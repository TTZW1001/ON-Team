"""Conservative compatibility gate. No formula or remote executable is installed."""
import json
import math
import re
from local_app.rule_extensions import accepts, encode, leader_reference, skill_shapes
from pathlib import Path

MODEL_SHA="b66fb115dbd7e363a1a9e73a02a41a9dc26b246a576c2efef65d7002cad9e23a"
BASE_SHA="4c93af2bda304b2c9a6282f61703552c6cb4367655396542e8ce960bdd1ac643"
REVIEWED_RULES=json.loads((Path(__file__).resolve().parents[1]/'adapters/reviewed-data-rules.json').read_bytes())
CONTENT_TABLES={"MasterMemberCard","MasterSupportCard","MasterCharacter","MasterBand",
                "MasterLiveMusic","MasterLiveMusicScore","MasterEvent","MasterEventEffect"}
DOMAINS={"_musicType","_cardType","_eventBonusType","_resourceTypeConstraint"}
OPTIONAL_EMPTY_TABLES = REVIEWED_RULES['optionalEmptyTables']
CARD_RULE_OWNERS={name:rule['key'] for name,rule in REVIEWED_RULES['cardEffects'].items()}
CARD_RULE_OWNERS.update({rule['definition']:'_id' for rule in REVIEWED_RULES['cardEffects'].values() if 'definition' in rule})
REFERENCES = {
    'MasterMemberCard': {'_characterID': ('MasterCharacter', '_id'),
        '_leaderSkillID': ('MasterLeaderSkillEffect', '_leaderSkillID'),
        '_liveSkillID': ('MasterLiveSkill', '_id'), '_gekisouSkillID': ('MasterGekisouSkill', '_id')},
    'MasterSupportCard': {'_characterIDs': ('MasterCharacter', '_id'),
        '_supportSkillId01': ('MasterSupportSkill', '_id'), '_supportSkillId02': ('MasterSupportSkill', '_id'),
        '_gekisouSupportSkillId01': ('MasterGekisouSupportSkill', '_id'),
        '_gekisouSupportSkillId02': ('MasterGekisouSupportSkill', '_id')},
    'MasterSkillConditionSet': {'_conditionIds': ('MasterSkillCondition', '_id')},
    'MasterLiveMusic': {'_liveScoreRankGroup': ('MasterLiveScoreRank', '_group'),
        **{field: ('MasterLiveMusicScore', '_id') for field in ('_easyID','_normalID','_hardID','_expertID')}},
    'MasterEventEffect': {'_eventId': ('MasterEvent', '_id')},
    'MasterChallengeMusic': {'_eventId': ('MasterEvent', '_id'), '_liveMusicId': ('MasterLiveMusic', '_id')},
}


def rows(table):
    return [dict(zip(table["columns"], row)) for row in table["rows"]]


def valid_client(client):
    return (isinstance(client, dict)
            and isinstance(client.get('versionName'), str)
            and re.fullmatch(r'[0-9]{1,8}(?:\.[0-9]{1,8}){1,4}', client['versionName'])
            and (client.get('versionCode') is None or type(client['versionCode']) is int and client['versionCode'] > 0))


def validate_references(master,allow_isolation):
    for name, fields in REFERENCES.items():
        if allow_isolation and name in ('MasterMemberCard','MasterSupportCard'):continue
        table = master[name]
        for field, (target, key) in fields.items():
            index = table['columns'].index(field)
            source = master[target]
            key_index = source['columns'].index(key)
            allowed = {row[key_index] for row in source['rows']}
            for row in table['rows']:
                value = row[index]
                if ((field in ('_conditionIds','_characterIDs')) != isinstance(value, list)
                        or field == '_liveScoreRankGroup' and value == 0):
                    raise ValueError(f'计算引用无效：{name}.{field}')
                values = value if isinstance(value, list) else [value]
                if any(type(v) is not int or v != 0 and v not in allowed for v in values):
                    raise ValueError(f'计算引用无效：{name}.{field}')


def validate_master(data, baseline, *, allow_isolation=False, isolated=None):
    if data.get('format') != 'nnnotes.deck-data/1':
        raise ValueError('数据格式不兼容')
    p = data.get('provenance', {})
    if p.get('region') != 'tw' or p.get('synthetic'):
        raise ValueError('资料不是已支持的台港澳真实数据')
    if p.get('deck', {}).get('sourceSha256') != MODEL_SHA or REVIEWED_RULES['modelSha256'] != MODEL_SHA:
        raise ValueError('计算模型已变化，本版本不能使用新规则')
    if not valid_client(p.get('client')):
        raise ValueError('客户端版本格式不兼容')
    if p.get('exporter', {}).get('chartFormat') != 'nnnotes.live-score/1':
        raise ValueError('谱面导出格式不兼容')
    master, old = data['master'], baseline['master']
    if set(master) != set(old):
        raise ValueError('计算表集合变化，需升级兼容规则')
    reviewed = []
    for name, table in master.items():
        original = old[name]
        columns = table.get('columns')
        if set(table) != {'columns', 'rows'} or columns not in (original['columns'], REVIEWED_RULES['columns'].get(name)):
            raise ValueError('表结构变化：'+name)
        if not isinstance(table['rows'], list) or len(table['rows']) > 100000:
            raise ValueError('表规模无效：'+name)
        identities = set()
        index = columns.index('_id') if '_id' in columns else None
        base_index = original['columns'].index('_id') if index is not None else None
        id_types = {type(r[base_index]) for r in original['rows']} if index is not None else set()
        for row in table['rows']:
            if not isinstance(row, list) or len(row) != len(columns):
                raise ValueError('表行格式无效：'+name)
            if index is not None:
                identity = row[index]
                if type(identity) not in (id_types or {int}) or identity in identities:
                    raise ValueError('表 ID 重复或无效：'+name)
                identities.add(identity)
        if name not in CONTENT_TABLES and (table != original or encode(table) != encode(original)):
            keys=REVIEWED_RULES['calculationKeys'].get(name)
            if keys:
                selected={tuple(r) for r in table['rows'] if r[0] in keys}
                expected={tuple(r) for r in original['rows'] if r[0] in keys}
                compatible=selected==expected
            else:
                if name == 'MasterLeaderSkillEffect':
                    table = leader_reference(master, original, REVIEWED_RULES['retiredLeaderRange'])
                compatible=accepts(table,original,REVIEWED_RULES['tables'].get(name,[]),
                    REVIEWED_RULES['extensions'].get(name),ranges=REVIEWED_RULES['reviewedIdRanges'].get(name),
                    extra_shapes=skill_shapes(master, name, REVIEWED_RULES['bandConditionShapes']),
                    isolated=isolated.setdefault(name, set()) if isolated is not None else None,
                    isolate_by=CARD_RULE_OWNERS.get(name) if allow_isolation else None)
            if not compatible:
                raise ValueError('规则表变化，需升级助手后才能更新：'+name)
            reviewed.append(name)
        if name == 'MasterEvent':
            i = columns.index('_eventType')
            if any(type(r[i]) is not int or r[i] <= 0 for r in table['rows']):
                raise ValueError('活动类型字段无效')
        if name in CONTENT_TABLES:
            if allow_isolation and name in ('MasterMemberCard','MasterSupportCard'):continue
            for field in DOMAINS.intersection(columns):
                i, j = columns.index(field), original['columns'].index(field)
                values = [r[j] for r in original['rows']]
                if field == '_cardType' and name == 'MasterEventEffect':
                    values += [r['_cardType'] for r in rows(old['MasterMemberCard'])]
                allowed = {(type(v), v) for v in values}
                if any((type(r[i]), r[i]) not in allowed for r in table['rows']):
                    raise ValueError('出现未审核的规则类型：'+name+'.'+field)
    validate_references(master,allow_isolation)
    return reviewed


def validate_dataset(data,baseline,*,allow_isolation=False,isolated=None):
    reviewed=validate_master(data,baseline,allow_isolation=allow_isolation,isolated=isolated)
    chart_ids=[c.get("scoreId") for c in data.get("charts",[])]
    if not chart_ids or any(type(v)is not int for v in chart_ids) or len(chart_ids)!=len(set(chart_ids)):
        raise ValueError("谱面 ID 无效或重复")
    for chart in data["charts"]:
        for group,fields in [("notes",{"id","op","judgementType","timeMs"}),("skillEvents",{"timeMs"}),("fevers",{"startMs","endMs"})]:
            columns=chart.get(group,{})
            if set(columns)!=fields or any(not isinstance(v,list) or len(v)>50000 for v in columns.values()):
                raise ValueError("谱面结构不兼容："+group)
            if len({len(v) for v in columns.values()})!=1:raise ValueError("谱面列长度不一致："+group)
            if any(type(n) not in (int,float) or not math.isfinite(n) for values in columns.values() for n in values):
                raise ValueError("谱面包含无效数值")
    return {"modelSha256":MODEL_SHA,"rulePolicy":"reviewed-rules-and-content/2",
            "ruleTablesUnchanged":not reviewed,"reviewedRuleTables":reviewed,"tables":len(data["master"]),"charts":len(chart_ids)}

def check_metadata(meta):
    if meta.get("schema")!="haneoka-team-builder-data-v1" or meta.get("identity",{}).get("server")!="intl":
        raise ValueError("元数据格式或区服不匹配")
    for key, id_key in [('members', 'memberCardId'), ('snapshots', 'supportCardId'),
                        ('songs', 'musicId'), ('events', 'id')]:
        collection = meta.get(key, {})
        if not isinstance(collection, dict) or any(not k.isdecimal() or not isinstance(v, dict)
                or (id_key in v and str(v[id_key]) != k) for k, v in collection.items()):
            raise ValueError('元数据 ID 无效：'+key)
    return True
