//! JSON-lines worker. All game arithmetic and search are delegated to upstream.
use ournotes_search::{auxiliary, engine, search::Completion, owned_snapshot::{GoalDependencies, OwnedSnapshot}, types::*};
use ournotes_sim::{bonus, cards::Roster, data::DeckData, event, pool::Pool};
use serde_json::{json, value::RawValue, Value};
use sha2::{Digest,Sha256};
use std::{cell::Cell, collections::BTreeMap, io::{self, BufRead, Write}, time::{Duration, Instant}};

const DATA: &str = "4c93af2bda304b2c9a6282f61703552c6cb4367655396542e8ce960bdd1ac643";
// The public deck projection retains its upstream model identity. Pin the
// independently built ON-Team simulator (including song-band conditions) too.
const SIM_SOURCE:&str="0dc386e788ac2982d2c7147082f51b5ecec0b9aef9e53e5ba1a6c2a5a36cb08e";
const MODEL: &str = "b66fb115dbd7e363a1a9e73a02a41a9dc26b246a576c2efef65d7002cad9e23a";
const REVIEWED_RULES:&str=include_str!("../../reviewed-data-rules.json");
#[path="rule_extensions.rs"] mod rule_extensions;
#[path="card_scope.rs"] mod card_scope;
#[path="miss.rs"] mod miss;
#[path="worker_threads.rs"] mod worker_threads;
thread_local! { static SONG_INDEX: Cell<Option<usize>> = const { Cell::new(None) }; }
fn send(mut v: Value) {
    SONG_INDEX.with(|index| {
        if let Some(index) = index.get() { v["songIndex"] = json!(index); }
    });
    let mut out = io::stdout().lock();
    let _ = writeln!(out, "{v}").and_then(|_| out.flush());
}
fn send_in_song(index:Option<usize>,v:Value) {
    SONG_INDEX.with(|slot| {
        let previous=slot.replace(index);
        send(v);
        slot.set(previous);
    });
}
fn average(f: &Option<Fraction>) -> Option<f64> {
    f.as_ref().and_then(|f| Some(f.numerator.parse::<f64>().ok()? / f.denominator.parse::<f64>().ok()?))
}
fn rank_of(master: &ournotes_sim::master::Master, group: i64, fraction: &Fraction) -> Option<i64> {
    let numerator = fraction.numerator.parse::<i128>().ok()?;
    let denominator = fraction.denominator.parse::<i128>().ok()?.max(0);
    let score = i64::try_from(numerator.checked_div_euclid(denominator)?).ok()?;
    event::score_rank(master, group, score).ok()
}

fn add_ranks(values: &mut serde_json::Map<String, Value>, master: &ournotes_sim::master::Master,
             group: i64, mean: Option<&Fraction>, range: Option<&ScoreSummary>) {
    if let Some(rank) = mean.and_then(|score| rank_of(master, group, score)) {
        values.insert("meanRank".into(), json!(rank));
    }
    if let Some(range) = range {
        let minimum = event::score_rank(master, group, i64::from(range.minimum));
        let maximum = event::score_rank(master, group, i64::from(range.maximum));
        if let (Ok(minimum), Ok(maximum)) = (minimum, maximum) {
            values.insert("rankRange".into(), json!({"minimum":minimum, "maximum":maximum}));
        }
    }
}
fn result_limit(request: &Value) -> usize {
    match request["resultLimit"].as_u64() {
        Some(1) if request["comparisonPass"] == true => 1,
        Some(10) => 10,
        _ => 3,
    }
}
fn initial_decks(request: &Value, first: &RecommendationOutcome) -> Value {
    let mut decks = first.results.iter().map(|d|json!({"members":d.members,"snaps":d.snaps})).collect::<Vec<_>>();
    if request["comparisonPass"]==true {
        if let Some(seed)=request.get("incumbent").filter(|seed|!decks.contains(seed)) {decks.insert(0,seed.clone());}
    }
    json!(decks)
}

fn summary(out: &RecommendationOutcome) -> Value {
    let upper = out.telemetry.proof.global_upper_bound.as_ref()
        .zip(out.telemetry.environment.target.as_ref())
        .map(|(numerator,target)| json!({"numerator":numerator,"denominator":target.denominator}));
    json!({"completion":out.completion,"optimality":out.optimality,"exitReason":out.exit_reason,
        "elapsedMs":out.elapsed_ms,"visited":out.telemetry.leaves.visited,"nodes":out.telemetry.nodes,
        "objectiveUpperExact":upper,
        "proofScope":out.proof_scope,"teams":out.results.iter().map(|d| json!({
            "members":d.members,"snaps":d.snaps,"leaderId":d.members[2],"power":d.power,
            "meanScore":average(&d.expected_score),"maxScore":average(&d.objective_value),"scoreInterval":d.score_interval.as_ref().map(|v|json!({"lower":v.lower_f64(),"upper":v.upper_f64()})),"objective":average(&d.expected_payoff)})).collect::<Vec<_>>()})
}
pub fn run(args: Vec<String>) -> i32 {
    let mut cache = None;
    if args == ["--session"] {
        for line in io::stdin().lock().lines() {
            let Ok(line) = line else { return 2 };
            let status = report(session_request(&line,&mut cache));
            send(json!({"type":"sessionEnd","status":status}));
        }
        return 0;
    }
    report(file_request(&args,&mut cache))
}

fn report(result: Result<(), Box<dyn std::error::Error>>) -> i32 {
    match result {
        Ok(()) => 0,
        Err(e) => { send(json!({"type":"error","message":e.to_string()})); 2 }
    }
}
struct LoadedData {
    data: DeckData,
    card_scope: card_scope::CardScope,
    event_items: BTreeMap<i64,i64>,
    baseline: Option<String>,
    scoped: Option<ScopedRoster>,
}

struct ScopedRoster {
    digest: [u8;32],
    arena: bool,
    snapshot: Value,
    pool: Value,
    validation: Value,
}

fn load(source: &str, digest: String, baseline_path: Option<&String>) -> Result<LoadedData, Box<dyn std::error::Error>> {
    if ournotes_sim::SOURCE_SHA256!=SIM_SOURCE { return Err("计算模型未审核".into()); }
    // Compatibility checks do not decode the chart arrays into generic JSON
    // values. The typed DeckData loader owns chart validation and decoding.
    let mut fields: BTreeMap<String, &RawValue>=serde_json::from_str(source)?;
    let read = |name:&str|->Result<Value,Box<dyn std::error::Error>> {
        Ok(serde_json::from_str(fields.get(name).ok_or("缺少资料字段")?.get())?)
    };
    let provenance=read("provenance")?;
    let mut master=read("master")?;
    let baseline=if let Some(path) = baseline_path {
        let bytes=std::fs::read(path)?;
        if format!("{:x}",Sha256::digest(&bytes))!=DATA {return Err("兼容性基线摘要错误".into());}
        let baseline:BTreeMap<String,&RawValue>=serde_json::from_slice(&bytes)?;
        serde_json::from_str(baseline.get("master").ok_or("基线缺少 Master")?.get())?
    } else {
        if digest!=DATA {return Err("新版资料必须提供已审核兼容性基线".into());}
        master.clone()
    };
    let reviewed:Value=serde_json::from_str(REVIEWED_RULES)?;
    if reviewed["modelSha256"]!=MODEL {return Err("资料兼容策略不匹配".into());}
    if read("format")?!="nnnotes.deck-data/1" || provenance["region"]!="tw"
        || !matches!(provenance.get("synthetic"), None | Some(Value::Bool(false)))
        || provenance["deck"]["sourceSha256"]!=MODEL
        || provenance["exporter"]["chartFormat"]!="nnnotes.live-score/1" {
        return Err("数据区服、格式或模型不兼容".into());
    }
    let isolated=rule_extensions::validate_master(&master, &baseline, &reviewed)?;
    let card_scope=card_scope::CardScope::from_master(&master,&baseline,&reviewed,&isolated);
    for name in ["MasterMemoryMusicGroup","MasterMemoryMusic","MasterMemoryMusicBonus","MasterMemoryMemberLevel","MasterMemorySupportLevel"] {
        if !master[name]["rows"].as_array().ok_or("缺少回忆效果表")?.is_empty() {
            return Err("当前回忆效果表非空，必须提供真实回忆进度".into());
        }
    }
    let mut data=if isolated.is_empty() { DeckData::from_json(source)? } else {
        for (name,bad) in &isolated {
            let rows=master[name]["rows"].as_array_mut().unwrap();
            let mut omitted=bad.iter().copied().peekable();
            let mut index=0;
            rows.retain(|_| {
                let remove=omitted.next_if_eq(&index).is_some();
                index+=1;
                !remove
            });
        }
        let master=serde_json::value::to_raw_value(&master)?;
        fields.insert("master".into(),&master);
        let mut data=DeckData::from_json(&serde_json::to_string(&fields)?)?;
        data.sha256=Some(digest);
        data
    };
    // Trial songs use the same parameter/attribute view as Challenge, but never
    // its consumption or payoff route. Adapt only in memory after rule checks.
    if let Some(rows)=provenance["trialMusic"].as_array() {
        for row in rows {
            let id=row["id"].as_i64().filter(|n|*n>0).ok_or("试炼曲 ID 无效")?;
            let event_id=row["eventId"].as_i64().ok_or("试炼活动 ID 无效")?;
            if data.master.event(event_id).is_none_or(|e|e.event_type!=2) || row["startAt"]!=0 || row["endAt"]!=0 {return Err("试炼曲规则无效".into());}
            data.master.challenge_musics.push(ournotes_sim::master::ChallengeMusicRow {
                id:-id,event_id,live_music_id:row["liveMusicId"].as_i64().filter(|id|data.master.live_music(*id).is_some()).ok_or("试炼歌曲无效")?,
                music_type:row["musicType"].as_i64().filter(|n|matches!(n,1..=5|99)).ok_or("试炼属性无效")?,
                gekisou_mission_1:0,gekisou_mission_2:0,gekisou_mission_3:0,
            });
        }
        data.master.reindex()?;
    }
    // EventRow does not expose the badge ID. Keep it from the validated source.
    let events=&master["MasterEvent"];
    let columns=events["columns"].as_array().unwrap();
    let id=columns.iter().position(|v|v=="_id").unwrap();
    let item=columns.iter().position(|v|v=="_eventItemId").unwrap();
    let event_items=events["rows"].as_array().unwrap().iter()
        .filter_map(|row|Some((row[id].as_i64()?,row[item].as_i64()?))).collect();
    Ok(LoadedData { data, event_items, card_scope, baseline: baseline_path.cloned(), scoped: None })
}

fn file_request(args:&[String],cache:&mut Option<LoadedData>)->Result<(),Box<dyn std::error::Error>> {
    if args.len()!=3 && args.len()!=4 { return Err("usage: p2_worker DATA REPORT REQUEST [REVIEWED-BASELINE]".into()); }
    let report=std::fs::read(&args[1])?;
    let report:BTreeMap<String,&RawValue>=serde_json::from_slice(&report)?;
    let request=serde_json::from_slice(&std::fs::read(&args[2])?)?;
    work(&args[0],args.get(3),report.get("snapshot").ok_or("缺少养成快照")?.get(),request,cache)
}

fn session_request(line:&str,cache:&mut Option<LoadedData>)->Result<(),Box<dyn std::error::Error>> {
    let command:BTreeMap<String,&RawValue>=serde_json::from_str(line)?;
    let field=|key:&str|command.get(key).map(|raw|raw.get()).ok_or("缺少计算请求字段");
    let data:String=serde_json::from_str(field("data")?)?;
    let baseline:String=serde_json::from_str(field("baseline")?)?;
    let request=serde_json::from_str(field("request")?)?;
    work(&data,Some(&baseline),field("snapshot")?,request,cache)
}

fn work(path:&str,baseline:Option<&String>,raw_snapshot:&str,request:Value,cache:&mut Option<LoadedData>)->Result<(),Box<dyn std::error::Error>> {
    let start=Instant::now();
    let source=std::fs::read_to_string(path)?;
    let digest=format!("{:x}",Sha256::digest(source.as_bytes()));
    if cache.as_ref().is_none_or(|loaded| loaded.data.sha256.as_deref()!=Some(&digest)
        || loaded.baseline.as_ref()!=baseline) {
        // Keep only one dataset resident, including during a dataset switch.
        *cache=None;
        *cache=Some(load(&source,digest,baseline)?);
    }
    drop(source);
    let LoadedData {data,event_items,card_scope,scoped,..}=cache.as_mut().unwrap();
    let digest: [u8;32]=Sha256::digest(raw_snapshot.as_bytes()).into();
    let arena=request["mode"]=="arena";
    let dataset=data.sha256.as_deref().ok_or("缺少数据摘要")?;
    if scoped.as_ref().is_none_or(|roster| roster.digest!=digest || roster.arena!=arena) {
        let mut snapshot=serde_json::from_str(raw_snapshot)?;
        let pool=card_scope.apply(&mut snapshot,arena);
        let owned=OwnedSnapshot::from_json(&snapshot.to_string())?;
        let checked=owned.resolve_data(data,dataset,GoalDependencies::NormalLive);
        let missing: Vec<_>=checked.missing.iter().filter(|m| !["player.memory","player.eventIds"].contains(&m.path.as_str())).collect();
        let validation=json!({"ready":checked.errors.is_empty() && missing.is_empty(),"missing":missing,"errors":checked.errors});
        *scoped=Some(ScopedRoster {digest,arena,snapshot,pool,validation});
    }
    let roster=scoped.as_ref().unwrap();
    let s=&roster.snapshot;
    let mut boost_counts=vec![0];boost_counts.extend(data.master.live_music_boost_bonuses.iter().map(|r|r.consumed_count));
    boost_counts.sort_unstable();boost_counts.dedup();
    let boost_options:Vec<_>=boost_counts.iter().map(|&count| {
        event::boost_bonus(&data.master,count).map(|rates|json!({"count":count,"ptMultiplier":rates[4],"rewardMultiplier":rates[0]}))
    }).collect::<Result<_,_>>()?;
    // Only explicitly published consumption rows are selectable. The native <=200 fallback is not an eligibility list.
    let challenge_counts:Vec<_>=data.master.challenge_music_boost_bonuses.iter().map(|r|r.consumed_count).collect();
    if challenge_counts.iter().any(|&n|n<=0 || n>i32::MAX as i64) {return Err("挑战 PT 消耗表无效".into());}
    let challenge_options:Vec<_>=challenge_counts.iter().map(|&count| {
        event::challenge_point_bonus(&data.master,count).map(|rates|json!({"count":count,"ptMultiplier":rates[4],"rewardMultiplier":rates[0]}))
    }).collect::<Result<_,_>>()?;
    let pools=if request["operation"]=="validate" {
        let arena_scope=card_scope.apply(&mut serde_json::from_str(raw_snapshot)?,true);
        json!({"live":roster.pool,"arena":arena_scope})
    } else { json!({"selected":roster.pool}) };
    let ready=roster.validation["ready"]==true;
    send(json!({"type":"validation","ready":ready,"missing":roster.validation["missing"],"errors":roster.validation["errors"],
        "boostOptions":boost_options,"challengeOptions":challenge_options,"cardPools":pools,
        "exemptions":["回忆未知；已审核版本的五张回忆效果表全部为空","活动按所选场景声明，不作为账号存档事实"],
        "datasetId":dataset,"modelSha256":MODEL}));
    if request["operation"]=="validate" { return Ok(()); }
    if !ready { return Err("卡库有缺失或无效养成，请先更新卡库".into()); }
    let mode = &request["mode"];
    let needs_bands=data.master.skill_conditions.iter().any(|c|c.condition_type==4013);
    let source=if arena || needs_bands {Some(arena::Source::load(data,path)?)} else {None};
    if let Some(batch) = request.get("songBatch") {
        let entries = batch.as_array().filter(|b| (1..=500).contains(&b.len())).ok_or("歌曲批次无效")?;
        if entries.iter().any(|row| row["comparisonPass"]!=true || &row["mode"]!=mode
            || row.get("operation").is_some() || (mode=="arena" && row["arenaContext"]!=request["arenaContext"])) {
            return Err("歌曲批次条件不一致".into());
        }
        if mode=="arena" {
            let source=source.as_ref().unwrap();
            for (index, row) in entries.iter().enumerate() {
                song(index, || arena_song(data,source,s,row,Instant::now()));
            }
        } else {
            let data=&*data;
            worker_threads::for_each(entries.len(),worker_threads::count(),|index| {
                song(index, || {
                    let row=&entries[index];
                    // Parallel songs cannot share mutable condition context.
                    let mut scoped;
                    let input=if let Some(source)=&source {
                        let chart=data.data_chart(row["scoreId"].as_i64().ok_or("谱面编号无效")?).ok_or("缺少谱面")?;
                        scoped=DeckData{master:data.master.clone(),charts:vec![chart.clone()],
                            provenance:data.provenance.clone(),sha256:data.sha256.clone()};
                        scoped.master.song_band_ids=Some(source.song_bands(row)?);
                        &scoped
                    } else {data};
                    live(input,event_items,s,row,Instant::now(),&boost_counts,&challenge_counts,1)
                });
            });
        }
        return Ok(());
    }
    if mode=="arena" {
        return arena_song(data,source.as_ref().unwrap(),s,&request,start);
    }
    if let Some(source)=source {data.master.song_band_ids=Some(source.song_bands(&request)?);}
    live(data,event_items,s,&request,start,&boost_counts,&challenge_counts,worker_threads::count())
}

fn song(index:usize, calculate:impl FnOnce()->Result<(),Box<dyn std::error::Error>>) {
    SONG_INDEX.with(|slot| slot.set(Some(index)));
    send(json!({"type":"songBegin","index":index}));
    if let Err(error)=calculate() { send(json!({"type":"error","message":error.to_string()})); }
    send(json!({"type":"songEnd","index":index}));
    SONG_INDEX.with(|slot| slot.set(None));
}

fn arena_song(data:&mut DeckData,source:&arena::Source,s:&Value,row:&Value,start:Instant)->Result<(),Box<dyn std::error::Error>> {
    data.master.song_band_ids=Some(source.song_bands(row)?);
    // The rotation temporarily overrides only the selected song's fields.
    let original=data.master.live_musics.iter().position(|music| row["musicId"]==music.id)
        .map(|i|(i,data.master.live_musics[i].clone()));
    let result=arena::run(data,source,s,row,start);
    if let Some((i,music))=original { data.master.live_musics[i]=music; }
    result
}

fn live(data:&DeckData,event_items:&BTreeMap<i64,i64>,s:&Value,request:&Value,start:Instant,boost_counts:&[i64],challenge_counts:&[i64],threads:usize)->Result<(),Box<dyn std::error::Error>> {
    let dataset=data.sha256.as_deref().ok_or("缺少数据摘要")?;
    let p=&s["player"];
    if p["characterRanks"]["coverage"]!="complete" || p["bandItemFacts"]["coverage"]!="complete" {
        return Err("角色评级或乐器覆盖不完整".into());
    }
    let mut ranks=serde_json::Map::new();
    for v in p["characterRanks"]["values"].as_array().ok_or("角色评级无效")? { ranks.insert(v["id"].to_string(),v["value"].clone()); }
    let mut items=serde_json::Map::new();
    for v in p["bandItemFacts"]["values"].as_array().ok_or("乐器无效")? {
        if v["owned"]==true { items.insert(v["id"].to_string(),v["level"].clone()); }
        else if v["owned"]!=false || !v["level"].is_null() { return Err("未确认的乐器状态".into()); }
    }
    let music_id=request["musicId"].as_i64().ok_or("请选择歌曲")?;
    let score_id=request["scoreId"].as_i64().ok_or("请选择难度")?;
    let event_id=request["eventId"].as_i64().ok_or("请选择活动")?;
    let mode=match request.get("mode") {Some(v)=>v.as_str().ok_or("演出模式格式无效")?,None=>"free"};
    if !["free","challenge","trial"].contains(&mode) {return Err("演出模式不支持".into());}
    let trial=mode=="trial";
    let selected=data.master.event(event_id).ok_or("活动不存在")?;
    if ![1,2].contains(&selected.event_type) || (mode=="challenge" && selected.event_type!=1) || (trial && selected.event_type!=2) {return Err("活动类型暂不支持".into());}
    let scenario;
    let consumed;
    if trial {
        if request["goal"]!="score" || request["missCount"].as_u64().unwrap_or(0)>0 {return Err("试炼曲支持无 Miss 的最高分搜索".into());}
        if request.get("challengeMusicId").is_some() || request.get("challengeConsumption").is_some() {return Err("试炼不消耗挑战 PT".into());}
        let id=request["trialMusicId"].as_i64().filter(|n|*n>0).ok_or("请选择试炼曲")?;
        let row=data.master.challenge_music(-id).ok_or("试炼曲不存在")?;
        if row.event_id!=event_id || row.live_music_id!=music_id {return Err("试炼曲与活动不符".into());}
        consumed=request["boost"].as_i64().ok_or("请选择 Live Boost")?;
        if !boost_counts.contains(&consumed) {return Err("Boost 档位无效".into());}
        scenario=json!({"kind":"challenge","musicId":-id});
    } else if mode=="challenge" {
        if request.get("boost").is_some() {return Err("挑战演出不使用 Live Boost".into());}
        consumed=request["challengeConsumption"].as_i64().ok_or("请选择挑战 PT 消耗")?;
        if !challenge_counts.contains(&consumed) {return Err("挑战 PT 档位不在真实规则表中".into());}
        let id=request["challengeMusicId"].as_i64().ok_or("请选择活动指定挑战歌曲")?;
        let row=data.master.challenge_music(id).ok_or("挑战歌曲不存在")?;
        if row.event_id!=event_id || row.live_music_id!=music_id {return Err("挑战歌曲与所选活动不一致".into());}
        if selected.challenge_live_event_point_group<=0 || !data.master.challenge_live_event_points.iter().any(|r|r.group==selected.challenge_live_event_point_group) {
            return Err("活动缺少挑战 PT 奖励规则".into());
        }
        scenario=json!({"kind":"challenge","musicId":id});
    } else {
        if request.get("challengeMusicId").is_some() || request.get("challengeConsumption").is_some() {return Err("自由演出不能使用挑战消耗条件".into());}
        consumed=match request.get("boost") {Some(v)=>v.as_i64().ok_or("Boost 需要整数")?,None=>0};
        if !boost_counts.contains(&consumed) {return Err("Boost 档位不在真实规则表中".into());}
        scenario=json!({"kind":"free","musicId":music_id});
    }
    let music=data.master.live_music(music_id).ok_or("歌曲不存在")?;
    if ![music.easy_id,music.normal_id,music.hard_id,music.expert_id].contains(&score_id) {return Err("谱面与歌曲不一致".into());}
    let window=event::event_window_canonical(selected)?;
    let end=window.end_jst_ticks.ok_or("该活动缺少已审核结束时间")?;
    // Deliberate historical scenario midpoint; no claim to synchronized server time or boundary behavior.
    let ticks=window.start_jst_ticks+(end-window.start_jst_ticks)/2;
    let held=event::holding_event_ids(&data.master.events.iter().map(event::event_window_canonical).collect::<Result<Vec<_>,_>>()?,
        event::EventResultClock::Played{live_start_jst_ticks:Some(ticks),server_now_jst_ticks:ticks});
    let roster=Roster::from_json(&json!({"player":{"characterRanks":ranks,"explicitCharacterTotalRank":p["characterTotalRank"],
        "bandItems":items,"vipRank":p["vipRank"],"events":held,"memory":p["memory"],
        "ownedMemberCardIds":s["ownedFacts"]["memberIds"],"ownedSupportCardIds":s["ownedFacts"]["snapIds"]},
        "members":s["eligible"]["members"],"snaps":s["eligible"]["snaps"]}).to_string())?;
    let counters:Vec<_>=data.master.events.iter().map(|e| event::LocalEvent{event_id:e.id,..event::LocalEvent::default()}).collect();
    // Same explicit per-result projection as upstream recommendation/parse.rs; these are NOT saved account balances.
    let context=json!({"powerSnapshot":{"eventIds":held,"capturedJstTicks":ticks},
        "resultClock":{"execution":"played","savedStartJstTicks":ticks,"serverNowJstTicks":ticks},
        "eventPayoff":{"consumedCount":consumed,"localEvents":counters,"eventWindowAdapter":"canonical-master-no-offset"}});
    let perfect_rate = match request.get("perfectRate") {
        Some(value) => value.as_f64().filter(|v| (0.0..=100.0).contains(v))
            .ok_or("预计 Perfect 率须介于 0 到 100")?,
        None => 100.0,
    };
    let play = if perfect_rate == 100.0 {
        json!({"kind":"theoreticalBest"})
    } else {
        json!({"kind":"accuracy","greatFraction":(100.0-perfect_rate)/100.0,"justFraction":0.0})
    };
    let miss_count = match request.get("missCount") {
        Some(value) => value.as_u64().and_then(|v| usize::try_from(v).ok()).ok_or("预计 Miss 数须为非负整数")?,
        None => 0,
    };
    let miss_plays = if miss_count > 0 { Some(miss::plays(data,score_id,perfect_rate,miss_count)?) } else { None };
    let live=miss_plays.as_ref().map(|plays| plays[1].clone())
        .unwrap_or_else(|| json!({"kind":"live","scoreId":score_id,"gekisou":false,"play":play}));
    let pt=json!({"kind":"clientEventPoints","eventId":event_id});
    let goal=request["goal"].as_str().ok_or("请选择目标")?;
    if mode=="challenge" && goal=="power" {return Err("挑战演出请选择活动 PT 或歌曲分数目标".into());}
    let reward_key=if matches!(goal,"items"|"challengePt") {"estimatedReward"} else {"estimatedPt"};
    let route=if mode=="challenge" {event::EventResultRoute::ChallengePlayed{event_id}} else {event::EventResultRoute::NormalPlayed};
    let badges=event_items.get(&event_id).filter(|&&item| {
        if trial || item<=0 {return false;}
        let ranks=event::rank_rows_of_group(&data.master,music.live_score_rank_group);
        !ranks.is_empty() && ranks.iter().all(|rank|
            event::ranked_event_reward(&data.master,event_id,&route,rank.live_score_rank)
                .is_ok_and(|r| r.resource_type==1 && r.resource_id==item && r.resource_count>=0))
    }).map(|item|json!({"kind":"rankedEventItems","eventId":event_id,"resourceType":1,"resourceId":item}));
    let metric=match goal {
        "challengePt" if mode=="free" && selected.event_type==1 => json!({"kind":"clientChallengePoints","eventId":event_id}),
        "items"=>badges.clone().ok_or("此活动没有可确定的单局徽章奖励")?,
        "pt"=>pt.clone(),"score"=>json!({"kind":"score"}),"power"=>json!({"kind":"power"}),_=>return Err("目标不支持".into())};
    let reward=if matches!(goal,"score"|"power") {&pt} else {&metric};
    let minimum=if request["comparisonPass"]==true {200}else{3000};
    let budget=request["budgetMs"].as_u64().filter(|n| *n==0 || (minimum..=600000).contains(n)).ok_or("搜索预算超出允许范围")?;
    let unlimited=budget==0;
    let result_limit=result_limit(request);
    let pool=Pool::new(&data.master,&roster)?;
    let deck_bonus=|d:&RecommendedDeck| -> Result<i32,ournotes_sim::Error> {
        let deck=pool.deck(d.members,d.snaps,[0,1,2,3,4])?;
        let m:Vec<_>=deck.members.iter().map(|&i|bonus::event_member(&data.master,&pool.members[i])).collect();
        let s:Vec<_>=deck.snaps.iter().map(|&i|i.map(|i|bonus::event_snap(&pool.snaps[i]))).collect();
        let mr:Vec<_>=m.iter().map(Some).collect();let sr:Vec<_>=s.iter().map(|s|s.as_ref()).collect();
        let effect=if goal=="items" {event::EVENT_ITEM} else {event::EVENT_POINT};
        event::total_effect_10000_deck(&[event::event_effects(&data.master,event_id)],&mr,Some(&sr),effect)
    };
    let report_search = |out: &RecommendationOutcome| {
        let mut value=summary(out);
        // Search results already contain the selected payout. Avoid a fixed
        // replay on each progress tick; Miss scenarios still need final review.
        if goal=="items" && miss_count==0 {
            for (team,deck) in value["teams"].as_array_mut().unwrap().iter_mut().zip(&out.results) {
                team["estimatedItems"]=team["objective"].clone();
                if let Ok(bonus)=deck_bonus(deck) {
                    team["eventBonusPercent"]=json!(event::as_percentage(bonus));
                }
            }
        }
        if miss_count>0 && goal!="power" {
            value["optimality"]=json!("unproven");
            value["objectiveUpperExact"]=Value::Null;
            value["proofScope"]=json!("中间位置生成候选，再复核偏早、居中、偏晚三种断连情景");
        }
        value
    };
    let mut base=json!({"format":"ournotes-deck.search-request/1","execution":live,
        "scenario":scenario,"context":context,"metric":metric,"k":result_limit});
    if trial {base["aggregation"]=json!("maximum");}
    if goal=="power" {
        base["execution"]=json!({"kind":"power","musicId":music_id,"eventParameter":false});
        base["context"]=json!({"powerSnapshot":{"eventIds":held,"capturedJstTicks":ticks}});
    }
    let search_start=Instant::now();
    // First bounded candidate pass, then an independently reported proof attempt sharing the total search budget.
    let mut quick=base.clone();quick["k"]=json!(1);
    quick["strategy"]=json!({"kind":"candidate","powerSeeds":1,"proposals":1,"proposalSeed":20261022});
    quick["limits"]=json!({"timeLimitMs":if unlimited{2000}else{budget.min(2000)},"maxCandidates":1,"cacheEntries":128});
    if goal=="power" {
        quick["k"]=json!(result_limit);
        quick["strategy"]=json!({"kind":"branchAndBound"});
        quick["limits"]=json!({"timeLimitMs":if unlimited{None}else{Some(budget)},"cacheEntries":256});
    }
    // Refinement already has a complete incumbent for this exact song. Spend
    // the slice on branch-and-bound instead of repeating candidate generation.
    let seeded=request["comparisonPass"]==true && request["screenSongs"]!=true
        && request.get("incumbent").is_some() && miss_count==0;
    if seeded {
        quick["strategy"]=json!({"kind":"branchAndBound"});
        quick["initialDecks"]=json!([request["incumbent"]]);
        quick["limits"]=json!({"timeLimitMs":if unlimited{None}else{Some(budget)},"cacheEntries":256});
    }
    let quick:RecommendationRequest=serde_json::from_value(quick)?;
    let fixed=request["operation"]=="fixed";
    let first=if fixed {
        let members:[i64;5]=serde_json::from_value(request["members"].clone())?;
        let snaps:[Option<i64>;5]=serde_json::from_value(request["snaps"].clone())?;
        auxiliary::evaluate_fixed(data,&roster,&quick,members,snaps)?
    } else if seeded || goal=="power" {
        let mut hook=|o:&RecommendationOutcome| send(json!({"type":"progress","phase":"refine","search":report_search(o)}));
        engine::recommend_with_progress(data,&roster,&quick,engine::Progress{interval:Duration::from_millis(500),report:&mut hook})?
    } else {engine::recommend(data,&roster,&quick)?};
    send(json!({"type":"progress","phase":"quick","search":report_search(&first)}));
    let mut pool_results=first.results.clone();
    let mut last=report_search(&first);
    let remaining=if unlimited{None}else{Some(budget.saturating_sub(search_start.elapsed().as_millis() as u64))};
    if !fixed && !seeded && goal!="power" && request["screenSongs"]!=true && remaining!=Some(0)
        && (result_limit>1 || miss_count>0 || !matches!(first.optimality,Optimality::Proven)) {
        let mut refine=base.clone();
        if miss_count>0 {refine["k"]=json!(result_limit.max(3));}
        refine["strategy"]=json!({"kind":"branchAndBound"});
        refine["limits"]=json!({"timeLimitMs":remaining,"cacheEntries":256});
        if goal!="power" {refine["initialDecks"]=initial_decks(request,&first);}
        let refine:RecommendationRequest=serde_json::from_value(refine)?;
        let mut hook=|o:&RecommendationOutcome| send(json!({"type":"progress","phase":"refine","search":report_search(o)}));
        match engine::recommend_with_progress(data,&roster,&refine,engine::Progress{interval:Duration::from_millis(500),report:&mut hook}) {
            Ok(out)=>{
                last=report_search(&out);
                if out.results.is_empty() {
                    // A quick incumbent remains a candidate; never inherit a proof for a different/empty result set.
                    if !pool_results.is_empty() {last["optimality"]=json!("unproven");}
                } else {pool_results=out.results;}
            },
            Err(e)=>{send(json!({"type":"notice","message":format!("精化阶段暂不支持，保留快速候选：{e}")}));}
        }
    }
    send(json!({"type":"progress","phase":"evaluating","search":last}));
    let mut teams=Vec::new();
    let miss_evaluations: Option<Vec<RecommendationRequest>> = miss_plays.as_ref().map(|plays| plays.iter()
        .map(|execution| serde_json::from_value(json!({"format":"ournotes-deck.search-request/1",
            "execution":execution,"scenario":scenario,"context":context,"metric":reward,"k":1,
            "limits":{"timeLimitMs":4000,"maxCandidates":1,"cacheEntries":128}})))
        .collect::<Result<_,_>>()).transpose()?;
    let candidates=pool_results.len().min(if miss_count>0 {result_limit.max(3)} else {result_limit});
    let evaluation: RecommendationRequest = serde_json::from_value(json!({"format":"ournotes-deck.search-request/1","strategy":{"kind":"exhaustive"},
        "execution":live,"scenario":scenario,"context":context,"metric":reward,"k":1,
        "limits":{"timeLimitMs":4000,"maxCandidates":1,"cacheEntries":128}}))?;
    // Only evaluate missing payouts for the selected decks. The search metric,
    // its exact objective and the optimality certificate remain unchanged.
    let mut additional=Vec::new();
    if !trial && reward_key!="estimatedPt" {
        additional.push(("estimatedPt",serde_json::from_value::<Metric>(pt.clone())?));
    }
    if goal!="items" {
        if let Some(items)=badges {
            additional.push(("estimatedItems",serde_json::from_value::<Metric>(items)?));
        }
    }
    let rank_group=music.live_score_rank_group;
    let reusable_reward = |d:&RecommendedDeck| matches!(goal,"pt"|"challengePt"|"items") && d.expected_score.is_some() && d.expected_payoff.is_some() && d.score_summary.is_some();
    let needs_replay=|d:&RecommendedDeck| trial || (miss_count==0 && !reusable_reward(d));
    let evaluate = |d:&RecommendedDeck, built:Option<&ournotes_search::handler::BuiltProblem<'_>>| -> Result<Value,Box<dyn std::error::Error>> {
        let mut values=if let Some(evaluations)=&miss_evaluations {
            miss::review(data,&roster,d,evaluations,music.live_score_rank_group,reward_key)?
        } else {serde_json::Map::new()};
        if trial {
            values.insert("maxScore".into(),json!(average(&d.objective_value)));
            values.insert("maxScoreExact".into(),json!(d.objective_value));
            values.insert("bestOrder".into(),json!(d.best_order));
            if let Some(rank)=d.objective_value.as_ref().and_then(|score|rank_of(&data.master,rank_group,score)) {
                values.insert("maxRank".into(),json!(rank));
            }
            // Maximum search can prune performance orders. Evaluate only the
            // selected deck to obtain its full distribution and mean.
            let expected=auxiliary::evaluate_built(built.unwrap(),d.members,d.snaps)?;
            if matches!(expected.completion, Completion::Complete) {
                if let Some(row)=expected.results.first() {
                    values.insert("meanScore".into(),json!(average(&row.expected_score)));
                    add_ranks(&mut values,&data.master,rank_group,row.expected_score.as_ref(),row.score_summary.as_ref());
                }
            }
        } else if miss_count==0 {
            // Reuse the exact reward and score from the same evaluation.
            let evaluated;
            let row=if reusable_reward(d) {
                d
            } else {
            evaluated=auxiliary::evaluate_built(built.unwrap(),d.members,d.snaps)?;
            if !matches!(evaluated.completion,Completion::Complete) { return Err("固定队伍对比未完成，请缩短谱面或增大外层限制".into()); }
            evaluated.results.first().ok_or("固定队伍缺少结果")?
            };
            values.insert("meanScore".into(),json!(average(&row.expected_score)));
            values.insert("meanScoreExact".into(),json!(row.expected_score));
            values.insert("scoreRange".into(),json!(row.score_summary));
            values.insert(reward_key.into(),json!(average(&row.expected_payoff)));
            values.insert(format!("{reward_key}Exact"),json!(row.expected_payoff));
            add_ranks(&mut values,&data.master,rank_group,row.expected_score.as_ref(),row.score_summary.as_ref());
        }
        if goal=="items" {
            values.insert("estimatedItems".into(),values["estimatedReward"].clone());
            if let Some(cases)=values.get_mut("missCases").and_then(Value::as_array_mut) {
                for case in cases {case["estimatedItems"]=case["estimatedReward"].clone();}
            }
        }
        for (key,metric) in &additional {
            let mut minimum:Option<f64>=None;
            let requests=miss_evaluations.as_deref().unwrap_or_else(||std::slice::from_ref(&evaluation));
            for (index,request) in requests.iter().enumerate() {
                let mut check=request.clone();
                check.metric=metric.clone();
                let out=auxiliary::evaluate_fixed(data,&roster,&check,d.members,d.snaps)?;
                if !matches!(out.completion,Completion::Complete) {return Err("固定队伍收益复核未完成".into());}
                let amount=out.results.first().and_then(|r|average(&r.expected_payoff)).ok_or("固定队伍缺少收益")?;
                if let Some(cases)=values.get_mut("missCases") {cases[index][*key]=json!(amount);}
                minimum=Some(minimum.map_or(amount,|prev|prev.min(amount)));
            }
            values.insert((*key).into(),json!(minimum));
        }
        let b=deck_bonus(d)?;
        values.insert("eventBonusPercent".into(),json!(event::as_percentage(b)));
        values.insert("members".into(),json!(d.members));values.insert("snaps".into(),json!(d.snaps));
        values.insert("leaderId".into(),json!(d.members[2]));values.insert("power".into(),json!(d.power));
        Ok(Value::Object(values))
    };
    if threads>1 && candidates>1 {
        let results:Vec<_>=(0..candidates).map(|_| std::sync::OnceLock::new()).collect();
        worker_threads::for_each(candidates,threads,|index| {
            let deck=&pool_results[index];
            let value=needs_replay(deck).then(|| ournotes_search::handler::build_card_pool(data,&roster,&evaluation))
                .transpose().map_err(|err|err.to_string())
                .and_then(|built| evaluate(deck,built.as_ref()).map_err(|err|err.to_string()));
            let _=results[index].set(value);
        });
        for result in results { teams.push(result.into_inner().unwrap()?); }
        send(json!({"type":"progress","phase":"comparison","done":candidates,"total":candidates,"search":last,"teams":teams}));
    } else {
        let built=pool_results[..candidates].iter().any(needs_replay)
            .then(|| ournotes_search::handler::build_card_pool(data,&roster,&evaluation)).transpose()?;
        for (i,d) in pool_results.iter().take(candidates).enumerate() {
            teams.push(evaluate(d,built.as_ref())?);
            send(json!({"type":"progress","phase":"comparison","done":i+1,"total":candidates,"search":last,"teams":teams}));
        }
    }
    if miss_count>0 && goal!="power" {
        let metric=if goal=="score" {"meanScore"} else {reward_key};
        teams.sort_by(|a,b| b[metric].as_f64().unwrap_or(0.0).total_cmp(&a[metric].as_f64().unwrap_or(0.0)));
    }
    teams.truncate(result_limit);
    send(json!({"type":"result","search":last,"teams":teams,"elapsedMs":start.elapsed().as_secs_f64()*1000.0,
        "datasetId":dataset,"modelSha256":MODEL,"scene":{"mode":mode,"musicId":music_id,"scoreId":score_id,"eventId":event_id,
        "boost":if mode!="challenge" {Some(consumed)} else {None},"challengeConsumption":if mode=="challenge" {Some(consumed)} else {None},
        "trialMusicId":request.get("trialMusicId"),"aggregation":if trial {"maximum"}else{"expected"},
        "challengeMusicId":request.get("challengeMusicId"),"play":live["play"]["kind"],"perfectRate":perfect_rate,"missCount":miss_count,
        "clockPolicy":"selected-event-midpoint-canonical-no-offset","resultJstTicks":ticks},
        "scope":"已导入卡池及实际养成；回忆空表豁免仅限审核版本；PT 为客户端单局模型预估，未经游戏实测"}));
    Ok(())
}
#[path="arena.rs"]
mod arena;

#[cfg(test)]
mod rating_tests {
    use super::*;

    #[test]
    fn exact_mean_does_not_round_across_master_threshold() {
        let mut master=ournotes_sim::master::Master::default();
        master.live_score_ranks=serde_json::from_value(json!([
            {"_id":1,"_group":9,"_liveScoreRank":2,"_requiredScore":0,"_battleLiveRequiredScore":0},
            {"_id":2,"_group":9,"_liveScoreRank":3,"_requiredScore":1000,"_battleLiveRequiredScore":1500}
        ])).unwrap();
        let fraction=|numerator: &str|Fraction{numerator:numerator.into(),denominator:"120".into()};
        assert_eq!(rank_of(&master,9,&fraction("119999")),Some(2));
        assert_eq!(rank_of(&master,9,&fraction("120000")),Some(3));
        assert_eq!(rank_of(&master,90,&fraction("120000")),None);
        let range=ScoreSummary{minimum:900,maximum:1100,p10:900,p50:1000,p90:1100,
            target_score:None,probability_at_least:None,expected_shortfall:None};
        let mut values=serde_json::Map::new();
        add_ranks(&mut values,&master,9,Some(&fraction("120000")),Some(&range));
        assert_eq!(values["meanRank"],3);
        assert_eq!(values["rankRange"],json!({"minimum":2,"maximum":3}));
    }
}
