"""Offline BLACKBULL XAUUSD 100R replay. Inputs are immutable; no Drive writes."""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backfill.replay_raw_weeks import load_run
from collector.pipeline import gold_range_merge as gold
from collector.pipeline.normalize import normalize_frame
from collector.pipeline.weekly import atomic_json, unpack_bundle

log = logging.getLogger(__name__)


def directories(inputs):
    for path in inputs:
        if path.is_file() and path.suffix == '.zip':
            with TemporaryDirectory() as temp:
                unpack_bundle(path, Path(temp), kind='raw')
                yield from directories([Path(temp)])
        elif path.is_dir():
            for manifest in sorted(path.rglob('manifest.json')):
                if (manifest.parent/'data.parquet').is_file():
                    yield manifest.parent
            for bundle in sorted(path.rglob('*.zip')):
                yield from directories([bundle])
        else:
            raise ValueError(f'Expected a raw root or a raw bundle: {path}')


def rebuild(inputs, output):
    if any(output.resolve().is_relative_to(p.resolve()) for p in inputs):
        raise ValueError('Rebuild destination must be separate from input roots')
    output.mkdir(parents=True, exist_ok=False)
    seen, captures, minutes, minute_starts = {}, [], {}, set()
    with TemporaryDirectory(dir=output) as temp:
        cache = Path(temp)
        for directory in directories(inputs):
            manifest, items = load_run(directory)
            run, sha = manifest['run_id'], manifest['sha256']
            if run in seen:
                if seen[run] != sha:
                    raise ValueError(f'Conflicting copies of {run}')
                continue
            seen[run] = sha
            if manifest.get('replay_reference_only'):
                continue
            phantom = bool(manifest.get('replay_phantom'))
            if 'phantom' in directory.parts and not phantom:
                raise ValueError('Ambiguous phantom capture mode')
            for item in items:
                req = item['request']
                if (req['broker'], req['symbol']) != gold.MARKET[:2]:
                    continue
                at = req['received_at']
                identity = f"{run}:{req['request_id']}"
                if not phantom and req['timeframe'] in ('1', '1m'):
                    frame = normalize_frame(item['frame'], drop_latest_candle=False)
                    if frame.faraz.any():
                        raise ValueError('Non-native M1 reference')
                    values = gold.grid(frame)
                    minute_starts.update(values[:, 0])
                    for bar in values[:-1]:
                        stamp = bar[0]
                        # Input traversal order must not decide a revised M1 value.
                        version = (at, identity)
                        if stamp not in minutes or minutes[stamp][0] < version:
                            minutes[stamp] = version, bar
                elif req['timeframe'] == gold.MARKET[2]:
                    declared = item.get('definition', {}).get('inputs', {}).get('phantomBars')
                    if (phantom or declared is not None) and declared is not phantom:
                        raise ValueError('Ambiguous range series definition')
                    file = cache/f'{len(captures)}.parquet'
                    item['frame'].to_parquet(file, index=False)
                    captures.append((at, identity, phantom, file))
            if len(seen) % 25 == 0:
                log.info('Verified %d archives, staged %d gold requests', len(seen), len(captures))
        if not minutes or not captures:
            raise ValueError('No native M1 reference or no successful gold range captures')
        closed = np.array([minutes[t][1] for t in sorted(minutes)])
        starts = np.array(sorted(minute_starts))
        totals = {}
        with (output/'decisions.jsonl').open('x') as stream:
            for phantom, mode in ((False, 'normal'), (True, 'phantom')):
                ref = gold.MinuteReference.from_grid(closed, starts, phantom)
                history = pd.DataFrame()
                for at, identity, is_phantom, file in sorted(captures):
                    if is_phantom != phantom:
                        continue
                    annotated, evidence = gold.classify_gold(pd.read_parquet(file), ref, phantom=phantom)
                    result, decision = gold.plan_gold(history, annotated, phantom=phantom, source=identity)
                    if result is not None:
                        history = result
                    stream.write(json.dumps(dict(mode=mode, raw=identity, captured=at.isoformat(),
                                                 **decision, **evidence))+'\n')
                if not history.empty:
                    history.to_parquet(output/f'{mode}.parquet', compression='zstd', index=False)
                totals[mode] = len(history)
    if not any(totals.values()):
        raise ValueError('No eligible observed gold bars')
    # Publish the completion marker last; an interrupted directory is not a valid rebuild.
    atomic_json(output/'complete.json', dict(policy=gold.POLICY, archives=seen, rows=totals,
                                             requests=len(captures)))
    return totals


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', action='append', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
    print(rebuild(args.input, args.output))
