"""Recover the exact scheduled technical archive, not a financial RUN."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import re

from adaptive_method import digest, stamp
from cron_collector import SLOTS


def read_slot(slot, cron, get_archive):
    day, sep, minute = slot.partition('|') if isinstance(slot, str) else ('', '', '')
    try:
        valid_day = date.fromisoformat(day).isoformat() == day
    except ValueError:
        valid_day = False
    if not valid_day or not sep or minute not in SLOTS:
        raise ValueError('CYCLE_SLOT_INVALID')
    common = dict(slot=slot, technical_only=True, financial_run_completed=False,
                  ticket_authorized=False)
    if cron.get('slot') != slot:
        return {**common, 'status':'SLOT_NOT_AVAILABLE', 'observed_slot':cron.get('slot')}
    if cron.get('state') != 'ARCHIVED':
        return {**common, 'status':'ARCHIVE_NOT_READY', 'collector_state':cron.get('state')}
    job, object_id = cron.get('job_id'), cron.get('archive_object_id')
    if not isinstance(job, str) or not re.fullmatch(r'cycle-\d{1,24}', job) or not isinstance(object_id, str) or not re.fullmatch(r'[a-f0-9]{64}', object_id):
        return {**common, 'status':'ARCHIVE_REFERENCE_UNVERIFIED'}
    try:
        artifact = get_archive(job, object_id)
        archived_hash = artifact['archive_id']
        if digest({k:v for k,v in artifact.items() if k != 'archive_id'}) != archived_hash:
            return {**common, 'status':'ARCHIVE_HASH_MISMATCH'}
        scheduled_at = datetime.fromisoformat(day+'T'+minute+':00').replace(tzinfo=ZoneInfo('Europe/Rome'))
        frozen_at = stamp(artifact['frozen_at'])
        if not scheduled_at <= frozen_at <= scheduled_at + timedelta(minutes=45):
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
        complete = (cron.get('scan_complete') is True and not errors and all(map(completed, scans)))
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, AttributeError):
        return {**common, 'status':'ARCHIVE_READ_FAILED'}
    return {**common, 'status':'COMPLETE' if complete else 'PARTIAL',
            'scan_complete':complete, 'coverage':deepcopy(scans), 'technical_error_count':len(errors),
            'archive_id':archived_hash, 'archive_frozen_at':artifact.get('frozen_at'),
            'job_id':job, 'archive_object_id':object_id,
            'archive_path':f'/cycle-archive/{job}?archive_object_id={object_id}'}
