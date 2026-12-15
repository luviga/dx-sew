"""The substation check: feeder ratios, summed curves and the units by the coupling's rule, on small tables."""

import numpy as np
import pandas as pd
import pytest

from dxsew import config
from dxsew.assembly import substation_check as check

RULE = {"substation_limit_percent": 100, "sizing_percent": 75, "ratio_sum_tolerance": 1.0e-9,
        "curve_sum_tolerance": 1.0e-9}
GROUPS = pd.DataFrame({"feeder": ["s1--a", "s1--b", "s2--c", "s2--d", "s3--e"],
                       "stratum": ["U", "U", "U", "R", "R"], "group": [1, 1, 1, 1, 1]})
REPRESENTATIVES = pd.DataFrame({"stratum": ["U", "R"], "group": [1, 1], "representative": ["s1--a", "s3--e"],
                                "representative_real_kw": [100.0, 50.0], "weight": [6.0, 3.0]})
REAL = pd.DataFrame({"feeder": ["s1--a", "s1--b", "s2--c", "s2--d", "s3--e"],
                     "fitted_real_kw": [100.0, 200.0, 300.0, 100.0, 50.0]})
RATINGS = pd.DataFrame({"subregion": ["A", "A", "B", "B"], "substation": ["s1", "s2", "s3", "s4"],
                        "units": [1, 2, 1, 0], "rating_kva": [1000.0, 2000.0, 400.0, float("nan")],
                        "largest_unit_kva": [1000.0, 1000.0, 400.0, float("nan")]})


def curves() -> pd.DataFrame:
    rows = []
    shapes = {"s1--a": {"summer": [(300.0, 0.0), (400.0, 300.0)], "winter": [(100.0, 0.0), (200.0, 0.0)]},
              "s3--e": {"summer": [(10.0, 0.0), (20.0, 0.0)], "winter": [(400.0, 0.0), (30.0, 0.0)]}}
    for name, seasons in shapes.items():
        for season, steps in seasons.items():
            for step, (kw, kvar) in enumerate(steps, start=1):
                rows.append({"pass": "p", "representative": name, "season": season, "mix": "stress", "step": step,
                             "kw": kw, "kvar": kvar})
    return pd.DataFrame(rows)


@pytest.fixture()
def ratios():
    return check.feeder_ratios(GROUPS, REPRESENTATIVES, REAL)


def test_a_feeder_ratio_is_its_fitted_real_load_over_its_representatives_real_load(ratios):
    table = ratios.set_index("feeder")
    assert table.loc["s1--b", "ratio"] == 2.0 and table.loc["s1--b", "representative"] == "s1--a"
    assert table.loc["s2--d", "ratio"] == 2.0 and table.loc["s2--d", "representative"] == "s3--e"
    assert table.loc["s2--c", "substation"] == "s2"
    gate = check.ratio_gate(ratios, REPRESENTATIVES, 1.0e-9).set_index("representative")
    assert gate.loc["s1--a", "ratio_sum"] == 6.0 and gate["within_tolerance"].all()
    assert ratios["ratio"].sum() == REPRESENTATIVES["weight"].sum()


def test_the_ratio_gate_fails_when_a_weight_differs(ratios):
    wrong = REPRESENTATIVES.assign(weight=[6.5, 3.0])
    gate = check.ratio_gate(ratios, wrong, 1.0e-9).set_index("representative")
    assert not gate.loc["s1--a", "within_tolerance"] and gate.loc["s3--e", "within_tolerance"]


def test_a_feeder_without_a_representative_stops():
    more = pd.concat([GROUPS, pd.DataFrame({"feeder": ["s3--z"], "stratum": ["X"], "group": [9]})])
    with pytest.raises(ValueError):
        check.feeder_ratios(more, REPRESENTATIVES, REAL)


def test_substation_ratios_sum_the_feeders_of_a_substation_per_representative(ratios):
    shares = check.substation_ratios(ratios, RATINGS).set_index(["substation", "representative"])
    assert shares.loc[("s1", "s1--a"), "ratio"] == 3.0 and shares.loc[("s1", "s1--a"), "feeders"] == 2
    assert shares.loc[("s2", "s1--a"), "ratio"] == 3.0 and shares.loc[("s2", "s3--e"), "ratio"] == 2.0
    assert shares.loc[("s3", "s3--e"), "subregion"] == "B"


def test_units_follow_the_rule_of_the_coupling():
    args = dict(limit_percent=100, sizing_percent=75, percent=100)
    assert check.units_needed(999.0, 1000.0, 1, 1000.0, **args) == {"over": False, "units_in_all": 1, "units_added": 0}
    assert check.units_needed(1000.0, 1000.0, 1, 1000.0, **args)["units_added"] == 0
    # over: ceil(1001 / 750) = 2 units in all
    assert check.units_needed(1001.0, 1000.0, 1, 1000.0, **args) == {"over": True, "units_in_all": 2, "units_added": 1}
    # over with two units of 1000 kVA: ceil(2300 / 750) = 4
    assert check.units_needed(2300.0, 2000.0, 2, 1000.0, **args)["units_in_all"] == 4
    # the largest unit sets the size: 2 x 500 + 1 x 1000, peak 2100 over 2000: ceil(2100 / 750) = 3 = existing
    assert check.units_needed(2100.0, 2000.0, 3, 1000.0, **args) == {"over": True, "units_in_all": 3, "units_added": 0}


def test_a_substation_peak_is_the_highest_apparent_power_over_both_days(ratios):
    shares = check.substation_ratios(ratios, RATINGS)
    table, gate = check.check_mix(curves(), shares, RATINGS, REPRESENTATIVES, RULE, ["s3--e"], ["summer", "winter"],
                                  100)
    table = table.set_index("substation")
    # s1: 3 x (400 kW, 300 kvar) = 1200 kW, 900 kvar = 1500 kVA in summer step 2
    assert table.loc["s1", "peak_kva"] == pytest.approx(1500.0)
    assert (table.loc["s1", "peak_season"], table.loc["s1", "peak_step"]) == ("summer", 2)
    assert table.loc["s1", "over"] and table.loc["s1", "units_in_all"] == 2 and table.loc["s1", "units_added"] == 1
    # s2: 3 x a + 2 x e; summer step 2: (1240, 900) = 1532.2 kVA; winter step 1: 300 + 800 = 1100
    assert table.loc["s2", "peak_kva"] == pytest.approx(np.hypot(1240.0, 900.0))
    assert not table.loc["s2", "over"] and table.loc["s2", "units_added"] == 0
    # s3: the winter day of its representative, 400 kW against 400 kVA: not over
    assert table.loc["s3", "peak_kva"] == pytest.approx(400.0) and table.loc["s3", "peak_season"] == "winter"
    assert table.loc["s3", "units_added"] == 0
    # without s3--e: s2 keeps 3 x a, s3 has nothing
    assert table.loc["s2", "peak_kva_without"] == pytest.approx(1500.0)
    assert table.loc["s3", "peak_kva_without"] == 0.0 and table.loc["s3", "units_added_without"] == 0
    # s4 has no unit in its files: no check, and no feeder
    assert not table.loc["s4", "checked"] and table.loc["s4", "units_added"] == "" and table.loc["s4", "feeders"] == 0
    assert len(table) == len(RATINGS)
    assert gate["within_tolerance"] and gate["steps"] == 4
    assert gate["sum_of_substation_kw_at_peak"] == pytest.approx(6.0 * 400.0 + 3.0 * 20.0)


def test_a_missing_head_curve_stops(ratios):
    shares = check.substation_ratios(ratios, RATINGS)
    part = curves()
    part = part[~((part["representative"] == "s3--e") & (part["season"] == "winter"))]
    with pytest.raises(ValueError):
        check.check_mix(part, shares, RATINGS, REPRESENTATIVES, RULE, [], ["summer", "winter"], 100)


def test_check_pass_gives_one_row_per_mix_and_substation(ratios):
    shares = check.substation_ratios(ratios, RATINGS)
    both = pd.concat([curves(), curves().assign(mix="baseline")])
    table, gates = check.check_pass(both, shares, RATINGS, REPRESENTATIVES, RULE, [], ["summer", "winter"], 100)
    assert len(table) == 2 * len(RATINGS) and gates["mix"].tolist() == ["stress", "baseline"]


def test_the_setup_holds_the_two_percentages_of_the_coupling():
    rule = config.load_setup()["substation_check"]
    assert rule["substation_limit_percent"] == 100 and rule["sizing_percent"] == 75
    assert rule["curves_assumption"].startswith("ASSUMPTION: every feeder of a group follows")


FEATURES = pd.DataFrame({"feeder": ["s1--a", "s1--b", "s2--c", "s2--d", "s3--e"],
                         "customers": [10, 20, 30, 40, 50]})


def test_substation_ratios_sum_the_customers_of_the_frame_per_substation_and_representative(ratios):
    shares = check.substation_ratios(check.attach_customers(ratios, FEATURES), RATINGS)
    shares = shares.set_index(["substation", "representative"])
    assert shares.loc[("s1", "s1--a"), "customers"] == 30 and shares.loc[("s2", "s1--a"), "customers"] == 30
    assert shares.loc[("s2", "s3--e"), "customers"] == 40 and shares.loc[("s3", "s3--e"), "customers"] == 50
    assert shares["customers"].sum() == FEATURES["customers"].sum()
    assert "customers" not in check.substation_ratios(ratios, RATINGS)


def test_a_feeder_without_a_row_of_features_stops(ratios):
    with pytest.raises(ValueError):
        check.attach_customers(ratios, FEATURES[FEATURES["feeder"] != "s2--d"])


def test_the_two_peaks_of_the_area_with_and_without_a_representative(ratios):
    shares = check.substation_ratios(ratios, RATINGS)
    table, gate = check.check_mix(curves(), shares, RATINGS, REPRESENTATIVES, RULE, ["s3--e"], ["summer", "winter"],
                                  100)
    # sum of the curves by step: summer 1830 and 2460, winter 1800 and 1290 kW
    assert gate["area_peak_kw"] == pytest.approx(2460.0)
    assert gate["area_peak_kw"] == pytest.approx(gate["sum_of_substation_kw_at_peak"])
    # own peaks: s1 1200 kW (summer 2), s2 1240 kW (summer 2), s3 400 kW (winter 1), s4 nothing
    assert gate["own_peaks_sum_kw"] == pytest.approx(1200.0 + 1240.0 + 400.0)
    assert gate["own_peaks_sum_kw"] == pytest.approx(table["peak_kw"].sum())
    # without s3--e: s1 and s2 each 3 x a, s3 nothing
    assert gate["area_peak_kw_without"] == pytest.approx(6.0 * 400.0)
    assert gate["own_peaks_sum_kw_without"] == pytest.approx(1200.0 + 1200.0)
    assert gate["own_peaks_sum_kw_without"] == pytest.approx(table["peak_kw_without"].sum())


def test_area_peaks_of_curves_given_by_hand():
    kw = np.array([[1.0, 5.0, 2.0], [4.0, 1.0, 2.0]])
    assert check.area_peaks(kw, np.array([5.0, 4.0])) == {"area_peak_kw": 6.0, "own_peaks_sum_kw": 9.0}
    assert check.area_peaks(kw, np.array([5.0, 4.0]), "_without")["area_peak_kw_without"] == 6.0
