"""Match immutable rule rows by primary key before checking extension semantics."""
import hashlib
import json
from collections import defaultdict


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def preserves(table, original, isolated=()):
    current = {row[0]: row for row in table['rows']}
    return table['columns'] == original['columns'] and all(
        encode(current.get(row[0])) == encode(row) for row in original['rows'] if row[0] not in isolated)


def leader_reference(master, original, bounds):
    # Only the complete, unused legacy block may retire. Reconstruct it for
    # historical verification only. Never add retired effects to the simulator.
    table = master['MasterLeaderSkillEffect']
    lo, hi = bounds
    retired = [r for r in original['rows'] if lo <= r[0] <= hi]
    owners = {r[1] for r in retired}
    cards = master['MasterMemberCard']
    index = cards['columns'].index('_leaderSkillID')
    if any(lo <= r[0] <= hi for r in table['rows']):
        return table
    if any(r[1] in owners for r in table['rows']) or any(r[index] in owners for r in cards['rows']):
        raise ValueError('退役队长技能仍被引用')
    return dict(table, rows=table['rows'] + retired)


def skill_shapes(master, name, templates):
    # Fixed fields only, in projection column order. 4013 is data-only:
    # no effect template below accepts a group using this condition.
    if name == 'MasterSkillCondition':
        for target in range(3, 8):
            yield [3001, [], False, [target]]
            for positive in (True, False):
                yield [4013, [], positive, [target]]
    elif name == 'MasterSkillCumulativeCondition':
        for target in range(3, 8):
            yield [3001, [1], [target], 4]
    elif name.endswith('SkillEffect'):
        conditions = {r[0]: r[1:] for r in master['MasterSkillCondition']['rows']}
        cumulative = master['MasterSkillCumulativeCondition']['rows']
        groups = defaultdict(list)
        for _, group, ids in master['MasterSkillConditionSet']['rows']:
            groups[group].append(ids)
        for group, sets in groups.items():
            if len(sets) != 1 or len(sets[0]) != 1:
                continue
            condition = conditions.get(sets[0][0])
            if not condition:
                continue
            kind, values, positive, targets = condition
            if values or type(positive) is not bool:
                continue
            band = len(targets) == 1 and targets[0] in range(3, 8)
            if band and kind in (3001, 5000):
                key = -kind if kind == 5000 and not positive else kind
                for template in templates.get(name, {}).get(str(key), []):
                    yield [group if field is None else field for field in template]
            if name == 'MasterLeaderSkillEffect' and kind == 3000 and positive:
                for cid, mode, counts, ids, cap in cumulative:
                    if counts != [1] or ids != targets:
                        continue
                    if (band and mode == 3001 and cap == 4 or
                            mode == 3000 and cap == 2 and len(ids) == 4 and set(ids) <= set(range(8, 13))):
                        for level in range(1, 6):
                            for effect in range(1500, 1504):
                                yield [level, group, [], effect, cid]


def accepts(table, original, approved, fields, *, isolate_by=None, ranges=(), isolated=None, extra_shapes=()):
    columns, rows = table['columns'], table['rows']
    def reviewed(entries):
        return hashlib.sha256(encode(dict(columns=columns, rows=entries))).hexdigest() in approved

    if not fields:
        return reviewed(rows)
    by_id = {row[0]: row for row in rows}
    if len(by_id) != len(rows) or columns != original['columns']:
        return False
    # Reconstruct previously audited exceptions in their original order. The
    # ranges alone never authorize any values or any newly downloaded rows.
    trusted = original['rows']
    if approved and reviewed(rows):
        return True
    if ranges:
        historical = [by_id.get(i) for lo, hi in ranges for i in range(lo, hi+1)]
        if None not in historical and reviewed(historical):
            trusted = historical
    if trusted is original['rows'] and not preserves(table, original):
        return False
    known = {row[0] for row in trusted}
    extra = [row for row in rows if row[0] not in known]
    if not extra:
        return True

    variables = [(i, fields[name]) for i, name in enumerate(columns) if name in fields]
    fixed = [i for i, name in enumerate(columns) if name not in fields]
    def shape(row):
        return encode([row[i] for i in fixed])
    shapes = {shape(row) for row in trusted}

    shapes.update(map(encode, extra_shapes))
    if '_conditionIds' in fields:
        existing = {r[1] for r in trusted}
        if any(r[1] in existing or not r[2] for r in extra):
            return False

    def valid(n, minimum=0):
        return type(n) is int and minimum <= n <= 2**31 - 1

    def allowed(value, kind):
        if kind == 'musicType':
            return valid(value) and value in (1,2,3,4,5,99)
        if kind == 'ids':
            return isinstance(value, list) and len(value) <= 1000 and all(valid(n, 1) for n in value)
        return valid(value, int(kind == 'positive'))

    if '_leaderSkillID' in columns:
        # A simple stat boost may combine member selectors already used by
        # simple boosts. Conditions and cumulative effects retain exact shapes.
        owners = {r[1] for r in trusted}
        targets = {t for r in trusted if r[3] == r[7] == 0 and 1000 <= r[5] <= 1003 for t in r[4]}
        levels = defaultdict(list)
        unsupported = set()
        for row in extra:
            identity, skill, level, condition, ids, effect, value, cumulative = row
            if not valid(skill, 1) or skill in owners:
                return False
            simple = (valid(condition) and valid(cumulative) and condition == cumulative == 0
                      and valid(effect) and 1000 <= effect <= 1003 and ids and allowed(ids, 'ids')
                      and len(set(ids)) == len(ids) and targets.issuperset(ids))
            if not (valid(identity, 1) and valid(value) and valid(level, 1)
                    and (simple or (shape(row) in shapes and (1000 <= effect <= 1003 or 1500 <= effect <= 1503)))):
                unsupported.add(skill)
                continue
            levels[skill, encode([condition, ids, effect, cumulative])].append(level)
        unsupported.update(skill for (skill, _), values in levels.items() if sorted(values) != [1,2,3,4,5])
        if isolated is not None:
            isolated.update(row[0] for row in extra if row[1] in unsupported)
        return not unsupported or bool(isolate_by)

    incompatible = [row for row in extra if shape(row) not in shapes
                    or not all(allowed(row[i],kind) for i,kind in variables)]
    if incompatible:
        if not isolate_by:return False
        if isolated is not None:
            isolated.update(row[0] for row in incompatible)
        owner=columns.index(isolate_by)
        return all(valid(row[owner],1) for row in incompatible)
    rank = next((name for name in ('_liveScoreRank','_scoreRank') if name in columns), None)
    if rank and '_group' in fields:
        group_index, rank_index = columns.index('_group'), columns.index(rank)
        old_groups = {row[group_index] for row in trusted}
        ranks = {row[rank_index] for row in trusted}
        groups = defaultdict(list)
        for row in extra:
            groups[row[group_index]].append(row)
        for group, entries in groups.items():
            if group <= 0 or group in old_groups or len(entries) != len(ranks) or {row[rank_index] for row in entries} != ranks:
                return False
            for field in ('_requiredScore','_battleLiveRequiredScore'):
                if field in columns:
                    scores = [row[columns.index(field)] for row in sorted(entries, key=lambda row: row[rank_index])]
                    if scores[0] != 0 or scores != sorted(set(scores)):
                        return False
    return True
