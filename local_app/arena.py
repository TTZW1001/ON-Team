"""Release-bound Arena input adapter. No scoring formula and no wall-clock inference.

Contract reference: Haneoka 3fb11f4d6b27754f07d3fe217eb09aabde7e4eb7,
src/lib/team-builder/arena.ts and src/lit/team-builder/arena-tab.ts.
This module projects published facts; arithmetic stays in ournotes-sim/search.
"""
from adapters.otonote import InputError

POLICY='arena-single-song-conditional-rank/1'
REFERENCE='https://github.com/haneoka-gakuen/haneoka/blob/3fb11f4d6b27754f07d3fe217eb09aabde7e4eb7/src/lib/team-builder/arena.ts'

def integer(value,minimum=1):
    if type(value)is not int or value<minimum or value>=2**53:raise ValueError('舞台资料包含无效数值')
    return value

def catalog(c):
    raw=c.metadata.get('arena',{}).get('intl')
    if raw is None:return {'supported':False,'reason':'当前游戏资料尚未提供激奏舞台，请检查资料更新','leagues':[]}
    try:
        if raw['identity']!=c.identity or raw['timeZone']!='Asia/Tokyo':raise ValueError('舞台区服或来源不匹配')
        bands={b['id']:b['name'] for b in c.bands}
        for group in ('seasons','leagues','regulations'):
            values=raw[group]
            if not isinstance(values,list) or not values or len(values)>5000:raise ValueError('舞台资料不完整')
            ids=[integer(v['id']) for v in values]
            if len(ids)!=len(set(ids)):raise ValueError('舞台记录重复')
        for v in raw['seasons']+raw['regulations']:
            if integer(v['endAt'])<=integer(v['startAt']):raise ValueError('舞台时间范围无效')
        league_ids={v['id'] for v in raw['leagues']}
        for v in raw['leagues']:
            if integer(v['bandId']) not in bands:raise ValueError('舞台乐队不存在')
            integer(v['startAt'],0)
        for v in raw['regulations']:
            if integer(v['leagueId']) not in league_ids:raise ValueError('舞台轮换所属乐队无效')
            if type(v['musicType'])is not int or v['musicType'] not in (0,1,2,3,4,5,99):raise ValueError('舞台属性暂不支持')
            if not isinstance(v['missions'],list) or len(v['missions'])!=3 or any(type(n)is not int or n not in (0,1,2,3) for n in v['missions']):raise ValueError('舞台激奏任务暂不支持')
        return {'supported':True,'reason':'','identity':c.identity,'seasons':raw['seasons'],
                'regulations':raw['regulations'],'leagues':[dict(v,name=bands[v['bandId']]) for v in raw['leagues']],
                'rankOptions':sorted({r['_rank'] for r in c.tables['MasterLiveGekisouRankingScoreBonus']}),
                'policy':POLICY,'reference':REFERENCE}
    except (KeyError,TypeError,ValueError) as e:
        return {'supported':False,'reason':str(e) if isinstance(e,ValueError) else '舞台资料结构不完整，请检查资料更新','leagues':[]}

def published(value,now):
    # First slot is the source/Japanese timestamp, as in our existing event contract.
    if not isinstance(value,list) or not value or type(value[0])is not int:return False
    return value[0]<=now

def view(c,clock):
    result=catalog(c)
    if not result['supported']:return result
    now=clock.now();uncertainty=clock.uncertainty or 0
    season=next((v for v in result['seasons'] if now is not None and v['startAt']<=now<v['endAt']),None)
    result['season']=season;result['clockVerified']=now is not None
    for league in result['leagues']:
        options=[r for r in result['regulations'] if r['leagueId']==league['id'] and now is not None and r['startAt']<=now<r['endAt']]
        rule=options[0] if len(options)==1 and season and league['startAt']<=now else None
        boundary=rule and any(abs(now-t)<=uncertainty for t in (rule['startAt'],rule['endAt'],season['startAt'],season['endAt']))
        if boundary:rule=None
        league['current']=rule
        league['reason']=('请联网检查游戏资料，确认当前舞台时间' if now is None else '当前时段尚无明确可用的舞台规则，请稍后检查资料' if rule is None else '')
        league['songIds']=[];league['scoreIds']=[]
        for song in c.songs:
            row=c.metadata['songs'][str(song['id'])]
            if league['bandId'] not in song['bandIds'] or now is None or not published(row.get('publishedAt'),now):continue
            scores={d.get('scoreId') for d in row.get('difficulty',[]) if published(d.get('publishedAt'),now)}
            scores.intersection_update(d['scoreId'] for d in song['difficulties'])
            if scores:league['songIds'].append(song['id']);league['scoreIds'].extend(sorted(scores))
    # Never export every future rotation to the normal settings UI.
    result.pop('regulations');result.pop('seasons')
    return result

def normalize(c,v,clock):
    a=view(c,clock)
    if not a['supported']:raise InputError(a['reason'])
    if v.get('goal')!='score':raise InputError('激奏舞台目前支持指定歌曲估分，不预测活动 PT 或段位加分')
    league=next((l for l in a['leagues'] if type(v.get('arenaLeagueId'))is int and l['id']==v['arenaLeagueId']),None)
    if not league or not league['current']:raise InputError(league['reason'] if league else '请选择舞台乐队')
    rule=league['current']
    if type(v.get('arenaRegulationId'))is not int or v['arenaRegulationId']!=rule['id']:raise InputError('舞台条件已轮换，请重新选择后配队')
    if v['musicId'] not in league['songIds'] or v['scoreId'] not in league['scoreIds']:raise InputError('请选择该乐队已经开放的歌曲和难度')
    auto=v.get('arenaAutoCompare',False)
    if type(auto)is not bool:raise InputError('自动综合比较选项无效')
    unlimited=v.get('arenaUnlimited',False)
    if type(unlimited)is not bool or unlimited and not auto:raise InputError('不限时计算仅用于激奏自动综合比较')
    rank=a['rankOptions'][0] if auto else v.get('arenaRank')
    if type(rank)is not int or rank not in a['rankOptions']:raise InputError('请选择估分时假设的激奏段名次')
    preference=v.get('arenaSkillPreference',0)
    if type(preference)is not int or preference not in (0,1,2,3):raise InputError('成员技能偏好无效')
    if any(k in v for k in ('boost','challengeConsumption','challengeMusicId')):raise InputError('舞台估分不使用活动 PT、Live Boost 或挑战 PT 消耗条件')
    return {**{k:v[k] for k in ('goal','musicId','scoreId','budgetMs')},'mode':'arena',
            'arenaLeagueId':league['id'],'arenaRegulationId':rule['id'],'arenaRank':rank,'arenaSkillPreference':preference,
            'arenaAutoCompare':auto,
            'arenaUnlimited':unlimited,
            'arenaContext':{'policy':POLICY,'identity':c.identity,'metadataSha256':c.metadata_sha,
                'seasonId':a['season']['id'],'bandId':league['bandId'],'rule':rule,'checkedAtMs':int(clock.now()),
                'seasonStartMs':a['season']['startAt'],'seasonEndMs':a['season']['endAt']}}
