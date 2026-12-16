"""Offline research only. No login, production registration, persistence, or fabricated release binding.

Upstream GrowthLevels is injected, not copied. The resulting preview is deliberately
NOT an ournotes.owned-snapshot/1 and cannot be sent to the calculation worker.
"""
from __future__ import annotations
import copy
import hashlib
import json
import re
from adapters.otonote import InputError, _pairs
from local_app.library_updates import merge

GROUPS=('memberCards','supportCards','bandItems','characterRanks','tgw')
class MissingCardData(InputError):
    def __init__(self,missing):
        self.missing=missing
        self.counts={k:len(v) for k,v in missing.items()}
        super().__init__(f"读取成功，但有 {self.counts['members']} 张成员卡、{self.counts['snaps']} 张留影尚未收录。请更新游戏资料后继续，原卡库没有改变。")
FIELDS={
    'memberCards':{'masterId','exp','cardRank','awakeCount','leaderSkillLevel','liveSkillLevel','performanceSkillLevel','linkSkillLevel','gekisouSkillLevel'},
    'supportCards':{'masterId','exp','cardRank','duplicateCount'},
    'bandItems':{'masterId','level'},'characterRanks':{'characterId','exp'},'tgw':{'point'},
}


def fail():raise InputError('研究快照格式或养成无效；未修改本机卡库')


def adapt(raw:bytes,catalog,projector=None,*,allow_partial=False):
    if not isinstance(raw,bytes) or len(raw)>16*1024**2:fail()
    try:
        value=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_pairs,
                         parse_constant=lambda _:fail())
    except (UnicodeError,ValueError):fail()
    if not isinstance(value,dict) or set(value)-{'format','schemaVersion','decoderProfile','exportedAt','verification','complete','coverage','growth','source','derived'}:fail()
    if value.get('format')!='ournotes-growth-snapshot' or type(value.get('schemaVersion'))is not int or value['schemaVersion']!=1:fail()
    if value.get('decoderProfile')!='global-android-1.0.1-25' or value.get('complete')is not False:fail()
    source=value.get('source')
    if not isinstance(source,dict) or set(source)-{'kind','region','clientVersion','serverId','edition','masterVersion'}:fail()
    if source.get('kind') not in ('direct_game_read','offline_protocol_fixture') or source.get('region')!='TW/HK/MO':fail()
    if source.get('edition','global')!='global':fail()
    if source.get('serverId','global-hmt')!='global-hmt' or not isinstance(source.get('clientVersion'),str) or not re.fullmatch(r'[0-9]{1,8}(?:\.[0-9]{1,8}){1,4}',source['clientVersion']):fail()
    master=source.get('masterVersion')
    if master is not None and (not isinstance(master,str) or not re.fullmatch('[a-f0-9]{32}',master)):fail()
    growth=value.get('growth');coverage=value.get('coverage')
    if not isinstance(growth,dict) or not isinstance(coverage,dict) or set(growth)!=set(GROUPS) or set(coverage)!=set(GROUPS):fail()
    for group in GROUPS:
        rows=growth[group]
        if coverage[group]=='not_observed':
            if rows is not None:fail()
            continue
        if coverage[group]!='observed' or rows is None:fail()
        if group=='tgw':rows=[rows]
        if not isinstance(rows,list) or len(rows)>10000:fail()
        seen=set()
        for row in rows:
            if not isinstance(row,dict) or not set(row)<=FIELDS[group] or set(row)!=FIELDS[group]:fail()
            if any(type(n)is not int or not 0<=n<=(1<<31)-1 for n in row.values()):fail()
            key='characterId' if group=='characterRanks' else 'masterId'
            if key in row:
                if row[key]<=0 or row[key] in seen:fail()
                seen.add(row[key])
    missing={kind:[r['masterId'] for r in growth[group] or [] if str(r['masterId']) not in catalog.cards[kind]]
             for group,kind in [('memberCards','members'),('supportCards','snaps')]}
    if not allow_partial and any(missing.values()):raise MissingCardData(missing)
    skipped=[dict(kind=kind,id=identity,reason='本机资料尚未收录') for kind,ids in missing.items() for identity in ids]
    missing={kind:set(ids) for kind,ids in missing.items()}
    # This is an interpretation against explicitly supplied local tables, not proof of server compatibility.
    projected=projector.derive(growth) if projector else None
    levels=projected['growth'] if projected else {}
    eligible={'members':[],'snaps':[]};unresolved=[]
    for group,kind in [('memberCards','members'),('supportCards','snaps')]:
        derived={r['masterId']:r['level'] for r in levels.get(group) or []}
        for row in growth[group] or []:
            identity=row['masterId']
            if identity in missing[kind]:continue
            item={'id':identity,'exp':row['exp'],'level':derived.get(identity),'rank':row['cardRank']}
            if kind=='members':item.update(awake=row['awakeCount'],liveSkillLevel=row['liveSkillLevel'],gekisouSkillLevel=row['gekisouSkillLevel'])
            rules=catalog.edit_rules(kind,identity)
            if item['level'] is None:unresolved.append(f'{kind}:{identity}:level')
            invalid=any(field in item and item[field] not in choices for field,choices in
                [('rank',rules['ranks']),('awake',rules.get('awake',[])),('liveSkillLevel',rules.get('liveSkillLevel',[])),('gekisouSkillLevel',rules.get('gekisouSkillLevel',[]))])
            cap=rules['caps'].get(item['awake'] if kind=='members' else item['rank'])
            if invalid or item['level'] is not None and (item['level'] not in rules['levels'] or cap is None or item['level']>cap):
                if not allow_partial:raise InputError('卡牌养成不在解释资料允许范围')
                skipped.append(dict(kind=kind,id=identity,reason='养成暂无法按本机资料换算'))
                continue
            eligible[kind].append(item)
    items=[]
    for row in growth['bandItems'] or []:
        identity=row['masterId'];level=row['level']
        if identity not in catalog.item_ids or level>0 and not any(r['_bandItemId']==identity and r['_level']==level for r in catalog.tables['MasterBandItemLevel']):
            if not allow_partial:fail()
            skipped.append(dict(kind='bandItems',id=identity,reason='本机资料尚未收录此乐器或等级'))
            continue
        items.append(dict(id=identity,owned=True if level>0 else None,level=level if level>0 else None))
    characters=[]
    for row in levels.get('characterRanks') or []:
        if row['characterId'] not in catalog.playable:
            if not allow_partial:fail()
            skipped.append(dict(kind='characterRanks',id=row['characterId'],reason='本机资料尚未收录此角色'))
            continue
        characters.append(dict(id=row['characterId'],value=row['rank']))
    if growth['characterRanks'] is not None and not characters:unresolved.append('character-rank-thresholds')
    vip=(levels.get('tgw') or {}).get('level')
    if growth['tgw'] is not None and vip is None:unresolved.append('tgw-point-thresholds')
    sha=hashlib.sha256(raw).hexdigest()
    facts={'format':'ournotes-research.unverified-growth/1','datasetId':'unbound:source-master-unverified','revision':sha,
           'ownedFacts':dict(memberIds=[r['id'] for r in eligible['members']],snapIds=[r['id'] for r in eligible['snaps']],memberCoverage='partial',snapCoverage='partial'),
           'eligible':eligible,'player':dict(characterRanks={'coverage':'partial','values':characters},characterTotalRank=None,vipRank=vip,
               bandItems=None,bandItemFacts={'coverage':'partial','values':items},memory=None,eventIds=None),'assumptions':[]}
    return {'format':'ournotes-research.sync-preview/1','calculationEligible':False,
            'blockers':['live-client-version-unverified','source-master-binding-unverified','coverage-not-proven',*unresolved],
            'source':{'format':value['format'],'region':'global','serverId':'global-hmt','clientVersion':source['clientVersion'],
                      'sha256':sha,'kind':source['kind'],'masterVersion':master},
            'interpretation':{'datasetId':catalog.data_sha,'masterVersion':catalog.sources['masterVersion'],
                              'thresholdsSha256':None if projected is None else projected['masterTablesSha256'],
                              'matchesLiveSource':False,'upstreamDerivedTrusted':False},
            'skipped':skipped,'coverage':copy.deepcopy(coverage),'observations':copy.deepcopy(growth),
            'facts':facts,'snapshot':copy.deepcopy(facts),'counts':{k:len(v) for k,v in eligible.items()}}


def preview(old,incoming,catalog,choices=None):
    if incoming.get('format')!='ournotes-research.sync-preview/1' or incoming.get('calculationEligible')is not False:fail()
    result,view=merge(old,incoming,catalog,choices)
    # merge is reused only for diff semantics. Neither an identity check nor a production commit is bypassed.
    result['calculationEligible']=False
    for name in ('facts','snapshot'):
        result[name]['format']='ournotes-research.unverified-growth/1'
        result[name]['datasetId']='unbound:source-master-unverified'
    return result,dict(view,canConfirm=False,reason='仅离线预览；来源版本、所属账号和覆盖范围尚未验证')
