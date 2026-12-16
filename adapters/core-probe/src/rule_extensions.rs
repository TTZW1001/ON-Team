//! Checks the same rule policy for the native worker's file inputs.
use super::*;
use std::collections::{HashMap, HashSet};

fn incompatible_rows(table: &Value, original: &Value, approved: &Value, fields: &Value, owner: Option<&str>) -> Option<Vec<usize>> {
    let approved = |hash: String| approved.as_array().is_some_and(|values| values.iter().any(|v| v == &hash));
    let Some(fields) = fields.as_object() else {
        return approved(format!("{:x}", Sha256::digest(serde_json::to_vec(table).unwrap()))).then(Vec::new);
    };
    let rows = table["rows"].as_array().unwrap();
    let old = original["rows"].as_array().unwrap();
    let mut prefix = (table["columns"] == original["columns"] && rows.starts_with(old)).then_some(old.len());
    let mut hash = Sha256::new();
    hash.update(b"{\"columns\":");
    hash.update(serde_json::to_vec(&table["columns"]).unwrap());
    hash.update(b",\"rows\":[");
    for (i, row) in rows.iter().enumerate() {
        if i > 0 { hash.update(b","); }
        hash.update(serde_json::to_vec(row).unwrap());
        let mut ending = hash.clone();
        ending.update(b"]}");
        if approved(format!("{:x}", ending.finalize())) { prefix = Some(i + 1); }
    }
    let prefix = prefix?;
    if prefix == rows.len() { return Some(vec![]); }
    let columns = table["columns"].as_array().unwrap();
    let field = |i: usize| fields.get(columns[i].as_str().unwrap());
    let shape = |row: &Value| {
        serde_json::to_vec(&row.as_array().unwrap().iter().enumerate()
            .filter(|(i, _)| field(*i).is_none()).map(|(_, v)| v).collect::<Vec<_>>()).unwrap()
    };
    let shapes: HashSet<_> = rows[..prefix].iter().map(shape).collect();
    let integer = |value: &Value, minimum| value.as_i64().is_some_and(|n| (minimum..=i32::MAX as i64).contains(&n));
    let compatible = |row: &Value| shapes.contains(&shape(row))
        && row.as_array().unwrap().iter().enumerate().all(|(i, v)| match field(i).and_then(Value::as_str) {
            Some("ids") => v.as_array().is_some_and(|ids| ids.len() <= 1000 && ids.iter().all(|id| integer(id, 1))),
            Some("integer") => integer(v, 0),
            Some("positive") => integer(v, 1),
            _ => true,
        });
    let bad: Vec<_> = (prefix..rows.len()).filter(|&i| !compatible(&rows[i])).collect();
    if !bad.is_empty() {
        let key=columns.iter().position(|c| c==owner.unwrap_or(""))?;
        return bad.iter().all(|&i| integer(&rows[i][key],1)).then_some(bad);
    }
    let group_index = columns.iter().position(|v| v == "_group").filter(|_| fields.contains_key("_group"));
    let rank_index = columns.iter().position(|v| v == "_liveScoreRank" || v == "_scoreRank");
    if let (Some(group_index),Some(rank_index)) = (group_index,rank_index) {
        let old_groups: HashSet<_> = rows[..prefix].iter().map(|r| &r[group_index]).collect();
        let ranks: HashSet<_> = rows[..prefix].iter().map(|r| &r[rank_index]).collect();
        let score_index = columns.iter().position(|v| v == "_requiredScore");
        let mut groups = HashMap::<_, Vec<_>>::new();
        for row in &rows[prefix..] { groups.entry(&row[group_index]).or_default().push(row); }
        for (group, mut entries) in groups {
            if old_groups.contains(group) || entries.len() != ranks.len()
                || entries.iter().map(|r| &r[rank_index]).collect::<HashSet<_>>() != ranks { return None; }
            if let Some(i) = score_index {
                entries.sort_by_key(|r| r[rank_index].as_i64());
                if entries[0][i] != 0 || entries.windows(2).any(|w| w[0][i].as_i64() >= w[1][i].as_i64()) { return None; }
            }
        }
    }
    Some(vec![])
}

pub fn validate_master(tables: &Value, old: &Value, policy: &Value) -> Result<HashMap<String, Vec<usize>>, String> {
    let tables = tables.as_object().ok_or("缺少 Master")?;
    let old = old.as_object().ok_or("基线缺少 Master")?;
    if tables.keys().ne(old.keys()) { return Err("计算表集合变化".into()); }
    let content = ["MasterMemberCard", "MasterSupportCard", "MasterCharacter", "MasterBand",
        "MasterLiveMusic", "MasterLiveMusicScore", "MasterEvent", "MasterEventEffect"];
    let domains = ["_musicType", "_cardType", "_eventBonusType", "_resourceTypeConstraint"];
    let card_effects=policy["cardEffects"].as_object().unwrap();
    let mut isolated = HashMap::new();
    for (name, table) in tables {
        let original = &old[name];
        let columns = table["columns"].as_array().ok_or("表列无效")?;
        if table.as_object().is_none_or(|t| t.len() != 2)
            || (table["columns"] != original["columns"] && table["columns"] != policy["columns"][name]) {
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
        if rows.len() > 100_000 || rows.iter().any(|row| {
            row.as_array().is_none_or(|r| r.len() != columns.len()) || id.is_some_and(|i| {
                (if id_is_string { !row[i].is_string() } else { !row[i].is_i64() }) || !identities.insert(&row[i])
            })
        }) { return Err(format!("表行格式或 ID 无效：{name}")); }
        if content.contains(&name.as_str()) {
            if ["MasterMemberCard","MasterSupportCard"].contains(&name.as_str()) { continue; }
            for (i, field) in columns.iter().enumerate().filter(|(_, field)| domains.contains(&field.as_str().unwrap_or(""))) {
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
                keys.iter().all(|key| rows.iter().find(|r| &r[0] == key) == old_rows.iter().find(|r| &r[0] == key)).then(Vec::new)
            } else {
                let owner=card_effects.get(name).and_then(|rule|rule["key"].as_str())
                    .or_else(||card_effects.values().any(|rule|rule["definition"].as_str()==Some(name)).then_some("_id"));
                incompatible_rows(table, original, &policy["tables"][name], &policy["extensions"][name], owner)
            }.ok_or_else(||format!("出现未审核规则表变更：{name}"))?;
            if !bad.is_empty() { isolated.insert(name.clone(), bad); }
        }
    }
    Ok(isolated)
}
