import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from collector.pipeline.weekly import open_week, save_week, read_week, carry_tail, assemble_weeks, frame_digest
from collector.pipeline.storage import merge_and_save_parquet
from collector.pipeline.range_guard import guarded_save


def frame(count=20):
    return pd.DataFrame({'ts':[1794182400.+i for i in range(count)],'open':1.,'high':2.,
                         'low':0.,'close':1.5,'volume':2.,'faraz':0,'range_segment':'source'})


def test_parent_anchor_rejection_does_not_modify_verified_week_file(tmp_path):
    path,_,meta=open_week(tmp_path/'B/100R/S','2026-46',is_range=True)
    save_week(path,frame(),meta)
    next_path,seed,info=open_week(path.parent,'2026-47',is_range=True)
    save_week(next_path,seed,info)
    before=next_path.read_bytes()
    corrupted=seed.copy();corrupted.loc[0,'close']=1.7
    with pytest.raises(ValueError,match='anchor'):
        save_week(next_path,corrupted,info)
    assert next_path.read_bytes()==before
    assert_frame_equal(read_week(next_path)[0],seed)


def test_time_bucket_repaint_updates_values_not_parent_clock(tmp_path):
    path,_,meta=open_week(tmp_path/'B/1m/S','2026-46',is_range=False)
    old=frame().drop(columns='range_segment')
    save_week(path,old,meta)
    next_path,seed,info=open_week(path.parent,'2026-47',is_range=False)
    incoming=seed.copy();incoming.loc[:,'close']=1.7
    merge_and_save_parquet(next_path,seed,incoming,save_frame=lambda p,f:save_week(p,f,info))
    assembled=assemble_weeks([path,next_path])
    assert len(assembled)==20 and assembled.close.eq(1.7).all()


def test_portable_parent_digest_does_not_depend_on_float_or_int_provenance_dtype():
    a=frame();b=a.copy();b.faraz=b.faraz.astype('int8')
    assert frame_digest(a)==frame_digest(b)
    b.loc[0,'volume']+=.001
    assert frame_digest(a)!=frame_digest(b)


def test_carried_anchor_accepts_identical_values_with_changed_pandas_string_dtype(tmp_path):
    path,_,meta=open_week(tmp_path/'B/100R/S','2026-46',is_range=True)
    save_week(path,frame(),meta)
    next_path,seed,info=open_week(path.parent,'2026-47',is_range=True)
    seed.range_segment=seed.range_segment.astype('string')
    save_week(next_path,seed,info)
    result=assemble_weeks([path,next_path])
    assert len(result)==20 and result.range_segment.eq('source').all()


def test_short_predecessor_carries_every_available_bar_and_reports_shortfall(tmp_path):
    path,_,meta=open_week(tmp_path/'B/10R/S','2026-53',is_range=True)
    save_week(path,frame(12),meta)
    next_path,seed,info=open_week(path.parent,'2027-01',is_range=True)
    assert len(seed)==12 and info['carry_shortfall']==4988
    assert info['parent']['week']=='2026-53'
    save_week(next_path,seed,info)
    assert_frame_equal(assemble_weeks([path,next_path]),frame(12))
