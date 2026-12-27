"""One-time, digest-pinned publication under the production collector concurrency group."""
import json
import logging
from pathlib import Path
import re
import sys
import zipfile

import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from collector.pipeline.weekly import assemble_weeks, unpack_bundle, pack_bundle, sha256, atomic_json, read_week
from scripts.weekly_pipeline import download, upload, remote_metadata, md5, rclone

ROOT='gdrive_work:'
RELEASE='migrations/observed-gold-20261227-v1'
MARKET='BLACKBULL/100R/XAUUSD'
YEAR='data/tradingview/'+MARKET+'/2026.parquet'
WORK=Path('migration-work')
def run(digest):
    folder=WORK/'inputs'
    patch=WORK/'candidate.zip'
    download(ROOT+RELEASE+'/candidate.zip',patch)
    if sha256(patch)!=digest:raise ValueError('Unrecognized release')
    unpack_bundle(patch,folder,kind='gold-recovery:2026')
    ledger=json.loads((folder/'complete.json').read_text())
    plan=[]
    for mode,prefix in [('normal',''),('phantom','phantom/')]:
        stats=ledger['modes'][mode]
        weekly=folder/mode/'weekly'/MARKET
        annual=folder/mode/'2026.parquet'
        side=folder/mode/'2026.parquet.manifest.json'
        meta=json.loads(side.read_text())
        year=pd.read_parquet(annual)
        pd.testing.assert_frame_equal(assemble_weeks(weekly.glob('*.parquet')),year)
        if (len(year)!=stats['rows'] or not year.ts.is_monotonic_increasing or
            not pd.to_datetime(year.ts,unit='s',utc=True).dt.year.eq(2026).all() or
            not year.faraz.eq(0).all() or year.source_row.min()<0 or
            sha256(annual)!=meta['sha256'] or md5(annual)!=meta['md5']):raise ValueError('Invalid annual')
        # Never publish if another week opened or the target market advanced since staging.
        remote=ROOT+prefix+'weekly-v1'
        names=rclone('lsf',remote,'--files-only','--max-depth','1').splitlines()
        keys=sorted(name[:-4] for name in names if re.fullmatch(r'\d{4}-\d{2}\.zip',name))
        if keys!=sorted(stats['weeks']):raise ValueError('Week inventory advanced')
        for key in keys:
            name=f'{prefix}weekly-v1/{key}.zip'
            base=WORK/'before'/name
            download(ROOT+name,base)
            tree=WORK/'trees'/mode/key
            bundle=unpack_bundle(base,tree,kind='weekly:'+key)
            member='weekly/'+MARKET+'/'+key
            p=tree/(member+'.parquet')
            old,old_meta=read_week(p)
            new_df,new_meta=read_week(weekly/p.name)
            if (old_meta['sha256']!=stats['weeks'][key]['prior_parquet_sha'] or
                new_meta['recovery_source']!=('normal-raw-only' if mode=='normal' else 'server-phantom-paired-normal-v1')):
                raise ValueError(f'Gold changed or mode mismatch: {name}')
            if key==keys[-1] and old.ts.iloc[-1]>new_df.ts.iloc[-1]:raise ValueError('Would regress current weekly tail')
            import shutil
            updates={member+'.parquet',member+'.manifest.json'}
            for rel in updates:shutil.copyfile(folder/mode/rel,tree/rel)
            dst=WORK/'after'/name
            new=pack_bundle(tree,[tree/f for f in bundle['files']],dst,kind='weekly:'+key)
            if any(new['files'][f]!=v for f,v in bundle['files'].items() if f not in updates):raise ValueError('Other data changed')
            plan.append((name,base,dst))
        for name,candidate in [(prefix+YEAR,annual),(prefix+YEAR+'.manifest.json',side)]:
            base=WORK/'before'/name
            download(ROOT+name,base)
            plan.append((name,base,candidate))
        base=WORK/'before'/(prefix+YEAR)
        if md5(base)!=stats['prior_annual_md5'] or md5(base)!=json.loads(Path(str(base)+'.manifest.json').read_text())['md5']:
            raise ValueError('Existing annual or manifest changed')
    # One rollback bundle for current derived files only. No raw or legacy .backup writes.
    rollback=WORK/'rollback.zip'
    pack_bundle(WORK/'before',[p for _,p,_ in plan],rollback,kind='gold-rollback:2026')
    upload(rollback,ROOT+RELEASE+'/rollback.zip',immutable=True)
    records=[]
    attempted=[]
    try:
        for name,before,after in plan:
            attempted.append((name,before,after))
            records.append(upload(after,ROOT+name,expected_md5=md5(before)))
        atomic_json(WORK/'published.json',dict(candidate_sha256=digest,files=records))
        upload(WORK/'published.json',ROOT+RELEASE+'/published.json',immutable=True)
    except BaseException:
        for name,before,after in reversed(attempted):
            current=remote_metadata(ROOT+name)['Hashes']['md5']
            if current==md5(before):continue
            if current!=md5(after):raise RuntimeError('Unexpected concurrent writer: '+name)
            upload(before,ROOT+name,expected_md5=current)
        raise
if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    run(sys.argv[1])
