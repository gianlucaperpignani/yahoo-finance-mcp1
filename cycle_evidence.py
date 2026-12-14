"""Recover the exact scheduled technical archive, not a financial RUN."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import re
import threading
import time

from adaptive_method import digest, stamp
from archive_client import ArchiveClient
from cron_collector import SLOTS
import scan_archive_store

ROME = ZoneInfo('Europe/Rome')


def _slot_time(slot):
    day, sep, minute = slot.partition('|') if isinstance(slot, str) else ('', '', '')
    try:
        valid_day = date.fromisoformat(day).isoformat() == day
    except ValueError:
        valid_day = False
    if not valid_day or not sep or minute not in SLOTS:
        raise ValueError('CYCLE_SLOT_INVALID')
    return datetime.fromisoformat(day+'T'+minute+':00').replace(tzinfo=ROME)


def _in_slot(scheduled, artifact):
    return scheduled <= stamp(artifact['frozen_at']) <= scheduled + timedelta(minutes=45)


class RecentArchiveReference:
    """Bounded restart fallback using only the signed finished scanner references."""

    def __init__(self, factory=ArchiveClient.from_env, wall=None, monotonic=time.monotonic):
        self.factory = factory
        self.wall = wall or (lambda: datetime.now(ROME))
        self.monotonic = monotonic
        self.lock = threading.Lock()
        self.refs = ()
        self.loaded_at = None
        self.objects = {}

    def lookup(self, slot):
        scheduled = _slot_time(slot)
        age = self.wall() - scheduled
        if not timedelta(minutes=3) <= age <= timedelta(days=4):
            return None
        with self.lock:
            now = self.monotonic()
            client = None
            if self.loaded_at is None or now-self.loaded_at >= 60:
                client = self.factory()
                result = client._call('learning_scan_refs').get('refs')
                if (not isinstance(result, list) or len(result) > 14
                        or any(not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{64}', key) for key in result)):
                    raise ValueError('SCAN_SLOT_REFERENCES_INVALID')
                # The gateway returns claims in insertion order, oldest first;
                # this fallback only covers the two latest finished slots.
                self.refs = tuple(dict.fromkeys(reversed(result)))[:2]
                self.objects = {k:v for k,v in self.objects.items() if k in self.refs}
                self.loaded_at = self.monotonic()
            selected = []
            error = None
            for ref in self.refs:
                try:
                    if ref not in self.objects:
                        client = client or self.factory()
                        self.objects[ref] = scan_archive_store.read_reference(ref, client)
                    job, artifact = self.objects[ref]
                    if _in_slot(scheduled, artifact):
                        selected.append((job, ref, artifact))
                except (KeyError, ValueError, TypeError, OSError, RuntimeError, AttributeError) as exc:
                    error = exc
            if len(selected) > 1:
                raise ValueError('SCAN_SLOT_REFERENCE_AMBIGUOUS')
            if not selected and error is not None:
                raise error
            return selected[0] if selected else None


def read_slot(slot, cron, get_archive, recover=None):
    scheduled_at = _slot_time(slot)
    minute = slot.split('|')[1]
    common = dict(slot=slot, technical_only=True, financial_run_completed=False,
                  ticket_authorized=False)
    archive = None
    recovered = False
    if cron.get('slot') != slot or cron.get('state') != 'ARCHIVED':
        if cron.get('slot') == slot:
            missing = {**common, 'status':'ARCHIVE_NOT_READY', 'collector_state':cron.get('state')}
        else:
            missing = {**common, 'status':'SLOT_NOT_AVAILABLE', 'observed_slot':cron.get('slot')}
        if recover is None or (cron.get('slot') == slot and cron.get('state') in ('CLAIMING','SCANNING')):
            return missing
        try:
            reference = recover(slot)
        except (KeyError, ValueError, TypeError, OSError, RuntimeError, AttributeError):
            return {**missing, 'recovery_status':'ARCHIVE_REFERENCE_UNAVAILABLE'}
        if reference is None:
            return missing
        job, object_id, archive = reference
        recovered = True
    else:
        job, object_id = cron.get('job_id'), cron.get('archive_object_id')
    if not isinstance(job, str) or not re.fullmatch(r'cycle-\d{1,24}', job) or not isinstance(object_id, str) or not re.fullmatch(r'[a-f0-9]{64}', object_id):
        return {**common, 'status':'ARCHIVE_REFERENCE_UNVERIFIED'}
    try:
        artifact = archive if recovered else get_archive(job, object_id)
        archived_hash = artifact['archive_id']
        if digest({k:v for k,v in artifact.items() if k != 'archive_id'}) != archived_hash:
            return {**common, 'status':'ARCHIVE_HASH_MISMATCH'}
        if not _in_slot(scheduled_at, artifact):
            return {**common, 'status':'ARCHIVE_SLOT_TIME_MISMATCH'}
        scans, errors = artifact['coverage'], artifact['errors']
        keys = {(row['market'], row['level']) for row in scans}
        expected = {(market,level) for market in SLOTS[minute] for level in ('A','B')}
        if len(scans) != len(expected) or keys != expected or not isinstance(errors,list):
            return {**common, 'status':'ARCHIVE_SCOPE_MISMATCH'}
        def completed(row):
            if row['level'] == 'B':
                return row.get('job_status') == 'COMPLETE'
            counts = row.get('coverage') or {}
            expected_n = counts.get('expected_total')
            return (row.get('scan_complete') is True and type(expected_n) is int
                    and expected_n > 0 and counts.get('screening_accepted') == expected_n)
        complete = ((recovered or cron.get('scan_complete') is True)
                    and not errors and all(map(completed, scans)))
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, AttributeError):
        return {**common, 'status':'ARCHIVE_READ_FAILED'}
    return {**common, 'status':'COMPLETE' if complete else 'PARTIAL',
            'scan_complete':complete, 'coverage':deepcopy(scans), 'technical_error_count':len(errors),
            'diagnostics':deepcopy(artifact.get('diagnostics')),
            'archive_id':archived_hash, 'archive_frozen_at':artifact.get('frozen_at'),
            'job_id':job, 'archive_object_id':object_id,
            'reference_source':'DURABLE_RECENT_ARCHIVE' if recovered else 'COLLECTOR_SLOT',
            'archive_path':f'/cycle-archive/{job}?archive_object_id={object_id}'}
