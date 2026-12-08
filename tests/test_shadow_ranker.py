import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json

from adaptive_method import digest, initial
from opportunity_cohorts import scanner_coverage
from shadow_ranker import compare_scope, signed

SCOPE = 'DISCOVERY|test-shadow'
DAY0 = datetime(2026, 10, 19, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def at(day):
    return (DAY0+timedelta(days=day)).isoformat()


def row(i):
    candidates = []
    features = dict(A1_VOLUME=0, A2_TECHNICAL=0, A3_CATALYST=0, A4_ATTENTION=0, A5_SECTOR=0)
    # Champion's max score is BAD; training can discover the positive attention feature.
    for key, special, net in [('BAD', 'A1_VOLUME', -.02), ('GOOD', 'A4_ATTENTION', .03)]:
        candidates.append(dict(key=key, features={**features,special:100}, ranking_penalty=0,
                               features_recorded_at=at(i*3), net_return=net, benchmark_return=.01,
                               initial_risk_fraction=.02, costs_included=True, slippage_included=True,
                               outcome_reference='fixture'))
    return dict(cohort_id=f'id-{i}', scope_key=SCOPE, state='CLOSED', kind='SHADOW_SIMULATION',
                category='DISCOVERY', method_id='test-shadow', outcome_protocol='session-close-1.0.0',
                complete_universe=True, exit_session_verified=True, comparable_count=len(candidates),
                source_reference='fixture', source_scan_coverage={'complete':True,'markets':['US']},
                universe_frozen_at=at(i*3), signal_at=at(i*3), closed_at=at(i*3+1),
                outcomes_observed_at=at(i*3+2), candidates=candidates)


def store(rows):
    return signed(dict(schema_version=1,cohorts=rows),'store_hash')


def state():
    value=initial()
    value['scope']={'category':'DISCOVERY','method_id':'test-shadow'}
    value.pop('state_hash')
    return signed(value,'state_hash')


class ShadowRankerTest(unittest.TestCase):
    def test_partial_and_unattested_cohorts_do_not_train(self):
        rows=[row(i) for i in range(41)]
        rows[0]['source_scan_coverage']={'complete':False}
        rows[1].pop('source_scan_coverage')
        result=compare_scope(store(rows),SCOPE,state(),at(123))
        self.assertEqual('ATTESA_CAMPIONE',result['status'])
        self.assertEqual(39,result['qualified'])
        self.assertEqual(2,result['excluded']['SOURCE_SCAN_NOT_COMPLETE_OR_ATTESTED'])
        self.assertNotIn('model',result)

    def test_future_only_shadow_freezes_one_archivable_comparison(self):
        initial_rows=[row(i) for i in range(40)]
        receipt=compare_scope(store(initial_rows),SCOPE,state(),at(124))
        self.assertEqual('WAIT_FUTURE_SHADOW',receipt['status'])
        # Cohort 41 was frozen on day 123, before the model freeze at day 124.
        history=initial_rows+[row(i) for i in range(41,51)]
        pending=compare_scope(store(history),SCOPE,state(),at(154),receipt)
        self.assertEqual(9,pending['fresh_shadow'])
        done=compare_scope(store(history+[row(51)]),SCOPE,state(),at(156),pending)
        self.assertEqual('SHADOW_PASS_NOT_ACTIVATED',done['status'])
        self.assertEqual(10,done['shadow']['n'])
        self.assertNotIn('id-41',done['used_cohort_ids'])
        self.assertFalse(done['active_profile_changed'])
        self.assertFalse(done['ticket_authorized'])
        self.assertEqual(done,compare_scope(store(history+[row(51)]),SCOPE,state(),at(157),done))

    def test_outcomes_observed_late_cannot_enter_early_validation(self):
        rows=[row(i) for i in range(40)]
        rows[29]['outcomes_observed_at']=at(94)
        out=compare_scope(store(rows),SCOPE,state(),at(125))
        self.assertEqual('ATTESA_CAMPIONE',out['status'])
        self.assertEqual(8,out['validation_available'])

    def test_tampered_store_or_comparison_receipt_rejected(self):
        verified=store([row(0)])
        verified['cohorts'][0]['candidates'][0]['net_return']=1
        with self.assertRaisesRegex(ValueError,'STORE_HASH_MISMATCH'):
            compare_scope(verified,SCOPE,state(),at(5))
        verified=store([row(i) for i in range(40)])
        old=compare_scope(verified,SCOPE,state(),at(124))
        old['status']='SHADOW_PASS_NOT_ACTIVATED'
        with self.assertRaisesRegex(ValueError,'RECEIPT_HASH_MISMATCH'):
            compare_scope(verified,SCOPE,state(),at(125),old)

    def test_capture_does_not_count_partial_or_malformed_scans(self):
        level_a=dict(level='A',market='US',scan_complete=True,coverage=dict(expected_total=577,screening_accepted=577))
        level_b=dict(level='B',market='US',job_status='COMPLETE')
        self.assertTrue(scanner_coverage(dict(coverage=[level_a,level_b],errors=[]))['complete'])
        for coverage in [[level_a], [level_a,level_b,level_b], [{**level_a,'coverage':42},level_b],
                         [{**level_a,'scan_complete':False},level_b],
                         [{**level_a,'coverage':dict(expected_total=577,screening_accepted=576)},level_b]]:
            self.assertFalse(scanner_coverage(dict(coverage=coverage,errors=[]))['complete'])
        self.assertFalse(scanner_coverage(dict(coverage=[level_a,level_b],errors=['fixture']))['complete'])

    def test_cli_makes_new_receipt_and_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as root:
            data, out = Path(root)/'input.json', Path(root)/'receipt.json'
            data.write_text(json.dumps(dict(store=store([row(i) for i in range(4)]),
                                           scope=SCOPE,state=state(),as_of=at(13))))
            proc=[sys.executable,str(ROOT/'shadow_ranker.py'),str(data),str(out)]
            subprocess.run(proc, check=True, env={**os.environ,'WARMER':'0'})
            receipt=json.loads(out.read_text())
            self.assertEqual('ATTESA_CAMPIONE',receipt['status'])
            self.assertEqual(4,receipt['qualified'])
            self.assertNotEqual(0,subprocess.run(proc,capture_output=True).returncode)
            self.assertEqual(receipt,json.loads(out.read_text()))
