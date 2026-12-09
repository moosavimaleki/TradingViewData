import json
import shutil

import pandas as pd
import numpy as np
import pytest

from collector.pipeline.weekly import open_week,save_week,atomic_json,sha256,read_week
from scripts.weekly_pipeline import rollup
from scripts.verify_recovered_weeks import verify


@pytest.mark.parametrize('change',['row-order','one-ulp','weekly-value','omitted-market'])
def test_full_recovery_verifier_checks_both_calendar_years_and_exact_source_order(tmp_path,change):
    folder=tmp_path/'weekly/B/10R/S'
    path,_,info=open_week(folder,'2026-53',is_range=True)
    times=[pd.Timestamp(t).timestamp() for t in ['2026-12-31T23:59:59Z','2026-12-31T23:59:59Z','2027-01-01T00:00:00Z']]
    frame=pd.DataFrame({'ts':times,'open':1.,'high':2.,'low':0.,'close':1.5,'volume':[1.,2.,3.],
                        'faraz':0,'range_segment':'source'})
    save_week(path,frame,info)
    replay=tmp_path/'replay_manifest.json'
    atomic_json(replay,{'completed_runs':1,'total_runs':1,'representation':'regular-wire-s','records':[{'market':'B/10R/S','decision':'raw_segments_updated'}]})
    tree=tmp_path/'activation-tree'
    shutil.copytree(tmp_path/'weekly',tree/'weekly')
    output=tmp_path/'annual'
    rollup(tree,output)
    report=verify(tree,output,replay_manifest=replay)
    assert report['yearly_rows']==3 and report['yearly_files']==2
    assert sum(r['same_exact_timestamp_rows'] for r in report['files'])==2
    if change in ('weekly-value','omitted-market'):
        copied=tree/'weekly/B/10R/S/2026-53.parquet'
        if change=='weekly-value':
            data,metadata=read_week(copied)
            data.loc[0,'close']=np.nextafter(data.close.iloc[0],np.inf)
            save_week(copied,data,metadata)
        else:
            shutil.rmtree(copied.parent)
        rollup(tree,output)
        with pytest.raises((AssertionError,ValueError)):
            verify(tree,output,replay_manifest=replay)
        return
    target=output/'tradingview/B/10R/S/2026.parquet'
    bad=pd.read_parquet(target)
    if change=='row-order':
        bad.volume=bad.volume.iloc[::-1].to_numpy()
    else:
        bad.loc[0,'close']=np.nextafter(bad.close.iloc[0],np.inf)
    bad.to_parquet(target,index=False)
    # Updating the checksum must not hide a different source value.
    manifest_path=output/'annual_manifest.json'
    manifest=json.loads(manifest_path.read_text())
    next(item for item in manifest['files'] if item['file'].endswith('/2026.parquet'))['sha256']=sha256(target)
    atomic_json(manifest_path,manifest)
    with pytest.raises(AssertionError):
        verify(tree,output,replay_manifest=replay)
