"""Compare validated songs with the native search and scoring."""
from fractions import Fraction
import threading
import time

from adapters.otonote import InputError
from local_app.preferences import valid_score_overrides
from local_app.arena import view as arena_view
from local_app.arena_comparison import bounds, finish, fraction


def normalize(catalog, value, clock):
    mode = value.get('mode', 'free')
    goal = value.get('goal')
    if mode not in ('free', 'challenge', 'trial', 'arena') or goal not in ('pt', 'score', 'items', 'challengePt'):
        raise InputError('歌曲比较支持歌曲分数和单局收益目标')
    difficulty = value.get('difficulty')
    if difficulty not in ('EASY', 'NORMAL', 'HARD', 'EXPERT'):
        raise InputError('请选择要统一比较的难度')
    band_id = value.get('songBandId')
    if mode != 'free' and any(k in value for k in ('songBandId', 'minLevel', 'maxLevel', 'scoreOverrides')):
        raise InputError('当前演出已限定可比较曲目')
    if mode == 'free' and band_id != 'all' and (type(band_id) is not int or band_id not in {b['id'] for b in catalog.bands}):
        raise InputError('请先选择要比较歌曲的乐队')
    low, high = value.get('minLevel', 0), value.get('maxLevel', 0)
    if any(type(n) is not int or not 0 <= n < 2**53 for n in (low, high)) or (high and low > high):
        raise InputError('请选择有效的谱面等级范围')
    overrides = value.get('scoreOverrides', {})
    if not valid_score_overrides(overrides):
        raise InputError('歌曲例外设置无效')
    applied = {}
    common = {key: item for key, item in value.items()
              if key not in ('musicId', 'scoreId', 'compareSongs', 'difficulty', 'songBandId', 'minLevel', 'maxLevel', 'scoreOverrides')}
    charts = screen_rank = None
    songs = {s['id']: s for s in catalog.songs}
    if mode == 'trial':
        event = next((e for e in catalog.events if e['id'] == value.get('eventId')), None)
        if not event or not event.get('trialSupported'):raise InputError('请选择已支持的试炼活动')
        pool = {r['musicId']: {'trialMusicId': r['trialMusicId']} for r in event['trialSongs']}
    elif mode == 'challenge':
        event = next((e for e in catalog.events if e['id'] == value.get('eventId')), None)
        if not event or not event['challengeSupported']:
            raise InputError('请选择挑战歌曲资料完整且受支持的活动')
        pool = {row['musicId']: {'challengeMusicId': row['challengeMusicId']} for row in event['challengeSongs']}
    elif mode == 'arena':
        if clock is None:
            raise InputError('请先检查游戏资料以确认舞台时间')
        stage = arena_view(catalog, clock)
        if not stage['supported']:
            raise InputError(stage['reason'])
        league = next((l for l in stage['leagues'] if l['id'] == value.get('arenaLeagueId')), None)
        if not league or not league['current']:
            raise InputError(league['reason'] if league else '请选择舞台乐队')
        pool = dict.fromkeys(league['songIds'], {})
        charts = set(league['scoreIds'])
        if value.get('arenaAutoCompare'):
            screen_rank = stage['rankOptions'][len(stage['rankOptions']) // 2]
        else:
            budget = value.get('budgetMs')
            if type(budget) is not int or not (budget == 0 or 3000 <= budget <= 600000):
                raise InputError('时间预算超出当前模式允许范围')
            common['budgetMs'] = min(budget or 30000, 30000)
    else:
        pool = {s['id']: {} for s in songs.values() if band_id == 'all' or band_id in s['bandIds']}

    candidates = []
    omitted = []
    for music_id, conditions in pool.items():
        song = songs.get(music_id)
        chart = next((d for d in song['difficulties'] if d['name'] == difficulty
                      and (charts is None or d['scoreId'] in charts)), None) if song else None
        if chart is None:
            omitted.append({'musicId': music_id, 'reason': '所选难度没有已验证谱面'})
            continue
        key = str(chart['scoreId'])
        action = overrides.get(key)
        if action:
            applied[key] = action
        if action == 'exclude':
            continue
        if action != 'include' and ((low and chart['level'] < low) or (high and chart['level'] > high)):
            continue
        candidates.append(catalog.normalize({**common, **conditions, 'musicId': music_id, 'scoreId': chart['scoreId']}, clock))
    if not candidates:
        raise InputError('没有可比较的所选难度谱面，请调整难度、等级范围、乐队或歌曲例外')
    result = {**candidates[0], 'budgetMs': value['budgetMs'], 'compareSongs': True, 'difficulty': difficulty,
              'candidateSongs': candidates, 'omittedSongs': omitted}
    if band_id is not None:
        result['songBandId'] = band_id
        if applied:
            result['scoreOverrides'] = applied
        if low:
            result['minLevel'] = low
        if high:
            result['maxLevel'] = high
    if screen_rank is not None:
        result['screenRank'] = screen_rank
    return result


def score_bounds(team, goal):
    if team.get('maxScoreExact') is not None:
        value=fraction(team['maxScoreExact'])
        return value,value
    if 'arenaWorstExact' in team:
        interval = team['arenaWorstExact']
        return fraction(interval['lower']), fraction(interval['upper'])
    if goal == 'score':
        return bounds(team)
    value = fraction(team['estimatedPtExact' if goal=='pt' else 'estimatedRewardExact'])
    return value, value


def run(app, job, report, params, message):
    started = time.monotonic()
    budget = params['budgetMs']
    mode = params['mode']
    automatic = params.get('arenaAutoCompare', False)
    goal = params['goal']
    limit = params.get('resultLimit', 3)
    candidates = params['candidateSongs']
    by_id = {p['musicId']: p for p in candidates}
    order = {music_id: index for index, music_id in enumerate(by_id)}
    worker = getattr(app, 'compute_worker', None)
    parallel = worker.threads if worker and mode != 'arena' else 1
    deadline = started + budget / 1000 + 8 if budget else None
    screen_deadline = None if deadline is None else min(deadline, started + max(2, budget / 1000 * .4))
    rows, rank_checked = {}, {}
    upper_bounds = {}
    misses = params.get('missCount', 0)
    # Trial rewards sum each song's own high score. A weaker song must still be
    # optimized; it cannot be discarded just because another song scores higher.
    use_bounds = mode in ('free', 'challenge') and not misses
    visited = nodes = peak = 0
    stats = {'screenMs': 0, 'screenedSongs': 0, 'refinePasses': 0}
    reason = None

    def ordered(source):
        return sorted((row for row in source.values() if 'bestTeam' in row),
                      key=lambda row: (score_bounds(row['bestTeam'], goal), -order[row['musicId']]), reverse=True)

    def leaders():
        return [row['bestTeam'] for row in ordered(rank_checked or rows)[:limit]]

    def upper(row):
        candidate = upper_bounds.get(row['musicId'])
        if proven(row):
            value = score_bounds(row['bestTeam'], goal)[1]
            return value if candidate is None else min(candidate, value)
        return candidate

    def settled(row, leader):
        if proven(row):
            return True
        ceiling = upper(row)
        return use_bounds and ceiling is not None and ceiling <= leader

    def batch(requests, kind, phase, until, round_number=0, *, stop_at=None, offset=0, total=None):
        nonlocal visited, nodes, peak
        if stopped():
            return 'cancelled'
        if not requests or (until is not None and time.monotonic() >= until):
            return 'exited'
        if mode == 'arena':
            for request in requests:
                request['arenaContext'] = params['arenaContext']
        active = {}
        live_counts = {}
        last_started = None
        done = 0
        batch_problem = None
        decided = threading.Event() if stop_at is not None else None

        # A stop interrupts the entire worker. Include queued songs as well
        # as active ones so one low bound cannot abort an unrelated search.
        pending = {p['musicId'] for p in requests} if decided is not None else set()

        def record_upper(current, search):
            wire = search.get('objectiveUpperExact')
            if not use_bounds or not wire:
                return
            ceiling = fraction(wire)
            music_id = current['musicId']
            upper_bounds[music_id] = min(upper_bounds.get(music_id, ceiling), ceiling)
            if decided is not None and ceiling <= stop_at and 'bestTeam' in rows.get(music_id, {}):
                pending.discard(music_id)
                if not pending:
                    decided.set()

        def commit(index):
            nonlocal visited, nodes
            current, result, interim, problem = active.pop(index)
            live_counts.pop(index, None)
            packet = result or interim
            music_id = current['musicId']
            if packet:
                search = packet['search']
                record_upper(current, search)
                visited += search.get('visited', 0)
                nodes += search.get('nodes', 0)
                if packet['teams'] and (kind != 'allRanks' or packet['arenaComparison']['complete']):
                    best = packet['teams'][0] if kind == 'allRanks' else max(packet['teams'], key=lambda t: score_bounds(t, goal))
                    current.update(status='completed', bestTeam={**best, **current}, search=search)
            if 'bestTeam' not in current:
                current.update(status='unfinished', error=problem or ('尚未完成全部名次组合' if kind == 'allRanks' else '本首歌曲未得到完整估分'))
            target = rank_checked if kind == 'allRanks' else rows
            previous = target.get(music_id)
            if (not previous and kind != 'allRanks') or ('bestTeam' in current and (not previous or 'bestTeam' not in previous
                    or proven(current) or score_bounds(current['bestTeam'], goal) >= score_bounds(previous['bestTeam'], goal))):
                target[music_id] = current

        def receive(m):
            nonlocal last_started, done, batch_problem
            index = m.get('songIndex', m.get('index', last_started))
            current = active[index][0] if index in active else None
            match m['type']:
                case 'songBegin':
                    p = requests[index]
                    current = {k: p[k] for k in ('musicId', 'scoreId', 'challengeMusicId', 'trialMusicId') if k in p}
                    current['comparisonKind'] = kind
                    active[index] = [current, None, None, None]
                    last_started = index
                    with app.lock:
                        job.update(phase='comparingSongs', songProgress={'done': offset + done, 'total': total or len(requests),
                                   'musicId': p['musicId'], 'stage': phase, 'round': round_number}, search=None)
                        job.pop('arenaProgress', None)
                case 'songEnd':
                    pending.discard(current['musicId'])
                    commit(index)
                    done += 1
                    if decided is not None and not pending and done < len(requests):
                        decided.set()
                    with app.lock:
                        job['songProgress']['done'] = offset + done
                        job['partialTeams'] = leaders()
                        job['songsReady'] = len(ordered(rows))
                case 'result' if current is not None:
                    active[index][1] = finish(m) if kind == 'allRanks' else m
                case 'error':
                    if current is None:
                        batch_problem = m['message']
                    else:
                        active[index][3] = m['message']
                case 'notice':
                    with app.lock:
                        if m['message'] not in job['notices']:
                            job['notices'].append(m['message'])
                case 'progress' if current is not None:
                    search = m.get('search') or {}
                    teams = m.get('teams') or search.get('teams', [])
                    record_upper(current, search)
                    with app.lock:
                        job['songProgress']['musicId'] = current['musicId']
                        if search:
                            previous_leaves, previous_nodes = live_counts.get(index, (0, 0))
                            live_counts[index] = (max(previous_leaves, search.get('visited', 0)),
                                                  max(previous_nodes, search.get('nodes', 0)))
                            job['search'] = {**search,
                                'visited': visited + sum(count[0] for count in live_counts.values()),
                                'nodes': nodes + sum(count[1] for count in live_counts.values())}
                        if m.get('arenaProgress'):
                            job['arenaProgress'] = m['arenaProgress']
                        if m.get('comparisonResult') and kind == 'allRanks':
                            interim = finish(m['comparisonResult'])
                            active[index][2] = interim
                            if interim['teams']:
                                preview = {**current, 'bestTeam': {**interim['teams'][0], **current}}
                                job['partialTeams'] = [r['bestTeam'] for r in ordered({**rank_checked, current['musicId']: preview})[:limit]]
                        elif teams and not rows:
                            first = {**teams[0], **current}
                            if goal != 'score':
                                first.setdefault('estimatedPt' if goal=='pt' else 'estimatedReward', first.get('objective'))
                            job['partialTeams'] = [first]

        request = {'mode': mode, 'songBatch': requests}
        if mode == 'arena':
            request['arenaContext'] = params['arenaContext']
        try:
            wall = None if until is None else max(.1, until - time.monotonic())
            metrics = app.execute(report, request, receive, cancel=job['_cancel'], wall=wall, decided=decided)
        except RuntimeError:
            if not rows:
                raise InputError(batch_problem or '后台未能完成歌曲比较') from None
            return 'failed'
        peak = max(peak, metrics.get('peakRssMiB', 0))
        reason = metrics['reason']
        if reason in ('wallLimit', 'cancelled', 'boundReached'):
            for index, (_, result, interim, _) in list(active.items()):
                if result or interim:
                    commit(index)
        if reason=='boundReached':
            with app.lock:
                job['songProgress']['done'] = offset + len(requests)
            return 'exited'
        return reason

    def stopped():
        return job['_cancel'].is_set() or app.closing

    if worker and mode == 'trial' and len(candidates) <= parallel:
        # Every independent objective can search from the beginning. Screening
        # and restarting would discard work without giving another song a turn.
        requests = [{**p, 'comparisonPass': True, 'resultLimit': 1, 'budgetMs': budget} for p in candidates]
        reason = batch(requests, 'standard', 'refine', deadline, 1)
        stats['refinePasses'] = 1
        round_budgets = ()
    else:
        requests = []
        for p in candidates:
            request = {**p, 'comparisonPass': True, 'screenSongs': True, 'resultLimit': 1, 'budgetMs': 800}
            if automatic:
                request.update(arenaAutoCompare=False, arenaUnlimited=False, arenaRank=params['screenRank'])
            requests.append(request)
        reason = batch(requests, 'rank' if automatic else 'standard', 'screen', screen_deadline)
        stats.update(screenMs=round((time.monotonic()-started)*1000), screenedSongs=len(ordered(rows)))
        # Give every song a bounded turn before a single one can run indefinitely.
        round_budgets = (budget,) if budget else ((40000, 0) if automatic else (1500, 8000, 0))
    for index, allowance in enumerate(round_budgets, 1):
        if stopped() or reason in ('sceneExpired', 'memoryLimit', 'failed'):
            break
        source = {r['musicId']: r for r in ordered(rows)}
        source.update(rank_checked)
        ranked_now = ordered(rank_checked or rows)
        leader = score_bounds(ranked_now[0]['bestTeam'], goal)[0] if ranked_now else 0
        promising = [row['musicId'] for row in ranked_now if not settled(row, leader) or (automatic and row['musicId'] not in rank_checked)]
        if automatic:
            promising += [row['musicId'] for row in ordered(rows) if row['musicId'] not in promising and row['musicId'] not in rank_checked]
        # A short screening pass can time out before producing any complete deck.
        # Missing songs must get another turn, including songs never reached before
        # the screening deadline. Their lack of a lower bound is not a rejection.
        missing = [music_id for music_id in by_id if music_id not in source]
        promising = missing + promising
        if budget:
            remaining = int((deadline-time.monotonic())*1000)
            if remaining < 200:
                break
            waves = max(1, -(-len(promising) // parallel))
            allowance = max(200, (remaining-250*waves)//waves)
        requests = []
        for music_id in promising:
            p = by_id[music_id]
            slice_ms = min(allowance, 30000 if mode=='arena' and not automatic else 600000)
            request = {**p, 'comparisonPass': True, 'resultLimit': 3 if automatic else 1, 'budgetMs': slice_ms}
            if automatic:
                request['arenaUnlimited'] = slice_ms == 0
            else:
                team = source.get(music_id, {}).get('bestTeam', {})
                if 'members' in team and 'snaps' in team:
                    request['incumbent'] = {k: team[k] for k in ('members', 'snaps')}
            requests.append(request)
        if requests:
            stats['refinePasses'] += 1
            if use_bounds and allowance==0:
                for offset in range(0, len(requests), parallel):
                    ranked_now = ordered(rows)
                    leader = score_bounds(ranked_now[0]['bestTeam'], goal)[0] if ranked_now else None
                    wave = []
                    for request in requests[offset:offset + parallel]:
                        row = rows.get(request['musicId'])
                        if row and 'bestTeam' in row and leader is not None and settled(row, leader):
                            continue
                        wave.append(request)
                    if not wave:
                        continue
                    reason = batch(wave, 'standard', 'refine', deadline, index,
                                   stop_at=leader, offset=offset, total=len(requests))
                    if stopped() or reason in ('sceneExpired', 'memoryLimit', 'failed'):
                        break
            else:
                reason = batch(requests, 'allRanks' if automatic else 'standard', 'refine', deadline, index)

    ranked = ordered(rank_checked or rows)
    kept = stopped() and job.get('_keepResults') and not app.closing and bool(ranked)
    if reason in ('sceneExpired', 'memoryLimit'):
        return {'reason': reason, **stats}
    if stopped() and not kept:
        return {'reason': 'cancelled', **stats}
    if not ranked:
        raise InputError(next((row['error'] for row in rows.values() if 'error' in row),
                              '预算内没有得到完整队伍，请增加计算时间后重试'))
    complete = not kept and len(ranked) == len(candidates) and (not automatic or bool(rank_checked))
    certified = complete and not misses
    if certified:
        lower = score_bounds(ranked[0]['bestTeam'], goal)[0]
        if use_bounds:
            certified = all((row is ranked[0] and proven(row)) or
                            ((ceiling := upper(row)) is not None and ceiling <= lower) for row in ranked)
        else:
            certified = all(proven(row) for row in ranked) and all(
                lower >= score_bounds(row['bestTeam'], goal)[1] for row in ranked[1:])
    search = {'completion': 'Complete' if complete else 'TimedOut', 'optimality': 'proven' if certified else 'unproven',
              'exitReason': 'stoppedWithResults' if kept else 'winnerProven' if certified else 'budgetOrUnprovenSongs',
              'elapsedMs': (time.monotonic()-started)*1000, 'visited': visited, 'nodes': nodes,
              'proofScope': '当前模式、统一难度、所选歌曲范围和已导入卡池', 'teams': leaders()}
    comparisons = {**rows, **rank_checked}
    if use_bounds:
        leader = score_bounds(ranked[0]['bestTeam'], goal)[0]
        for row in ranked[1:]:
            if not proven(row) and settled(row,leader):
                row['cannotBeatWinner'] = True
    message({'type': 'result', 'teams': search['teams'], 'search': search, 'songComparisons': [comparisons[i] for i in by_id if i in comparisons],
             'comparedCount': len(ordered(rows)), 'totalSongs': len(candidates), 'rankCheckedCount': len(rank_checked),
             'screenRank': params.get('screenRank'), 'omittedSongs': params['omittedSongs'], 'elapsedMs': search['elapsedMs'],
             'scene': {'mode': mode, 'eventId': params.get('eventId'), 'difficulty': params['difficulty'], 'compareSongs': True,
                       **({'perfectRate': params.get('perfectRate', 100), 'missCount': misses} if mode != 'arena' else {})},
             'scope': search['proofScope']})
    return {'reason': 'exited', 'peakRssMiB': peak, 'elapsedMs': search['elapsedMs'], **stats}


def proven(row):
    search = row['search']
    return search['optimality'] == 'proven' and search['completion'] == 'Complete'
