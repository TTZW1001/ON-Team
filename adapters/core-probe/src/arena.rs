//! Arena is an explicit contextual song view, never a fabricated MasterArenaMusic row.
//! Published input semantics: Haneoka 3fb11f4d, team-builder/arena.ts.
//! Network confirmations mirror upstream recommendation/parse.rs; no scoring arithmetic here.
use super::*;
use std::path::Path;
#[path="arena_compare.rs"] mod compare;

pub struct Source { meta: Value, sha: String }

impl Source {
    pub fn song_bands(&self, request:&Value) -> Result<Vec<i64>, Box<dyn std::error::Error>> {
        let id=request["musicId"].as_i64().ok_or("歌曲编号无效")?;
        let song=&self.meta["songs"][id.to_string()];
        let primary=song["bandId"].as_i64().ok_or("缺少歌曲乐队资料")?;
        if song["musicId"]!=id {return Err("歌曲乐队资料不匹配".into());}
        if primary==0 && song["bandIds"].is_null() {return Ok(vec![]);}
        let ids:Vec<i64>=serde_json::from_value(song["bandIds"].clone())?;
        if !ids.contains(&primary) || ids.iter().any(|&v|v<=0) {return Err("歌曲乐队资料无效".into());}
        Ok(ids)
    }

    pub fn load(data:&DeckData,path:&str)->Result<Self,Box<dyn std::error::Error>> {
        let parent=Path::new(path).parent().ok_or("舞台资料位置无效")?;
        let bytes=std::fs::read(parent.join("metadata.json"))?;
        let manifest:Value=serde_json::from_slice(&std::fs::read(parent.join("bundle.json"))?)?;
        let sha=format!("{:x}",Sha256::digest(&bytes));
        if manifest["dataSha256"].as_str()!=data.sha256.as_deref() || manifest["metadataSha256"]!=sha {
            return Err("舞台资料摘要与计算资料不匹配".into());
        }
        Ok(Self {meta:serde_json::from_slice(&bytes)?,sha})
    }
}

pub fn run(data:&mut DeckData,source:&Source,s:&Value,request:&Value,start:Instant)->Result<(),Box<dyn std::error::Error>> {
    if request["goal"]!="score" {return Err("舞台估分目标暂不支持".into());}
    if ["boost","challengeMusicId","challengeConsumption","eventId"].iter().any(|k|request.get(k).is_some()) {return Err("舞台估分不能使用自由或挑战活动条件".into());}
    let meta=&source.meta;
    let ctx=&request["arenaContext"];
    let arena=&meta["arena"]["intl"];
    if ctx["policy"]!="arena-single-song-conditional-rank/1" || ctx["identity"]!=meta["identity"] || arena["identity"]!=meta["identity"] || arena["timeZone"]!="Asia/Tokyo"
        || ctx["metadataSha256"]!=source.sha {return Err("舞台来源或规则版本不匹配".into());}
    let league=request["arenaLeagueId"].as_i64().ok_or("请选择舞台乐队")?;
    let regulation=request["arenaRegulationId"].as_i64().ok_or("请选择舞台轮换")?;
    let band=arena["leagues"].as_array().ok_or("缺少舞台乐队资料")?.iter().find(|r|r["id"]==league).ok_or("舞台乐队不存在")?;
    let rule=arena["regulations"].as_array().ok_or("缺少舞台轮换资料")?.iter().find(|r|r["id"]==regulation && r["leagueId"]==league).ok_or("舞台轮换不存在")?;
    let season=arena["seasons"].as_array().ok_or("缺少舞台赛季资料")?.iter().find(|r|r["id"]==ctx["seasonId"]).ok_or("舞台赛季不存在")?;
    let now=ctx["checkedAtMs"].as_i64().ok_or("缺少公开来源校时")?;
    let band_id=band["bandId"].as_i64().ok_or("舞台乐队无效")?;
    if &ctx["rule"]!=rule || ctx["bandId"]!=band_id || ctx["seasonStartMs"]!=season["startAt"] || ctx["seasonEndMs"]!=season["endAt"]
        || [rule,season].iter().any(|r| r["startAt"].as_i64().is_none_or(|t|now<t) || r["endAt"].as_i64().is_none_or(|t|now>=t))
        || band["startAt"].as_i64().is_none_or(|t|now<t) {return Err("舞台规则已过期或尚未生效，请重新选择".into());}
    let music_id=request["musicId"].as_i64().ok_or("请选择歌曲")?;
    let score_id=request["scoreId"].as_i64().ok_or("请选择难度")?;
    let song=&meta["songs"][music_id.to_string()];
    let published=|r:&Value| r["publishedAt"].get(0).and_then(Value::as_i64).is_some_and(|t|t<=now);
    if !song["bandIds"].as_array().is_some_and(|v|v.iter().any(|v|v==band_id)) || !published(song)
        || !song["difficulty"].as_array().is_some_and(|v|v.iter().any(|d|d["scoreId"]==score_id && published(d))) {return Err("歌曲或难度不属于该乐队已开放曲目".into());}
    let rank=request["arenaRank"].as_i64().filter(|n|(1..=5).contains(n)).ok_or("请选择激奏段名次假设")?;
    let auto=match request.get("arenaAutoCompare") {None=>false,Some(v)=>v.as_bool().ok_or("自动比较选项无效")?};
    let automatic_unlimited=match request.get("arenaUnlimited") {None=>false,Some(v)=>v.as_bool().ok_or("不限时选项无效")?};
    if automatic_unlimited && !auto {return Err("不限时仅支持自动综合比较或逐曲比较".into());}
    let unlimited=automatic_unlimited || (!auto && request["comparisonPass"]==true && request["budgetMs"]==0);
    if !data.master.gekisou_ranking_score_bonuses.iter().any(|r|r.rank==rank) {return Err("激奏段名次不在同版资料中".into());}
    let attribute=rule["musicType"].as_i64().filter(|n|matches!(*n,0..=5|99)).ok_or("舞台属性暂不支持")?;
    let missions:Vec<i64>=rule["missions"].as_array().ok_or("缺少激奏任务")?.iter().map(|v|v.as_i64().filter(|n|(0..=3).contains(n)).ok_or("激奏任务暂不支持")).collect::<Result<_,_>>()?;
    if missions.len()!=3 {return Err("激奏任务必须完整".into());}
    // Only these contextual fields change, only in this worker's memory. The source file is immutable.
    let row=data.master.live_musics.iter_mut().find(|r|r.id==music_id).ok_or("歌曲不存在")?;
    if ![row.easy_id,row.normal_id,row.hard_id,row.expert_id].contains(&score_id) {return Err("谱面与歌曲不一致".into());}
    let original=json!({"musicType":row.music_type,"missions":[row.gekisou_mission_1,row.gekisou_mission_2,row.gekisou_mission_3]});
    if attribute!=0 {row.music_type=attribute;}
    for (target,value) in [&mut row.gekisou_mission_1,&mut row.gekisou_mission_2,&mut row.gekisou_mission_3].into_iter().zip(&missions) {if *value!=0 {*target=*value;}}
    let effective=json!({"musicType":row.music_type,"missions":[row.gekisou_mission_1,row.gekisou_mission_2,row.gekisou_mission_3]});
    let resolved=ournotes_sim::scenario::Scenario::Battle(music_id).resolve(&data.master)?;
    let factors=ournotes_sim::live::full::gekisou_rank_factors(&data.master,&resolved.gekisou_missions)?;
    let chart=data.data_chart(score_id).ok_or("缺少谱面")?;
    if chart.fevers.is_empty() || chart.fevers.len()>3 {return Err("舞台激奏段数据不完整，暂不能估分".into());}
    let confirmations:Vec<_>=(0..chart.fevers.len()).map(|range|ournotes_sim::replay::RankConfirmation{frame:0,range,rank:rank as i32,percent:factors[range][rank as usize-1]}).collect();
    let ranges=chart.fevers.len();
    let explicit_ranks=if let Some(v)=request.get("arenaRanks") {
        if auto || request["operation"]!="fixed" {return Err("逐段名次仅用于固定队伍核对".into());}
        let values:Vec<i64>=serde_json::from_value(v.clone())?;
        if values.len()!=ranges || values.iter().any(|n|!data.master.gekisou_ranking_score_bonuses.iter().any(|r|r.rank==*n)) {return Err("逐段名次无效".into());}Some(values)
    }else{None};
    let p=&s["player"];
    if p["characterRanks"]["coverage"]!="complete" || p["bandItemFacts"]["coverage"]!="complete" {return Err("请补齐角色评级和乐器状态".into());}
    let mut ranks=serde_json::Map::new();for v in p["characterRanks"]["values"].as_array().ok_or("缺少评级")? {ranks.insert(v["id"].to_string(),v["value"].clone());}
    let mut items=serde_json::Map::new();for v in p["bandItemFacts"]["values"].as_array().ok_or("缺少乐器")? {if v["owned"]==true {items.insert(v["id"].to_string(),v["level"].clone());}else if v["owned"]!=false || !v["level"].is_null(){return Err("乐器拥有状态未确认".into());}}
    let member_band=|id:i64|data.master.member_card(id).and_then(|r|data.master.character(r.character_id)).map(|r|r.band_id);
    let mut allowed:Vec<Value>=s["eligible"]["members"].as_array().ok_or("缺少成员")?.iter().filter(|r|r["id"].as_i64().and_then(member_band)==Some(band_id)).cloned().collect();
    let preference=match request.get("arenaSkillPreference") {None=>0,Some(v)=>v.as_i64().filter(|n|(0..=3).contains(n)).ok_or("成员技能偏好无效")?};
    if preference!=0 {
        let preferred=|r:&Value|r["id"].as_i64().and_then(|id|data.master.member_card(id)).and_then(|m|data.master.gekisou_skills.iter().find(|skill|skill.id==m.gekisou_skill_id)).is_some_and(|skill|skill.gekisou_mission_type==preference);
        let preferred_characters:std::collections::HashSet<_>=allowed.iter().filter(|r|preferred(r)).filter_map(|r|data.master.member_card(r["id"].as_i64()?)).map(|r|r.character_id).collect();
        allowed.retain(|r|preferred(r) || r["id"].as_i64().and_then(|id|data.master.member_card(id)).is_some_and(|m|!preferred_characters.contains(&m.character_id)));
        send(json!({"type":"notice","message":"已启用成员技能偏好：同角色有对应技能卡时仅比较这些卡，没有时保留该角色其他卡。此限定可能降低总分，不代表完整卡库最优。"}));
    }
    let characters:std::collections::HashSet<_>=allowed.iter().filter_map(|r|data.master.member_card(r["id"].as_i64()?)).map(|r|r.character_id).collect();
    if characters.len()<5 {return Err("该乐队尚不足五位已拥有且养成完整的角色，请更新卡库或选择其他乐队".into());}
    let mut scoped=s.clone();scoped["eligible"]["members"]=json!(allowed);
    let owned=OwnedSnapshot::from_json(&scoped.to_string())?;
    let checked=owned.resolve_data(data,data.sha256.as_deref().ok_or("缺少数据摘要")?,GoalDependencies::GekisouLive);
    if !checked.errors.is_empty() || checked.missing.iter().any(|m|!["player.memory","player.eventIds"].contains(&m.path.as_str())) {return Err("所选乐队的激奏技能或养成有缺项，请在我的卡库中补齐后配队".into());}
    // Stage estimation does not opt into activity bonuses/rewards. This is a declared scenario,
    // not an assertion that the account has no events. Ordinary account bonuses use the core.
    let held:Vec<i64>=vec![];
    let roster=Roster::from_json(&json!({"player":{"characterRanks":ranks,"explicitCharacterTotalRank":p["characterTotalRank"],"bandItems":items,"vipRank":p["vipRank"],"events":held,"memory":p["memory"],
        "ownedMemberCardIds":s["ownedFacts"]["memberIds"],"ownedSupportCardIds":s["ownedFacts"]["snapIds"]},"members":allowed,"snaps":s["eligible"]["snaps"]}).to_string())?;
    let minimum=if request["comparisonPass"]==true {200}else{3000};
    let budget=request["budgetMs"].as_u64().filter(|n|unlimited&&*n==0 || (minimum..=if auto{600000}else{30000}).contains(n)).ok_or("计算时间超出当前模式范围")?;
    let limit=result_limit(request);
    let mut base=json!({"format":"ournotes-deck.search-request/1","execution":{"kind":"live","scoreId":score_id,"gekisou":true,"play":{"kind":"theoreticalBest"}},
        "scenario":{"kind":"battle","musicId":music_id},"context":{"powerSnapshot":{"eventIds":held}},"metric":{"kind":"score"},"networkConfirmations":confirmations,"k":limit});
    if let Some(ranks)=explicit_ranks {base["networkConfirmations"]=compare::confirmations(&ranks,&factors);}
    if auto {
        if request["operation"]=="fixed" {return Err("自动比较不接受固定队伍覆盖".into());}
        let ranks:std::collections::BTreeSet<_>=data.master.gekisou_ranking_score_bonuses.iter().map(|r|r.rank).collect();
        return compare::run(data,&roster,&base,&ranks.into_iter().collect::<Vec<_>>(),ranges,&factors,budget,unlimited,start,
            json!({"mode":"arena","musicId":music_id,"scoreId":score_id,"arenaLeagueId":league,"arenaRegulationId":regulation,
                "arenaContext":ctx,"effectiveSongRules":effective,"skillPreference":preference,"arenaAutoCompare":true}));
    }
    let mut quick=base.clone();quick["k"]=json!(1);quick["strategy"]=json!({"kind":"candidate","powerSeeds":1,"proposals":1,"proposalSeed":20261028});
    quick["limits"]=json!({"timeLimitMs":if unlimited{2000}else{budget.min(2000)},"maxCandidates":1,"cacheEntries":128});
    let spec:RecommendationRequest=serde_json::from_value(quick)?;let search_start=Instant::now();
    let fixed=request["operation"]=="fixed";
    let first=if fixed {auxiliary::evaluate_fixed(data,&roster,&spec,serde_json::from_value(request["members"].clone())?,serde_json::from_value(request["snaps"].clone())?)?}else{engine::recommend(data,&roster,&spec)?};
    let mut candidates=first.results.clone();let mut last=summary(&first);
    send(json!({"type":"progress","phase":"quick","search":last}));
    let remaining=if unlimited{None}else{Some(budget.saturating_sub(search_start.elapsed().as_millis() as u64))};
    if !fixed && request["screenSongs"]!=true && remaining!=Some(0)
        && (limit>1 || !matches!(first.optimality,Optimality::Proven)) {
        let mut refine=base.clone();refine["strategy"]=json!({"kind":"branchAndBound"});refine["limits"]=json!({"timeLimitMs":remaining,"cacheEntries":128});
        refine["initialDecks"]=initial_decks(request,&first);
        let spec:RecommendationRequest=serde_json::from_value(refine)?;
        let mut hook=|o:&RecommendationOutcome|send(json!({"type":"progress","phase":"refine","search":summary(o)}));
        match engine::recommend_with_progress(data,&roster,&spec,engine::Progress{interval:Duration::from_millis(500),report:&mut hook}) {
            Ok(out)=>{last=summary(&out);if !out.results.is_empty(){candidates=out.results;}else if !candidates.is_empty(){last["optimality"]=json!("unproven");}},
            Err(e)=>send(json!({"type":"notice","message":format!("暂不能继续证明，保留条件估分候选：{e}")}))
        }
    }
    let teams:Vec<_>=candidates.iter().take(limit).map(compare::team).collect();
    send(json!({"type":"result","search":last,"teams":teams,"elapsedMs":start.elapsed().as_secs_f64()*1000.,"datasetId":data.sha256,"modelSha256":MODEL,
        "scene":{"mode":"arena","musicId":music_id,"scoreId":score_id,"arenaLeagueId":league,"arenaRegulationId":regulation,"arenaRank":rank,"arenaContext":ctx,
            "originalSongRules":original,"effectiveSongRules":effective,"skillPreference":preference,"play":"theoreticalBest","rankPolicy":"conditional-network-confirmed-on-completion","poolPolicy":"selected-song-only"},
        "scope":"激奏舞台实验估分：指定歌曲、当前轮换、所选名次假设；全 Perfect / 可判定 Just 全 Just，120 种技能顺序等权；不预测胜率、段位积分或整个抽歌池最优，未经游戏实测"}));
    Ok(())
}
