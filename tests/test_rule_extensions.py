"""Exercise both input gates with synthetic extensions of the pinned public Master."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from local_app.compatibility import validate_master
from local_app.data import DATA, ROOT
from local_app.server import Application


@pytest.fixture(scope='module')
def baseline():
    return json.loads(DATA.read_bytes())


def extension(baseline):
    master = copy.deepcopy(baseline['master'])
    effects = master['MasterLeaderSkillEffect']['rows']
    for level in range(1, 6):
        for target in (7, 52):
            effects.insert(2, [800000 + level * 100 + target, 800000, level, 0, [target], 1003, 1800, 0])
    cards = master['MasterMemberCard']
    card = next(row for row in cards['rows'] if row[0] == 1)
    card[cards['columns'].index('_leaderSkillID')] = 800000
    ranks = master['MasterLiveScoreRank']['rows']
    ranks.extend([800000+i, 800000, i+2, i*100, i*200] for i in range(6))
    ranks.reverse()
    music = master['MasterLiveMusic']
    song = music['rows'][0].copy()
    song[0] = song[music['columns'].index('_liveScoreRankGroup')] = 800000
    music['rows'].append(song)
    challenge = master['MasterChallengeMusic']['rows']
    challenge.insert(1, [800000, challenge[0][1], 800000, 3, *challenge[0][4:]])
    return dict(baseline, master=master)


def test_legacy_leaders_retire_together_only_when_unreferenced(baseline):
    data = extension(baseline)
    master = data['master']
    table = master['MasterLeaderSkillEffect']
    removed = [r for r in table['rows'] if 90001 <= r[0] <= 90830]
    table['rows'] = [r for r in table['rows'] if r not in removed]
    validate_master(data, baseline)
    table['rows'].append(removed[0])
    with pytest.raises(ValueError):
        validate_master(data, baseline, allow_isolation=True)
    table['rows'].pop()
    cards = master['MasterMemberCard']
    cards['rows'][0][cards['columns'].index('_leaderSkillID')] = removed[0][1]
    with pytest.raises(ValueError):
        validate_master(data, baseline, allow_isolation=True)


def test_band_conditions_and_unsupported_snap(baseline):
    data = extension(baseline)
    master = data['master']
    conditions = master['MasterSkillCondition']['rows']
    conditions.extend([[810001, 3001, [], False, [4]], [810002, 4013, [], True, [4]]])
    sets = master['MasterSkillConditionSet']['rows']
    sets.extend([[810001, 810001, [810001]], [810002, 810002, [810002]]])
    master['MasterSkillCumulativeCondition']['rows'].append([810001, 3001, [1], [4], 4])
    master['MasterLiveSkillEffect']['rows'].append([810001, 810001, 1, 810001, 0, [], 2000, 5.0, 6500, 0, 0, 0, 0, 0])
    master['MasterSupportSkillEffect']['rows'].append(
        [810002, 810002, 1, 53, 1, 810002, 0, [], 15000, 0.0, 1750, 0, 0, 0, 0, 0])
    isolated = {}
    validate_master(data, baseline, allow_isolation=True, isolated=isolated)
    assert {k: v for k, v in isolated.items() if v} == {'MasterSupportSkillEffect': {810002}}
    sets[-1][1] = sets[0][1]
    with pytest.raises(ValueError):
        validate_master(data, baseline, allow_isolation=True)
    sets[-1][1] = 810002
    conditions[-2][-1] = [999999]
    with pytest.raises(ValueError):
        validate_master(data, baseline, allow_isolation=True)


def test_insert_reorder_append_and_old_row_integrity(baseline):
    data = extension(baseline)
    validate_master(data, baseline)
    for name in ('MasterLiveScoreRank', 'MasterLeaderSkillEffect', 'MasterChallengeMusic'):
        rows = data['master'][name]['rows']
        rows.sort(key=lambda r: r[0])
        validate_master(data, baseline)
        original = rows.pop(0)
        with pytest.raises(ValueError, match=name):
            validate_master(data, baseline, allow_isolation=True)
        rows.insert(0, original)
        rows.append(original)
        with pytest.raises(ValueError, match=name):
            validate_master(data, baseline, allow_isolation=True)
        rows.pop()
        old = original[1]
        original[1] = 999999
        with pytest.raises(ValueError, match=name):
            validate_master(data, baseline, allow_isolation=True)
        original[1] = old


@pytest.mark.parametrize('fault', ['level', 'target', 'effect', 'rank', 'battle', 'reference'])
def test_bad_extensions(baseline, fault):
    data = extension(baseline)
    master = data['master']
    if fault == 'reference':
        master['MasterChallengeMusic']['rows'][1][2] = 999999
    elif fault in ('rank', 'battle'):
        master['MasterLiveScoreRank']['rows'][0][3 if fault == 'rank' else 4] = 0
    else:
        master['MasterLeaderSkillEffect']['rows'][2][{'level':2,'target':4,'effect':5}[fault]] = (
            [999999] if fault == 'target' else 999999)
        validate_master(data, baseline, allow_isolation=True)
    with pytest.raises(ValueError):
        validate_master(data, baseline)


@pytest.mark.skipif(not (ROOT/'target/release/ON-Team.exe').exists(), reason='requires the desktop worker')
def test_native_scope_and_rejection(tmp_path, baseline):
    app = Application(tmp_path, worker_session=True)
    try:
        data = extension(baseline)
        path = tmp_path/'candidate.json'
        report = copy.deepcopy(app.report)
        def validate():
            raw = json.dumps(data, separators=(',', ':')).encode()
            path.write_bytes(raw)
            report['snapshot']['datasetId'] = hashlib.sha256(raw).hexdigest()
            return app.validate(report, catalog=SimpleNamespace(path=path))
        good = validate()
        assert good['ready'] and not good['cardPools']['live']['members']['excluded']
        effects = data['master']['MasterLeaderSkillEffect']['rows']
        effects[2][5] = 999999
        partial = validate()
        assert partial['ready']
        for mode in ('live', 'arena'):
            pool = partial['cardPools'][mode]['members']
            assert [v['id'] for v in pool['excluded']] == [1]
            assert pool['eligible'] == good['cardPools'][mode]['members']['eligible'] - 1
        assert report['snapshot']['eligible'] == app.report['snapshot']['eligible']
        effects[2][5] = 1003
        effects[2][4] = [999999]
        assert validate()['cardPools']['live']['members']['excluded'][0]['id'] == 1
        data['master']['MasterLiveScoreRank']['rows'].pop(0)
        with pytest.raises(RuntimeError):
            validate()
    finally:
        app.close()
