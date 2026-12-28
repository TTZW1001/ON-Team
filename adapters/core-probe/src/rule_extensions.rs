//! Checks the same rule policy for the native worker's file inputs.
use super::*;
use std::collections::{HashMap, HashSet};

// Reconstruct the retired block only while checking historical approvals.
// The simulator always receives the downloaded rows in their original order.
fn leader_reference(table: &Value, original: &Value, cards: &Value, bounds: &Value) -> Option<Value> {
    let range = bounds[0].as_i64()?..=bounds[1].as_i64()?;
    let retired = |r: &&Value| r[0].as_i64().is_some_and(|id| range.contains(&id));
    let rows = table["rows"].as_array()?;
    if rows.iter().any(|r| retired(&r)) {
        return Some(table.clone());
    }
    let block: Vec<_> = original["rows"].as_array()?.iter().filter(retired).collect();
    let owners: HashSet<_> = block.iter().map(|r| &r[1]).collect();
    let key = cards["columns"].as_array()?.iter().position(|c| c == "_leaderSkillID")?;
    if rows.iter().any(|r| owners.contains(&r[1])) || cards["rows"].as_array()?.iter().any(|r| owners.contains(&r[key]))
    {
        return None;
    }
    let mut reference = table.clone();
    reference["rows"].as_array_mut()?.extend(block.into_iter().cloned());
    Some(reference)
}

fn skill_shapes(name: &str, master: &Value, templates: &Value) -> Option<Vec<Value>> {
    let mut shapes = Vec::new();
    if name == "MasterSkillCondition" {
        for target in 3..=7 {
            shapes.push(json!([3001, [], false, [target]]));
            // Data only. No supported effect shape uses a 4013 group.
            for positive in [true, false] {
                shapes.push(json!([4013, [], positive, [target]]));
            }
        }
    } else if name == "MasterSkillCumulativeCondition" {
        for target in 3..=7 {
            shapes.push(json!([3001, [1], [target], 4]));
        }
    } else if name.ends_with("SkillEffect") {
        let conditions: HashMap<_, _> =
            master["MasterSkillCondition"]["rows"].as_array()?.iter().map(|r| (&r[0], r)).collect();
        let mut groups = HashMap::<_, Vec<_>>::new();
        for row in master["MasterSkillConditionSet"]["rows"].as_array()? {
            groups.entry(&row[1]).or_default().push(&row[2]);
        }
        for (group, sets) in groups {
            if sets.len() != 1 || sets[0].as_array()?.len() != 1 {
                continue;
            }
            let c = conditions.get(&sets[0][0])?;
            let kind = c[1].as_i64()?;
            let positive = c[3].as_bool()?;
            let ids = c[4].as_array()?;
            if !c[2].as_array()?.is_empty() {
                continue;
            }
            let band = ids.len() == 1 && matches!(ids[0].as_i64(), Some(3..=7));
            if band && matches!(kind, 3001 | 5000) {
                let key = if kind == 5000 && !positive { -kind } else { kind };
                if let Some(patterns) = templates[name][key.to_string()].as_array() {
                    for pattern in patterns {
                        shapes.push(Value::Array(
                            pattern
                                .as_array()?
                                .iter()
                                .map(|v| if v.is_null() { group.clone() } else { v.clone() })
                                .collect(),
                        ));
                    }
                }
            }
            if name == "MasterLeaderSkillEffect" && kind == 3000 && positive {
                for r in master["MasterSkillCumulativeCondition"]["rows"].as_array()? {
                    if r[2] != json!([1]) || r[3] != c[4] {
                        continue;
                    }
                    if (band && r[1] == 3001 && r[4] == 4)
                        || (r[1] == 3000
                            && r[4] == 2
                            && ids.len() == 4
                            && ids.iter().all(|v| matches!(v.as_i64(), Some(8..=12))))
                    {
                        for level in 1..=5 {
                            for effect in 1500..=1503 {
                                shapes.push(json!([level, group, [], effect, r[0]]));
                            }
                        }
                    }
                }
            }
        }
    }
    Some(shapes)
}

fn incompatible_rows(
    table: &Value,
    original: &Value,
    approved: &Value,
    ranges: &Value,
    fields: &Value,
    owner: Option<&str>,
    extra_shapes: Vec<Value>,
) -> Option<Vec<usize>> {
    let has_approvals = approved.is_array();
    let approved = |hash: String| approved.as_array().is_some_and(|values| values.iter().any(|v| v == &hash));
    let Some(fields) = fields.as_object() else {
        return approved(format!("{:x}", Sha256::digest(serde_json::to_vec(table).unwrap()))).then(Vec::new);
    };
    let rows = table["rows"].as_array().unwrap();
    let old = original["rows"].as_array().unwrap();
    if table["columns"] != original["columns"] {
        return None;
    }
    let by_id: HashMap<_, _> = rows.iter().map(|r| (&r[0], r)).collect();
    let reviewed = |value: &Value| approved(format!("{:x}", Sha256::digest(serde_json::to_vec(value).unwrap())));
    if has_approvals && reviewed(table) {
        return Some(vec![]);
    }
    // Ranges only reconstruct a historical table. Its existing approval must
    // still authenticate every field before it can serve as the reference.
    let historical = ranges.as_array().and_then(|spans| {
        let entries = spans
            .iter()
            .flat_map(|span| span[0].as_i64().unwrap()..=span[1].as_i64().unwrap())
            .map(|id| by_id.get(&Value::from(id)).copied())
            .collect::<Option<Vec<_>>>()?;
        reviewed(&json!({"columns":table["columns"],"rows":entries})).then_some(entries)
    });
    let trusted = if let Some(entries) = historical {
        entries
    } else {
        if old.iter().any(|r| by_id.get(&r[0]).copied() != Some(r)) {
            return None;
        }
        old.iter().collect()
    };
    let known: HashSet<_> = trusted.iter().map(|r| &r[0]).collect();
    let extra: Vec<_> = (0..rows.len()).filter(|&i| !known.contains(&rows[i][0])).collect();
    if extra.is_empty() {
        return Some(vec![]);
    }
    let columns = table["columns"].as_array().unwrap();
    let field = |i: usize| fields.get(columns[i].as_str().unwrap());
    let shape = |row: &Value| {
        serde_json::to_vec(
            &row.as_array()
                .unwrap()
                .iter()
                .enumerate()
                .filter(|(i, _)| field(*i).is_none())
                .map(|(_, v)| v)
                .collect::<Vec<_>>(),
        )
        .unwrap()
    };
    let mut shapes: HashSet<_> = trusted.iter().copied().map(shape).collect();
    shapes.extend(extra_shapes.iter().map(|v| serde_json::to_vec(v).unwrap()));
    if fields.contains_key("_conditionIds") {
        let existing: HashSet<_> = trusted.iter().map(|r| &r[1]).collect();
        if extra.iter().any(|&i| existing.contains(&rows[i][1]) || rows[i][2].as_array().is_none_or(Vec::is_empty)) {
            return None;
        }
    }
    let integer = |value: &Value, minimum| value.as_i64().is_some_and(|n| (minimum..=i32::MAX as i64).contains(&n));
    if fields.contains_key("_leaderSkillID") {
        let owners: HashSet<_> = trusted.iter().map(|r| &r[1]).collect();
        let targets: HashSet<_> = trusted
            .iter()
            .filter(|r| r[3] == 0 && r[7] == 0 && matches!(r[5].as_i64(), Some(1000..=1003)))
            .flat_map(|r| r[4].as_array().unwrap())
            .collect();
        let mut levels = HashMap::<_, Vec<i64>>::new();
        let mut unsupported = HashSet::new();
        for &i in &extra {
            let r = &rows[i];
            if !integer(&r[1], 1) || owners.contains(&r[1]) {
                return None;
            }
            let simple = r[3] == 0
                && r[7] == 0
                && matches!(r[5].as_i64(), Some(1000..=1003))
                && r[4].as_array().is_some_and(|ids| {
                    !ids.is_empty()
                        && ids.len() <= 1000
                        && ids.iter().collect::<HashSet<_>>().len() == ids.len()
                        && ids.iter().all(|id| integer(id, 1) && targets.contains(id))
                });
            if !integer(&r[0], 1)
                || !integer(&r[2], 1)
                || !integer(&r[6], 0)
                || !(simple || (shapes.contains(&shape(r)) && matches!(r[5].as_i64(), Some(1000..=1003 | 1500..=1503))))
            {
                unsupported.insert(&r[1]);
                continue;
            }
            levels.entry((&r[1], &r[3], &r[4], &r[5], &r[7])).or_default().push(r[2].as_i64().unwrap());
        }
        for ((skill, ..), mut values) in levels {
            values.sort_unstable();
            if values != [1, 2, 3, 4, 5] {
                unsupported.insert(skill);
            }
        }
        return Some(extra.into_iter().filter(|&i| unsupported.contains(&rows[i][1])).collect());
    }
    let compatible = |row: &Value| {
        shapes.contains(&shape(row))
            && row.as_array().unwrap().iter().enumerate().all(|(i, v)| match field(i).and_then(Value::as_str) {
                Some("ids") => v.as_array().is_some_and(|ids| ids.len() <= 1000 && ids.iter().all(|id| integer(id, 1))),
                Some("musicType") => matches!(v.as_i64(), Some(1..=5 | 99)),
                Some("integer") => integer(v, 0),
                Some("positive") => integer(v, 1),
                _ => true,
            })
    };
    let bad: Vec<_> = extra.iter().copied().filter(|&i| !compatible(&rows[i])).collect();
    if !bad.is_empty() {
        let key = columns.iter().position(|c| c == owner.unwrap_or(""))?;
        return bad.iter().all(|&i| integer(&rows[i][key], 1)).then_some(bad);
    }
    let group_index = columns.iter().position(|v| v == "_group").filter(|_| fields.contains_key("_group"));
    let rank_index = columns.iter().position(|v| v == "_liveScoreRank" || v == "_scoreRank");
    if let (Some(group_index), Some(rank_index)) = (group_index, rank_index) {
        let old_groups: HashSet<_> = trusted.iter().map(|r| &r[group_index]).collect();
        let ranks: HashSet<_> = trusted.iter().map(|r| &r[rank_index]).collect();
        let scores: Vec<_> = columns
            .iter()
            .enumerate()
            .filter_map(|(i, v)| (v == "_requiredScore" || v == "_battleLiveRequiredScore").then_some(i))
            .collect();
        let mut groups = HashMap::<_, Vec<_>>::new();
        for &index in &extra {
            let row = &rows[index];
            groups.entry(&row[group_index]).or_default().push(row);
        }
        for (group, mut entries) in groups {
            if group == 0
                || old_groups.contains(group)
                || entries.len() != ranks.len()
                || entries.iter().map(|r| &r[rank_index]).collect::<HashSet<_>>() != ranks
            {
                return None;
            }
            for &i in &scores {
                entries.sort_by_key(|r| r[rank_index].as_i64());
                if entries[0][i] != 0 || entries.windows(2).any(|w| w[0][i].as_i64() >= w[1][i].as_i64()) {
                    return None;
                }
            }
        }
    }
    Some(vec![])
}

pub fn validate_master(tables: &Value, old: &Value, policy: &Value) -> Result<HashMap<String, Vec<usize>>, String> {
    let master = tables;
    let tables = tables.as_object().ok_or("缺少 Master")?;
    let old = old.as_object().ok_or("基线缺少 Master")?;
    if tables.keys().ne(old.keys()) {
        return Err("计算表集合变化".into());
    }
    let content = [
        "MasterMemberCard",
        "MasterSupportCard",
        "MasterCharacter",
        "MasterBand",
        "MasterLiveMusic",
        "MasterLiveMusicScore",
        "MasterEvent",
        "MasterEventEffect",
    ];
    let domains = ["_musicType", "_cardType", "_eventBonusType", "_resourceTypeConstraint"];
    let card_effects = policy["cardEffects"].as_object().unwrap();
    let mut isolated = HashMap::new();
    for (name, table) in tables {
        let original = &old[name];
        let columns = table["columns"].as_array().ok_or("表列无效")?;
        if table.as_object().is_none_or(|t| t.len() != 2)
            || (table["columns"] != original["columns"] && table["columns"] != policy["columns"][name])
        {
            return Err(format!("表结构不兼容：{name}"));
        }
        let rows = table["rows"].as_array().ok_or("表行无效")?;
        let id = columns.iter().position(|column| column == "_id");
        let old_rows = original["rows"].as_array().unwrap();
        let id_is_string = id.is_some_and(|_| {
            let old_id = original["columns"].as_array().unwrap().iter().position(|c| c == "_id").unwrap();
            old_rows.first().is_some_and(|r| r[old_id].is_string())
        });
        let mut identities = HashSet::new();
        if rows.len() > 100_000
            || rows.iter().any(|row| {
                row.as_array().is_none_or(|r| r.len() != columns.len())
                    || id.is_some_and(|i| {
                        (if id_is_string { !row[i].is_string() } else { !row[i].is_i64() })
                            || !identities.insert(&row[i])
                    })
            })
        {
            return Err(format!("表行格式或 ID 无效：{name}"));
        }
        if name == "MasterEvent" {
            let kind = columns.iter().position(|v| v == "_eventType").unwrap();
            if rows.iter().any(|r| r[kind].as_i64().is_none_or(|n| n <= 0)) {
                return Err("活动类型字段无效".into());
            }
        }
        if content.contains(&name.as_str()) {
            if ["MasterMemberCard", "MasterSupportCard"].contains(&name.as_str()) {
                continue;
            }
            for (i, field) in
                columns.iter().enumerate().filter(|(_, field)| domains.contains(&field.as_str().unwrap_or("")))
            {
                let index = original["columns"].as_array().unwrap().iter().position(|value| value == field).unwrap();
                let mut allowed: HashSet<_> = old_rows.iter().map(|row| &row[index]).collect();
                if name == "MasterEventEffect" && field == "_cardType" {
                    let member = &old["MasterMemberCard"];
                    let index = member["columns"].as_array().unwrap().iter().position(|c| c == field).unwrap();
                    allowed.extend(member["rows"].as_array().unwrap().iter().map(|row| &row[index]));
                }
                if rows.iter().any(|row| !allowed.contains(&row[i])) {
                    return Err(format!("出现未审核的规则类型：{name}.{field}"));
                }
            }
        } else if table != original {
            let bad = if let Some(keys) = policy["calculationKeys"][name].as_array() {
                keys.iter()
                    .all(|key| rows.iter().find(|r| &r[0] == key) == old_rows.iter().find(|r| &r[0] == key))
                    .then(Vec::new)
            } else {
                let owner = card_effects.get(name).and_then(|rule| rule["key"].as_str()).or_else(|| {
                    card_effects.values().any(|rule| rule["definition"].as_str() == Some(name)).then_some("_id")
                });
                let reference;
                let checked = if name == "MasterLeaderSkillEffect" {
                    reference =
                        leader_reference(table, original, &master["MasterMemberCard"], &policy["retiredLeaderRange"])
                            .ok_or("退役队长技能仍被引用")?;
                    &reference
                } else {
                    table
                };
                incompatible_rows(
                    checked,
                    original,
                    &policy["tables"][name],
                    &policy["reviewedIdRanges"][name],
                    &policy["extensions"][name],
                    owner,
                    skill_shapes(name, master, &policy["bandConditionShapes"]).ok_or("技能条件无效")?,
                )
            }
            .ok_or_else(|| format!("出现未审核规则表变更：{name}"))?;
            if !bad.is_empty() {
                isolated.insert(name.clone(), bad);
            }
        }
    }
    for (name, field, target, key) in [
        ("MasterLiveMusic", "_liveScoreRankGroup", "MasterLiveScoreRank", "_group"),
        ("MasterLiveMusic", "_easyID", "MasterLiveMusicScore", "_id"),
        ("MasterLiveMusic", "_normalID", "MasterLiveMusicScore", "_id"),
        ("MasterLiveMusic", "_hardID", "MasterLiveMusicScore", "_id"),
        ("MasterLiveMusic", "_expertID", "MasterLiveMusicScore", "_id"),
        ("MasterChallengeMusic", "_eventId", "MasterEvent", "_id"),
        ("MasterChallengeMusic", "_liveMusicId", "MasterLiveMusic", "_id"),
        ("MasterEventEffect", "_eventId", "MasterEvent", "_id"),
        ("MasterSkillConditionSet", "_conditionIds", "MasterSkillCondition", "_id"),
    ] {
        let column = |name: &str, field: &str| {
            tables[name]["columns"].as_array().unwrap().iter().position(|v| v == field).unwrap()
        };
        let k = column(target, key);
        let ids: HashSet<_> = tables[target]["rows"].as_array().unwrap().iter().map(|r| &r[k]).collect();
        let i = column(name, field);
        for row in tables[name]["rows"].as_array().unwrap() {
            if (field == "_conditionIds") != row[i].is_array() || (field == "_liveScoreRankGroup" && row[i] == 0) {
                return Err(format!("计算引用无效：{name}.{field}"));
            }
            let values = row[i].as_array().map(Vec::as_slice).unwrap_or_else(|| std::slice::from_ref(&row[i]));
            if values.iter().any(|v| !v.is_i64() || (v != 0 && !ids.contains(v))) {
                return Err(format!("计算引用无效：{name}.{field}"));
            }
        }
    }
    Ok(isolated)
}
