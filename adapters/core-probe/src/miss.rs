//! Arrange user-declared judgements on a chart. Scoring and rewards stay in the engine.
use ournotes_search::{auxiliary, types::RecommendationRequest};
use ournotes_sim::{cards::Roster, data::DeckData, event, live::model::JudgementStream};
use serde_json::{json, Map, Value};

pub fn plays(
    data: &DeckData, score_id: i64, perfect_rate: f64, misses: usize,
) -> Result<[Value; 3], Box<dyn std::error::Error>> {
    let chart = data.chart(score_id)?;
    let base = JudgementStream::theoretical_best(&chart);
    let notes = base.judged.len();
    if misses > notes {
        return Err(format!("预计 Miss 数不能超过本谱面的 {notes} 个判定音符").into());
    }
    // Misses count toward the non-Perfect share. At 100% with Misses, every
    // other note is Perfect. Round the total non-Perfect share like the engine.
    let nonperfect = ((100.0 - perfect_rate) * notes as f64 / 100.0).round() as usize;
    let greats = nonperfect.saturating_sub(misses);
    let [early, middle, late] = [1, 2, 3].map(|phase| {
        let mut stream = base.clone();
        assign(&mut stream, misses, greats, phase);
        json!({"kind":"live","scoreId":score_id,"gekisou":false,
            "play":{"kind":"stream","stream":stream}})
    });
    Ok([early, middle, late])
}

fn assign(stream: &mut JudgementStream, misses: usize, greats: usize, phase: usize) {
    let notes = stream.judged.len();
    let mut miss_indices = (0..misses).map(|i| ((4 * i + phase) * notes) / (4 * misses)).peekable();
    let remaining = notes - misses;
    let mut spread = 0;
    for (index, row) in stream.judged.iter_mut().enumerate() {
        if miss_indices.peek() == Some(&index) {
            row[2] = 1; // Engine's explicit-stream Miss judgement.
            miss_indices.next();
        } else {
            spread += greats;
            if spread >= remaining {
                row[2] = 4; // Engine's explicit-stream Great judgement.
                spread -= remaining;
            }
        }
    }
}

pub fn review(
    data: &DeckData, roster: &Roster, candidate: &ournotes_search::types::RecommendedDeck,
    evaluations: &[RecommendationRequest], rank_group: i64, reward_key: &str,
) -> Result<Map<String, Value>, Box<dyn std::error::Error>> {
    let mut cases = Vec::with_capacity(evaluations.len());
    for (name, request) in ["偏早", "居中", "偏晚"].into_iter().zip(evaluations) {
        let evaluated = auxiliary::evaluate_fixed(data, roster, request, candidate.members, candidate.snaps)?;
        if format!("{:?}", evaluated.completion) != "Complete" {
            return Err("断连情景复核未完成，请缩短谱面或减少候选队伍".into());
        }
        let row = evaluated.results.first().ok_or("断连情景缺少结果")?;
        let score = super::average(&row.expected_score).ok_or("断连情景缺少分数")?;
        let pt = super::average(&row.expected_payoff).ok_or("断连情景缺少奖励")?;
        let range = row.score_summary.as_ref().ok_or("断连情景缺少分数范围")?;
        let min_rank = event::score_rank(&data.master, rank_group, i64::from(range.minimum))?;
        let max_rank = event::score_rank(&data.master, rank_group, i64::from(range.maximum))?;
        cases.push((score, pt, row.expected_score.clone(), row.expected_payoff.clone(),
            json!({"name":name,"meanScore":score,(reward_key):pt,"minRank":min_rank,"maxRank":max_rank})));
    }
    let score = cases.iter().min_by(|a,b| a.0.total_cmp(&b.0)).ok_or("缺少断连情景")?;
    let pt = cases.iter().min_by(|a,b| a.1.total_cmp(&b.1)).ok_or("缺少断连情景")?;
    let mut result = Map::new();
    result.insert("meanScore".into(),json!(score.0));
    result.insert("meanScoreExact".into(),json!(score.2));
    if let Some(rank) = score.2.as_ref().and_then(|mean| super::rank_of(&data.master, rank_group, mean)) {
        result.insert("meanRank".into(),json!(rank));
    }
    result.insert(reward_key.into(),json!(pt.1));
    result.insert(format!("{reward_key}Exact"),json!(pt.3));
    result.insert("missCases".into(),json!(cases.into_iter().map(|case|case.4).collect::<Vec<_>>()));
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_counts_include_misses_and_distinct_positions() {
        let base = JudgementStream { frames: vec![], judged: vec![[0, 0, 5, 0];1086],
            base_seed: 0, assist: false, delta_times: None };
        let mut indices = Vec::new();
        for phase in 1..=3 {
            let mut stream = base.clone();
            assign(&mut stream, 1, 14, phase);
            let count = |grade| stream.judged.iter().filter(|row|row[2]==grade).count();
            assert_eq!((count(5), count(4), count(1)), (1071, 14, 1));
            indices.push(stream.judged.iter().position(|row|row[2]==1).unwrap());
        }
        assert_eq!(indices, [271, 543, 814]);
        let mut stream = base;
        assign(&mut stream, 1086, 0, 1);
        assert!(stream.judged.iter().all(|row|row[2]==1));
    }
}
