#!/usr/bin/env python3
"""Merge real server phantom captures, never synthesize phantom prices.

BLACKBULL XAUUSD 100R uses its own raw and a native M1 reference. For other
markets, source labels are transferred only from the explicitly paired normal request,
for complete timestamp groups with identical ordered volumes. This conservative
policy does not claim independent tick verification or use normal OHLC as phantom.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
from collections import Counter
import json
import logging
from pathlib import Path
import sys

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backfill.replay_raw_weeks import load_run
from collector.pipeline import gold_range_merge as gold
from collector.pipeline.range_source import classify_snapshot, FINE_LABELS
from collector.pipeline.range_guard import plan_raw_segments
from collector.pipeline.weekly import open_week, save_week, week_key, atomic_json


def annotate(phantom, normal, *, run_id, request_id, captured):
    frame, _ = classify_snapshot(phantom, None, run_id=run_id,
        request_id=request_id, captured_at_UTC=captured)
    # Never infer identity from WS indexes across separate connections.
    left = frame[['ts','volume']].copy()
    right = normal[['ts','volume','source_class']].copy()
    for data in (left,right):
        data['ordinal'] = data.groupby('ts',sort=False).cumcount()
        data['group_rows'] = data.groupby('ts',sort=False).ts.transform('size')
    paired = left.merge(right,on=['ts','ordinal'],how='left',sort=False,
                        suffixes=('_phantom','_normal'),validate='one_to_one')
    valid = (paired.volume_phantom.eq(paired.volume_normal)
             & paired.group_rows_phantom.eq(paired.group_rows_normal)
             & paired.source_class.isin(FINE_LABELS))
    whole_group = valid.groupby(paired.ts,sort=False).transform('all').to_numpy()
    frame.loc[whole_group, 'source_class'] = 'corroborated_candidate'
    frame.loc[whole_group, 'reason'] = 'Paired normal clean timestamp group with identical ordered volumes'
    return frame


def apply_pair(args):
    req, item, pair, normal, nm, m, minutes, output = args
    rid = req["request_id"]
    broker,symbol,tf = (req[k] for k in ('broker','symbol','timeframe'))
    capture = req['received_at'].isoformat()
    path, old, meta = open_week(output/'weekly'/broker/tf/symbol,
                               week_key(req['received_at']), is_range=True)
    if meta.get('phantom_capture_at', '') > capture or (
            meta.get('phantom_capture_at') == capture and
            (meta.get('last_phantom_request') or rid) >= rid):
        return None
    if (broker, symbol, tf) == gold.MARKET:
        annotated, evidence = gold.classify_gold(item['frame'], minutes.get((broker, symbol)), phantom=True)
        result, decision = gold.plan_gold(old, annotated, phantom=True,
            source=f"{m['run_id']}:{rid}", protected=min(8, meta['carry_rows']))
        decision.update(evidence)
    else:
        labelled, _ = classify_snapshot(normal['frame'], minutes.get((broker,symbol)),
            run_id=nm['run_id'],request_id=pair['normal_request_id'],
            captured_at_UTC=normal['request']['received_at'].isoformat())
        annotated = annotate(item['frame'], labelled, run_id=m['run_id'],
                             request_id=rid,captured=capture)
        result, decision = plan_raw_segments(old, annotated, context_bars=8)
    record = {'run_id':m['run_id'],'market':f'{broker}/{tf}/{symbol}',
              'raw_sha256':m['sha256'],'normal_run_id':nm['run_id'],
              'normal_raw_sha256':nm['sha256'],'phantom_request_id':rid,
              'normal_request_id':pair['normal_request_id'],
              'captured':capture,'labels':dict(Counter(annotated.source_class)),
              'decision':decision}
    if result is not None:
        meta.update(recovery_source='server-phantom-paired-normal-v1',
                    merge_policy=decision['join_policy'], phantom_capture_at=capture,
                    last_phantom_request=rid, last_raw_sha256=m['sha256'])
        save_week(path,result,meta)
    logging.info('Phantom merge market=%s accepted=%s replaced=%s', record['market'],
                 decision['accepted_rows'],decision['replaced_rows'])
    return record


def merge(directories, output, *, expected_week=None):
    inventory = {}
    for directory in directories:
        m = json.loads((directory/'manifest.json').read_text())
        if m['run_id'] in inventory and inventory[m['run_id']][0]['sha256'] != m['sha256']:
            raise ValueError('Conflicting raw run copies')
        inventory[m['run_id']] = (m, directory)
    reports = []
    ordered = sorted(inventory.values(), key=lambda pair: pair[0]['created_at'])
    for _, directory in ordered:
        if 'phantom' not in directory.parts:
            continue
        # Inspect the tiny capture-mode event before decoding normal wire data.
        events = pq.read_table(directory/'data.parquet', columns=['kind','payload']).to_pylist()
        modes = [json.loads(e['payload']) for e in events if e['kind']=='capture_mode']
        if not modes or modes[0].get('phantomBars') is not True:
            continue
        mode = modes[0]
        m, items = load_run(directory)
        if expected_week and any(week_key(x['request']['received_at']) != expected_week for x in items):
            raise ValueError('Phantom capture crossed the pinned UTC week; raw retained, publication blocked')
        if not m.get('replay_phantom'):
            raise ValueError('Expected explicit server phantom capture')
        if mode['normal_run_id'] not in inventory:
            raise ValueError('Missing paired normal raw archive')
        nm, ni = load_run(inventory[mode['normal_run_id']][1])
        if nm.get('replay_phantom') or nm['sha256'] != mode['normal_archive_sha256']:
            raise ValueError('Paired normal archive identity mismatch')
        normals = {x['request']['request_id']: x for x in ni}
        minutes = {(x['request']['broker'],x['request']['symbol']): x['frame'] for x in ni
                   if x['request']['timeframe'] in ('1','1m')}
        pair_events = pq.read_table(directory/'data.parquet', columns=['kind','payload']).to_pylist()
        pairs = {p['phantom_request_id']: p for e in pair_events if e['kind']=='paired_request'
                 for p in [json.loads(e['payload'])]}
        arguments = []
        keys = ('broker','symbol','timeframe')
        for item in items:
            req = item['request']; rid = req['request_id']
            definition = item.get('definition', {}).get('inputs', {}).get('phantomBars')
            if definition is not None and definition is not True:
                raise ValueError('Phantom archive contains an explicit normal series')
            pair = pairs.get(rid)
            if not pair:
                continue
            normal = normals.get(pair['normal_request_id'])
            is_gold = tuple(req[k] for k in keys) == gold.MARKET
            if normal is None and not is_gold:
                continue
            if any(req[k] != pair[k] for k in keys) or (normal and any(req[k] != normal['request'][k] for k in keys)):
                raise ValueError('Paired request market mismatch')
            if is_gold and definition is not True:
                raise ValueError('Gold phantom requires an explicit phantom series definition')
            arguments.append((req,item,pair,normal,nm,m,minutes,output))
        with ProcessPoolExecutor(max_workers=4) as pool:
            # Multiple gold captures target the same parquet; never race its read/modify/write.
            others = [a for a in arguments if tuple(a[0][k] for k in keys) != gold.MARKET]
            reports.extend(record for record in pool.map(apply_pair,others) if record is not None)
        golds = [a for a in arguments if tuple(a[0][k] for k in keys) == gold.MARKET]
        for args in sorted(golds, key=lambda a: a[0]['received_at']):
            record = apply_pair(args)
            if record is not None:
                reports.append(record)
        atomic_json(output/'phantom-replay-checkpoint.json', {'last_run':m['run_id'], 'records':reports})
    atomic_json(output/'range_quality/phantom/merge-report.json', {'representation':'server-phantom',
                'gold_100r_policy':gold.POLICY,
                'policy':'paired-clean-complete-timestamp-and-volume-groups-v1','records':reports})
    return reports


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--raw-root', type=Path, action='append', required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--date', help='Pinned UTC workflow date; fail closed if capture crosses its ISO week')
    a=p.parse_args()
    logging.basicConfig(level=logging.INFO)
    directories={m.parent for root in a.raw_root for m in root.rglob('manifest.json')
                 if (m.parent/'data.parquet').exists()}
    merge(directories,a.output,expected_week=week_key(a.date) if a.date else None)
