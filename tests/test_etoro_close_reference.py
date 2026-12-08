import io
import json
import unittest
from unittest.mock import patch

from etoro_close_reference import fetch, project


def row(instrument_id, price, stamp='2026-12-07 00:00:00Z'):
    return {'instrumentId': instrument_id, 'officialClosingPrice': 900,
            'closingPrices': {'daily': {'price': price, 'date': stamp}}}


class Response(io.BytesIO):
    status = 200


class CloseReferenceTests(unittest.TestCase):
    def test_selects_only_dated_daily_close_for_requested_ids(self):
        payload = [row(4167, 53.8), row(14356, 4.47), row(1, 200)]
        with patch('etoro_close_reference.auth_headers', return_value={'x-request-id': 'test'}):
            result = fetch([4167, 14356], '2026-12-07',
                           opener=lambda request, timeout: Response(json.dumps(payload).encode()))
        self.assertTrue(result['not_bid_ask'])
        self.assertEqual({'4167', '14356'}, set(result['records']))
        self.assertEqual(4.47, result['records']['14356']['close'])
        self.assertEqual(64, len(result['response_sha256']))

    def test_wrong_date_duplicates_and_missing_do_not_fall_back_to_undated_close(self):
        payload = [row(4167, 53.8, '2026-12-04 00:00:00Z'), row(14356, 4.47), row(14356, 4.47)]
        result = project(payload, [4167, 14356, 1], '2026-12-07')
        self.assertEqual(['WRONG_SESSION', 'AMBIGUOUS', 'MISSING'], [r['status'] for r in result.values()])
        self.assertTrue(all('close' not in r for r in result.values()))

    def test_bad_values_and_truncated_body_fail_closed(self):
        for price in (-1, 0, float('nan'), True, '4.47'):
            self.assertEqual('INVALID', project([row(14356, price)], [14356], '2026-12-07')['14356']['status'])
        with patch('etoro_close_reference.auth_headers', return_value={'x-request-id': 'test'}), \
             patch('etoro_close_reference.MAX_RESPONSE_BYTES', 10):
            with self.assertRaisesRegex(ValueError, 'ETORO_CLOSE_RESPONSE_TOO_LARGE'):
                fetch([14356], '2026-12-07', opener=lambda request, timeout: Response(b'x' * 11))
