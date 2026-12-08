"""Read-only diagnostic for dated eToro closes; not a live quote or risk input."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import math
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from etoro_history import BASE, NoRedirect, auth_headers

PATH = '/api/v1/market-data/instruments/history/closing-price'
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}[T ]00:00:00(?:Z|\+00:00)')


def project(payload, ids, expected_session):
    """Match exactly the documented daily date, never the undated top-level close."""
    if type(payload) is not list:
        raise ValueError('ETORO_CLOSE_RESPONSE_INVALID')
    if not ids or len(ids) > 20 or any(type(i) is not int or not 0 < i < 10**15 for i in ids) or len(set(ids)) != len(ids):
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


def _download(opener=None):
    """One bounded market-data GET. Never publish headers or the bulk body."""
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
        'payload': json.loads(raw),
    }


def _projection(snapshot, ids, expected_session):
    return {**{k:v for k,v in snapshot.items() if k != 'payload'},
            'records': project(snapshot['payload'], ids, expected_session),
            'ticket_authorized': False}


def fetch(ids, expected_session, opener=None):
    """Run a bounded read for a local diagnostic, with no shared state."""
    project([], ids, expected_session)
    return _projection(_download(opener), ids, expected_session)


class FeedUnavailable(RuntimeError):
    def __init__(self, code, retry_after_s):
        super().__init__(code)
        self.retry_after_s = retry_after_s


class CloseFeed:
    """One full request per cache interval, even across IDs and caller dates."""
    def __init__(self, download=_download, clock=time.monotonic, ttl_s=300):
        self.download, self.clock, self.ttl_s = download, clock, ttl_s
        self.lock = threading.Lock()
        self.snapshot = None
        self.expires = self.retry_at = 0.
        self.error = None

    def get(self, ids, expected_session):
        project([], ids, expected_session)
        with self.lock:
            now = self.clock()
            if now < self.retry_at:
                raise FeedUnavailable(self.error, max(1, math.ceil(self.retry_at-now)))
            if self.snapshot is None or now >= self.expires:
                self.snapshot = None  # never serve expired data if refresh fails
                delay = 60
                try:
                    snapshot = self.download()
                    # Keep only the documented dated market-data fields in memory.
                    payload = snapshot['payload']
                    if type(payload) is not list:
                        raise ValueError('ETORO_CLOSE_RESPONSE_INVALID')
                    snapshot['payload'] = [
                        {'instrumentId': row.get('instrumentId'), 'closingPrices': {'daily':
                            (row.get('closingPrices') or {}).get('daily')
                            if isinstance(row.get('closingPrices'), dict) else None}}
                        for row in payload if isinstance(row, dict)
                    ]
                except (ValueError, KeyError, TypeError, URLError, OSError) as exc:
                    code = 'ETORO_CLOSE_FEED_UNAVAILABLE'
                    if isinstance(exc, HTTPError):
                        code = 'ETORO_CLOSE_HTTP_' + str(exc.code)
                        if exc.code == 429:
                            try: delay = min(3600, max(60, int(exc.headers.get('Retry-After', '60'))))
                            except (AttributeError, TypeError, ValueError): pass
                    elif isinstance(exc, ValueError) and str(exc).startswith('ETORO_CLOSE_'):
                        code = str(exc)
                    elif isinstance(exc, ValueError) and str(exc).startswith('ETORO_AUTH_NOT_CONFIGURED:'):
                        code = 'ETORO_CLOSE_AUTH_NOT_CONFIGURED'
                    self.error, self.retry_at = code, self.clock() + delay
                    raise FeedUnavailable(code, delay) from None
                self.snapshot = snapshot
                self.expires = self.clock() + self.ttl_s
            return _projection(self.snapshot, ids, expected_session)


feed = CloseFeed()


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
