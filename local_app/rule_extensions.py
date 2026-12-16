"""Only append rows with supported semantics to a trusted rule table."""
import hashlib
import json


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def reviewed_prefix(table, original, approved):
    columns, rows = table['columns'], table['rows']
    # A reviewed table may be an unchanged prefix of a newer release. Hash each
    # row once so the check works with historical approvals and large tables.
    prefix = None
    if columns == original['columns'] and rows[:len(original['rows'])] == original['rows']:
        prefix = len(original['rows'])
    if approved:
        hasher = hashlib.sha256(b'{"columns":' + encode(columns) + b',"rows":[')
        for i, row in enumerate(rows):
            if i:
                hasher.update(b',')
            hasher.update(encode(row))
            ending = hasher.copy()
            ending.update(b']}')
            if ending.hexdigest() in approved:
                prefix = i + 1
    return prefix


def accepts(table, original, approved, fields, *, isolate_by=None):
    columns, rows = table['columns'], table['rows']
    if not fields:
        return hashlib.sha256(encode(table)).hexdigest() in approved
    prefix=reviewed_prefix(table,original,approved)
    if prefix is None:return False
    if prefix == len(rows):
        return True

    variables = [(i, fields[name]) for i, name in enumerate(columns) if name in fields]
    fixed = [i for i, name in enumerate(columns) if name not in fields]
    shapes = {encode([row[i] for i in fixed]) for row in rows[:prefix]}

    def valid(n, minimum=0):
        return type(n) is int and minimum <= n <= 2**31 - 1

    def allowed(value, kind):
        if kind == 'ids':
            return isinstance(value, list) and len(value) <= 1000 and all(valid(n, 1) for n in value)
        return valid(value, int(kind == 'positive'))

    incompatible=[row for row in rows[prefix:] if encode([row[i] for i in fixed]) not in shapes
                  or not all(allowed(row[i],kind) for i,kind in variables)]
    if incompatible:
        if not isolate_by:return False
        owner=columns.index(isolate_by)
        return all(valid(row[owner],1) for row in incompatible)
    # Rank/point tables must append complete groups. A partial or duplicate
    # group could change the outcome of an otherwise identical old song.
    rank = next((name for name in ('_liveScoreRank','_scoreRank') if name in columns), None)
    if rank and '_group' in fields:
        group_index, rank_index = columns.index('_group'), columns.index(rank)
        old_groups = {row[group_index] for row in rows[:prefix]}
        ranks = {row[rank_index] for row in rows[:prefix]}
        groups = {}
        for row in rows[prefix:]:
            groups.setdefault(row[group_index], []).append(row)
        for group, entries in groups.items():
            if group in old_groups or len(entries) != len(ranks) or {row[rank_index] for row in entries} != ranks:
                return False
            if '_requiredScore' in columns:
                score_index = columns.index('_requiredScore')
                scores = [row[score_index] for row in sorted(entries, key=lambda row: row[rank_index])]
                if scores[0] != 0 or scores != sorted(set(scores)):
                    return False
    return True
