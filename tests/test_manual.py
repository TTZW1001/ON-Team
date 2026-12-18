import json
import pytest
from local_app import manual
from local_app.data import Catalog, ROOT
from local_app.server import Application
from local_app.cultivation import atomic
from adapters.otonote import InputError

def test_manual_cycle(tmp_path):
    c=Catalog()
    atomic(tmp_path/'account.json',manual.blank(c))
    app=Application(tmp_path,binary=ROOT/'target/release/ON-Team.exe',worker_args=['--compute'],worker_session=True)
    def change(op,**kw):
        app.revise(dict(operation=op,baseRevision=app.report['snapshot']['revision'],**kw))
    try:
        assert app.report['counts']==dict(members=0,snaps=0)
        ids=list(range(21,26))
        for kind in ('members','snaps'):
            change('batch',kind=kind,action='add',ids=ids,fields=dict(level=10))
        assert app.validation['ready']
        assert len(app.library()['cards']['members'])==5
        def power():
            msgs=[]
            app.execute(app.report,dict(operation='fixed',goal='pt',musicId=100001,scoreId=10000100,eventId=3,boost=0,budgetMs=3000,members=ids,snaps=ids),msgs.append)
            return next(x for x in msgs if x['type']=='result')['teams'][0]['power']
        before=power()
        change('batch',kind='members',action='edit',ids=ids,fields=dict(level=20))
        assert power()>before
        archive=json.dumps(manual.export(app.report))
        change('batch',kind='members',action='remove',ids=ids,fields={})
        assert not app.report['snapshot']['ownedFacts']['memberIds']
        change('undo');assert app.report['counts']['members']==5
        change('redo');assert not app.report['counts']['members']
        change('archive',text=archive)
        assert app.report['counts']['members']==5
        copy=manual.blank(c);manual.restore(c,copy,archive)
        assert copy['snapshot']['eligible']==app.report['snapshot']['eligible']
        with pytest.raises(InputError):change('batch',kind='members',action='edit',ids=ids,fields=dict(level=999))
        with pytest.raises(InputError):change('archive',text=archive.replace('global-hmt','jp'))
        change('restore')
        assert app.report['counts']==dict(members=0,snaps=0)
    finally:app.close()

def test_login_first(tmp_path,monkeypatch):
    monkeypatch.setenv('OURNOTES_EXPERIMENTAL','1')
    atomic(tmp_path/'account.json',manual.blank(Catalog(),True))
    app=Application(tmp_path)
    try:
        assert not app.validation['errors']
        job=app.account_sync.handle('begin',{})
        assert job['ticket']
        app.account_sync.handle('stop',dict(id=job['id'],ticket=job['ticket'],cancelled=True))
    finally:app.close()

def test_first_read_and_refresh(tmp_path,monkeypatch):
    import hashlib
    from local_app import raw_growth
    monkeypatch.setenv('OURNOTES_EXPERIMENTAL','1')
    c=Catalog()
    atomic(tmp_path/'account.json',manual.blank(c,True))
    app=Application(tmp_path)
    def decoded(app,raw,*,rematch):
        assert not rematch
        incoming=manual.blank(c)
        manual.batch(c,incoming,dict(kind='members',action='add',ids=list(range(21,26)),fields={'level':json.loads(raw)['level']}))
        manual.batch(c,incoming,dict(kind='snaps',action='add',ids=list(range(21,26)),fields={}))
        manual.sync_counts(incoming)
        incoming['facts']=incoming['snapshot']
        incoming['source']['sha256']=hashlib.sha256(raw).hexdigest()
        if json.loads(raw)['level']==10:incoming['facts']['player']['vipRank']=None
        return incoming,[]
    monkeypatch.setattr(raw_growth,'automatic',decoded)
    try:
        for level in (10,15):
            job=app.account_sync.handle('begin',{})
            app.account_sync.handle('apply',{**job,'snapshot':dict(format='ournotes-growth-snapshot',level=level)})
            assert app.report['counts']['members']==5
            assert app.report['snapshot']['eligible']['members'][0]['level']==level
            assert app.validation['ready']==(level==15)
    finally:app.close()
