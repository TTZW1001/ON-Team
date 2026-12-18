"""Owned cards and portable growth archives. Never deserialize a saved journal."""
import json
from adapters.otonote import InputError,_pairs
from local_app.cultivation import capture

FORMAT='on-team.library/1'
FIELDS={'members':('level','rank','awake','liveSkillLevel','gekisouSkillLevel'),'snaps':('level','rank')}

def blank(c,login=False):
    inv=dict(schemaVersion=1,sourceReleaseId='global-prod-remote-local-'+c.data['provenance']['master']['version']+'-0000000000000',memberCardIds=[],supportCardIds=[],growth={})
    account={} if login else dict(characterRanks={str(i):min(c.character_rank_values()) for i in c.playable},tgwCardRank=min(c.tgw_levels()))
    p=dict(format='otonote-personal-growth',schemaVersion=1,region='global',serverId='global-hmt',inventory=inv,account=account)
    r,_=c.prepare(json.dumps(p).encode(),not login)
    return r

def sync_counts(r):
    s=r['snapshot']
    for k,key in [('members','memberIds'),('snaps','snapIds')]:
        ids=[v['id'] for v in s['eligible'][k]]
        s['ownedFacts'][key]=ids
        r['counts'][k]=len(ids)

def catalog(c,r):
    result={}
    for k in FIELDS:
        owned={x['id']:x for x in r['snapshot']['eligible'][k]}
        result[k]=[dict(id=int(i),name=a['name'],thumbnail=a.get('thumbnail'),character=a.get('character',''),rarity=a.get('rarity'),owned=int(i) in owned)
                   for i,a in c.cards[k].items()]
    return dict(cards=result,revision=r['snapshot']['revision'])

def batch(c,r,p):
    kind=p['kind'];ids=p['ids'];action=p['action']
    if kind not in FIELDS or not isinstance(ids,list) or not ids or len(ids)>10000 or any(type(i)!=int or str(i) not in c.cards[kind] for i in ids) or len(set(ids))!=len(ids):
        raise InputError('请选择有效卡牌')
    rows=r['snapshot']['eligible'][kind]
    live={v['id']:v for v in rows}
    values=p.get('fields',{})
    if action not in ('add','remove','edit') or not isinstance(values,dict) or set(values)-set(FIELDS[kind]) or any(type(v)!=int for v in values.values()):raise InputError('批量设置无效')
    changes=[]
    for i in ids:
        if (action=='add')==(i in live):raise InputError('持有状态已变化，请刷新')
        if action=='remove':
            del live[i]
            continue
        rules=c.edit_rules(kind,i)
        row=live.setdefault(i,dict(id=i,exp=None))
        for field in FIELDS[kind]:
            valid=rules[{'level':'levels','rank':'ranks'}.get(field,field)]
            if field in values:
                if values[field] not in valid:raise InputError(f'卡牌 #{i} 不支持所填等级')
                row[field]=values[field]
            elif action=='add':row[field]=min(valid) if valid else None
        if 'level' in values:row['exp']=None
        changes.append(dict(kind=kind,id=i,fields=values))
    rows[:]=live.values()
    c.validate_edits(r,changes)

def export(r):
    return dict(format=FORMAT,server='global-hmt',growth=capture(r))

def restore(c,r,text):
    def require(ok):
        if not ok:raise InputError('档案格式、区服或养成范围无效')
    def num(x):return x is None or type(x)==int and 0<=x<=2147483647
    def rows(items,keys):
        require(type(items)==list and len(items)<=10000)
        seen=set()
        for x in items:
            require(isinstance(x,dict) and set(x)==set(keys) and type(x['id'])==int and x['id'] not in seen)
            seen.add(x['id'])
            yield x
    a=json.loads(text,object_pairs_hook=_pairs)
    require(a['format']==FORMAT and a['server']=='global-hmt')
    g=a['growth'];s=r['snapshot'];player=s['player']
    for kind,fields in FIELDS.items():
        cards=[]
        for x in rows(g['eligible'][kind],['id','exp',*fields]):
            i=x['id'];require(str(i) in c.cards[kind] and num(x['exp']))
            rules=c.edit_rules(kind,i)
            for field in fields:
                require(num(x[field]) and (x[field] is None or x[field] in rules[{'level':'levels','rank':'ranks'}.get(field,field)]))
            cap=rules['caps'].get(x['awake' if kind=='members' else 'rank'])
            require(not cap or not x['level'] or x['level']<=cap)
            cards.append(x)
        s['eligible'][kind]=cards
    items=list(rows(g['bandItemFacts']['values'],['id','owned','level']))
    for x in items:
        require(x['id'] in c.item_ids and (x['owned'] is None or type(x['owned'])==bool) and num(x['level']))
        require(x['level'] in c.instrument_levels(x['id']) if x['owned'] else x['level'] is None)
    ag=g['accountGrowth']
    ranks=list(rows(ag['characterRanks']['values'],['id','value']))
    for x in ranks:require(x['id'] in c.playable and num(x['value']) and x['value'] in c.character_rank_values())
    require(num(ag['vipRank']) and (ag['vipRank'] is None or ag['vipRank'] in c.tgw_levels()) and num(ag['characterTotalRank']))
    player.update(vipRank=ag['vipRank'],characterTotalRank=ag['characterTotalRank'],characterRanks={'values':ranks},bandItemFacts={'values':items})
    c.refresh_coverage(player)
    if player['characterRanks']['coverage']=='complete':player['characterTotalRank']=sum(x['value'] for x in ranks)
    r['manualItemOverrides']=[x['id'] for x in items if x['owned'] is not None]
    sync_counts(r)
