"""Experimental, offline comparison of a learned ranker to the current profile.

Input is the existing verified cohort store, never trade P/L. The only output is
an experiment receipt. Nothing here writes the Registry or activates a profile.
"""
import argparse
import json
from pathlib import Path
import random

import numpy as np

from adaptive_method import CONFIG, cohorts, digest, evaluate, stamp, validate_state

VERSION = 'shadow-ridge-1.0.0'
FEATURES = tuple(sorted(CONFIG['profiles']['balanced']))
RIDGE_ALPHA = 0.1  # fixed before inspecting any validation or shadow outcomes


def signed(data, field):
    return {**data, field: digest(data)}


def verify(data, field):
    if not isinstance(data, dict):
        raise ValueError(f'{field.upper()}_INVALID')
    payload = {k: v for k, v in data.items() if k != field}
    if not data.get(field) or data[field] != digest(payload):
        raise ValueError(f'{field.upper()}_MISMATCH')


def feature_vector(candidate):
    return [candidate['features'][k] / 100 for k in FEATURES] + [candidate.get('ranking_penalty', 0) / 100, 1.0]


def fit(rows):
    # A cohort with more candidates does not receive more total weight.
    x, y = [], []
    for row in rows:
        weight = len(row['candidates']) ** -0.5
        for c in row['candidates']:
            x.append([f * weight for f in feature_vector(c)])
            y.append(weight * c['net_return'] / c['initial_risk_fraction'])
    x, y = np.asarray(x), np.asarray(y)
    regularizer = np.eye(x.shape[1]) * RIDGE_ALPHA
    regularizer[-1, -1] = 0  # intercept
    weights = np.linalg.solve(x.T @ x + regularizer, x.T @ y).tolist()
    if not np.all(np.isfinite(weights)):
        raise ValueError('MODEL_WEIGHTS_INVALID')
    return weights


def compare(rows, weights, baseline):
    champion = evaluate(rows, baseline)
    selected = [min(row['candidates'],
                    key=lambda c: (-sum(a*b for a, b in zip(feature_vector(c), weights)), c['key']))
                for row in rows]
    returns = [c['net_return'] for c in selected]
    excess = [c['net_return'] - c['benchmark_return'] for c in selected]
    utility = [net / c['initial_risk_fraction'] for net, c in zip(returns, selected)]
    diffs = [a-b for a, b in zip(utility, champion.pop('utility'))]
    rng = random.Random(20261208)
    boot = sorted(sum(rng.choices(diffs, k=len(diffs))) / len(diffs) for _ in range(1000))
    wealth, peak, drawdown = 1., 1., 0.
    for net in returns:
        wealth *= 1 + net
        peak = max(peak, wealth)
        drawdown = max(drawdown, 1 - wealth / peak)
    challenger = dict(n=len(rows), mean_r=sum(utility)/len(utility),
                      mean_excess=sum(excess)/len(excess), drawdown=drawdown,
                      net_compound_return=wealth-1)
    passed = (boot[24] > 0 and challenger['mean_excess'] >= champion['mean_excess']
              and drawdown <= champion['drawdown']
              and challenger['net_compound_return'] > champion['net_compound_return'])
    return dict(pass_=passed, n=len(rows), paired_mean_r=sum(diffs)/len(diffs),
                interval95=[boot[24], boot[974]], challenger=challenger, champion=champion)


def compare_scope(store, scope, state, as_of, previous=None):
    """Fit once, validate once, then test on cohorts frozen after the receipt."""
    verify(store, 'store_hash')
    validate_state(state)
    now = stamp(as_of)
    category, sep, method = scope.partition('|')
    if not sep or not method or state.get('scope') != dict(category=category, method_id=method):
        raise ValueError('SHADOW_BASELINE_SCOPE_MISMATCH')
    if store.get('schema_version') != 1 or not isinstance(store.get('cohorts'), list):
        raise ValueError('SHADOW_STORE_INVALID')
    baseline = state['active']
    matched = [r for r in store['cohorts'] if r.get('scope_key') == scope and r.get('state') == 'CLOSED']
    excluded = {}
    ready = []
    for row in matched:
        candidates=row.get('candidates')
        reason = None
        if row.get('exit_session_verified') is not True:
            reason = 'EXIT_SESSION_NOT_VERIFIED'
        elif (row.get('source_scan_coverage') or {}).get('complete') is not True:
            reason = 'SOURCE_SCAN_NOT_COMPLETE_OR_ATTESTED'
        elif (not isinstance(candidates, list) or len(candidates) < 2
              or row.get('comparable_count') != len(candidates)
              or not all(isinstance(c, dict) and c.get('outcome_reference') for c in candidates)):
            reason = 'COMPARABLE_OUTCOMES_MISSING'
        elif row.get('category') != category or row.get('method_id') != method:
            reason = 'ROW_SCOPE_MISMATCH'
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        else:
            ready.append(row)
    rows, rejected = cohorts(ready, now)
    for reason in rejected:
        # Never echo unrelated source data in a compact receipt.
        key = reason.get('reason') if reason.get('reason') in {'MIXED_CATEGORY_OR_METHOD','OVERLAPPING_COHORTS'} else 'COHORT_CONTRACT_INVALID'
        excluded[key] = excluded.get(key, 0) + 1
    baseline_epoch = dict(revision=state.get('revision'), activated_at=state.get('activated_at'))
    base = dict(version=VERSION, scope=scope, baseline=baseline, baseline_epoch=baseline_epoch, as_of=as_of,
                dataset_hash=digest(rows), store_hash=store['store_hash'],
                training_required=CONFIG['min_training'], validation_required=CONFIG['min_validation'],
                shadow_required=CONFIG['min_shadow'], closed_labeled=len(matched),
                qualified=len(rows), excluded=excluded, results_are_simulated=True,
                active_profile_changed=False, ticket_authorized=False)
    n,v,k=CONFIG['min_training'],CONFIG['min_validation'],CONFIG['min_shadow']
    if previous:
        verify(previous, 'receipt_hash')
        if (previous.get('version') != VERSION or previous.get('scope') != scope
                or previous.get('baseline') != baseline or previous.get('baseline_epoch') != baseline_epoch
                or stamp(previous['as_of']) > now):
            raise ValueError('SHADOW_RECEIPT_MISMATCH')
        if previous['status'] in {'VALIDATION_REJECTED', 'SHADOW_REJECTED', 'SHADOW_PASS_NOT_ACTIVATED'}:
            return previous
        if previous['status'] == 'WAIT_FUTURE_SHADOW':
            frozen = stamp(previous['model_frozen_at'])
            fresh = [r for r in rows if stamp(r['universe_frozen_at']) > frozen
                     and stamp(r['signal_at']) > frozen
                     and r['cohort_id'] not in previous['used_cohort_ids']]
            model = previous['model']
            if len(fresh) < k:
                return signed({**base, **{x:previous[x] for x in ('model','model_frozen_at','validation','used_cohort_ids')},
                               'status':'WAIT_FUTURE_SHADOW','fresh_shadow':len(fresh)}, 'receipt_hash')
            evidence = compare(fresh[:k], model['weights'], baseline)
            return signed({**base, 'model':model, 'model_frozen_at':previous['model_frozen_at'],
                           'validation':previous['validation'], 'shadow':evidence,
                           'used_cohort_ids':previous['used_cohort_ids']+[r['cohort_id'] for r in fresh[:k]],
                           'status':'SHADOW_PASS_NOT_ACTIVATED' if evidence['pass_'] else 'SHADOW_REJECTED'}, 'receipt_hash')
        if previous['status'] != 'ATTESA_CAMPIONE':
            raise ValueError('SHADOW_RECEIPT_STATUS_INVALID')
    if len(rows) < n:
        return signed({**base, 'status':'ATTESA_CAMPIONE'}, 'receipt_hash')
    training = rows[:n]
    cutoff = max(stamp(r['outcomes_observed_at']) for r in training)
    validation = [r for r in rows[n:] if stamp(r['universe_frozen_at']) > cutoff][:v]
    if len(validation) < v:
        return signed({**base, 'status':'ATTESA_CAMPIONE','validation_available':len(validation)}, 'receipt_hash')
    weights = fit(training)
    evidence = compare(validation, weights, baseline)
    model = dict(features=list(FEATURES)+['ranking_penalty','intercept'], weights=weights,
                 ridge_alpha=RIDGE_ALPHA, training_hash=digest(training), validation_hash=digest(validation))
    return signed({**base, 'model':model, 'model_frozen_at':as_of, 'validation':evidence,
                   'used_cohort_ids':[r['cohort_id'] for r in training+validation],
                   'status':'WAIT_FUTURE_SHADOW' if evidence['pass_'] else 'VALIDATION_REJECTED'}, 'receipt_hash')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='Private JSON: store, scope, state, as_of, optional previous receipt')
    parser.add_argument('receipt', type=Path, help='New output JSON path')
    args = parser.parse_args()
    data = json.loads(args.input.read_text())
    output = compare_scope(data['store'], data['scope'], data['state'], data['as_of'], data.get('previous'))
    with args.receipt.open('x') as out:
        json.dump(output, out, ensure_ascii=False, allow_nan=False, indent=2)
        out.write('\n')


if __name__ == '__main__':
    main()
