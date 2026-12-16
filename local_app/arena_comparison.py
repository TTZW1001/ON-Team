"""Compare native score certificates; never compute game scores or assume rank odds."""
import copy
from fractions import Fraction

def fraction(value):return Fraction(int(value['numerator']),int(value['denominator']))
def bounds(team):
    if team.get('meanScoreExact') is not None:
        value=fraction(team['meanScoreExact']);return value,value
    interval=team['scoreIntervalExact'];return fraction(interval['lower']),fraction(interval['upper'])

def finish(result,limit=10):
    result=copy.deepcopy(result);comparison=result['arenaComparison'];rows=result.pop('rankComparisons');teams=result['teams']
    comparison['complete']=len(rows)==comparison['total'];comparison['done']=len(rows)
    comparison['rankingCertified']=False
    if not rows:
        comparison['message']='预算内尚未完成名次交叉校验，下面只显示快速候选；请增加计算时间。'
        for team in teams:team['arenaSummary']={'kind':'quick','complete':False}
    else:
        scored=[]
        for i,team in enumerate(teams):
            values=[bounds(row['teams'][i]) for row in rows]
            worst=(min(v[0] for v in values),min(v[1] for v in values))
            best=(max(v[0] for v in values),max(v[1] for v in values))
            worst_i=min(range(len(values)),key=lambda j:values[j][0]);best_i=max(range(len(values)),key=lambda j:values[j][0])
            team['meanScore']=None;team['scoreInterval']={'lower':float(worst[0]),'upper':float(worst[1])}
            team['arenaSummary']={'kind':'alternative','complete':comparison['complete'],
                'worst':{'lower':float(worst[0]),'upper':float(worst[1])},'best':{'lower':float(best[0]),'upper':float(best[1])},
                'worstRanks':rows[worst_i]['ranks'],'bestRanks':rows[best_i]['ranks']}
            team['arenaWorstExact']={edge:{'numerator':str(bound.numerator),'denominator':str(bound.denominator)}
                                    for edge,bound in zip(('lower','upper'),worst)}
            scored.append((i,worst,best,values))
        # Conservative ordering of the native expectation bounds, not a new game formula.
        ordered=sorted(scored,key=lambda r:(r[1][0],r[1][1],r[2][0]),reverse=True)
        robust=ordered[0];ceiling=max(scored,key=lambda r:(r[2][0],r[2][1],r[1][0]));certified=None
        proof=comparison.get('proof')
        if comparison['complete'] and proof and proof['completion']=='Complete' and proof['optimality']=='proven' and proof['team'].get('rankCertified') is not False:
            identity=lambda t:(t['members'],t['snaps'])
            index=next((i for i,t in enumerate(teams) if identity(t)==identity(proof['team'])),None)
            anchor=next((j for j,r in enumerate(rows) if r['ranks']==proof['ranks']),None)
            if index is not None and anchor is not None:
                # A proven optimum in one case bounds every team's worst case.
                # Certify the other cases with exact rational score intervals.
                bound=bounds(rows[anchor]['teams'][index])[1]
                if all(j==anchor or bounds(r['teams'][index])[0]>=bound for j,r in enumerate(rows)):
                    certified=index;robust=next(r for r in scored if r[0]==index)
        comparison['globallyProven']=certified is not None
        order=([robust[0]]+[r[0] for r in ordered if r[0]!=robust[0]])[:limit]
        teams[robust[0]]['arenaSummary']['kind']='robust'
        if ceiling[0]!=robust[0]:teams[ceiling[0]]['arenaSummary']['kind']='ceiling'
        comparison['rankingCertified']=comparison['complete'] and all(robust[1][0]>=r[1][1] for r in scored if r[0]!=robust[0])
        comparison['commonWinner']=comparison['complete'] and len(scored)>1 and all(
            all(a[0]>=b[1] for a,b in zip(robust[3],r[3])) for r in scored if r[0]!=robust[0])
        comparison['message']=('原引擎单场景最优证明与全部名次交叉校验一致，第一队已证明为声明模型内的稳健最优。' if certified is not None else '已比较全部名次组合，优先推荐最低预计得分更高的候选；尚未证明跨名次全卡池最优。' if comparison['complete']
            else '只完成部分名次组合，暂按已比较组合排序；最低分尚不能代表全部组合的下限。')
        if certified is None and proof and proof['completion']!='Complete':
            comparison['message']='已比较全部名次组合，但最优搜索未完成。可选 5 分钟、10 分钟或不限时重新计算；当前结果仍是候选。'
        teams=[teams[i] for i in order]
        comparison['cases']=[{'ranks':row['ranks'],'scores':[{'lower':float(bounds(row['teams'][i])[0]),'upper':float(bounds(row['teams'][i])[1])} for i in order]} for row in rows]
    result['teams']=teams[:limit]
    proven=comparison.get('globallyProven',False)
    result['search'].update(teams=result['teams'],optimality='proven' if proven else 'unproven',
        proofScope='所选歌曲、轮换、限定卡池和全部名次组合的最低平均估分' if proven else '生成候选与所选歌曲的名次组合；非全部卡牌队伍的最优证明')
    if comparison.get('proof'):
        search=comparison['proof'].get('search',{})
        result['search']['visited']=result['search'].get('visited',0)+search.get('visited',0)
        result['search']['nodes']=search.get('nodes',0)
    return result
