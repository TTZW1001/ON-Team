"""Experimental raw-file previews and explicit user reconciliation. No authentication."""
import copy
import hashlib
import json
import re
from datetime import datetime
from adapters.otonote import InputError,_pairs
from research.growth_sync_adapter import adapt
from research.growth_readiness import verified_tgw,source_readiness
from p5.sync_worker import projector
from p5.vendor import growth_levels
from local_app.updates import download,write_json

LABELS={'level':'等级','rank':'觉醒星数','awake':'特训阶段','liveSkillLevel':'普通技能等级','gekisouSkillLevel':'激奏技能等级'}

def thresholds(app):
    """Only pinned public archive data; never use an unmatched cached threshold."""
    c=app.catalog;identity=c.identity;release=identity.get('releaseId')
    if not isinstance(release,str) or not re.fullmatch('r-[a-f0-9]{20}',release):raise ValueError('Invalid public release identity')
    root=app.directory/'public-thresholds';root.mkdir(exist_ok=True)
    if root.is_symlink() or getattr(root.lstat(),'st_file_attributes',0)&0x400:raise ValueError('Unsafe threshold cache')
    path=root/(release+'.json');receipt=root/(release+'.receipt.json')
    if path.is_file() and receipt.is_file() and not path.is_symlink() and not receipt.is_symlink() and path.stat().st_size<=128*1024 and receipt.stat().st_size<=8192:
        try:return verified_tgw(c,path.read_bytes(),json.loads(receipt.read_bytes()),growth_levels.Thresholds)
        except (ValueError,KeyError,TypeError):pass
    url='https://haneoka.org/api/v1/servers/intl/tgw-card?release='+release
    raw,headers,_=download(url,128*1024)
    record={'url':url,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),
            'headers':{k:v for k,v in headers.items() if k.lower() in ('x-haneoka-release-id','x-haneoka-source-id','etag','date')}}
    result=verified_tgw(c,raw,record,growth_levels.Thresholds)
    path.write_bytes(raw);write_json(receipt,record)
    return result

def prepare(app,raw,*,allow_partial=False,rematch=False):
    if not app.experimental:raise InputError('原始导出目前只在独立实验版中导入，正式卡库不会改变')
    value=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_pairs)
    if not isinstance(value,dict):raise InputError('请选择原始养成 JSON 文件')
    if value.get('verification') not in ('static_schema_only','live_response_not_ui_reconciled'):
        raise InputError('这份导出的校验标记暂不支持，原卡库未改变')
    if value.get('exportedAt') is not None:
        if not isinstance(value['exportedAt'],str) or len(value['exportedAt'])>40:raise InputError('导出时间无效')
        try:datetime.fromisoformat(value['exportedAt'].replace('Z','+00:00'))
        except ValueError:raise InputError('导出时间无效') from None
    # Never persist arbitrary optional metadata alongside the immutable source.
    if 'derived' in value:
        d=value['derived']
        if (not isinstance(d,dict) or set(d)!={'method','masterTablesSha256','verification','unresolvedCardCount','growth'}
                or d['method']!='cumulative_master_thresholds' or d['verification']!='table_projection_not_ui_reconciled'
                or not isinstance(d['masterTablesSha256'],str) or not re.fullmatch('[a-f0-9]{64}',d['masterTablesSha256'])
                or type(d['unresolvedCardCount'])is not int or not 0<=d['unresolvedCardCount']<=10000):
            raise InputError('导出附带了不支持的额外内容，请使用上游原始养成导出，不包含账号或会话信息')
        g=d['growth']
        if not isinstance(g,dict) or set(g)!={'memberCards','supportCards','characterRanks','tgw'}:raise InputError('附带换算内容无效')
        for name,fields in [('memberCards',{'masterId','level'}),('supportCards',{'masterId','level'}),('characterRanks',{'characterId','rank'}),('tgw',{'level'})]:
            rows=g[name]
            if rows is None:continue
            if name=='tgw':rows=[rows]
            if not isinstance(rows,list) or len(rows)>10000 or any(not isinstance(r,dict) or set(r)!=fields or any(v is not None and (type(v)is not int or not 0<=v<=2**53-1) for v in r.values()) for r in rows):raise InputError('附带换算内容无效')
    tgw=None;threshold_note='TGW 换算资料暂未取得；不会自动改动现有等级。'
    if rematch:
        threshold_note='重新匹配保留原有 TGW 等级。'
    else:
        try:
            tgw=thresholds(app);threshold_note='已取得与本机游戏资料一致的 TGW 换算表；仍需核对文件来源。'
        except (OSError,ValueError,KeyError,TypeError):pass
    incoming=adapt(raw,app.catalog,projector(app.catalog,growth_levels,tgw),allow_partial=allow_partial)
    source=source_readiness(value,app.catalog,tgw[1] if tgw else {'datasetId':None})
    incoming['source']['sourceReleaseId']=None
    incoming['rawImport']={'sourceVerified':False,'mode':'unverified-observation','checks':[
        '文件声明为港澳台服，格式及卡牌 ID 已检查。',
        f"文件记录的客户端版本：{incoming['source']['clientVersion']}；本机资料版本：{app.catalog.sources['clientVersion']}。",
        '文件未附可核验的游戏资料版本，不能自动确认经验值换算出的等级。',
        '导出字段尚未与当前游戏逐项对账；以下数值只是待核对参考。',threshold_note,
        '文件没有列出的旧卡、乐器和账号加成会保留，不能据此判定未拥有。'],
        'blockers':source['blockers'],'coverage':source['coverageDetails']}
    return incoming,review_records(app,incoming)

def automatic(app,raw,*,rematch=False):
    """Apply the user's standing request, not a fabricated game-UI/source witness.

    The known decoder and current local Master interpret observations. Unknown
    facts stay unknown; provenance limitations remain in the private audit.
    """
    value=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_pairs)
    source=value.get('source',{})
    if source.get('kind')!='direct_game_read':raise InputError('这是离线测试导出，不会自动用于实际卡库')
    incoming,_=prepare(app,raw,allow_partial=True,rematch=rematch)
    skipped=incoming.pop('skipped')
    for kind in ('members','snaps'):
        known={r['id'] for r in app.report['snapshot']['eligible'][kind]}
        keep=[]
        for row in incoming['facts']['eligible'][kind]:
            if row['id'] not in known and row.get('level') is None:
                skipped.append({'kind':kind,'id':row['id'],'reason':'缺少可换算的实际等级'})
            else:keep.append(row)
        incoming['facts']['eligible'][kind]=keep
    # Projection and native validation establish numerical eligibility only.
    # Do not label this as UI-reconciled, identity-proven or full inventory.
    incoming['facts'].update(format='ournotes.owned-snapshot/1',datasetId=app.catalog.data_sha)
    incoming['snapshot']=copy.deepcopy(incoming['facts'])
    incoming.update(format='ournotes-team-up.automatic-growth/1',calculationEligible=True)
    incoming['rawImport'].update(mode='automatic-local-projection',sourceVerified=False,
        liveMasterVersion=source.get('masterVersion'),
        userPolicy='automatic-update-request/1',skipped=skipped)
    incoming['datasetBinding']={'policy':'automatic-local-projection/1','datasetId':app.catalog.data_sha,'matchesLiveSource':False}
    return incoming,skipped


def review_records(app,incoming):
    """Only changed observations need review; unchanged cards are retained as local facts."""
    c=app.catalog;records=[];current=app.report['snapshot']
    for kind in ('members','snaps'):
        live={r['id']:r for r in current['eligible'][kind]}
        for row in incoming['facts']['eligible'][kind]:
            fields=[k for k in ('level','rank','awake','liveSkillLevel','gekisouSkillLevel') if k in row]
            if row['id'] in live and all(row.get(k)==live[row['id']].get(k) for k in fields):continue
            card=c.cards[kind][str(row['id'])];rules=c.edit_rules(kind,row['id'])
            records.append({'key':f"{kind}:{row['id']}",'kind':kind,'id':row['id'],'name':(card['character']+' · ' if card['character'] else '')+card['name'],
                'fields':[{'key':k,'label':'留影突破阶段' if kind=='snaps' and k=='rank' else LABELS[k],
                    'suggested':row.get(k),'current':live.get(row['id'],{}).get(k),
                    'choices':rules.get({'level':'levels','rank':'ranks'}.get(k,k),[])} for k in fields]})
    op=current['player'];np=incoming['facts']['player']
    def single(key,kind,identity,name,field,label,suggested,current,choices):
        if suggested!=current:records.append({'key':key,'kind':kind,'id':identity,'name':name,
            'fields':[{'key':field,'label':label,'suggested':suggested,'current':current,'choices':choices}]})
    if np['vipRank'] is not None or incoming['observations']['tgw'] is not None:
        single('tgw','tgw',0,'TGW 卡','value','TGW 等级',np['vipRank'],op['vipRank'],[r['_vipRank'] for r in c.tables['MasterVip']])
    for row in np['characterRanks']['values']:
        old=next((v['value'] for v in op['characterRanks']['values'] if v['id']==row['id']),None)
        from local_app.data import text
        name=text(c.metadata['characters'].get(str(row['id']),{}).get('characterName')) or f"角色 #{row['id']}"
        single(f"characterRanks:{row['id']}",'characterRanks',row['id'],name,'value','角色评级',row['value'],old,[r['_rank'] for r in c.tables['MasterCharacterRank']])
    for row in np['bandItemFacts']['values']:
        if row['owned'] is not True:continue
        old=next((v for v in op['bandItemFacts']['values'] if v['id']==row['id']),None)
        if old==row:continue
        single(f"bandItems:{row['id']}",'bandItems',row['id'],c.items[row['id']],'level','已拥有乐器的等级',row['level'],None if old is None else old['level'],sorted({r['_level'] for r in c.tables['MasterBandItemLevel'] if r['_bandItemId']==row['id']}))
    return records

def reviewed(app,pending,answers):
    if not app.experimental or not isinstance(answers,list) or not answers:raise InputError('请选择已在游戏中核对的变化；未核对的项目保持原样')
    allowed={r['key']:r for r in pending['reviewRecords']};chosen={};changes=[]
    for answer in answers:
        if not isinstance(answer,dict) or set(answer)!={'key','values','confirmed'} or answer['confirmed'] is not True:raise InputError('请逐项确认实际养成')
        key=answer['key'];record=allowed.get(key)
        if record is None or key in chosen:raise InputError('核对项目已经变化，请重新预览')
        fields={f['key']:f for f in record['fields']};values=answer['values']
        if not isinstance(values,dict) or set(values)!=set(fields):raise InputError('请填写该项目所有实际养成字段')
        if any(type(values[k])is not int or values[k] not in f['choices'] for k,f in fields.items()):raise InputError('填写的实际养成不在本机已验证规则中')
        chosen[key]=values
    incoming=copy.deepcopy(pending['incoming']);p=incoming['facts']['player']
    incoming['facts']['eligible']={'members':[],'snaps':[]}
    p['vipRank']=None;p['characterRanks']={'coverage':'partial','values':[]};p['bandItemFacts']={'coverage':'partial','values':[]}
    for key,values in chosen.items():
        r=allowed[key];kind=r['kind'];identity=r['id']
        if kind in ('members','snaps'):
            incoming['facts']['eligible'][kind].append({'id':identity,**values})
            changes.append({'kind':kind,'id':identity,'fields':values})
        elif kind=='tgw':p['vipRank']=values['value']
        elif kind=='characterRanks':p['characterRanks']['values'].append({'id':identity,'value':values['value']})
        elif kind=='bandItems':p['bandItemFacts']['values'].append({'id':identity,'owned':True,'level':values['level']})
    incoming['counts']={k:len(v) for k,v in incoming['facts']['eligible'].items()}
    for kind,idkey in [('members','memberIds'),('snaps','snapIds')]:incoming['facts']['ownedFacts'][idkey]=[r['id'] for r in incoming['facts']['eligible'][kind]]
    incoming['facts'].update(format='ournotes.owned-snapshot/1',datasetId=app.catalog.data_sha)
    incoming['snapshot']=copy.deepcopy(incoming['facts'])
    incoming['format']='ournotes-team-up.manually-reconciled-growth/1';incoming['calculationEligible']=True
    incoming['rawImport'].update(mode='explicit-game-ui-review',confirmedKeys=list(chosen),sourceVerified=False)
    incoming['datasetBinding']={'policy':'explicit-manual-facts/1','datasetId':app.catalog.data_sha,'matchesLiveSource':False}
    from local_app.library_updates import merge
    merged,_=merge(app.report,incoming,app.catalog)
    app.catalog.validate_edits(merged,changes)
    return incoming
