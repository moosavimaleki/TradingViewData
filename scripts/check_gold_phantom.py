#!/usr/bin/env python3
"""Reproduce the 2026-12-14 XAUUSD experiment. No network or Drive writes."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backfill.gold_phantom import PHANTOM_VERSION, fine_events, minute_events, replay
from backfill.phantom_from_normal import OPEN_OPPOSITE_MODEL, rebuild_from_normal
from backfill.phantom_metrics import ordered_score, rows


def millis(date):
    return pd.Timestamp(date, tz='UTC').value // 1_000_000


def iso(ms):
    return pd.Timestamp(ms, unit='ms', tz='UTC').isoformat()


def read(path, manifest):
    df = pd.read_parquet(path)
    if len(df) < 2 or not df.ts.is_monotonic_increasing or not df.bar_index.diff().iloc[1:].eq(1).all():
        raise ValueError(f'Incomplete or out-of-order input: {path}')
    fields = ['ts', 'open', 'high', 'low', 'close', 'volume']
    scaled = df[fields].to_numpy(dtype=float) * [1000, 100, 100, 100, 100, 1]
    if not np.isfinite(scaled).all() or not np.allclose(scaled, np.rint(scaled), atol=1e-3, rtol=0):
        raise ValueError(f'Off grid: {path}')
    manifest[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows(df.iloc[:-1])  # Last bar may still change.


def compare(actual, model, start, stop):
    """Inclusive UTC start, exclusive stop. Do not ignore extra model bars."""
    expected = [x for x in actual if start <= x[0] < stop]
    generated = [x for x in model if start <= x[0] < stop]
    if not expected:
        raise ValueError('Cannot score empty reference')
    exact = ordered_score(expected, generated, volume=True)
    return {
        'start': iso(start), 'stop_exclusive': iso(stop),
        'server': len(expected), 'model': len(generated),
        'exact_ordered_utc_ohlcv': exact, 'exact_ordered_utc_ohlc': ordered_score(expected, generated),
        'unmatched_server': len(expected) - exact, 'unmatched_model': len(generated) - exact,
        'identical_sequence': expected == generated,
        'missing_examples_ms_cents': list((Counter(expected) - Counter(generated)).elements())[:3],
        'extra_examples_ms_cents': list((Counter(generated) - Counter(expected)).elements())[:3],
    }


def save(path, model, start, stop, source):
    data = [x for x in model if start <= x[0] < stop]
    frame = pd.DataFrame(data, columns=['ts_ms', 'open', 'high', 'low', 'close', 'volume'])
    frame.insert(0, 'model_index', np.arange(len(frame)))
    frame['ts'] = frame.ts_ms / 1000
    for key in ('open', 'high', 'low', 'close'):
        frame[key] = frame[key] / 100
    frame['is_reconstructed'] = True
    frame['formula_version'] = PHANTOM_VERSION
    frame['source_model'] = source
    frame.to_parquet(path, index=False, compression='zstd')


def normal_only(bars):
    source = pd.DataFrame(bars, columns=['ts', 'open', 'high', 'low', 'close', 'volume'])
    source['ts'] = source.ts / 1000
    for field in ('open', 'high', 'low', 'close'):
        source[field] = source[field] / 100
    model, _ = rebuild_from_normal(source.assign(range_segment='raw'), tick_size=.01, width_ticks=100,
                                   model=OPEN_OPPOSITE_MODEL)
    return rows(model)


def run(inputs, output):
    output.mkdir(parents=True, exist_ok=False)
    manifest = {}
    report = {'symbol': 'XAUUSD', 'range': '100R', 'formula_version': PHANTOM_VERSION,
              'input_sha256': manifest, 'minute': {}, 'fine': {}}

    def series(prefix, tf, phantom=False):
        return read(inputs / f'{prefix}{tf}-{phantom}.parquet', manifest)

    # Explicit historical window, not a detector of whether bars are M1-derived.
    stop = millis('2026-12-13 23:00')
    for broker, prefix in [('BLACKBULL', 'history-'), ('PEPPERSTONE', 'phist-')]:
        minutes = series(prefix, '1')
        history = [x for x in minutes if x[0] < stop]
        reopen = next(x[:2] for x in minutes if x[0] >= stop)
        events = list(minute_events(history, reopen=reopen, carry_gaps=True))
        record = report['minute'][broker] = {
            'gaps': [(iso(x[0]), iso(y[0])) for x, y in zip(history, history[1:]) if y[0] - x[0] > 60_000],
            'reopening_quote_ms_cents': reopen,
        }
        for on in (False, True):
            generated = list(replay(events, phantom=on))
            actual = series(prefix, '100R', on)
            start = max(actual[0][0], history[0][0])
            # Report both scores: first minute may depend on prior session state.
            after_warmup = max(start, history[0][0] + 60_000)
            record['phantom' if on else 'normal'] = {
                'full': compare(actual, generated, start, stop),
                'after_first_input_minute': compare(actual, generated, after_warmup, stop),
            }
            if on:
                save(output / f'{broker}-historical.parquet', generated, start, stop, 'm1-anchored')

    for name, prefix, fine_prefix in [('BLACKBULL', '', 'session-'), ('PEPPERSTONE', 'hold-', 'hold-'),
                                      ('BLACKBULL-forward', 'forward-', 'forward-')]:
        unit = series(fine_prefix, '1R')
        ten = series(fine_prefix, '10R')
        hundred = series(prefix, '100R')
        events, offsets = fine_events(unit, ten, hundred)
        generated = list(replay(events))
        actual = series(prefix, '100R', True)
        start = max(unit[0][0], actual[0][0], hundred[0][0])
        if name.endswith('-forward'):
            start = max(start, millis('2026-12-14 08:31'))
        stop = min(unit[-1][0], ten[-1][0], hundred[-1][0], actual[-1][0]) + 1
        report['fine'][name] = {
            'alignment': offsets,
            'phantom': compare(actual, generated, start, stop),
            '100R_only_v2_split_volume': compare(actual, normal_only(hundred), start, stop),
            'normal_replay_control': compare(hundred, list(replay(events, phantom=False)), start, stop),
        }
        save(output / f'{name}-fine.parquet', generated, start, stop, 'normal-1R-10R-100R')
    (output / 'scores.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New directory')
    args = parser.parse_args()
    result = run(args.inputs, args.output)
    for section in ('minute', 'fine'):
        for name, record in result[section].items():
            metric = record['phantom']
            if section == 'minute':
                metric = metric['full']
            print(section, name, json.dumps(metric))
