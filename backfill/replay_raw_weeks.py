#!/usr/bin/env python3
"""Rebuild ONLY normal range raw into a new weekly tree; no legacy price input.

Every clean island gets an explicit continuity segment. No source raw is changed.
Checkpointing is per complete run/market update; reruns use a new destination.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys

import pandas as pd
import numpy as np
import pyarrow as pa
import pyarrow.ipc as ipc
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from collector.pipeline import gold_range_merge as gold
from collector.pipeline.range_guard import plan_raw_segments
from collector.pipeline.range_source import classify_snapshot
from collector.pipeline.raw_archive import GOLD_1R_CAPTURE_PURPOSE, GOLD_1R_RAW_PATH, verify_archive
from collector.pipeline.weekly import week_key, open_week, save_week, atomic_json
from collector.pipeline.ws_fetcher import _ws_decode

logger = logging.getLogger(__name__)


def label(args):
    raw, minute, run_id, request_id, captured = args
    return classify_snapshot(raw, minute, run_id=run_id, request_id=request_id, captured_at_UTC=captured)


def apply_market(args):
    key, raw, request, minute, manifest, output, context_bars = args
    broker, symbol, timeframe = key
    week=week_key(request['received_at'])
    path, old, meta=open_week(output/'weekly'/broker/timeframe/symbol,week,is_range=True)
    if key == gold.MARKET:
        annotated, evidence = gold.classify_gold(raw, minute, phantom=False)
        result, decision = gold.plan_gold(old, annotated, phantom=False,
            source=f"{manifest['run_id']}:{request['request_id']}", protected=min(8, meta['carry_rows']),
            context_bars=context_bars)
    else:
        annotated,evidence=label((raw,minute,manifest['run_id'],request['request_id'],request['received_at'].isoformat()))
        result,decision=plan_raw_segments(old,annotated,context_bars=context_bars)
    if result is not None:
        meta['recovery_source']='normal-raw-only'
        meta['last_raw_sha256']=manifest['sha256']
        save_week(path,result,meta)
    return {'run_id':manifest['run_id'],'raw_sha256':manifest['sha256'],
            'request_id':request['request_id'],'market':'/'.join([broker,timeframe,symbol]),'week':week,
            'counts':evidence['counts'],'decision':decision['decision'],
            'accepted_rows':decision['accepted_rows'],'replaced_rows':decision['replaced_rows'],
            'rows_after':len(result) if result is not None else len(old),'representation':'regular-wire-s'}


def load_run(directory):
    manifest = verify_archive(directory)
    events = pq.read_table(directory/'data.parquet').to_pylist()
    starts, statuses, selected = {}, {}, {}
    for event in events:
        rid=event['request_id']
        if event['kind']=='request':
            starts[rid]=event
        elif event['kind']=='request_end':
            statuses[rid]=json.loads(event['payload'])['status']
        elif event['kind']=='capture_mode':
            mode = json.loads(event['payload'])
            if mode.get('phantomBars') is True:
                manifest['replay_phantom']=True
            if mode.get('purpose') == GOLD_1R_CAPTURE_PURPOSE:
                manifest['replay_reference_only'] = True
    # Adaptive attempts remain in immutable raw, but the latest successful
    # observation per market is authoritative. Avoid decoding every superseded
    # 2k/4k/8k attempt again (and accidentally treating them as separate history).
    for rid,event in starts.items():
        if statuses.get(rid)=='ok':
            tf='1m' if event['timeframe']=='1' else event['timeframe']
            selected[(event['broker'],event['symbol'],tf)]=rid
    allowed=set(selected.values())
    # Short and long observations from one execution may witness different edges.
    allowed.update(rid for rid, event in starts.items() if statuses.get(rid) == 'ok' and
                   (event['broker'], event['symbol'], event['timeframe']) == gold.MARKET)
    grouped = defaultdict(dict)
    for batch in [events]:
        for row in batch:
            if not row['request_id']:
                continue
            if row['request_id'] not in allowed:
                continue
            item = grouped[row['request_id']]
            if row['kind'] == 'request':
                item['request'] = row
            elif row['kind'] == 'series_definition':
                item['definition'] = json.loads(row['payload'].decode().lstrip('='))
            elif row['kind'] == 'frame_arrow':
                item['frame'] = ipc.open_stream(pa.BufferReader(row['payload'])).read_pandas()
            elif row['kind'] == 'request_end':
                item['status'] = json.loads(row['payload'])['status']
            elif row['kind'] in ('ws_text', 'ws_bytes') and item.get('request', {}).get('timeframe', '').upper().endswith('R'):
                # Re-parse regular server bars, not historical parser output:
                # older frame captures sometimes included ns projection values.
                text = row['payload'].decode('utf-8', errors='strict')
                for payload in _ws_decode(text) or [text]:
                    if payload.startswith('~h~'):
                        continue
                    try:
                        message = json.loads(payload)
                        if not isinstance(message, dict):
                            continue
                        method, params = message.get('m'), message.get('p', [])
                        if method == 'clear_data' and len(params)>1 and isinstance(params[1],dict) and 's1' in params[1]:
                            item['wire'] = {}
                            item['completed'] = False
                        elif method == 'series_completed' and len(params)>1 and params[1]=='s1':
                            item['completed'] = True
                        elif method in ('timescale_update','du') and len(params)>1 and isinstance(params[1],dict):
                            series = params[1].get('s1', {})
                            for bar in series.get('s', []):
                                values = bar['v']
                                if len(values)<5 or not np.isfinite(np.asarray(values[:5], dtype=float)).all():
                                    raise ValueError('Invalid regular wire bar')
                                item.setdefault('wire', {})[int(bar['i'])] = [*values[:5], values[5] if len(values)>5 and values[5] is not None else 0.]
                    except (ValueError,TypeError,KeyError,IndexError):
                        item['wire_invalid'] = True
    found=[]
    for item in grouped.values():
        if item.get('status') != 'ok' or 'request' not in item:
            continue
        if item['request']['timeframe'].upper().endswith('R'):
            wire=item.get('wire', {})
            if item.get('wire_invalid') or not item.get('completed') or not wire:
                continue
            indexes=sorted(wire)
            if len(indexes)>1 and not (np.diff(indexes)==1).all():
                continue
            frame=pd.DataFrame([[i,*wire[i]] for i in indexes],columns=['bar_index','ts','open','high','low','close','volume'])
            if not frame.ts.is_monotonic_increasing:
                continue
            item['frame']=frame
        if 'frame' in item:
            found.append(item)
    return manifest, found


def replay(directories, output, *, context_bars=8, limit=None, workers=4, resume=False):
    checkpoint = None
    if resume:
        checkpoint = json.loads((output/'replay_manifest.json').read_text())
        if checkpoint.get('gold_merge_policy') != gold.POLICY:
            raise ValueError('Replay policy changed: start in a new directory, do not mix old and new results')
        if checkpoint.get('representation') != 'regular-wire-s':
            raise ValueError('Cannot resume a frame-based trial as authoritative wire recovery')
        if checkpoint['context_bars'] != context_bars:
            raise ValueError('Resume cannot change the matching contract')
    if not resume and output.exists() and any(output.iterdir()):
        raise ValueError('Use a NEW empty recovery destination, never the existing collector tree')
    output.mkdir(parents=True, exist_ok=True)
    runs = []
    seen = {}
    for directory in directories:
        if len(runs) % 50 == 0:
            logger.info('Validating raw inventory progress=%s', len(runs))
        if any(p.name == 'phantom' or p.parts[-2:] == GOLD_1R_RAW_PATH.parts for p in directory.parents):
            continue
        manifest = json.loads((directory/'manifest.json').read_text())
        if manifest['run_id'] in seen:
            if seen[manifest['run_id']] != manifest['sha256']:
                raise ValueError('Conflicting raw archive copies with the same run ID')
            continue
        seen[manifest['run_id']] = manifest['sha256']
        runs.append((manifest['created_at'], directory))
    runs.sort()
    if limit:
        runs = runs[-limit:]
    records = checkpoint['records'] if checkpoint else []
    for record in records:
        parts=record['market'].split('/')
        if parts[-1].endswith('R'):
            record['market']='/'.join([parts[0],parts[2],parts[1]])
    completed = checkpoint['completed_runs'] if checkpoint else 0
    if checkpoint:
        indices = [i for i,(_,d) in enumerate(runs) if d.name == checkpoint['last_completed_run']]
        if len(indices) != 1:
            raise ValueError('Cannot find exact raw resume checkpoint')
        runs = runs[indices[0]+1:]
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    for number, (_, directory) in enumerate(runs, 1):
        manifest, items = load_run(directory)
        if manifest.get('replay_reference_only'):
            continue
        if manifest.get('replay_phantom'):
            raise ValueError('A phantom archive was passed as a normal raw input')
        selected, minutes, gold_attempts = {}, {}, []
        for item in items:
            request = item['request']
            key = request['broker'], request['symbol']
            if request['timeframe'] in ('1', '1m'):
                minutes[key] = item['frame']
            elif request['timeframe'].upper().endswith('R'):
                # Legacy raw before explicit definitions used the configured
                # normal Python WS path. An explicit phantom true is excluded.
                if item.get('definition', {}).get('inputs', {}).get('phantomBars') is True:
                    continue
                market = (*key, request['timeframe'].upper())
                if market == gold.MARKET:
                    gold_attempts.append(item)
                else:
                    selected[market] = item
        entries = [(key, item) for key, item in selected.items() if 'bar_index' in item['frame'] and len(item['frame']) >= 2]
        arguments = [(key,item['frame'],item['request'],minutes.get(key[:2]),manifest,output,context_bars)
                     for key,item in entries]
        # Markets have disjoint files. Complete this whole run before advancing
        # to the next UTC run, so parallel I/O never reorders market history.
        records.extend(pool.map(apply_market,arguments) if pool else map(apply_market,arguments))
        for item in sorted(gold_attempts, key=lambda x: x['request']['received_at']):
            records.append(apply_market((gold.MARKET, item['frame'], item['request'],
                minutes.get(gold.MARKET[:2]), manifest, output, context_bars)))
        logger.info('Replay run=%s/%s utc=%s markets=%s source=%s', number+completed, len(runs)+completed, manifest['created_at'], len(selected), directory)
        atomic_json(output/'replay_manifest.json', {'version': 1, 'raw_only': True,
            'representation': 'regular-wire-s', 'gold_merge_policy': gold.POLICY,
            'last_completed_run': manifest['run_id'], 'completed_runs': number+completed, 'total_runs': len(runs)+completed,
            'context_bars': context_bars, 'records': records})
    if pool:
        pool.shutdown()
    return records


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--raw-root', type=Path, action='append', required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--context-bars', type=int, default=8)
    p.add_argument('--limit-runs', type=int)
    p.add_argument('--workers', type=int, default=4)
    p.add_argument('--resume', action='store_true')
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    directories = {path.parent for root in args.raw_root for path in root.rglob('manifest.json')
                   if (path.parent/'data.parquet').exists()}
    replay(directories, args.output, context_bars=args.context_bars, limit=args.limit_runs, workers=args.workers, resume=args.resume)


if __name__ == '__main__':
    main()
