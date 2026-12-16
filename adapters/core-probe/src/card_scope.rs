//! Derive the playable portion of a saved roster from validated Master rows.
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap, HashSet};

const CARD_TABLES: [(&str, &str, &str); 2] = [
    ("members", "MasterMemberCard", "memberIds"),
    ("snaps", "MasterSupportCard", "snapIds"),
];

struct Table<'a>(&'a Value);

impl Table<'_> {
    fn column(&self, name: &str) -> usize {
        self.0["columns"].as_array().unwrap().iter().position(|c| c == name).unwrap()
    }

    fn rows(&self) -> &[Value] {
        self.0["rows"].as_array().unwrap()
    }

    fn ids(&self, field: &str) -> HashSet<i64> {
        let index = self.column(field);
        self.rows().iter().filter_map(|row| row[index].as_i64()).collect()
    }
}

#[derive(Default)]
pub struct CardScope {
    unavailable: HashMap<&'static str, BTreeMap<i64, &'static str>>,
    arena_only: HashMap<&'static str, BTreeMap<i64, &'static str>>,
    known: HashMap<&'static str, HashSet<i64>>,
    live_levels: HashSet<i64>,
    arena_levels: HashSet<i64>,
}

impl CardScope {
    pub fn from_master(master: &Value, baseline: &Value, policy: &Value,
                       isolated: &HashMap<String, Vec<usize>>) -> Self {
        let mut scope = Self::default();
        let characters = Table(&master["MasterCharacter"]).ids("_id");
        let rarities = Table(&master["MasterMemberCardLevelLimit"]).ids("_rarity");
        for (kind, name, _) in CARD_TABLES {
            let cards = Table(&master[name]);
            let ids = cards.ids("_id");
            let types = Table(&baseline[name]).ids("_cardType");
            let growth = if kind == "members" {
                [("_memberCardLevelGroup", "MasterMemberCardLevel"),
                 ("_memberCardRankGroup", "MasterMemberCardRank"),
                 ("_memberCardAwakeGroup", "MasterMemberCardAwake")].as_slice()
            } else {
                [("_supportCardLevelGroup", "MasterSupportCardLevel"),
                 ("_supportCardRankGroup", "MasterSupportCardRank")].as_slice()
            };
            let growth: Vec<_> = growth.iter().map(|(field, table)|
                (cards.column(field), Table(&master[table]).ids("_group"))).collect();
            let id = cards.column("_id");
            let attribute = cards.column("_cardType");
            let rarity = cards.column("_rarity");
            let character = cards.column(if kind == "members" { "_characterID" } else { "_characterIDs" });
            let blocked = scope.unavailable.entry(kind).or_default();
            for row in cards.rows() {
                let Some(card) = row[id].as_i64() else { continue; };
                let known_characters = if kind == "members" {
                    row[character].as_i64().is_some_and(|id| characters.contains(&id))
                } else {
                    row[character].as_array().is_some_and(|values| values.iter()
                        .all(|id| id.as_i64().is_some_and(|id| characters.contains(&id))))
                };
                if !row[attribute].as_i64().is_some_and(|value| types.contains(&value)) {
                    blocked.insert(card, "卡牌属性尚未支持");
                } else if !known_characters || kind=="members" && row[rarity].as_i64().is_none_or(|v|!rarities.contains(&v)) || growth.iter().any(|(i, groups)|
                    row[*i].as_i64().is_none_or(|g| !groups.contains(&g))) {
                    blocked.insert(card, "角色或养成资料不全");
                }
            }
            scope.known.insert(kind, ids);
        }
        for (name, rule) in policy["cardEffects"].as_object().unwrap() {
            let effects = Table(&master[name]);
            let key = rule["key"].as_str().unwrap();
            let effect_groups = effects.ids(key);
            let effect_column = effects.column(key);
            let mut incompatible: HashSet<_> = isolated.get(name).into_iter().flatten()
                .filter_map(|&i| effects.rows()[i][effect_column].as_i64()).collect();
            let definitions = rule["definition"].as_str().map(|name| {
                let table=Table(&master[name]);
                let column=table.column("_id");
                incompatible.extend(isolated.get(name).into_iter().flatten()
                    .filter_map(|&i|table.rows()[i][column].as_i64()));
                table.ids("_id")
            });
            let (kind, table, _) = CARD_TABLES.iter().find(|(kind, _, _)| &rule["kind"] == kind).unwrap();
            let cards = Table(&master[table]);
            let id = cards.column("_id");
            let fields: Vec<_> = rule["cardFields"].as_array().unwrap().iter()
                .map(|field| cards.column(field.as_str().unwrap())).collect();
            let scopes = if rule["arenaOnly"] == true { &mut scope.arena_only } else { &mut scope.unavailable };
            let blocked = scopes.entry(kind).or_default();
            for row in cards.rows() {
                let Some(card) = row[id].as_i64() else { continue; };
                if row[fields[0]].as_i64().is_some_and(|skill| skill > 0) {
                    if name=="MasterLiveSkillEffect" { scope.live_levels.insert(card); }
                    if name=="MasterGekisouSkillEffect" { scope.arena_levels.insert(card); }
                }
                for skill in fields.iter().map(|i| row[*i].as_i64()) {
                    match skill {
                        Some(0) => (),
                        Some(skill) if incompatible.contains(&skill) => {
                            blocked.entry(card).or_insert("技能规则尚未支持");
                        }
                        Some(skill) if effect_groups.contains(&skill)
                            && definitions.as_ref().is_none_or(|ids| ids.contains(&skill)) => (),
                        _ => { blocked.entry(card).or_insert("缺少技能资料"); }
                    }
                }
            }
        }
        scope
    }

    pub fn apply(&self, snapshot: &mut Value, arena: bool) -> Value {
        let mut scope = json!({});
        for (kind, _, owned) in CARD_TABLES {
            let reasons = &self.unavailable[kind];
            let arena_reasons = self.arena_only.get(kind);
            let known = &self.known[kind];
            let mut excluded = BTreeMap::new();
            if let Some(facts) = snapshot["ownedFacts"][owned].as_array_mut() {
                facts.retain(|id| match id.as_i64() {
                    Some(id) if id > 0 && !known.contains(&id) => {
                        excluded.insert(id, "本机资料尚未收录");
                        false
                    }
                    _ => true,
                });
            }
            if let Some(rows) = snapshot["eligible"][kind].as_array_mut() {
                rows.retain(|row| {
                    let Some(id) = row["id"].as_i64().filter(|id| *id > 0) else { return true; };
                    let reason = reasons.get(&id)
                        .or_else(|| arena.then_some(arena_reasons).flatten().and_then(|reasons| reasons.get(&id)))
                        .copied().or_else(|| (!known.contains(&id)).then_some("本机资料尚未收录"))
                        .or_else(|| {
                            let level_missing=row["level"].is_null() && row["exp"].is_null();
                            let member_missing=kind=="members" && (row["awake"].is_null()
                                || self.live_levels.contains(&id) && row["liveSkillLevel"].is_null()
                                || arena && self.arena_levels.contains(&id) && row["gekisouSkillLevel"].is_null());
                            (level_missing || row["rank"].is_null() || member_missing).then_some("养成待补齐")
                        });
                    if let Some(reason) = reason {
                        excluded.insert(id, reason);
                        false
                    } else { true }
                });
                scope[kind] = json!({"eligible":rows.len(),"excluded":excluded.into_iter()
                    .map(|(id,reason)| json!({"id":id,"reason":reason})).collect::<Vec<_>>()});
            }
        }
        scope
    }
}
