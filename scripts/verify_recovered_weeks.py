#!/usr/bin/env python3
"""Offline full read-back: weekly lineage, UTC years and exact annual row order."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from collector.pipeline.weekly import assemble_weeks, atomic_json, read_week, sha256


def verify(data_root, output, *, replay_manifest):
    replay=json.loads(replay_manifest.read_text())
    if replay['completed_runs'] != replay['total_runs'] or replay.get('representation') != 'regular-wire-s':
        raise ValueError('Recovery is incomplete or used a non-authoritative frame representation')
    manifest=json.loads((output/'annual_manifest.json').read_text())
    source_root=replay_manifest.parent/'weekly'
    source_markets={p.relative_to(source_root).as_posix() for p in source_root.glob('*/*/*')
                    if any(p.glob('????-??.parquet'))}
    markets={p.relative_to(data_root/'weekly').as_posix() for p in (data_root/'weekly').glob('*/*/*')
             if any(p.glob('????-??.parquet'))}
    if not source_markets or markets!=source_markets:
        raise ValueError('Prepared weekly tree omitted or added a recovered market')
    expected_files=set()
    files=[]
    for folder in sorted((data_root/'weekly').glob('*/*/*')):
        paths=list(folder.glob('????-??.parquet'))
        if not paths:
            continue
        data=assemble_weeks(paths)
        relative=folder.relative_to(data_root/'weekly')
        source=assemble_weeks((source_root/relative).glob('????-??.parquet'))
        assert_frame_equal(data,source,check_dtype=False,check_exact=True)
        if not data.faraz.eq(0).all() or data.range_segment.isna().any():
            raise ValueError('Range recovery contains legacy or unlabelled rows')
        ids=data.range_segment.to_numpy()
        # A segment may run across weeks, but may not disappear and later resume
        # after an unrelated island. That would imply fabricated continuity.
        starts=np.r_[True,ids[1:]!=ids[:-1]] if len(ids) else np.array([],bool)
        if len(set(ids[starts])) != int(starts.sum()):
            raise ValueError('A continuity segment reappears after a different segment')
        years=pd.to_datetime(data.ts,unit='s',utc=True).dt.year
        for year in sorted(years.unique()):
            key=Path('tradingview')/relative/f'{year}.parquet'
            path=output/key
            expected=data.loc[years==year].reset_index(drop=True)
            actual=pd.read_parquet(path)
            assert_frame_equal(actual,expected,check_dtype=False,check_exact=True)
            item=next(item for item in manifest['files'] if item['file']==key.as_posix())
            if sha256(path)!=item['sha256'] or len(actual)!=item['rows']:
                raise ValueError('Annual manifest does not describe the exact output')
            expected_files.add(key.as_posix())
            files.append({'file':key.as_posix(),'sha256':item['sha256'],'rows':len(actual),
                'first_utc':item['first_utc'],'last_utc':item['last_utc'],
                'segments':int(actual.range_segment.nunique()),
                'same_exact_timestamp_rows':int(actual.ts.duplicated(keep=False).sum()),
                'same_second_rows':int(pd.Series(np.floor(actual.ts)).duplicated(keep=False).sum()),
                'weeks':len(paths),'bytes':path.stat().st_size})
    if expected_files != {item['file'] for item in manifest['files']}:
        raise ValueError('Unexpected or omitted annual outputs')
    report={'version':1,'verified':True,'raw_only':True,'replay_runs':replay['completed_runs'],
        'normal_range_markets_observed':len({r['market'] for r in replay['records']}),
        'yearly_files':len(files),'yearly_rows':sum(item['rows'] for item in files),
        'yearly_bytes':sum(item['bytes'] for item in files),
        'decisions':dict(Counter(r['decision'] for r in replay['records'])),
        'files':files,
        'limitation':'Only observed clean candidate segments. Unknown/M1 and gaps not manufactured. No guarantee of uninterrupted history or tick truth.'}
    atomic_json(output/'verification.json',report)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--replay-manifest',type=Path,required=True)
    args=p.parse_args()
    report=verify(args.data_root,args.output,replay_manifest=args.replay_manifest)
    print(json.dumps({k:v for k,v in report.items() if k!='files'},indent=2))
