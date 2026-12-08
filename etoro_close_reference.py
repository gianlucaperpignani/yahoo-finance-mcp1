"""Read-only diagnostic for dated eToro closes; not a live quote or risk input."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import math
import re
from urllib.request import Request, build_opener

from etoro_history import BASE, NoRedirect, auth_headers

PATH = '/api/v1/market-data/instruments/history/closing-price'
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}[T ]00:00:00(?:Z|\+00:00)')


def project(payload, ids, expected_session):
    """Match exactly the documented daily date, never the undated top-level close."""
    if type(payload) is not list:
        raise ValueError('ETORO_CLOSE_RESPONSE_INVALID')
    if not ids or len(ids) > 20 or any(type(i) is not int or i <= 0 for i in ids):
        raise ValueError('ETORO_CLOSE_IDS_INVALID')
    session = date.fromisoformat(expected_session).isoformat()
    if session != expected_session:
        raise ValueError('ETORO_CLOSE_DATE_INVALID')
    matches = {i: [] for i in ids}
    for record in payload:
        i = record.get('instrumentId') if isinstance(record, dict) else None
        if type(i) is int and i in matches:
            matches[i].append(record)
    result = {}
    for i, rows in matches.items():
        state = 'MISSING' if not rows else 'AMBIGUOUS' if len(rows) > 1 else 'INVALID'
        record = {'status': state}
        if len(rows) == 1:
            closes = rows[0].get('closingPrices')
            daily = closes.get('daily') if isinstance(closes, dict) else None
            if isinstance(daily, dict):
                stamp, price = daily.get('date'), daily.get('price')
                if isinstance(stamp, str) and _DATE.fullmatch(stamp):
                    try:
                        observed = date.fromisoformat(stamp[:10]).isoformat()
                    except ValueError:
                        observed = None
                    if observed is not None and observed != session:
                        record = {'status': 'WRONG_SESSION', 'observed_session': observed}
                    elif observed == session and type(price) in (float, int) and 0 < price <= 1e12 and math.isfinite(price):
                        record = {'status': 'MATCHED', 'session_date': session, 'close': price, 'source_date': stamp}
        result[str(i)] = record
    return result


def fetch(ids, expected_session, opener=None):
    """One bounded GET, project locally. Do not retry or publish private headers."""
    project([], ids, expected_session)
    headers = auth_headers()
    read = opener or build_opener(NoRedirect()).open
    with read(Request(BASE + PATH, headers=headers, method='GET'), timeout=20) as response:
        if response.status != 200:
            raise ValueError('ETORO_CLOSE_HTTP_' + str(response.status))
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError('ETORO_CLOSE_RESPONSE_TOO_LARGE')
    return {
        'source': PATH, 'kind': 'OFFICIAL_DAILY_CLOSE_REFERENCE', 'not_bid_ask': True,
        'request_id': headers['x-request-id'], 'response_sha256': hashlib.sha256(raw).hexdigest(),
        'received_at': datetime.now(timezone.utc).isoformat(),
        'records': project(json.loads(raw), ids, expected_session),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True, help='Attested prior regular session date (YYYY-MM-DD)')
    parser.add_argument('instrument_id', nargs='+', type=int)
    args = parser.parse_args()
    try:
        result = fetch(args.instrument_id, args.session)
    except Exception as exc:
        # Do not log transport data, arbitrary provider bodies or credentials.
        error = str(exc) if isinstance(exc, ValueError) and str(exc).startswith('ETORO_CLOSE_') else type(exc).__name__
        print(json.dumps({'status': 'UNVERIFIED', 'error': error}))
        return 2
    print(json.dumps(result, allow_nan=False))
    return 0 if all(r['status'] == 'MATCHED' for r in result['records'].values()) else 2


if __name__ == '__main__':
    raise SystemExit(main())
