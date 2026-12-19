import copy
import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path

import pytest

from adapters.otonote import InputError
from local_app.cultivation import Journal, create
from local_app.data import Catalog, ROOT
from local_app.library_updates import merge
from local_app.server import Application
from local_app.updates import write_json


@pytest.fixture
def sample():
    root=ROOT/'build/test/tmp'
    path=root/('cultivation-compatibility-'+uuid.uuid4().hex)
    path.mkdir()
    assert path.resolve().parent==root.resolve()
    catalog=Catalog()
    report,_=catalog.prepare((ROOT/'build/test/synthetic.json').read_bytes(),True)
    write_json(path/'account.json',report)
    yield path,catalog,report
    shutil.rmtree(path)


def patch(report, *changes):
    return {'format':'ournotes-team-up.cultivation-overrides/1',
            'baseRevision':report['snapshot']['revision'],'changes':list(changes)}


def rating(kind, identity, value):
    return {'kind':kind,'id':identity,'fields':{'value':value}}


def test_account_journal_migrates_and_replaces_manual_growth_on_sync(sample):
    root,catalog,report=sample
    path=root/'cultivation.json'
    legacy=create(report)
    legacy.pop('originalAccountGrowth')
    # A legacy undo entry recorded only card and instrument changes.
    legacy['undo']=[{'eligible':report['facts']['eligible'],
                     'bandItemFacts':report['snapshot']['player']['bandItemFacts']}]
    write_json(path,legacy)
    journal=Journal(path,report)
    original=journal.data['currentReport']
    owner=original['snapshot']['player']['characterRanks']['values'][0]
    selected=next(i for i in reversed(catalog.character_rank_values()) if i!=owner['value'])
    vip=next(i for i in reversed(catalog.tgw_levels()) if i!=original['snapshot']['player']['vipRank'])
    changes=[rating('characterRanks',owner['id'],selected),rating('tgw',0,vip)]
    edited,data=journal.stage(original,patch(original,*changes))
    catalog.validate_edits(edited,changes)
    journal.commit(data,root/'account.json')
    assert edited['facts']==original['facts']
    assert edited['snapshot']['player']['characterTotalRank'] is None
    assert journal.info()['modified']
    reopened=Journal(path,edited)
    previous=edited
    for name,expected in [('undo',original),('redo',edited),('restore',original)]:
        result,data=reopened.stage(previous,{'baseRevision':previous['snapshot']['revision'],'operation':name})
        reopened.commit(data,root/'account.json')
        assert result['snapshot']['player']==expected['snapshot']['player']
        previous=result

    incoming=copy.deepcopy(report)
    other=next(i for i in catalog.character_rank_values() if i not in (selected,owner['value']))
    incoming['facts']['player']['characterRanks']['values'][0]['value']=other
    incoming['facts']['player']['vipRank']=catalog.tgw_levels()[0]
    combined,view=merge(edited,incoming,catalog)
    assert combined['snapshot']['player']['vipRank']==catalog.tgw_levels()[0]
    assert combined['snapshot']['player']['characterRanks']['values'][0]['value']==other
    assert combined['facts']['player']['characterRanks']['values'][0]['value']==other
    assert combined['snapshot']['player']['characterTotalRank'] is None
    assert view['conflicts']>=1


def test_partial_rank_edit_does_not_reuse_a_stale_observed_total(sample):
    root,catalog,report=sample
    total=sum(row['value'] for row in report['snapshot']['player']['characterRanks']['values'])
    for key in ('facts','snapshot'):
        ranks=report[key]['player']['characterRanks']
        ranks['values'].pop()
        ranks['coverage']='partial'
    report['snapshot']['player']['characterTotalRank']=total
    journal=Journal(root/'cultivation.json',report)
    assert not journal.info()['modified']
    existing=report['snapshot']['player']['characterRanks']['values'][0]
    selected=next(rank for rank in catalog.character_rank_values() if rank!=existing['value'])
    change=rating('characterRanks',existing['id'],selected)
    edited,data=journal.stage(report,patch(report,change))
    catalog.validate_edits(edited,[change])
    catalog.refresh_coverage(edited['snapshot']['player'])
    journal.commit(data,root/'account.json')
    assert edited['snapshot']['player']['characterTotalRank'] is None
    assert edited['snapshot']['player']['characterRanks']['coverage']=='partial'
    restored,_=journal.stage(edited,{'operation':'undo','baseRevision':edited['snapshot']['revision']})
    assert restored['snapshot']['player']['characterTotalRank']==total


@pytest.fixture
def app(sample):
    # Override to test the staged/installed native desktop, not the older
    # standalone worker binaries used by historical regression fixtures.
    default=ROOT/'release/ON-Team/ON-Team.exe'
    binary=Path(os.environ.get('OURNOTES_CULTIVATION_TEST_EXE',str(default)))
    if not binary.is_file():pytest.skip('new desktop calculation worker has not been built')
    application=Application(sample[0],binary=binary,worker_args=['--compute'],allow_example=False,worker_session=True)
    yield application
    application.close()
    application.media.thread.join(2)


def fixed_team(app,excluded=()):
    chars={r['_id']:r['_characterID'] for r in app.catalog.tables['MasterMemberCard']}
    members={}
    for row in app.report['snapshot']['eligible']['members']:
        if row['id'] in chars and row['id'] not in excluded:
            members.setdefault(chars[row['id']],row['id'])
    team=list(members.items())[:5]
    assert len(team)==5
    return team


def fixed_power(app,team):
    request={'mode':'free','goal':'power','musicId':100001,'scoreId':10000103,'eventId':3,'boost':0,'budgetMs':3000}
    request=app.catalog.normalize(request)|{'operation':'fixed','members':[card for _,card in team],'snaps':[None]*5}
    messages=[]
    app.execute(app.report,request,messages.append,wall=10)
    return next(m['teams'][0]['power'] for m in messages if m['type']=='result')


def test_reward_goals_use_grade_rewards_and_route_multipliers(app):
    from local_app.song_comparison import score_bounds
    catalog=app.catalog
    base=dict(mode='free',eventId=3,musicId=100001,scoreId=10000103,budgetMs=3000,boost=1)
    fixed=dict(operation='fixed',members=[card for _,card in fixed_team(app)],snaps=[None]*5)
    def evaluate(goal,**extra):
        messages=[]
        request=catalog.normalize(dict(base,goal=goal,**extra))|fixed
        app.execute(app.report,request,messages.append,wall=10)
        return next(m['teams'][0] for m in messages if m['type']=='result')
    cp=evaluate('challengePt')
    items=evaluate('items')
    pt=evaluate('pt')
    assert cp['meanScore']==items['meanScore']==pt['meanScore']
    rank=cp['rankRange']['minimum']
    assert rank==cp['rankRange']['maximum']
    boost=next(r for r in catalog.boosts if r['count']==1)
    points=next(r['_value'] for r in catalog.tables['MasterLiveChallengePoint'] if r['_scoreRank']==rank)
    assert cp['estimatedReward']==points*boost['ptMultiplier']
    group=next(r['_liveEventRewardGroup'] for r in catalog.tables['MasterEvent'] if r['_id']==3)
    count=next(r['_resourceCount'] for r in catalog.tables['MasterLiveEventReward']
               if r['_eventGroup']==group and r['_scoreRank']==rank)
    amount=count*(100+items['eventBonusPercent'])*boost['rewardMultiplier']//100
    assert score_bounds(items,'items')==(amount,amount)
    for team in (pt,cp,items,evaluate('power'),evaluate('score')):
        assert team['estimatedPt']==items['estimatedPt']==pt['estimatedPt']
        assert team['estimatedItems']==items['estimatedReward']
    missed=evaluate('items',missCount=1)
    assert missed['estimatedReward']==min(case['estimatedReward'] for case in missed['missCases'])
    for key in ('estimatedItems','estimatedPt'):
        assert missed[key]==min(case[key] for case in missed['missCases'])
    pair=next(e for e in catalog.events if e['id']==3)['challengeSongs'][0]
    base.pop('boost')
    base.update(mode='challenge',**pair,scoreId=pair['musicId']*100+3,challengeConsumption=min(catalog.challenge_counts))
    challenge=evaluate('items')
    assert challenge['estimatedPt']==evaluate('pt')['estimatedPt']
    assert challenge['estimatedReward']==evaluate('score')['estimatedItems']
    with pytest.raises(InputError,match='自由演出'):
        catalog.normalize(dict(base,mode='challenge',goal='challengePt'))


def test_badge_preview_and_exact_ranking_against_all_bindings(app):
    from local_app.song_comparison import score_bounds
    report=copy.deepcopy(app.report)
    eligible=report['snapshot']['eligible']
    cards=sorted(card for _,card in fixed_team(app))
    eligible['members']=[row for row in eligible['members'] if row['id'] in cards]
    eligible['snaps']=eligible['snaps'][:1]
    snap=eligible['snaps'][0]['id']
    request=app.catalog.normalize(dict(mode='free',goal='items',eventId=3,musicId=100001,
                                      scoreId=10000103,budgetMs=0,perfectRate=99,boost=3))
    def evaluate(**extra):
        messages=[]
        app.execute(report,request|extra,messages.append,wall=10)
        return next(m for m in messages if m['type']=='result'),messages

    result,messages=evaluate()
    assert result['search']['optimality']=='proven'
    quick=next(m for m in messages if m.get('phase')=='quick')['search']['teams'][0]
    assert quick['estimatedItems']==quick['objective'] and quick['eventBonusPercent'] is not None
    # Five leaders, each with the single Snap unused or attached to one of five slots.
    all_teams=[]
    for leader in cards:
        members=[card for card in cards if card!=leader]
        members.insert(2,leader)
        for slot in range(6):
            row,_=evaluate(operation='fixed',members=members,snaps=[snap if i==slot else None for i in range(5)])
            all_teams.append(row['teams'][0])
    def key(t):
        return (-score_bounds(t,'items')[0],-t['power'],t['members'],[i or 0 for i in t['snaps']])
    assert list(map(key,result['teams']))==sorted(map(key,all_teams))[:3]


def test_library_exposes_master_groups_and_display_bonuses_without_writing(app):
    files=(app.report_path,app.journal.path)
    before=[p.read_bytes() if p.exists() else None for p in files]
    view=app.library()
    master=app.catalog.tables
    char_bands={r['_id']:r['_bandID'] for r in master['MasterCharacter']}
    item_bands={r['_id']:r['_bandId'] for r in master['MasterBandItem']}
    assert all(r['bandId']==char_bands[r['id']] for r in view['accountGrowth']['characters'])
    assert all(r['bandId']==item_bands[r['id']] for r in view['instruments'])
    assert view['accountGrowth']['totalBonuses']==sorted((r['_totalRank'],r['_bonus']) for r in master['MasterCharacterTotalRank'])
    assert all(view['accountGrowth']['tgw']['powerBonusBp'][r['_vipRank']]==r['_value']
        for r in master['MasterVipRankBonus'] if r['_vipBonusType']==7)
    assert [p.read_bytes() if p.exists() else None for p in files]==before


def test_rank_and_tgw_change_native_power_and_invalidate_cache(app):
    team=fixed_team(app)
    before=app.library()['accountGrowth']
    base=fixed_power(app,team)
    cache=app.directory/'cache'/'example.json'
    cache.write_text('{}')
    identity=team[2][0]
    old_rank=next(r['value'] for r in before['characters'] if r['id']==identity)
    new_rank=next(rank for rank in reversed(before['rankOptions']) if rank!=old_rank)
    app.revise(patch(app.report,rating('characterRanks',identity,new_rank)))
    assert not cache.exists()
    assert app.library()['accountGrowth']['totalRank']==before['totalRank']+new_rank-old_rank
    with_rank=fixed_power(app,team)
    assert with_rank!=base
    old_vip=before['tgw']['value']
    new_vip=next(level for level in reversed(before['tgw']['levels']) if level!=old_vip)
    app.revise(patch(app.report,rating('tgw',0,new_vip)))
    assert fixed_power(app,team)!=with_rank
    assert app.library()['accountGrowth']['totalRank']==before['totalRank']+new_rank-old_rank
    saved=app.journal.path.read_bytes()
    for invalid in (rating('tgw',0,9999),rating('characterRanks',identity,9999),rating('characterRanks',987654,1)):
        with pytest.raises(InputError):app.revise(patch(app.report,invalid))
        assert app.journal.path.read_bytes()==saved


def write_candidate(root,data):
    source=ROOT/'build/test/p29-trial/generated'
    stage=root/('staging-'+uuid.uuid4().hex)
    stage.mkdir()
    for name in ('metadata.json','public-master-manifest.json'):
        shutil.copyfile(source/name,stage/name)
    write_json(stage/'deck-data.json',data)
    proof=json.loads((source/'public-build.json').read_bytes())
    proof['charts']=len(data['charts'])
    write_json(stage/'public-build.json',proof)
    manifest=json.loads((source/'bundle.json').read_bytes())
    for name,field in [('deck-data.json','dataSha256'),('public-build.json','publicBuildSha256')]:
        manifest[field]=hashlib.sha256((stage/name).read_bytes()).hexdigest()
    return stage,manifest


def test_local_failures_activate_and_leave_original_growth_intact(app):
    data=copy.deepcopy(Catalog(ROOT/'build/test/p29-trial/generated').data)
    team=fixed_team(app)
    blocked=team[0][1]
    missing=team[1][1]
    arena_only=team[2][1]
    cards=data['master']['MasterMemberCard']
    skill_id=999000
    rows=data['master']['MasterLiveSkillEffect']
    bad=rows['rows'][-1].copy()
    for key,value in [('_id',999000),('_liveSkillID',skill_id),('_skillEffectType',99999)]:
        bad[rows['columns'].index(key)]=value
    rows['rows'].append(bad)
    definition=data['master']['MasterLiveSkill']
    new_definition=definition['rows'][-1].copy()
    new_definition[definition['columns'].index('_id')]=skill_id
    definition['rows'].append(new_definition)
    arena_skill=data['master']['MasterGekisouSkillEffect']
    arena_row=arena_skill['rows'][-1].copy()
    for key,value in [('_id',999000),('_gekisouSkillID',skill_id),('_skillEffectType',99999)]:
        arena_row[arena_skill['columns'].index(key)]=value
    arena_skill['rows'].append(arena_row)
    for row in cards['rows']:
        if row[0]==blocked:row[cards['columns'].index('_liveSkillID')]=skill_id
        if row[0]==missing:row[cards['columns'].index('_memberCardLevelGroup')]=999000
        if row[0]==arena_only:row[cards['columns'].index('_gekisouSkillID')]=skill_id
    unknown=999001
    report=copy.deepcopy(app.report)
    for key in ('snapshot','facts'):
        report[key]['eligible']['members'].append({**report[key]['eligible']['members'][0],'id':unknown})
        report[key]['ownedFacts']['memberIds'].append(unknown)
    report['counts']['members']+=1
    app.journal.commit(create(report),app.report_path)
    app.report=report
    # A missing chart disables this trial song; the other songs stay selectable.
    trial_music=data['provenance']['trialMusic'][0]['liveMusicId']
    music=data['master']['MasterLiveMusic']
    row=next(r for r in music['rows'] if r[0]==trial_music)
    absent={row[music['columns'].index(field)] for field in ('_easyID','_normalID','_hardID','_expertID')}
    data['charts']=[chart for chart in data['charts'] if chart['scoreId'] not in absent]
    stage,manifest=write_candidate(app.store.root,data)
    app.updater.activate(stage,manifest)
    assert app.updater.state()['phase']=='updated'
    assert app.report['snapshot']['eligible']==report['snapshot']['eligible']
    assert app.report['facts']==report['facts']
    pool=app.validation['cardPools']['live']['members']
    excluded={entry['id']:entry['reason'] for entry in pool['excluded']}
    assert excluded[blocked]=='技能规则尚未支持'
    assert excluded[missing]=='角色或养成资料不全'
    assert excluded[unknown]=='本机资料尚未收录'
    assert arena_only not in excluded
    arena_excluded={r['id']:r['reason'] for r in app.validation['cardPools']['arena']['members']['excluded']}
    assert arena_excluded[arena_only]=='技能规则尚未支持'
    assert fixed_power(app,fixed_team(app,excluded))>0
    trial=next(e for e in app.catalog.events if e['id']==8)
    assert trial['trialSupported'] and trial['trialUnavailable']==1
    assert any(row['card']['id']==unknown for row in app.library()['cards']['members'])

    # A later compatible snapshot re-enables the existing cards from the same saved growth.
    restored=Catalog(ROOT/'build/test/p29-trial/generated')
    stage,manifest=write_candidate(app.store.root,restored.data)
    app.updater.activate(stage,manifest)
    recovered={r['id'] for r in app.validation['cardPools']['live']['members']['excluded']}
    assert blocked not in recovered and missing not in recovered and unknown in recovered

    ptr=(app.store.root/'active.json').read_bytes()
    raw=copy.deepcopy(restored.data)
    raw['master']['MasterLiveMusicBoostBonus']['rows'][0][-1]+=1
    stage,manifest=write_candidate(app.store.root,raw)
    with pytest.raises(ValueError,match='MasterLiveMusicBoostBonus'):app.updater.activate(stage,manifest)
    assert (app.store.root/'active.json').read_bytes()==ptr
