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


def accepts(table, original, approved, fields, *, isolate_by=None, ranges=(), isolated=None):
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
