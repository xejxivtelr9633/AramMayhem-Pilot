//! The four pure functions in port.rs are also replayed by Rust Anything.
//! This binding keeps immutable per-patch tables on the Rust side between calls.

pub mod port;

#[cfg(feature = "extension")]
#[pyo3::pymodule]
mod _pilot {
    use super::port::{
        Catalog, Enemy, Route, Rules, Sample, State, Style, equipment, evaluate, rate, resolve,
    };
    use pyo3::{
        exceptions::{PyIndexError, PyKeyError, PyValueError},
        prelude::*,
        types::{PyDict, PyList},
    };
    use serde::de::DeserializeOwned;

    #[pymodule_export]
    const ABI: u32 = 1;

    enum Data {
        Styles(Vec<Style>),
        Rules(Rules),
        Route(Route),
        Catalog(Catalog),
        Samples(Vec<Sample>),
    }

    #[pyclass(frozen)]
    struct Table(Data);

    fn parse<T: DeserializeOwned>(text: &str) -> PyResult<T> {
        serde_json::from_str(text).map_err(|_| PyValueError::new_err("推荐数据格式无效"))
    }

    fn wrong_table() -> PyErr {
        PyValueError::new_err("推荐数据类型不匹配")
    }

    #[pyfunction]
    fn prepare(kind: &str, text: &str) -> PyResult<Table> {
        Ok(Table(match kind {
            "styles" => Data::Styles(parse(text)?),
            "rules" => Data::Rules(parse(text)?),
            "route" => Data::Route(parse(text)?),
            "catalog" => Data::Catalog(parse(text)?),
            "samples" => Data::Samples(parse(text)?),
            _ => return Err(wrong_table()),
        }))
    }

    fn error(message: String) -> PyErr {
        if let Some(text) = message.strip_prefix("IndexError: ") {
            PyIndexError::new_err(text.to_owned())
        } else if let Some(text) = message.strip_prefix("KeyError: ") {
            PyKeyError::new_err(text.trim_matches('\'').to_owned())
        } else {
            PyValueError::new_err(message.trim_start_matches("ValueError: ").to_owned())
        }
    }

    #[derive(FromPyObject)]
    enum Price {
        Whole(i64),
        Float(f64),
    }

    #[derive(FromPyObject)]
    #[pyo3(from_item_all)]
    struct Opponent {
        id: Option<String>,
        name: String,
        level: u32,
        kda: [u32; 3],
        prior: f64,
        heal: bool,
        shield: bool,
        tank: bool,
        items: Vec<(Price, Vec<String>)>,
    }

    impl TryFrom<Opponent> for Enemy {
        type Error = PyErr;
        fn try_from(e: Opponent) -> PyResult<Self> {
            let mut items = Vec::with_capacity(e.items.len());
            for (gold, tags) in e.items {
                let price = match gold {
                    Price::Whole(n) => n.into(),
                    Price::Float(n) => serde_json::Number::from_f64(n)
                        .ok_or_else(|| PyValueError::new_err("装备价格异常"))?,
                };
                items.push((price, tags));
            }
            Ok(Self {
                id: e.id,
                name: e.name,
                level: e.level,
                kda: e.kda,
                prior: e.prior,
                heal: e.heal,
                shield: e.shield,
                tank: e.tank,
                items,
            })
        }
    }

    #[pyfunction]
    fn assess(
        py: Python<'_>,
        enemies: Vec<Opponent>,
        compensated: bool,
    ) -> PyResult<Bound<'_, PyDict>> {
        let input = enemies
            .into_iter()
            .map(Enemy::try_from)
            .collect::<PyResult<_>>()?;
        let report = evaluate(input, compensated).map_err(error)?;
        let out = PyDict::new(py);
        out.set_item("threat_ad", report.ad)?;
        out.set_item("threat_ap", report.ap)?;
        out.set_item("ratio_ad", report.ratio)?;
        let scores = PyDict::new(py);
        for (kind, score) in ["crit", "heal", "shield", "tank"]
            .into_iter()
            .zip(report.scores)
        {
            scores.set_item(kind, score)?;
        }
        out.set_item("scores", scores)?;
        let details = PyList::empty(py);
        for enemy in report.details {
            let row = PyDict::new(py);
            row.set_item("id", enemy.id)?;
            row.set_item("name", enemy.name)?;
            row.set_item("kda", enemy.kda)?;
            row.set_item("fed_weight", enemy.fed_weight)?;
            row.set_item("fed", enemy.fed)?;
            row.set_item("level", enemy.level)?;
            if let Some(gold) = enemy.inventory_gold.as_i64() {
                row.set_item("inventory_gold", gold)?;
            } else if let Some(gold) = enemy.inventory_gold.as_u64() {
                row.set_item("inventory_gold", gold)?;
            } else {
                row.set_item("inventory_gold", enemy.inventory_gold.as_f64())?;
            }
            row.set_item("power", enemy.power)?;
            details.append(row)?;
        }
        let alerts = PyList::empty(py);
        for index in report.alerts {
            alerts.append(details.get_item(index)?)?;
        }
        out.set_item("fed_alerts", alerts)?;
        out.set_item("enemies", details)?;
        Ok(out)
    }

    #[pyfunction]
    fn choose(
        routes: &Table,
        owned: Vec<String>,
        selected: Vec<String>,
        locked: &str,
    ) -> PyResult<Vec<String>> {
        let Data::Styles(routes) = &routes.0 else {
            return Err(wrong_table());
        };
        Ok(resolve(routes, &owned, &selected, locked))
    }

    #[pyfunction]
    fn plan<'py>(
        py: Python<'py>,
        rules: &Table,
        route: &Table,
        owned: Vec<String>,
        selected: Vec<String>,
        counters: Vec<String>,
    ) -> PyResult<Bound<'py, PyDict>> {
        let (Data::Rules(rules), Data::Route(route)) = (&rules.0, &route.0) else {
            return Err(wrong_table());
        };
        let result = equipment(rules, route, &owned, &selected, &counters).map_err(error)?;
        let out = PyDict::new(py);
        out.set_item("tags", result.tags)?;
        out.set_item("slots", result.slots)?;
        Ok(out)
    }

    #[pyfunction]
    fn rank<'py>(
        py: Python<'py>,
        catalog: &Table,
        stats: &Table,
        state: &str,
    ) -> PyResult<Bound<'py, PyDict>> {
        let (Data::Catalog(catalog), Data::Samples(stats)) = (&catalog.0, &stats.0) else {
            return Err(wrong_table());
        };
        let snapshot: State = parse(state)?;
        let scores = rate(catalog, stats, &snapshot).map_err(error)?;
        let out = PyDict::new(py);
        let rows = PyList::empty(py);
        for (score, reason, factors) in scores.rows {
            let row = PyList::empty(py);
            row.append(score)?;
            row.append(reason)?;
            row.append(factors)?;
            rows.append(row)?;
        }
        out.set_item("rows", rows)?;
        out.set_item("order", scores.order)?;
        Ok(out)
    }
}
