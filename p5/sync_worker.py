"""Short-lived offline IPC worker. No SDK configuration or credentials are read."""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import time
import types
from p5.negotiation import Negotiation,UpgradeRequired

def pinned_component(path):
    sys.dont_write_bytecode=True
    root=Path(path)
    if str(path).startswith(('\\\\','//')) or not root.is_dir():raise ValueError('请选择本机已解压的上游组件文件夹')
    for parent in (root,*root.parents):
        if parent.is_symlink() or getattr(parent.lstat(),'st_file_attributes',0)&0x400:raise ValueError('组件目录不接受链接或网络位置')
    tools=root/'tools'
    if tools.is_symlink() or getattr(tools.lstat(),'st_file_attributes',0)&0x400:raise ValueError('组件子目录不接受链接')
    pin=json.loads((Path(__file__).parent/'component-pin.json').read_bytes())
    for name,digest in pin['files'].items():
        p=root/name
        if p.is_symlink() or p.stat().st_size>256*1024 or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:raise ValueError('组件版本或文件校验不符，需要固定的 alpha.3')
    package=types.ModuleType('tools');package.__path__=[str(root/'tools')];sys.modules['tools']=package
    for name in ('growth_export','growth_levels'):
        spec=importlib.util.spec_from_file_location('tools.'+name,root/'tools'/(name+'.py'))
        module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
    tree=ast.parse((root/'tools/growth_login.py').read_text(encoding='utf-8'))
    version=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CLIENT_VERSION' for t in n.targets))
    return pin,version,sys.modules['tools.growth_levels']

def projector(c,module,tgw=None):
    # Reuse the upstream cumulative threshold implementation against interpreted local data.
    reader=module.GrowthLevels.__new__(module.GrowthLevels);reader.cards={}
    for group,table,key in [('memberCards','MemberCard','_memberCardLevelGroup'),('supportCards','SupportCard','_supportCardLevelGroup')]:
        groups={}
        for r in c.tables['Master'+table+'Level']:groups.setdefault(r['_group'],[]).append(r)
        thresholds={g:module.Thresholds(rows,'_exp','_level') for g,rows in groups.items()}
        reader.cards[group]={r['_id']:thresholds[r[key]] for r in c.tables['Master'+table] if r[key] in thresholds}
    reader.characters=module.Thresholds(c.tables['MasterCharacterRank'],'_exp','_rank')
    reader.digest=c.data_sha if tgw is None else hashlib.sha256((c.data_sha+':'+tgw[1]['documentSha256']).encode()).hexdigest()
    reader.tgw=None if tgw is None else tgw[0]
    class Partial:
        def derive(self,growth):
            value=dict(growth)
            if tgw is None:value['tgw']=None
            return reader.derive(value)
    return Partial()

def fixture(c):
    mid=min(int(i) for i in c.cards['members']);sid=min(int(i) for i in c.cards['snaps'])
    return {'format':'ournotes-growth-snapshot','schemaVersion':1,'decoderProfile':'global-android-1.0.1-25','complete':False,
        'verification':'static_schema_only','source':{'kind':'offline_protocol_fixture','region':'TW/HK/MO','clientVersion':'1.0.2'},
        'coverage':{'memberCards':'observed','supportCards':'observed','bandItems':'not_observed','characterRanks':'not_observed','tgw':'not_observed'},
        'growth':{'memberCards':[{'masterId':mid,'exp':0,'cardRank':2,'awakeCount':1,'leaderSkillLevel':0,'liveSkillLevel':1,'performanceSkillLevel':0,'linkSkillLevel':0,'gekisouSkillLevel':1}],
            'supportCards':[{'masterId':sid,'exp':0,'cardRank':1,'duplicateCount':0}],'bandItems':None,'characterRanks':None,'tgw':None}}

def run():
    # No outbound network of any kind in this worker, including native gRPC (never imported).
    def denied(*a,**kw):raise RuntimeError('离线实验禁止网络请求')
    socket.socket.connect=denied;socket.create_connection=denied;socket.getaddrinfo=denied
    try:
        raw=sys.stdin.buffer.read(18*1024**2+1)
        if len(raw)>18*1024**2:raise ValueError('同步请求过大')
        v=json.loads(raw)
        if set(v)-{'component','scenario','catalogDir','text'} or v.get('scenario') not in ('normal','timeout','failure','incompatible'):raise ValueError('离线请求包含不支持字段；本阶段不接受账号密码')
        if v['scenario']=='timeout':time.sleep(60)
        if v['scenario']=='failure':raise ValueError('模拟读取失败；未修改卡库')
        pin,seed,module=pinned_component(v['component'])
        from local_app.data import Catalog
        from research.growth_sync_adapter import adapt
        c=Catalog(v.get('catalogDir'))
        target=c.sources['clientVersion']
        def rpc(method,version):
            if v['scenario']=='incompatible':raise UpgradeRequired('invalid')
            if version!=target:raise UpgradeRequired(target)
            return {'offline':True,'method':method}
        n=Negotiation(seed,rpc);n.public('GetServerList');n.public('Version')
        snapshot=json.loads(v['text']) if v.get('text') else fixture(c)
        incoming=adapt(json.dumps(snapshot).encode(),c,projector(c,module))
        incoming['blockers']+=['tgw-point-thresholds-unavailable','account-identity-unverified']
        out={'incoming':incoming,'negotiation':{'seed':seed,'selected':n.version,'calls':n.calls,'offline':True},
            'checks':[{'name':'区服','value':'台港澳；仅支持对应观察格式'},
                {'name':'客户端版本','value':f'组件 {seed}；模拟协商 {n.version}，未请求真实服务'},
                {'name':'解码布局','value':'历史 1.0.1 布局，尚未和当前游戏对账'},
                {'name':'游戏资料来源','value':'仅本机解释资料；未取得服务端版本绑定'},
                {'name':'TGW 积分阈值','value':'未取得；保留卡库已有确认值'},
                {'name':'账号与覆盖','value':'未确认所属账号；观察到的卡牌不代表完整拥有清单'}],
            'componentVersion':pin['version'],'canCommit':False}
        # Frozen Python on Windows may ignore PYTHONIOENCODING. Keep IPC ASCII
        # (JSON escapes are lossless) rather than depending on the console codepage.
        print(json.dumps({'type':'result','value':out},ensure_ascii=True),flush=True)
    except Exception as e:
        message=str(e) if type(e)is ValueError else '离线组件检查未完成，现有卡库已保留'
        print(json.dumps({'type':'error','message':message},ensure_ascii=True),flush=True);return 2
    return 0
