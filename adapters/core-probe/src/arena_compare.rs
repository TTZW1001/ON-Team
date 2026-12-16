//! Candidate generation and cross-evaluation only. All game scores are upstream.
use super::*;

pub fn team(d:&RecommendedDeck)->Value {
    json!({"members":d.members,"snaps":d.snaps,"leaderId":d.members[2],"power":d.power,"meanScore":average(&d.expected_score),
        "meanScoreExact":d.expected_score,"scoreIntervalExact":d.score_interval,
        "scoreInterval":d.score_interval.as_ref().map(|v|json!({"lower":v.lower_f64(),"upper":v.upper_f64()})),
        "rankCertified":d.rank_certified,"estimatedPt":null,"eventBonusPercent":null})
}
pub fn confirmations(ranks:&[i64],factors:&[[i64;5];3])->Value {
    json!(ranks.iter().enumerate().map(|(range,rank)|ournotes_sim::replay::RankConfirmation {
        frame:0,range,rank:*rank as i32,percent:factors[range][*rank as usize-1]
    }).collect::<Vec<_>>())
}
fn combinations(ranks:&[i64],ranges:usize)->Vec<Vec<i64>> {
    let mut rows=vec![vec![]];
    for _ in 0..ranges {rows=rows.into_iter().flat_map(|row|ranks.iter().map(move |r|{let mut next=row.clone();next.push(*r);next})).collect();}
    // Cover extremes early. No probabilities or score formulas are assumed.
    let mut ordered=vec![];
    for rank in [ranks[ranks.len()-1],ranks[0],ranks[ranks.len()/2]] {
        let row=vec![rank;ranges];if !ordered.contains(&row){ordered.push(row);}
    }
    for row in rows {if !ordered.contains(&row){ordered.push(row);}}
    ordered
}
pub fn run(data:&DeckData,roster:&Roster,base:&Value,ranks:&[i64],ranges:usize,factors:&[[i64;5];3],budget:u64,unlimited:bool,start:Instant,scene:Value)->Result<(),Box<dyn std::error::Error>> {
    if ranks.is_empty() || ranks.iter().any(|r|!(1..=5).contains(r)) {return Err("当前名次档位暂不支持自动比较".into());}
    let clock=Instant::now();let deadline=if unlimited{Duration::MAX}else{Duration::from_millis(budget)};let all=combinations(ranks,ranges);
    let seed_budget=if unlimited{1000}else{(budget/10).clamp(150,1000)};
    let limit=base["k"].as_u64().unwrap_or(3) as usize;
    let per_seed=limit.div_ceil(3);
    let seed_ranks=[ranks[ranks.len()-1],ranks[0],ranks[ranks.len()/2]];
    let threads=worker_threads::arena_count();
    // Concurrent LUCK searches allocate independent probability tables. On
    // multi-LUCK rotations three simultaneous seeds can exhaust the worker.
    let multi_luck=scene["effectiveSongRules"]["missions"].as_array()
        .is_some_and(|missions|missions.iter().take(ranges).filter(|m|**m==2).count()>1);
    let seed_threads=if multi_luck {threads.min(2)} else {threads};
    let rank_threads=if multi_luck {threads.min(4)} else {threads};
    let song_index=SONG_INDEX.with(Cell::get);
    let first_visible=std::sync::atomic::AtomicBool::new(false);
    let publish_candidates=|candidates:&[RecommendedDeck]| {
        send_in_song(song_index,json!({"type":"progress","phase":"arenaCandidates","teams":candidates.iter().map(|d|{let mut v=team(d);v["arenaSummary"]=json!({"kind":"quick","complete":false});v}).collect::<Vec<_>>(),
            "arenaProgress":{"done":0,"total":all.len(),"candidates":candidates.len(),"stage":"candidates"}}));
    };
    let seed = |rank:i64| -> Result<Vec<RecommendedDeck>,Box<dyn std::error::Error>> {
        let mut request=base.clone();request["networkConfirmations"]=confirmations(&vec![rank;ranges],factors);
        request["k"]=json!(per_seed);request["strategy"]=json!({"kind":"candidate","powerSeeds":2,"proposals":4,"proposalSeed":20261106});
        let allowance=|| deadline.saturating_sub(clock.elapsed()).as_millis().min(u128::from(seed_budget)) as u64;
        request["limits"]=json!({"timeLimitMs":allowance(),"cacheEntries":128});
        let spec:RecommendationRequest=serde_json::from_value(request.clone())?;
        let first=engine::recommend(data,roster,&spec)?;
        let mut best=first.results;
        if !best.is_empty() && !first_visible.swap(true,std::sync::atomic::Ordering::Relaxed) {
            publish_candidates(&best);
        }
        // Spend a small, bounded share improving the representative candidate.
        request["strategy"]=json!({"kind":"branchAndBound"});
        request["initialDecks"]=json!(best.iter().map(|d|json!({"members":d.members,"snaps":d.snaps})).collect::<Vec<_>>());
        if clock.elapsed()<deadline {
            request["limits"]["timeLimitMs"]=json!(allowance());
            match engine::recommend(data,roster,&serde_json::from_value(request)?) {
                Ok(out)=>if !out.results.is_empty(){best=out.results;},
                Err(e)=>send_in_song(song_index,json!({"type":"notice","message":format!("此名次精化未完成，保留快速候选：{e}")}))
            }
        }
        best.truncate(per_seed);
        Ok(best)
    };
    let seed_results=std::sync::Mutex::new([None,None,None]);
    let collect = |slots:&[Option<Result<Vec<RecommendedDeck>,String>>;3]| {
        let mut candidates:Vec<RecommendedDeck>=vec![];
        for d in slots.iter().filter_map(|slot|slot.as_ref()?.as_ref().ok()).flatten() {
            if candidates.len()==limit {break;}
            if !candidates.iter().any(|c|c.members==d.members&&c.snaps==d.snaps){candidates.push(d.clone());}
        }
        candidates
    };
    worker_threads::for_each(seed_ranks.len(),seed_threads,|index| {
        if clock.elapsed()>=deadline {return;}
        let result=seed(seed_ranks[index]).map_err(|error|error.to_string());
        let mut slots=seed_results.lock().unwrap();
        slots[index]=Some(result);
        let candidates=collect(&slots);
        if !candidates.is_empty() { publish_candidates(&candidates); }
    });
    let seeds=seed_results.into_inner().unwrap();
    let seed_rows:Vec<_>=seeds.iter().zip(seed_ranks).filter_map(|(slot,rank)|slot.as_ref().map(|_|vec![rank;ranges])).collect();
    for result in seeds.iter().flatten() { if let Err(error)=result { return Err(error.clone().into()); } }
    let mut candidates=collect(&seeds);
    if candidates.is_empty(){return Err("预算内未得到激奏候选队伍，请增加计算时间".into());}
    let completed=std::sync::Mutex::new(Vec::new());
    let evaluate = |ranks:&[i64]| -> Result<Option<Value>, Box<dyn std::error::Error>> {
        let remaining=if unlimited{None}else{Some(budget.saturating_sub(clock.elapsed().as_millis() as u64))};
        let mut request=base.clone();request["networkConfirmations"]=confirmations(ranks,factors);
        request["limits"]=json!({"timeLimitMs":remaining,"cacheEntries":128});
        request["strategy"]=json!({"kind":"exhaustive"});request["k"]=json!(1);
        let spec:RecommendationRequest=serde_json::from_value(request)?;
        let built=ournotes_search::handler::build_card_pool(data,roster,&spec)?;
        let mut scores=vec![];
        for d in &candidates {
            if clock.elapsed()>=deadline {break;}
            let out=auxiliary::evaluate_built(&built,d.members,d.snaps)?;
            if !matches!(out.completion,ournotes_search::search::Completion::Complete) || out.results.len()!=1 {break;}
            scores.push(team(&out.results[0]));
        }
        Ok((scores.len()==candidates.len()).then(|| json!({"ranks":ranks,"teams":scores})))
    };
    worker_threads::for_each(all.len(),rank_threads,|index| {
        if clock.elapsed()>=deadline {return;}
        let result=evaluate(&all[index]).map_err(|error|error.to_string());
        if matches!(result,Ok(None)) {return;}
        let mut done=completed.lock().unwrap();
        let ready=result.is_ok();
        done.push((index,result));
        if ready {
            send_in_song(song_index,json!({"type":"progress","phase":"comparingRanks","arenaProgress":{"done":done.iter().filter(|(_,row)|row.is_ok()).count(),
                "total":all.len(),"candidates":candidates.len(),"stage":"comparison"}}));
        }
    });
    let mut completed=completed.into_inner().unwrap();
    completed.sort_unstable_by_key(|(index,_)|*index);
    let mut rows=Vec::new();
    for (_,result) in completed { if let Some(row)=result? {rows.push(row);} }
    let mut proof=Value::Null;
    if rows.len()==all.len() && clock.elapsed()<deadline {
        send(json!({"type":"progress","phase":"arenaProof","comparisonResult":output(data,&candidates,&rows,&all,&seed_rows,&scene,clock,start,&proof),
            "arenaProgress":{"done":rows.len(),"total":all.len(),"candidates":candidates.len(),"stage":"proof"}}));
        // A single scenario optimum is a global upper bound on max(min(score)).
        // Pick the candidate's bottleneck to seek that bound. Selection is only
        // a work-order heuristic; Python checks the certificate with rationals.
        let lower=|v:&Value|v["meanScore"].as_f64().or_else(||v["scoreInterval"]["lower"].as_f64()).unwrap_or(f64::NEG_INFINITY);
        let best=(0..candidates.len()).max_by(|a,b| {
            let minimum=|i:usize|rows.iter().map(|r|lower(&r["teams"][i])).fold(f64::INFINITY,f64::min);
            minimum(*a).total_cmp(&minimum(*b))
        }).unwrap();
        let anchor=rows.iter().min_by(|a,b|lower(&a["teams"][best]).total_cmp(&lower(&b["teams"][best]))).unwrap()["ranks"].clone();
        let mut request=base.clone();request["networkConfirmations"]=confirmations(&serde_json::from_value::<Vec<i64>>(anchor.clone())?,factors);
        request["k"]=json!(1);request["strategy"]=json!({"kind":"branchAndBound"});
        let remaining=if unlimited{None}else{Some(budget.saturating_sub(clock.elapsed().as_millis() as u64))};
        request["limits"]=json!({"cacheEntries":128,"timeLimitMs":remaining});
        request["initialDecks"]=json!(candidates.iter().map(|d|json!({"members":d.members,"snaps":d.snaps})).collect::<Vec<_>>());
        let mut hook=|o:&RecommendationOutcome|send(json!({"type":"progress","phase":"arenaProof","search":summary(o)}));
        match engine::recommend_with_progress(data,roster,&serde_json::from_value(request)?,engine::Progress{interval:Duration::from_millis(500),report:&mut hook}) {
            Ok(out)=>if let Some(d)=out.results.first() {
                proof=json!({"ranks":anchor,"completion":out.completion,"optimality":out.optimality,"team":team(d),"search":summary(&out)});
                if !candidates.iter().any(|c|c.members==d.members&&c.snaps==d.snaps) {
                    // Publish a new candidate only after every scenario was checked.
                    // A deadline/cancelled refinement must not leave a ragged matrix.
                    let mut refined=vec![];
                    for (i,row) in rows.iter().enumerate() {
                        if clock.elapsed()>=deadline {break;}
                        let ranks:Vec<i64>=serde_json::from_value(row["ranks"].clone())?;
                        let mut request=base.clone();request["networkConfirmations"]=confirmations(&ranks,factors);
                        let remaining=if unlimited{None}else{Some(budget.saturating_sub(clock.elapsed().as_millis() as u64))};
                        request["limits"]=json!({"cacheEntries":128,"timeLimitMs":remaining});
                        let evaluated=auxiliary::evaluate_fixed(data,roster,&serde_json::from_value(request)?,d.members,d.snaps)?;
                        if !matches!(evaluated.completion,ournotes_search::search::Completion::Complete) || evaluated.results.len()!=1 {break;}
                        refined.push(team(&evaluated.results[0]));
                        send(json!({"type":"progress","phase":"comparingRanks","arenaProgress":{"done":i+1,"total":all.len(),"candidates":candidates.len()+1,"stage":"refinedCandidate"}}));
                    }
                    if refined.len()==rows.len() {
                        for (row,score) in rows.iter_mut().zip(refined){row["teams"].as_array_mut().unwrap().push(score);}
                        candidates.push(d.clone());
                    }
                }
            },
            Err(e)=>send(json!({"type":"notice","message":format!("原引擎未能完成最优证明，保留综合比较候选：{e}")}))
        }
    }
    send(output(data,&candidates,&rows,&all,&seed_rows,&scene,clock,start,&proof));
    Ok(())
}
fn output(data:&DeckData,candidates:&[RecommendedDeck],rows:&[Value],all:&[Vec<i64>],seeds:&[Vec<i64>],scene:&Value,clock:Instant,start:Instant,proof:&Value)->Value {
    json!({"type":"result","teams":candidates.iter().map(team).collect::<Vec<_>>(),"rankComparisons":rows,
        "arenaComparison":{"done":rows.len(),"total":all.len(),"candidates":candidates.len(),"seedRanks":seeds,"allRanks":all,"complete":rows.len()==all.len(),"proof":proof},
        "search":{"completion":if rows.len()==all.len(){"Complete"}else{"TimedOut"},"optimality":"unproven","exitReason":"candidateRankComparison",
            "elapsedMs":clock.elapsed().as_secs_f64()*1000.,"visited":rows.len()*candidates.len(),"nodes":0,"teams":[],"proofScope":"仅生成候选队伍与名次组合的交叉比较"},
        "scene":scene,"elapsedMs":start.elapsed().as_secs_f64()*1000.,"datasetId":data.sha256,"modelSha256":MODEL,
        "scope":"指定歌曲和当前轮换；比较名次组合，不预测名次概率、胜率或实际最高分，未经游戏实测"})
}
