import pandas as pd
from scripts.merge_phantom import annotate


def rows(times, volumes, price=100):
    return pd.DataFrame({'ts':times,'open':price,'high':price+1,'low':price,
                         'close':price+1,'volume':volumes})


def test_phantom_uses_own_prices_and_preserves_same_second_order():
    normal=rows([1.,1.,2.],[5,7,9]);normal['source_class']='subminute_candidate'
    phantom=rows([1.,1.,2.,3.],[5,7,9,10],price=200)
    result=annotate(phantom,normal,run_id='p',request_id='r',captured='2026-12-13T00:00:00Z')
    assert result.source_class.tolist()==['corroborated_candidate']*3
    assert result.open.tolist()==[200]*3
    assert result.volume.tolist()==[5,7,9]


def test_phantom_rejects_partial_groups_changed_volume_and_unknown_normal():
    normal=rows([1.,1.,2.,3.],[5,7,9,10]);normal['source_class']=['subminute_candidate']*3+['unknown']
    phantom=rows([1.,2.,3.,4.],[5,99,10,11])
    result=annotate(phantom,normal,run_id='p',request_id='r',captured='2026-12-13T00:00:00Z')
    assert result.source_class.eq('unknown').all()


def test_workflow_backs_up_before_publishing_independent_phantom():
    from pathlib import Path
    text=Path('.github/workflows/tvdatafeed-collect.yml').read_text()
    assert text.index('Run simple tvdatafeed collector') < text.index('Pull independent verified phantom weeks')
    assert text.index('Upload immutable raw archive to Drive') < text.index('Publish independent verified phantom weekly bundle')
    assert '--representation phantom' in text


def test_apply_pair_writes_phantom_prices_and_is_idempotent(tmp_path, monkeypatch):
    import scripts.merge_phantom as pipeline
    from collector.pipeline.weekly import read_week
    raw=rows(list(range(1,21)),list(range(1,21)),price=200)
    normal=rows(list(range(1,21)),list(range(1,21)),price=100)
    real=pipeline.classify_snapshot
    def classify(frame, minute, **kwargs):
        labelled, report=real(frame,minute,**kwargs)
        if kwargs['run_id']=='normal':
            labelled['source_class']='subminute_candidate'
        return labelled,report
    monkeypatch.setattr(pipeline,'classify_snapshot',classify)
    req={'request_id':'p','broker':'B','symbol':'X','timeframe':'100R',
         'received_at':pd.Timestamp('2026-12-10T12:00:00Z')}
    args=(req,{'frame':raw},{'normal_request_id':'n'},
          {'frame':normal,'request':req},{'run_id':'normal','sha256':'normal-hash'},
          {'run_id':'phantom','sha256':'raw-hash'},{},tmp_path)
    result=pipeline.apply_pair(args)
    assert result['decision']['accepted_rows']==19
    frame,meta=read_week(tmp_path/'weekly/B/100R/X/2026-50.parquet')
    assert frame.open.eq(200).all()
    assert pipeline.apply_pair(args) is None
