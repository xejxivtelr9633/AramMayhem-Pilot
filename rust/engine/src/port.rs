//! Typed decision kernels shared by the recording bridge and the desktop extension.
//! Keep this module free of file access, clocks and Python objects.
#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::Value;
use std::collections::HashMap;

type Ids = Vec<String>;
type Groups = HashMap<String, Ids>;
type Outcome<T> = Result<T, String>;

fn invalid(section: &str) -> String {
    format!("ValueError: {section}数据格式无效")
}

fn read<T: DeserializeOwned>(value: Value, section: &str) -> Outcome<T> {
    serde_json::from_value(value).map_err(|_| invalid(section))
}

fn data<T: Serialize>(value: &T) -> Outcome<Value> {
    serde_json::to_value(value).map_err(|e| format!("ValueError: {e}"))
}

fn has(list: &[String], key: &str) -> bool {
    list.iter().any(|entry| entry == key)
}

fn overlaps(a: &[String], b: &[String]) -> bool {
    a.iter().any(|key| b.contains(key))
}

#[derive(Deserialize)]
pub(crate) struct Enemy {
    pub(crate) id: Option<String>,
    pub(crate) name: String,
    pub(crate) level: u32,
    pub(crate) kda: [u32; 3],
    pub(crate) prior: f64,
    pub(crate) heal: bool,
    pub(crate) shield: bool,
    pub(crate) tank: bool,
    pub(crate) items: Vec<(serde_json::Number, Ids)>,
}

#[derive(Serialize)]
pub(crate) struct Detail {
    pub(crate) id: Option<String>,
    pub(crate) name: String,
    pub(crate) kda: [u32; 3],
    pub(crate) fed_weight: f64,
    pub(crate) fed: bool,
    pub(crate) level: u32,
    pub(crate) inventory_gold: serde_json::Number,
    pub(crate) power: f64,
}

pub(crate) struct Report {
    pub(crate) ad: f64,
    pub(crate) ap: f64,
    pub(crate) ratio: f64,
    pub(crate) scores: [i32; 4],
    pub(crate) alerts: Vec<usize>,
    pub(crate) details: Vec<Detail>,
}

// Python's round(x, n) rounds the original binary value to a decimal,
// not x * 10^n after another rounding step. Keep the binary boundary.
fn decimal(x: f64, digits: usize) -> Outcome<f64> {
    format!("{x:.digits$}").parse().map_err(|_| invalid("敌方"))
}

fn fed(level: u32, kda: [u32; 3], avg: f64) -> f64 {
    let [k, d, a] = kda.map(f64::from);
    let points = 100. + 8. * (k - d) + 3. * a + 5. * (f64::from(level) - avg);
    points.clamp(60., 180.) / 100.
}

// Match the compensated float sum used by CPython 3.12+ for exposure.
fn score(values: &[(f64, [f64; 4])], total: f64, index: usize, compensated: bool) -> i32 {
    if total == 0. {
        return 0;
    }
    let (mut hi, mut lo) = (0.0_f64, 0.);
    for (power, strengths) in values {
        let term = (18. + 90. * power / total) * strengths[index];
        let next = hi + term;
        lo += if hi.abs() >= term.abs() {
            (hi - next) + term
        } else {
            (term - next) + hi
        };
        hi = next;
    }
    (if compensated { hi + lo } else { hi })
        .round_ties_even()
        .min(100.) as i32
}

pub(crate) fn evaluate(enemies: Vec<Enemy>, compensated: bool) -> Outcome<Report> {
    let avg = enemies.iter().map(|e| f64::from(e.level)).sum::<f64>() / enemies.len().max(1) as f64;
    let (mut ad, mut ap) = (0., 0.);
    let mut exposure = Vec::with_capacity(enemies.len());
    let mut details = Vec::with_capacity(enemies.len());
    for enemy in enemies {
        let weight = fed(enemy.level, enemy.kda, avg);
        let innate = 600. + 110. * f64::from(enemy.level);
        let mut physical = innate * enemy.prior;
        let mut spent = 0.;
        let mut integral = Some(0_i128);
        let mut counts = [0.; 4];
        for (gold, tags) in &enemy.items {
            let price = gold.as_f64().ok_or_else(|| invalid("敌方"))?;
            integral = integral
                .zip(gold.as_i64())
                .map(|(sum, n)| sum + i128::from(n));
            spent += price;
            let (attack, magic) = (has(tags, "ad"), has(tags, "ap"));
            let share = if attack != magic {
                0.86 * f64::from(attack) + 0.14 * enemy.prior
            } else {
                enemy.prior
            };
            physical += price * share;
            for (i, key) in ["crit", "heal", "shield", "tank"].iter().enumerate() {
                counts[i] += f64::from(has(tags, key));
            }
        }
        let power = integral.map_or(innate + spent, |n| (innate as i128 + n) as f64) * weight;
        ad += physical * weight;
        ap += power - physical * weight;
        let strengths = [
            0.77 * counts[0],
            f64::from(enemy.heal) + 0.48 * counts[1],
            f64::from(enemy.shield) + 0.5 * counts[2],
            f64::from(enemy.tank) + 0.46 * counts[3],
        ]
        .map(|v| v.min(1.));
        exposure.push((power, strengths));
        let inventory_gold = if let Some(exact) = integral {
            serde_json::Number::from_i128(exact).ok_or_else(|| invalid("敌方"))?
        } else {
            serde_json::Number::from_f64(spent).ok_or_else(|| invalid("敌方"))?
        };
        details.push(Detail {
            id: enemy.id,
            name: enemy.name,
            kda: enemy.kda,
            fed_weight: decimal(weight, 4)?,
            fed: weight >= 1.35,
            level: enemy.level,
            inventory_gold,
            power: decimal(power, 2)?,
        });
    }
    let total = ad + ap;
    let scores = [0, 1, 2, 3].map(|i| score(&exposure, total, i, compensated));
    let mut alerts: Vec<_> = (0..details.len()).filter(|&i| details[i].fed).collect();
    alerts.sort_by(|&a, &b| details[b].power.total_cmp(&details[a].power));
    Ok(Report {
        ad: decimal(ad, 2)?,
        ap: decimal(ap, 2)?,
        ratio: if total == 0. {
            0.5
        } else {
            decimal(ad / total, 5)?
        },
        scores,
        alerts,
        details,
    })
}

fn require(row: &Value, keys: &[&str]) -> Outcome<()> {
    if let Some(key) = keys.iter().find(|&&k| row.get(k).is_none()) {
        return Err(format!("KeyError: '{key}'"));
    }
    Ok(())
}

pub fn assess(enemies: serde_json::Value) -> Result<serde_json::Value, String> {
    let rows = enemies.as_array().ok_or_else(|| invalid("敌方"))?;
    if rows.iter().any(|r| r.get("kda").is_none()) {
        return Err(invalid("敌方"));
    }
    for row in rows {
        require(row, &["level"])?;
    }
    for row in rows {
        require(
            row,
            &["prior", "items", "heal", "shield", "tank", "id", "name"],
        )?;
    }
    let r = evaluate(read(enemies, "敌方")?, true)?;
    let [crit, heal, shield, tank] = r.scores;
    let alerts: Vec<_> = r.alerts.iter().map(|&i| &r.details[i]).collect();
    Ok(serde_json::json!({
        "threat_ad": r.ad, "threat_ap": r.ap, "ratio_ad": r.ratio,
        "scores": {"crit":crit, "heal":heal, "shield":shield, "tank":tank},
        "fed_alerts": alerts, "enemies": r.details
    }))
}

#[derive(Deserialize)]
pub(crate) struct Style {
    id: String,
    anchors: Ids,
    signals: Ids,
}

pub(crate) fn resolve(
    routes: &[Style],
    owned: &[String],
    selected: &[String],
    locked: &str,
) -> Ids {
    let mut best = None;
    let mut highest = 0;
    let mut tied = false;
    for route in routes {
        if locked == route.id {
            return vec![locked.into(), "manual".into(), String::new()];
        }
        let gear = owned.iter().filter(|key| route.anchors.contains(key));
        let cards = selected.iter().filter(|key| route.signals.contains(key));
        let points = 4 * gear.clone().count() + 3 * cards.clone().count();
        if points > highest {
            highest = points;
            tied = false;
            best = gear
                .map(|key| ("gear", key))
                .chain(cards.map(|key| ("card", key)))
                .next()
                .map(|(kind, key)| (&route.id, kind, key));
        } else if points == highest && points != 0 {
            tied = true;
        }
    }
    if !tied && let Some((id, kind, key)) = best {
        return vec![id.clone(), kind.into(), key.clone()];
    }
    vec![
        "auto".into(),
        if tied { "tie" } else { "base" }.into(),
        String::new(),
    ]
}

pub fn choose(
    routes: serde_json::Value,
    owned: Vec<String>,
    selected: Vec<String>,
    locked: String,
) -> Result<Vec<String>, String> {
    let rows = routes.as_array().ok_or_else(|| invalid("流派"))?;
    if rows.iter().any(|r| r.get("anchors").is_none()) {
        return Err(invalid("流派"));
    }
    for row in rows {
        require(row, &["id"])?;
        if row.get("id").and_then(Value::as_str) == Some(&locked) {
            return Ok(vec![locked, "manual".into(), String::new()]);
        }
        if !selected.is_empty() {
            require(row, &["signals"])?;
        }
    }
    Ok(resolve(
        &read::<Vec<Style>>(routes, "流派")?,
        &owned,
        &selected,
        &locked,
    ))
}

#[derive(Deserialize)]
pub(crate) struct Rules {
    boots: Ids,
    conflicts: Groups,
    destiny: Ids,
    strong: Ids,
    requirements: Groups,
    cards: Groups,
    bias: Vec<(String, Ids)>,
}

#[derive(Deserialize)]
pub(crate) struct Route {
    allowed: Ids,
    core: Ids,
    style: String,
    anchors: Ids,
    destiny: Ids,
    role_items: Ids,
    counters: Groups,
    boots: String,
    popular: Ids,
}

#[derive(Serialize)]
pub(crate) struct Plan {
    pub(crate) tags: Ids,
    pub(crate) slots: Vec<[String; 4]>,
}

struct Planner<'a> {
    rules: &'a Rules,
    route: &'a Route,
    owned: &'a [String],
    slots: Vec<[String; 4]>,
}

impl Planner<'_> {
    fn contains(&self, key: &str) -> bool {
        self.slots.iter().any(|slot| slot[0] == key)
    }

    fn add(&mut self, key: &str, kind: &str, source: &str, tag: &str) -> bool {
        if self.slots.len() >= 6 || self.contains(key) {
            return false;
        }
        if !has(self.owned, key) {
            if !has(&self.route.allowed, key) {
                return false;
            }
            // Reserve space for every finished item, even when off-route.
            let reserved = self
                .owned
                .iter()
                .enumerate()
                .filter(|(i, k)| !self.owned[..*i].contains(k) && !self.contains(k))
                .count();
            if self.slots.len() + reserved >= 6 {
                return false;
            }
            if let Some(conflicts) = self.rules.conflicts.get(key)
                && conflicts
                    .iter()
                    .any(|k| self.contains(k) || self.owned.contains(k))
            {
                return false;
            }
        }
        self.slots
            .push([key.into(), kind.into(), source.into(), tag.into()]);
        true
    }

    fn destiny(&mut self) -> Outcome<()> {
        let r = self.route;
        if let Some(key) = self.owned.iter().find(|k| !self.rules.boots.contains(k)) {
            self.add(key, "destiny", "owned", "");
            return Ok(());
        }
        for key in &r.destiny {
            if (r.style.is_empty() || r.core.iter().take(3).any(|k| k == key))
                && self.add(key, "destiny", "sample", "")
            {
                return Ok(());
            }
        }
        if !r.style.is_empty() {
            let first = r
                .core
                .first()
                .ok_or_else(|| "IndexError: list index out of range".to_string())?;
            self.add(first, "destiny", "style", "");
        }
        Ok(())
    }
}

pub(crate) fn equipment(
    rules: &Rules,
    route: &Route,
    owned: &[String],
    selected: &[String],
    counters: &[String],
) -> Outcome<Plan> {
    let mut p = Planner {
        rules,
        route,
        owned,
        slots: Vec::with_capacity(6),
    };
    let styled = !route.style.is_empty();
    if overlaps(&rules.destiny, selected) {
        p.destiny()?;
    }
    for aid in selected {
        for key in rules.requirements.get(aid).into_iter().flatten() {
            if p.slots.len() < 2 && (!styled || route.core.contains(key)) {
                p.add(key, "override", aid, "");
            }
        }
    }
    let mut tags = Vec::new();
    let mut bias = Vec::new();
    for (tag, keys) in &rules.bias {
        if let Some(source) = selected
            .iter()
            .find(|a| rules.cards.get(*a).is_some_and(|t| t.contains(tag)))
        {
            tags.push(tag.clone());
            for key in keys {
                if route.allowed.contains(key) && (!styled || route.core.contains(key)) {
                    bias.push((key, tag, source));
                }
            }
        }
    }
    for &(key, tag, _) in &bias {
        if p.slots.len() < 2
            && rules.strong.contains(tag)
            && (!styled || (*tag == route.style && route.core.iter().take(3).any(|k| k == key)))
            && p.add(key, "override", "", tag)
        {
            break;
        }
    }
    if styled {
        for key in owned {
            if p.slots.len() < 2
                && (route.core.iter().take(2).any(|k| k == key)
                    || (route.anchors.contains(key) && route.core.iter().take(3).any(|k| k == key)))
            {
                p.add(key, "core", "owned", "");
            }
        }
    }
    for key in route.core.iter().chain(&route.role_items) {
        if p.slots.len() >= 2 {
            break;
        }
        p.add(
            key,
            "core",
            if route.core.contains(key) {
                "baseline"
            } else {
                "role"
            },
            "",
        );
    }
    for key in owned {
        p.add(key, "owned", "", "");
    }
    for kind in counters {
        let pool = route
            .counters
            .get(kind)
            .ok_or_else(|| format!("KeyError: '{kind}'"))?;
        if !pool.iter().any(|k| p.contains(k)) {
            pool.iter().any(|k| p.add(k, "counter", kind, ""));
        }
    }
    if !rules.boots.iter().any(|k| p.contains(k)) {
        p.add(&route.boots, "boots", "", "");
    }
    for (key, tag, source) in bias {
        if p.add(key, "synergy", source, tag) {
            break;
        }
    }
    for key in &route.core {
        p.add(key, "baseline", "", "");
    }
    for (source, keys) in [("sample", &route.popular), ("role", &route.role_items)] {
        for key in keys {
            if p.slots.len() == 6 {
                break;
            }
            p.add(key, "flex", source, "");
        }
    }
    Ok(Plan {
        tags,
        slots: p.slots,
    })
}

pub fn plan(
    rules: serde_json::Value,
    route: serde_json::Value,
    owned: Vec<String>,
    selected: Vec<String>,
    counters: Vec<String>,
) -> Result<serde_json::Value, String> {
    if rules.get("bias").is_none() || route.get("core").is_none() {
        return Err(invalid("出装"));
    }
    require(&route, &["allowed", "style"])?;
    data(&equipment(
        &read(rules, "出装")?,
        &read(route, "出装")?,
        &owned,
        &selected,
        &counters,
    )?)
}

#[derive(Deserialize)]
struct Card {
    name: String,
    tags: Ids,
    required: Ids,
    pairs: Ids,
    conflicts: Ids,
}

#[derive(Deserialize)]
pub(crate) struct Catalog {
    cards: HashMap<String, Card>,
    names: HashMap<String, String>,
}

#[derive(Deserialize)]
pub(crate) struct Sample {
    id: String,
    games: u64,
    wins: u64,
    baseline: f64,
    prior_games: u64,
    low_sample: bool,
}

impl Sample {
    fn prior(&self, styled: bool, locked: bool) -> i32 {
        if self.games == 0 {
            return 50;
        }
        let diff = (self.wins as f64 - self.games as f64 * self.baseline)
            / (self.games as f64 + self.prior_games as f64);
        let delta = (330. * diff).clamp(-28., 28.).round_ties_even();
        let shrink = if locked { 0.55 } else { 0.8 };
        50 + if styled {
            (delta * shrink).round_ties_even()
        } else {
            delta
        } as i32
    }
}

#[derive(Deserialize)]
struct Purchase {
    id: String,
    name: String,
    tags: Ids,
    full: bool,
}
type Pressure = (String, i32, HashMap<String, i32>);
type Bonus = (i32, String);
type Support<'a> = (i32, &'a str, &'a str, usize);

#[derive(Deserialize)]
pub(crate) struct State {
    gear: Vec<Purchase>,
    selected: Ids,
    allowed: Ids,
    destiny: Ids,
    pressure: Vec<Pressure>,
    locked: bool,
    style: String,
    style_tags: Ids,
    role: String,
    role_fit: Ids,
}

impl State {
    fn bonuses(&self) -> HashMap<&str, Bonus> {
        let mut result = HashMap::new();
        for (label, level, effects) in &self.pressure {
            for (tag, weight) in effects {
                let n = (f64::from(*weight) * (50. + f64::from(*level)) / 150.)
                    .round_ties_even()
                    .max(1.) as i32;
                let entry: &mut Bonus = result.entry(tag.as_str()).or_insert((0, String::new()));
                if n == entry.0 {
                    entry.1.push('、');
                    entry.1.push_str(label);
                } else if n > entry.0 {
                    *entry = (n, label.clone());
                }
            }
        }
        result
    }

    fn support(&self) -> HashMap<&str, Support<'_>> {
        let mut hits: HashMap<&str, Vec<(bool, &str)>> = HashMap::new();
        for item in &self.gear {
            for tag in &item.tags {
                hits.entry(tag).or_default().push((item.full, &item.id));
            }
        }
        hits.into_iter()
            .filter_map(|(tag, entries)| {
                let full = match tag {
                    "power" | "attack" | "tank_hp" | "ability_haste" | "speed" => 5,
                    _ => 8,
                };
                let points = entries
                    .iter()
                    .map(|(f, _)| if *f { full } else { 2 })
                    .sum::<i32>()
                    .min(12);
                let (_, key) = entries.iter().max()?;
                Some((tag, (points, *key, tag, entries.len())))
            })
            .collect()
    }
}

#[derive(Serialize)]
pub(crate) struct Scores {
    pub(crate) rows: Vec<(i32, String, Ids)>,
    pub(crate) order: Vec<usize>,
}

fn explain(base: i32, games: u64, mut parts: Vec<Bonus>) -> (i32, String, Ids) {
    let value = (base + parts.iter().map(|p| p.0).sum::<i32>()).clamp(0, 100);
    let summary = if games != 0 {
        "英雄样本"
    } else {
        "无样本起分"
    };
    let mut detail = Vec::with_capacity(parts.len() + 1);
    detail.push(format!("{summary} {base}"));
    detail.extend(parts.iter().map(|(n, why)| format!("{why} {n:+}")));
    parts.sort_by_key(|p| -p.0.abs());
    let reason = if parts.is_empty() {
        if games != 0 {
            format!("英雄样本基准 {base} 分")
        } else {
            "暂无该英雄样本".into()
        }
    } else {
        parts
            .iter()
            .take(2)
            .map(|(n, why)| format!("{why} {n:+}"))
            .collect::<Vec<_>>()
            .join(" · ")
    };
    (value, reason, detail)
}

pub(crate) fn rate(catalog: &Catalog, stats: &[Sample], state: &State) -> Outcome<Scores> {
    let active: Vec<_> = state
        .selected
        .iter()
        .filter_map(|k| catalog.cards.get(k).map(|c| (k, c)))
        .collect();
    let first = state
        .gear
        .iter()
        .find(|g| g.full)
        .filter(|g| state.destiny.contains(&g.id));
    let purchases: HashMap<_, _> = state
        .gear
        .iter()
        .map(|g| (g.id.as_str(), g.name.as_str()))
        .collect();
    let support = state.support();
    let enemy = state.bonuses();
    let styled = !state.style.is_empty();
    let mut rows = Vec::with_capacity(stats.len());
    let mut order = Vec::with_capacity(stats.len());
    for (index, sample) in stats.iter().enumerate() {
        let id = sample.id.as_str();
        let card = catalog
            .cards
            .get(id)
            .ok_or_else(|| format!("KeyError: '{id}'"))?;
        let tags = &card.tags;
        let base = sample.prior(styled, state.locked);
        let mut parts = Vec::with_capacity(5);
        if sample.games != 0 && sample.low_sample {
            parts.push((-4, "小样本".into()));
        }
        let supported = card.required.iter().find_map(|k| purchases.get(k.as_str()));
        if id == "3081"
            && let Some(first_item) = first
        {
            parts.push((6, format!("首件样本·{}", first_item.name)));
        } else if id == "1004" && support.contains_key("ult") {
            parts.push((-12, "禁用大招影响已购装备".into()));
        } else if id == "1319"
            && let Some(name) = purchases.get("6664")
        {
            parts.push((14, format!("已购{name}")));
        } else if let Some(name) = supported {
            parts.push((14, format!("已购{name}")));
        } else if !card.required.is_empty() && !overlaps(&state.allowed, &card.required) {
            parts.push((-18, "所需装备不合路线".into()));
        } else if let Some(&(n, key, tag, count)) =
            tags.iter().filter_map(|t| support.get(t.as_str())).max()
        {
            let source = if count == 1 {
                purchases[key].to_string()
            } else {
                format!("{count}件装备")
            };
            let label = catalog
                .names
                .get(tag)
                .ok_or_else(|| format!("KeyError: '{tag}'"))?;
            parts.push((n, format!("已购{source}·{label}")));
        }
        if let Some((_, conflict)) = active.iter().find(|(key, _)| card.conflicts.contains(key)) {
            parts.push((-22, format!("冲突·{}", conflict.name)));
        } else if let Some((points, key)) = active
            .iter()
            .filter_map(|&(key, known)| {
                if key == id {
                    return None;
                }
                if card.pairs.contains(key) {
                    Some((11, key))
                } else if overlaps(tags, &known.tags) {
                    Some((7, key))
                } else {
                    None
                }
            })
            .max()
        {
            parts.push((points, format!("联动·{}", catalog.cards[key].name)));
        }
        let matchup = match id {
            "3264" => enemy.get("mr"),
            "3265" => enemy.get("armor"),
            _ => tags.iter().filter_map(|tag| enemy.get(tag.as_str())).max(),
        };
        if let Some(bonus) = matchup {
            parts.push(bonus.clone());
        }
        if styled {
            let (primary, secondary) = state.style_tags.split_at(state.style_tags.len().min(2));
            if matches!(id, "1361" | "1319")
                && !has(&state.allowed, "3068")
                && !has(&state.allowed, "6664")
            {
                if card.required.is_empty() {
                    parts.push((-18, "本流派不出献祭装".into()));
                }
            } else if id == "1134" && state.role != "fighter" {
                parts.push((-9, "需放弃远程优势".into()));
            } else if overlaps(tags, primary) {
                parts.push((if state.locked { 15 } else { 6 }, state.style.clone()));
            } else if overlaps(tags, secondary) {
                parts.push((if state.locked { 8 } else { 3 }, state.style.clone()));
            }
        } else if overlaps(tags, &state.role_fit) {
            parts.push((3, "契合英雄定位".into()));
        }
        rows.push(explain(base, sample.games, parts));
        if sample.games != 0 && !has(&state.selected, id) {
            order.push(index);
        }
    }
    order.sort_by(|&i, &j| {
        rows[j]
            .0
            .cmp(&rows[i].0)
            .then_with(|| stats[i].low_sample.cmp(&stats[j].low_sample))
            .then_with(|| stats[j].games.cmp(&stats[i].games))
            .then_with(|| stats[i].id.cmp(&stats[j].id))
    });
    Ok(Scores { rows, order })
}

pub fn rank(
    catalog: serde_json::Value,
    stats: serde_json::Value,
    state: serde_json::Value,
) -> Result<serde_json::Value, String> {
    if catalog.get("cards").is_none() || !stats.is_array() || state.get("role").is_none() {
        return Err(invalid("强化"));
    }
    require(
        &state,
        &["gear", "selected", "allowed", "pressure", "locked", "style"],
    )?;
    data(&rate(
        &read(catalog, "强化")?,
        &read::<Vec<Sample>>(stats, "强化")?,
        &read(state, "强化")?,
    )?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn threat_boundaries_and_decimal_rounding() -> Outcome<()> {
        assert_eq!(fed(10, [5, 0, 0], 11.), 1.35);
        assert!(fed(10, [5, 0, 0], 11.5) < 1.35);
        assert_eq!(fed(10, [0, 100, 0], 10.), 0.6);
        assert_eq!(fed(10, [100, 0, 0], 10.), 1.8);
        assert_eq!(decimal(2.675, 2)?, 2.67);
        assert_eq!(decimal(2.125, 2)?, 2.12);
        let empty = assess(json!([]))?;
        assert_eq!(empty["ratio_ad"], 0.5);
        assert_eq!(empty["scores"]["heal"], 0);
        assert!(assess(json!([{}])).is_err());
        Ok(())
    }

    #[test]
    fn sum_modes_at_half_points() {
        let values =
            [4400., 4800., 2050., 7900., 7850.].map(|v| (v, [if v < 5000. { 1. } else { 0. }; 4]));
        assert_eq!(score(&values, 27000., 0, true), 92);
        assert_eq!(score(&values, 27000., 0, false), 91);
    }

    #[test]
    fn tied_alerts_keep_team_order() -> Outcome<()> {
        let a = json!({"id":"1","name":"甲","level":11,"kda":[10,0,0],"prior":0.5,
            "heal":true, "shield":false, "tank":false, "items":[[1000,["ad","crit"]]]});
        let mut b = a.clone();
        b["id"] = json!("2");
        let out = assess(json!([a, b]))?;
        assert_eq!(out["fed_alerts"][0]["id"], "1");
        assert_eq!(out["enemies"][1]["inventory_gold"], 1000);
        assert_eq!(out["scores"]["heal"], 100);
        assert_eq!(out["scores"]["crit"], 97);
        Ok(())
    }

    #[test]
    fn simultaneous_signals_and_lock() -> Outcome<()> {
        let paths = json!([{"id":"a","anchors":["i"],"signals":["x"]},
                           {"id":"b","anchors":["i"],"signals":["y"]}]);
        let tied = choose(paths.clone(), vec!["i".into()], vec![], "auto".into())?;
        assert_eq!(tied, ["auto", "tie", ""]);
        let signal = choose(paths.clone(), vec![], vec!["y".into()], "auto".into())?;
        assert_eq!(signal, ["b", "card", "y"]);
        assert_eq!(
            choose(paths, vec![], vec!["y".into()], "a".into())?,
            ["a", "manual", ""]
        );
        Ok(())
    }

    #[test]
    fn reserve_owned_slots_and_check_conflicts() -> Outcome<()> {
        let rules = json!({"boots":["6"],"conflicts":{"7":["3"]},"destiny":["d"],"strong":[],
            "requirements":{},"cards":{},"bias":[]});
        let route = json!({"allowed":["1","2","3","4","5","6","7"],"core":["1","2"],
            "style":"","anchors":[],"destiny":["2"],"role_items":["5","4"],
            "counters":{"heal":["7","4"]},"boots":"6","popular":[]});
        let owned = vec!["3".into()];
        let out = plan(
            rules.clone(),
            route.clone(),
            owned,
            vec!["d".into()],
            vec!["heal".into()],
        )?;
        assert_eq!(out["slots"][0], json!(["3", "destiny", "owned", ""]));
        assert_eq!(out["slots"][2], json!(["4", "counter", "heal", ""]));
        let six = (1..=6).map(|n| n.to_string()).collect();
        let full = plan(rules, route, six, vec![], vec![])?;
        assert_eq!(full["slots"][5][0], "6");
        assert_eq!(full["slots"][6], Value::Null);
        Ok(())
    }

    #[test]
    fn reason_order_and_score_limits() {
        let out = explain(
            95,
            100,
            vec![(8, "甲".into()), (-8, "乙".into()), (10, "丙".into())],
        );
        assert_eq!(out.0, 100);
        assert_eq!(out.1, "丙 +10 · 甲 +8");
        assert_eq!(out.2, ["英雄样本 95", "甲 +8", "乙 -8", "丙 +10"]);
        assert_eq!(explain(2, 0, vec![(-7, "甲".into())]).0, 0);
        assert_eq!(explain(50, 0, vec![]).1, "暂无该英雄样本");
    }
}
