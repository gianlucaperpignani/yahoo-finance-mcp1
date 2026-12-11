"""Both recovery paths are read-only and fail closed."""
import json
import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.error import HTTPError

import server
from adaptive_method import digest
from cycle_evidence import RecentArchiveReference, read_slot
from etoro_close_reference import CloseFeed, FeedUnavailable

SLOT = '2026-12-08|16:00'
CURRENT = dict(slot=SLOT, state='ARCHIVED', job_id='cycle-123',
               archive_object_id='a'*64, scan_complete=False)


def artifact(when='2026-12-08T15:05:00Z', complete=False):
    a = dict(frozen_at=when,
             coverage=[dict(market='US', level='A', scan_complete=complete,
                            coverage=dict(screening_accepted=576,expected_total=577)),
                       dict(market='US', level='B', job_status='COMPLETE')],
             errors=[])
    a['archive_id']=digest(a)
    return a


def snapshot():
    return dict(request_id='test-read', kind='OFFICIAL_DAILY_CLOSE_REFERENCE', not_bid_ask=True,
                payload=[dict(instrumentId=i, closingPrices={'daily':{'price':i/10,'date':'2026-12-07 00:00:00Z'}})
                         for i in (101, 102, 103)])


class RecoveryRoutesTest(unittest.TestCase):
    def test_one_bulk_call_serves_different_ids_and_sessions(self):
        calls=[]
        feed=CloseFeed(download=lambda: calls.append(1) or snapshot())
        self.assertEqual('MATCHED',feed.get([101],'2026-12-07')['records']['101']['status'])
        self.assertEqual('WRONG_SESSION',feed.get([102],'2026-12-08')['records']['102']['status'])
        self.assertEqual([1],calls)
        self.assertNotIn('payload',feed.get([103],'2026-12-07'))

    def test_expired_data_not_served_on_rate_limit(self):
        now=[1.]
        calls=[]
        def download():
            calls.append(1)
            if len(calls)>1:
                raise HTTPError('https://invalid.invalid',429,'wait',{'Retry-After':'99'},None)
            return snapshot()
        feed=CloseFeed(download=download,clock=lambda:now[0],ttl_s=1)
        self.assertEqual('MATCHED',feed.get([101],'2026-12-07')['records']['101']['status'])
        now[0]=3.
        for _ in range(2):
            with self.assertRaises(FeedUnavailable) as err:
                feed.get([101],'2026-12-07')
            self.assertEqual(99,err.exception.retry_after_s)
        self.assertEqual(2,len(calls))

    def test_scope_and_exact_time_guard_archive(self):
        self.assertEqual('SLOT_NOT_AVAILABLE',read_slot(SLOT,{**CURRENT,'slot':'2026-12-07|16:00'},
                                                       lambda *a: self.fail('unexpected read'))['status'])
        self.assertEqual('ARCHIVE_SLOT_TIME_MISMATCH',read_slot(SLOT,CURRENT,
                          lambda *a: artifact('2026-12-08T14:59:59Z'))['status'])
        out=read_slot(SLOT,CURRENT,lambda *a:artifact())
        self.assertEqual('PARTIAL',out['status'])
        self.assertEqual(576,out['coverage'][0]['coverage']['screening_accepted'])
        self.assertFalse(out['financial_run_completed'])
        self.assertFalse(out['ticket_authorized'])
        altered=artifact()
        altered['coverage'][0]['market']='EU'
        self.assertEqual('ARCHIVE_HASH_MISMATCH',read_slot(SLOT,CURRENT,lambda *a:altered)['status'])

    def test_signed_recent_archives_survive_slot_switch_or_restart(self):
        eu_slot = '2026-12-08|09:20'
        eu = artifact('2026-12-08T08:24:00Z')
        for row in eu['coverage']:
            row['market'] = 'EU'
        eu['archive_id'] = digest({k:v for k,v in eu.items() if k != 'archive_id'})
        us = artifact(complete=True)
        us['coverage'][0]['coverage']['screening_accepted'] = 577
        us['archive_id'] = digest({k:v for k,v in us.items() if k != 'archive_id'})
        client = unittest.mock.Mock()
        client._call.return_value={'refs':['c'*64, 'b'*64, 'a'*64]}
        reader = RecentArchiveReference(lambda:client,
            wall=lambda:datetime.fromisoformat('2026-12-08T21:40:00+01:00'))
        data={'a'*64:('cycle-123',us),'b'*64:('cycle-122',eu)}
        def loaded(key, client):
            return data[key]
        with patch('cycle_evidence.scan_archive_store.read_reference', side_effect=loaded) as fetch, \
             patch.object(server,'recent_scan_reference',reader), \
             patch.object(server.cron_collector_runtime,'archived_slot',return_value=None), \
             patch.object(server.cron_collector_runtime,'status',return_value={'state':'IDLE'}), \
             patch.object(server.cycle_scanner,'get_archive',side_effect=AssertionError('unexpected fetch')):
            with server.app.test_client() as c:
                e = c.get('/scan-slot-evidence',query_string={'slot':eu_slot}).get_json()
                self.assertEqual('PARTIAL',e['status'])
                self.assertEqual('DURABLE_RECENT_ARCHIVE',e['reference_source'])
                self.assertEqual('b'*64,e['archive_object_id'])
                self.assertFalse(e['financial_run_completed'])
                self.assertFalse(e['ticket_authorized'])
                u = c.get('/scan-slot-evidence',query_string={'slot':SLOT}).get_json()
                self.assertEqual('COMPLETE',u['status'])
                self.assertEqual(577,u['coverage'][0]['coverage']['screening_accepted'])
                mcp = c.post('/mcp',json={'jsonrpc':'2.0','id':1,'method':'tools/call',
                       'params':{'name':'get_scan_slot_evidence','arguments':{'slot':eu_slot}}}).get_json()
                self.assertEqual(e,json.loads(mcp['result']['content'][0]['text']))
            self.assertEqual(2,fetch.call_count)
            client._call.assert_called_once_with('learning_scan_refs')

    def test_recovery_cannot_present_wrong_scope_date_or_financial_evidence(self):
        ref='a'*64
        no_fetch=lambda *a:self.fail('unexpected fetch')
        def recovered_with(a):
            return read_slot('2026-12-08|09:20',{'slot':SLOT},no_fetch,
                             recover=lambda slot:('cycle-123',ref,a))
        self.assertEqual('ARCHIVE_SLOT_TIME_MISMATCH',recovered_with(artifact())['status'])
        self.assertEqual('ARCHIVE_SCOPE_MISMATCH',recovered_with(artifact('2026-12-08T08:25:00Z'))['status'])
        self.assertEqual('ARCHIVE_NOT_READY',read_slot(SLOT,{'slot':SLOT,'state':'SCANNING'},no_fetch,
                         recover=no_fetch)['status'])

    def test_live_completed_slot_uses_exact_memory_reference_not_fallback(self):
        with patch.object(server.cron_collector_runtime,'archived_slot',return_value=CURRENT), \
             patch.object(server.cron_collector_runtime,'status',side_effect=AssertionError('wrong pointer')), \
             patch.object(server.cycle_scanner,'get_archive',return_value=artifact()) as fetch:
            out=server.scan_slot_evidence(SLOT)
            self.assertEqual('COLLECTOR_SLOT',out['reference_source'])
            fetch.assert_called_once_with('cycle-123','a'*64)

    def test_rest_and_mcp_are_equivalent_and_read_only(self):
        headers={'content-type':'application/json'}
        with patch.object(server,'broker_close_feed',CloseFeed(download=snapshot)), \
             patch.object(server.cron_collector_runtime,'status',return_value=CURRENT), \
             patch.object(server.cycle_scanner,'get_archive',return_value=artifact()):
            with server.app.test_client() as c:
                rates=c.get('/broker-close-reference?session=2026-12-07&instrument_ids=101,102').get_json()
                self.assertEqual({'101','102'},set(rates['records']))
                self.assertEqual(400,c.get('/broker-close-reference?session=2026-12-07&instrument_ids=101,101').status_code)
                self.assertEqual(400,c.get('/broker-close-reference?session=2026-99-99&instrument_ids=101').status_code)
                self.assertEqual(400,c.get('/scan-slot-evidence?slot=old').status_code)
                self.assertEqual('PARTIAL',c.get('/scan-slot-evidence',query_string={'slot':SLOT}).get_json()['status'])
                mcp=c.post('/mcp',json={'jsonrpc':'2.0','id':1,'method':'tools/call',
                       'params':{'name':'get_scan_slot_evidence','arguments':{'slot':SLOT}}},headers=headers).get_json()
                self.assertEqual('PARTIAL',json.loads(mcp['result']['content'][0]['text'])['status'])
                self.assertFalse(mcp['result']['isError'])
