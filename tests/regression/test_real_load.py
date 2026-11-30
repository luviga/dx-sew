"""Fitted real load, weights by real load and the number of representatives (decision K85), on small made-up tables."""

import numpy as np
import pandas as pd
import pytest

from dxsew.frame import error_curve as ec
from dxsew.frame import real_load as rl
from dxsew.frame import representatives as rep
from dxsew.frame import sample_order as so

GROUPS_RULE = {"features": ["log(customers)", "log(load_kw)", "com_kw_share"], "scaling": "frame_z", "cap": 40}
SETTINGS = {"groups": GROUPS_RULE, "representatives": {"eligible": "all", "real_load_terms": ["stratum", "features"]}}
CURVE_BLOCK = {"sample_seed": 5, "bootstrap_draws": 50, "band": [0.05, 0.95]}
RULE = "ward_drop"
STEPS = 24
ZERO = 1e-12


def features(seed=11, sizes=(("A", 14), ("B", 10), ("C", 6))):
    rng = np.random.default_rng(seed)
    rows = []
    for stratum, count in sizes:
        for i in range(count):
            customers = int(rng.integers(5, 3000))
            rows.append({"stratum": stratum, "feeder": f"{stratum.lower()}--f{i:02d}", "customers": customers,
                         "loads": customers + int(rng.integers(0, 50)),
                         "load_kw": float(customers * rng.uniform(1.0, 9.0)),
                         "com_kw_share": float(rng.uniform(0.0, 1.0)), "line_km": float(rng.uniform(1.0, 80.0)),
                         "runnable_alone": True})
    return pd.DataFrame(rows)


def curves_for(table, level, seed=3):
    """Curves whose yearly mean is ``level`` times ``load_kw``; each feeder its own shape."""
    rng = np.random.default_rng(seed)
    names = sorted(table["feeder"])
    load = table.set_index("feeder")["load_kw"]
    shapes = rng.uniform(0.2, 2.0, size=(len(names), STEPS))
    shapes /= shapes.mean(axis=1, keepdims=True)
    matrix = shapes * (level.reindex(names).to_numpy() * load.reindex(names).to_numpy())[:, None]
    return names, matrix


def linear_level(table, noise=0.0, seed=5):
    """A level that is linear in the terms of the fit, plus noise."""
    strata, _, _ = rep.prepare(table, GROUPS_RULE, "all")
    terms = rl.design(strata, SETTINGS["representatives"]["real_load_terms"])
    # Strata A, B and C, then the three scaled features; every level stays well above 0.
    coefficients = np.array([0.30, 0.25, 0.20, 0.03, -0.02, 0.01])
    rng = np.random.default_rng(seed)
    return pd.Series(terms.to_numpy() @ coefficients + noise * rng.normal(size=len(terms)), index=terms.index)


def ordered(table):
    strata, in_grouping, _ = rep.prepare(table, GROUPS_RULE, "all")
    result = rep.sequence(strata, RULE, len(in_grouping))
    return rep.group_table(result["rows"]), rep.label_table(RULE, result)


def test_fit_recovers_a_level_linear_in_the_terms():
    table = features()
    level = linear_level(table)
    names, matrix = curves_for(table, level)
    sample = list(table["feeder"])[::2]
    found = rl.fitted(table, SETTINGS, names, matrix, sample)
    assert list(found["terms"].columns[:3]) == ["A", "B", "C"]
    assert found["fit"]["r_squared"] == pytest.approx(1.0, abs=1e-9)
    assert found["fit"]["feeders"] == sorted(sample)
    assert np.allclose(found["predicted_level"].reindex(level.index), level, atol=1e-9)
    load = table.set_index("feeder")["load_kw"]
    assert np.allclose(found["fitted_real_kw"], found["predicted_level"] * load.reindex(found["predicted_level"].index))


def test_weights_times_real_loads_add_to_the_fitted_real_load():
    table = features()
    level = linear_level(table, noise=0.005)
    names, matrix = curves_for(table, level)
    found = rl.fitted(table, SETTINGS, names, matrix, list(table["feeder"])[1::2])
    groups, labels = ordered(table)
    total = float(found["fitted_real_kw"].sum())
    real, last = rl.real_table(groups, labels, found["fitted_real_kw"], found["levels"], total)
    assert last == {RULE: len(table)}
    sums = (real["weight"] * real["representative_real_kw"]).groupby(real["n"]).sum()
    assert ((sums / total - 1.0).abs() <= 1e-12).all()
    assert ((real.groupby("n")["real_share"].sum() - 1.0).abs() <= 1e-12).all()
    # A group of one feeder that is its own representative has the weight of its fitted over its real load.
    full = real[real["n"] == len(table)].set_index("representative")
    assert np.allclose(full["weight"], (found["fitted_real_kw"] / found["levels"]["real_kw"]).reindex(full.index))


def test_steps_stop_where_a_representative_has_no_curve():
    table = features()
    level = linear_level(table, noise=0.005)
    names, matrix = curves_for(table, level)
    groups, labels = ordered(table)
    found = rl.fitted(table, SETTINGS, names, matrix, names)
    first_missing = groups.sort_values("since_n").drop_duplicates("representative")
    dropped = first_missing[first_missing["since_n"] > groups["n"].min()].iloc[0]
    keep = [i for i, name in enumerate(names) if name != dropped["representative"]]
    levels = rl.levels([names[i] for i in keep], matrix[keep], table.set_index("feeder")["load_kw"])
    real, last = rl.real_table(groups, labels, found["fitted_real_kw"], levels, float(found["fitted_real_kw"].sum()))
    assert last[RULE] == int(dropped["since_n"]) - 1
    assert real["n"].max() == last[RULE]


def test_energy_error_is_the_same_at_every_n_and_equals_the_fit_error():
    table = features()
    level = linear_level(table, noise=0.01)
    names, matrix = curves_for(table, level)
    sample = list(table["feeder"])[::3]
    found = rl.fitted(table, SETTINGS, names, matrix, sample)
    groups, labels = ordered(table)
    sized = rl.real_sizes(groups, found["levels"])
    shares = ec.stratum_shares(groups, RULE)
    assigned = ec.assignments(labels, sized, RULE, sample)
    built = ec.build_curve(assigned, found["fitted_real_kw"], names, matrix, shares, CURVE_BLOCK, len(table), 7)
    area = built["curve"][built["curve"]["scope"] == ec.AREA_SCOPE]
    load = table.set_index("feeder")["load_kw"]
    stratum = table.set_index("feeder")["stratum"]
    fit_error = rl.energy_error(load, found["levels"]["level"].loc[found["fit"]["feeders"]], found["predicted_level"],
                                stratum, shares, "area")[0]["error_energy"]
    assert abs(fit_error) > 1e-6
    assert (area["error_energy"] - fit_error).abs().max() <= 1e-12


def test_number_of_record_is_the_smallest_n_at_or_below_the_limit():
    largest = pd.DataFrame({"rule": RULE, "n": [3, 4, 5, 6, 7], "stratum": "A", "group": [1, 2, 1, 3, 2],
                            "representative": ["a", "b", "c", "d", "e"],
                            "real_share": [0.8, 0.34, 0.33, 0.2, 0.3]})
    record = rl.number_of_record(largest, {"largest_share_limit": 0.33, "top_up_share_limit": 0.25}, {RULE: 7})
    at = record.set_index("limit_key")
    assert at.loc["largest_share_limit", "n"] == 5 and at.loc["largest_share_limit", "representative"] == "c"
    assert at.loc["top_up_share_limit", "n"] == 6
    never = rl.number_of_record(largest, {"largest_share_limit": 0.1}, {RULE: 7})
    assert never["n"].isna().all()


def test_largest_share_picks_the_largest_group():
    real = pd.DataFrame({"rule": RULE, "n": [2, 2, 3, 3, 3], "stratum": ["A", "B", "A", "A", "B"],
                         "group": [1, 1, 1, 2, 1], "representative": ["a", "b", "a", "c", "b"],
                         "real_share": [0.6, 0.4, 0.3, 0.3, 0.4]})
    top = rl.largest_shares(real).set_index("n")
    assert top.loc[2, "representative"] == "a" and top.loc[3, "representative"] == "b"


def test_a_zero_or_negative_predicted_level_stops():
    with pytest.raises(ValueError, match="zero, negative"):
        rl.check_positive(pd.Series([0.3, 0.0], index=["x", "y"]))
    with pytest.raises(ValueError, match="zero, negative"):
        rl.check_positive(pd.Series([0.3, -0.1], index=["x", "y"]))
    table = features()
    names = sorted(table["feeder"])
    with pytest.raises(ValueError, match="zero, negative"):
        rl.fitted(table, SETTINGS, names, np.zeros((len(names), STEPS)), names)


def test_halves_are_the_odd_and_even_ranks():
    sample = pd.DataFrame({"feeder": ["a", "b", "c", "d", "e"], "rank": [1, 2, 3, 4, 7]})
    split = rl.halves(sample, ["a", "b", "c", "d", "e"])
    assert split == {"odd_ranks": ["a", "c", "e"], "even_ranks": ["b", "d"]}
    with pytest.raises(ValueError):
        rl.halves(sample, ["a", "z"])


def test_settings_are_checked():
    with pytest.raises(ValueError):
        rl.check_terms(["stratum", "constant"])
    with pytest.raises(ValueError):
        rl.check_terms([])
    with pytest.raises(ValueError):
        rl.check_limits({"largest_share_limit": 0.0, "top_up_share_limit": 0.25})
    assert rl.check_limits({"largest_share_limit": 0.33, "top_up_share_limit": 0.25}) == {
        "largest_share_limit": 0.33, "top_up_share_limit": 0.25}
    assert rl.REAL_WEIGHT in rep.WEIGHT_RULES


def test_sample_numbers_per_stratum():
    order = pd.DataFrame({"stratum": ["A"] * 6 + ["B"] * 6 + ["C"] * 2, "rank": list(range(1, 7)) * 2 + [1, 2],
                          "feeder": [f"f{i}" for i in range(14)]})
    found = so.first_of_order(order, 3, {"B": 5})
    assert found.groupby("stratum").size().to_dict() == {"A": 3, "B": 5, "C": 2}
    assert so.first_of_order(order, 3).groupby("stratum").size().to_dict() == {"A": 3, "B": 3, "C": 2}
    block = {"order_rule": RULE, "sample_per_stratum": 3, "sample_per_stratum_by_stratum": {"B": 0},
             "bootstrap_draws": 1, "power_flow_cap": 1, "band": [0.05, 0.95], "stop_gain": 0.01, "report_gains": []}
    representatives_block = {"order_rules": [RULE], "eligible": "all", "weight": "real_load_share",
                             "head_start_weights": [], "max_representatives": 3}
    with pytest.raises(ValueError, match="sample_per_stratum_by_stratum"):
        so.check_block(block, representatives_block)
