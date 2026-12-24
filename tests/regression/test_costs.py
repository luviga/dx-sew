"""The price file, the price of an item, present values and the cost tables. No test opens the network."""

import io

import openpyxl
import pandas as pd
import pytest

from dxsew import config
from dxsew.costs import items, present_value, prices, tables

PERMALINK_START = "https://github.com/NatLabRockies/disco/blob/"


@pytest.fixture(scope="module")
def settings():
    return config.load_setup()


@pytest.fixture(scope="module")
def rule(settings):
    return settings["costs"]


@pytest.fixture(scope="module")
def price_table(settings, rule):
    return prices.read_prices(prices.price_path(settings), rule["prices"])


# ---------------------------------------------------------------- the price file

def test_every_row_of_the_price_file_has_a_price_a_unit_the_permalink_a_sheet_and_a_row(settings, rule):
    table = pd.read_csv(prices.price_path(settings))
    assert len(table) > 0
    assert list(table.columns) == list(prices.COLUMNS)
    assert table["price"].notna().all() and (table["price"] > 0).all()
    assert table["unit"].isin(["USD/m", "USD/unit"]).all()
    assert (table["source"] == rule["prices"]["permalink"]).all()
    assert table["source"].str.startswith(PERMALINK_START).all()
    assert table["sheet"].isin([rule["prices"]["line_sheet"], rule["prices"]["transformer_sheet"]]).all()
    assert (table["row"] >= 2).all() and not table.duplicated(["sheet", "row"]).any()


def test_the_price_file_holds_the_line_rows_of_every_phase_count_and_both_kinds(price_table, rule):
    lines = price_table[price_table["category"] == prices.LINE]
    assert set(lines["kind"]) == set(rule["prices"]["line_kinds"].values())
    assert set(lines["phases"]) == {1, 2, 3}
    new = lines[lines["kind"] == rule["prices"]["line_kinds"]["new"]]
    assert len(new[new["phases"] == 1]) > 0 and len(new[new["phases"] == 2]) > 0
    assert set(lines["construction"]) == set(rule["prices"]["constructions"].values())
    assert set(lines["level"]) == {"lv", "mv"}
    units = price_table[price_table["category"] == prices.TRANSFORMER]
    assert (units["secondary_kv"] < units["voltage_kv"]).all()
    assert {150.0, 300.0} <= set(units["kva"])


def _workbook() -> bytes:
    book = openpyxl.Workbook()
    lines = book.active
    lines.title = "lines"
    lines.append(["upgrade_type", "phases", "voltage_kV", "ampere_rating", "line_placement", "cost_per_m", "cost_units"])
    lines.append(["new_line", 2, 0.12, 115, "overhead", 1017.5, "USD"])
    lines.append(["reconductored_line", 3, 7.2, 325, "overhead", 820.25, "USD"])
    units = book.create_sheet("transformers")
    units.append(["phases", "primary_kV", "secondary_kV", "num_windings", "rated_kVA", "cost", "cost_units"])
    units.append([1, 7.2, 0.12, 3, 25, 6600, "USD/unit"])
    units.append([3, 12.47, 12.47, 2, 10000, 178100, "USD/unit"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_build_copies_the_cells_and_leaves_out_rows_with_equal_voltages(rule):
    table = prices.build(_workbook(), rule["prices"])
    assert len(table) == 3
    first = table.iloc[0]
    assert (first["category"], first["kind"], first["phases"], first["ampacity"]) == ("line", "new_line", 2, 115)
    assert first["price"] == 1017.5 and first["unit"] == "USD/m" and first["row"] == 2 and first["sheet"] == "lines"
    assert table.iloc[1]["row"] == 3 and table.iloc[1]["price"] == 820.25
    unit = table.iloc[2]
    assert (unit["category"], unit["kva"], unit["price"], unit["unit"], unit["row"]) == \
        ("transformer", 25, 6600, "USD/unit", 2)
    assert (table["source"] == rule["prices"]["permalink"]).all()


def test_check_stops_on_a_row_without_a_price(rule):
    table = prices.build(_workbook(), rule["prices"])
    table.loc[0, "price"] = None
    with pytest.raises(ValueError):
        prices.check(table)


# ---------------------------------------------------------------- the row of an item

def test_line_row_takes_the_smallest_ampacity_at_or_above(price_table, rule):
    rebuilt = rule["prices"]["line_kinds"]["rebuilt"]
    row = prices.line_row(price_table, rebuilt, "lv", 2, "overhead", 200.0, 0.12)
    assert row["ampacity"] == 205 and row["construction"] == "overhead" and row["kind"] == rebuilt
    exact = prices.line_row(price_table, rebuilt, "lv", 2, "overhead", 205.0, 0.12)
    assert exact["row"] == row["row"]


def test_line_row_takes_the_largest_ampacity_when_none_is_above(price_table, rule):
    new = rule["prices"]["line_kinds"]["new"]
    rows = price_table[(price_table["kind"] == new) & (price_table["level"] == "lv") & (price_table["phases"] == 2)
                       & (price_table["construction"] == "overhead")]
    row = prices.line_row(price_table, new, "lv", 2, "overhead", 5000.0, 0.12)
    assert row["ampacity"] == rows["ampacity"].max()


def test_line_row_takes_the_nearest_voltage_among_equal_ampacities(price_table, rule):
    new = rule["prices"]["line_kinds"]["new"]
    low = prices.line_row(price_table, new, "mv", 3, "overhead", 960.0, 4.0)
    high = prices.line_row(price_table, new, "mv", 3, "overhead", 960.0, 34.5)
    assert low["ampacity"] == high["ampacity"] == 960
    assert low["voltage_kv"] == 4.157 and high["voltage_kv"] == 39.837
    unknown = prices.line_row(price_table, new, "mv", 3, "overhead", 960.0, None)
    assert unknown["ampacity"] == 960


def test_line_row_is_none_without_a_row_of_the_level_phases_and_construction(price_table, rule):
    assert prices.line_row(price_table, rule["prices"]["line_kinds"]["new"], "lv", 1, "overhead", 100.0, 0.12) is None


def test_transformer_row_takes_the_same_kva_or_the_next_larger(price_table):
    same = prices.transformer_row(price_table, 1, 50.0, 7.2, 0.12)
    assert (same["kva"], same["voltage_kv"], same["price"]) == (50, 7.2, 7000)
    larger = prices.transformer_row(price_table, 1, 37.5, 14.434, 0.12)
    assert (larger["kva"], larger["voltage_kv"]) == (50, 14.434)
    three = prices.transformer_row(price_table, 3, 300.0, 25.0, 0.48)
    assert (three["kva"], three["voltage_kv"], three["price"]) == (300, 25.0, 17300)
    assert prices.transformer_row(price_table, 1, 1.0e6, 7.2, 0.12) is None


# ---------------------------------------------------------------- the price of an item

def test_the_escalation_factor_is_the_ratio_of_the_two_index_values_of_the_series_of_the_kind(rule):
    assert rule["escalation"] == "item_ppi" and rule["dollar_year"]["price_year"] == 2022
    assert items.escalation_factor(rule, "transformer") == pytest.approx(352.944 / 312.641)
    assert items.escalation_factor(rule, "line") == pytest.approx(399.406 / 355.619)
    assert items.escalation_factor(rule, "feeder") == items.escalation_factor(rule, "line")
    assert items.escalation_factor(rule, "regulator_bank") == items.escalation_factor(rule, "transformer")
    consumer = tables.with_settings(rule, escalation="cpi_u")
    for kind in ("line", "feeder", "transformer", "regulator_bank"):
        assert items.escalation_factor(consumer, kind) == pytest.approx(321.943 / 292.655)
    assert round(items.escalation_factor(consumer, "line"), 4) == 1.1001
    assert items.escalation_factor(rule, "transformer", 2025) == 1.0
    assert items.escalation_factor(rule, "transformer", 2018) == pytest.approx(352.944 / 191.6)


def _line(**values):
    item = {"step": "reconductor", "element": "l(a-b)", "was": "CODE_A", "now": "CODE_B", "count_before": 1,
            "count": 1, "length_m": 100.0, "kva": "", "level": "lv", "phases": 2, "construction": "OH",
            "ampacity": 205.0, "voltage_kv": 0.12, "primary_kv": "", "secondary_kv": ""}
    item.update(values)
    return item


def test_a_rebuilt_line_takes_the_rebuilt_price_per_metre(price_table, rule):
    factor = items.escalation_factor(rule, "line")
    row = prices.line_row(price_table, rule["prices"]["line_kinds"]["rebuilt"], "lv", 2, "overhead", 205.0, 0.12)
    found = items.price_item(_line(), price_table, rule)
    assert found["priced"] and found["rebuilt_m"] == 100.0 and found["new_m"] == 0.0
    assert found["base_cost"] == pytest.approx(100.0 * row["price"] * factor)
    assert found["price_rows"] == f"lines:{int(row['row'])}" and found["price_unit"] == "USD/m"


def test_second_circuits_are_new_lines_and_a_rebuilt_line_with_one_more_circuit_pays_both(price_table, rule):
    factor = items.escalation_factor(rule, "line")
    kinds = rule["prices"]["line_kinds"]
    new = prices.line_row(price_table, kinds["new"], "lv", 2, "overhead", 205.0, 0.12)
    rebuilt = prices.line_row(price_table, kinds["rebuilt"], "lv", 2, "overhead", 205.0, 0.12)
    second = items.price_item(_line(was="CODE_B", count=3), price_table, rule)
    assert second["rebuilt_m"] == 0.0 and second["new_m"] == 200.0
    assert second["base_cost"] == pytest.approx(200.0 * new["price"] * factor)
    both = items.price_item(_line(count=2), price_table, rule)
    assert both["rebuilt_m"] == 100.0 and both["new_m"] == 100.0
    assert both["base_cost"] == pytest.approx(100.0 * (new["price"] + rebuilt["price"]) * factor)
    assert both["price_rows"].count(";") == 1


def test_a_new_feeder_is_a_new_three_phase_medium_voltage_line(price_table, rule):
    factor = items.escalation_factor(rule, "feeder")
    row = prices.line_row(price_table, rule["prices"]["line_kinds"]["new"], "mv", 3, "overhead", 525.0, 12.47)
    found = items.price_item(_line(step="new_feeder", was="l(open)", now="CODE_C", count_before=0, count=1,
                                   length_m=1000.0, level="lv", phases=1, ampacity=525.0, voltage_kv=12.47),
                             price_table, rule)
    assert found["priced"] and found["new_m"] == 1000.0
    assert found["base_cost"] == pytest.approx(1000.0 * row["price"] * factor)


def test_a_replaced_and_a_parallel_transformer(price_table, rule):
    factor = items.escalation_factor(rule, "transformer")
    base = {"step": "service_transformer", "element": "tr(a)", "length_m": "", "phases": 1, "primary_kv": 7.2,
            "secondary_kv": 0.12}
    replaced = items.price_item({**base, "was": 25.0, "now": 50.0, "count_before": 1, "count": 1, "kva": 50.0},
                                price_table, rule)
    assert replaced["units"] == 1.0 and replaced["base_cost"] == pytest.approx(7000 * factor)
    parallel = items.price_item({**base, "was": 50.0, "now": 50.0, "count_before": 1, "count": 3, "kva": 50.0},
                                price_table, rule)
    assert parallel["units"] == 2.0 and parallel["base_cost"] == pytest.approx(2 * 7000 * factor)
    assert parallel["price_unit"] == "USD/unit"


def test_a_regulator_a_moved_lateral_and_an_item_without_a_row(price_table, rule):
    regulator = items.price_item({"step": "regulator_rating", "element": "reg", "was": 100.0, "now": 200.0,
                                  "count_before": 1, "count": 1, "kva": 200.0}, price_table, rule)
    assert regulator["priced"] and regulator["base_cost"] == 452300.0 and regulator["escalation_factor"] == 1.0
    moved = items.price_item({"step": "rebalance_phases", "element": "bus", "was": 1, "now": 2}, price_table, rule)
    assert moved["priced"] and moved["base_cost"] == 0.0
    missing = items.price_item(_line(phases=1), price_table, rule)
    assert not missing["priced"] and missing["base_cost"] is None and "no rebuilt line row" in missing["price_note"]
    unknown = items.price_item({"step": "a_step_of_no_kind", "element": "l(a)", "was": "", "now": ""}, price_table,
                               rule)
    assert not unknown["priced"] and "no price rule" in unknown["price_note"]
    blank = items.price_item(_line(level="", phases="", construction="", ampacity=""), price_table, rule)
    assert not blank["priced"] and "catalog" in blank["price_note"]


def test_price_items_adds_the_cost_at_both_envelope_ends(price_table, rule):
    table = items.price_items(pd.DataFrame([_line(), _line(phases=1)]), price_table, rule)
    low, high = (items.envelope_column(end) for end in rule["envelope"])
    assert (low, high) == ("cost_at_0.71", "cost_at_1")
    assert table.loc[0, low] == pytest.approx(0.71 * table.loc[0, high])
    assert table.loc[0, high] == pytest.approx(table.loc[0, "base_cost"])
    assert pd.isna(table.loc[1, "base_cost"]) and not table.loc[1, "priced"]


# ---------------------------------------------------------------- present values

def test_present_value_of_wires_by_timing():
    cost, rate, years = 2000.0, 0.07, 20
    even = sum((cost / years) / (1 + rate) ** t for t in range(1, years + 1))
    assert present_value.wires(cost, rate, years, "even") == pytest.approx(even)
    assert present_value.wires(cost, rate, years, "early") == pytest.approx(cost / 1.07)
    assert present_value.wires(cost, rate, years, "late") == pytest.approx(cost / 1.07 ** 20)
    assert present_value.wires(cost, rate, years, "late") < even < present_value.wires(cost, rate, years, "early")
    assert present_value.wires(cost, 0.0, years, "even") == pytest.approx(cost)
    with pytest.raises(ValueError):
        present_value.wires(cost, rate, years, "never")


def test_present_value_of_a_programme_and_its_upper_value():
    cost, devices, rate, years = 100.0, 50.0, 0.07, 20
    ramp = sum(cost * devices * (t / years) / (1 + rate) ** t for t in range(1, years + 1))
    full = sum(cost * devices / (1 + rate) ** t for t in range(1, years + 1))
    assert present_value.programme(cost, devices, rate, years) == pytest.approx(ramp)
    assert present_value.programme(cost, devices, rate, years, full_count=True) == pytest.approx(full)
    assert ramp < full


def test_the_break_even_payment_spends_exactly_what_is_avoided():
    avoided, devices, rate, years = 1.0e6, 400.0, 0.07, 20
    payment = present_value.break_even(avoided, devices, rate, years)
    assert present_value.programme(payment, devices, rate, years) == pytest.approx(avoided)
    assert present_value.break_even(avoided, 0.0, rate, years) is None


# ---------------------------------------------------------------- the tables

REPS = ("f1", "f2")
WEIGHTS = pd.Series({"f1": 10.0, "f2": 4.0})


def _pass(strategy: str, scale: float) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Priced items, circuits and quantities of a small pass: two representatives, two seasons, one mix."""
    runs = [{"mix": "stress", "representative": rep, "season": season, "cars_controlled": 3 if rep == "f1" else 1,
             "homes_fuel_backup_or_storage": 5} for rep in REPS for season in ("summer", "winter")]
    cost = {("f1", "summer"): 100.0, ("f1", "winter"): 300.0, ("f2", "summer"): 50.0}
    priced = pd.DataFrame([{"mix": "stress", "representative": rep, "season": season, "base_cost": value * scale,
                            "priced": True} for (rep, season), value in cost.items()])
    quantities = pd.DataFrame([{**{key: run[key] for key in ("mix", "representative", "season")},
                                "last_voltage_low_over": 2 if run["season"] == "winter" else 1,
                                "last_voltage_high_over": 0} for run in runs])
    return priced, pd.DataFrame(runs), quantities


def test_a_representative_takes_the_larger_season_and_its_managed_devices(rule):
    priced, circuits, quantities = _pass("flex_limit", 1.0)
    table = tables.representative_costs("flex_limit", priced, circuits, quantities, WEIGHTS, rule)
    table = table.set_index("representative")
    assert table.loc["f1", "wires_cost_summer"] == 100.0 and table.loc["f1", "wires_cost_winter"] == 300.0
    assert table.loc["f1", "wires_cost"] == 300.0 and table.loc["f2", "wires_cost"] == 50.0
    assert table.loc["f2", "wires_cost_winter"] == 0.0
    assert table.loc["f1", "weight"] == 10.0
    assert table.loc["f1", "managed_cars"] == 3 and table.loc["f1", "managed_homes"] == 5
    assert table.loc["f1", "customers_under"] == 2 and table.loc["f1", "customers_under_summer"] == 1
    assert table.loc["f1", "wires_cost_at_0.71"] == pytest.approx(0.71 * 300.0)
    reinforce = tables.representative_costs("reinforce", priced, circuits, quantities, WEIGHTS, rule)
    assert (reinforce["managed_cars"] == 0).all() and (reinforce["managed_homes"] == 0).all()
    expected = tables.representative_costs("flex_expected", priced, circuits, quantities, WEIGHTS, rule)
    assert expected["managed_cars"].tolist() == [3, 1] and (expected["managed_homes"] == 0).all()


def _tables(rule, settings):
    shares = pd.DataFrame([{"subregion": "A", "substation": "s1", "representative": "f1", "feeders": 2, "ratio": 6.0,
                            "customers": 20},
                           {"subregion": "A", "substation": "s2", "representative": "f1", "feeders": 1, "ratio": 4.0,
                            "customers": 10},
                           {"subregion": "A", "substation": "s2", "representative": "f2", "feeders": 3, "ratio": 4.0,
                            "customers": 30}])
    # peaks of the area in kW: flex_expected as reinforce (no relief), flex_limit lower at the area and
    # higher as a sum of own peaks (a negative relief)
    peaks = {"reinforce": (1000.0, 1200.0, 900.0, 1100.0), "flex_expected": (1000.0, 1200.0, 900.0, 1100.0),
             "flex_limit": (800.0, 1300.0, 800.0, 1150.0)}
    check = pd.DataFrame([{"mix": "stress", "subregion": "A", "substation": "s1", "feeders": 2, "checked": True,
                           "unit_kva": 14000.0, "units_added": 1, "units_added_without": 0},
                          {"mix": "stress", "subregion": "A", "substation": "s2", "feeders": 4, "checked": True,
                           "unit_kva": 28000.0, "units_added": 0, "units_added_without": 0}])
    local = {**rule, "report_without": ["f2"]}
    representatives, substations, found = [], [], []
    for strategy, scale in (("reinforce", 1.0), ("flex_expected", 0.9), ("flex_limit", 0.5)):
        priced, circuits, quantities = _pass(strategy, scale)
        mine = tables.representative_costs(strategy, priced, circuits, quantities, WEIGHTS, local)
        representatives.append(mine)
        substations.append(tables.substation_costs(strategy, mine, shares, check, local, config.load_units()))
        gates = pd.DataFrame([dict(zip(["area_peak_kw", "own_peaks_sum_kw", "area_peak_kw_without",
                                        "own_peaks_sum_kw_without"], peaks[strategy]), mix="stress")])
        found.append(tables.area_peaks(strategy, gates))
    representatives, substations = pd.concat(representatives), pd.concat(substations)
    base = tables.area_base(representatives, substations, local, tables.area_customers(shares, local["report_without"]),
                            pd.concat(found, ignore_index=True))
    area = tables.area_table(base, local)
    return local, substations, base, area


def test_substation_and_area_sums_agree_and_a_unit_scales_with_its_size(rule, settings):
    local, substations, base, area = _tables(rule, settings)
    mine = substations[substations["strategy"] == "reinforce"].set_index("substation")
    assert mine.loc["s1", "wires_cost"] == pytest.approx(6.0 * 300.0)
    assert mine.loc["s2", "wires_cost"] == pytest.approx(4.0 * 300.0 + 4.0 * 50.0)
    assert mine.loc["s2", "wires_cost_without"] == pytest.approx(4.0 * 300.0)
    assert mine.loc["s1", "units_cost"] == pytest.approx(4685000 * 14 / 28)
    assert mine.loc["s1", "units_cost_without"] == 0.0 and mine.loc["s2", "units_cost"] == 0.0
    row = base[(base["strategy"] == "reinforce") & (base["scope"] == "all")].iloc[0]
    assert row["wires_cost"] == pytest.approx(10.0 * 300.0 + 4.0 * 50.0)
    assert row["wires_cost_by_substations"] == pytest.approx(row["wires_cost"])
    without = base[(base["strategy"] == "reinforce") & (base["scope"] == "without")].iloc[0]
    assert without["wires_cost"] == pytest.approx(10.0 * 300.0) and without["substation_units_cost"] == 0.0
    assert without["wires_cost_by_substations"] == pytest.approx(without["wires_cost"])
    checks = tables.checks_table(base, area, local)
    assert checks["sums_within_tolerance"].all() and checks["envelope_within_tolerance"].all()
    flex = checks[(checks["strategy"] == "flex_limit") & (checks["scope"] == "all")].iloc[0]
    assert flex["wires_against_reference"] == "below"


def test_the_area_table_holds_every_combination_and_the_envelope_scales_the_wires_only(rule, settings):
    local, _, base, area = _tables(rule, settings)
    assert len(area) == 3 * 2 * len(rule["envelope"]) * len(rule["timings"]) * len(rule["discount_rates"])
    pick = area[(area["strategy"] == "flex_expected") & (area["scope"] == "all") & (area["timing"] == "even")
                & (area["discount_rate"] == 0.07)].set_index("envelope")
    assert pick.loc[0.71, "pv_wires"] == pytest.approx(0.71 * pick.loc[1.0, "pv_wires"])
    assert pick.loc[0.71, "pv_substation_units"] == pytest.approx(0.71 * pick.loc[1.0, "pv_substation_units"])
    assert pick.loc[0.71, "pv_cars_programme"] == pick.loc[1.0, "pv_cars_programme"]
    cars = 10.0 * 3 + 4.0 * 1
    assert pick.loc[1.0, "managed_cars"] == cars
    assert pick.loc[1.0, "pv_cars_programme"] == pytest.approx(present_value.programme(111.95, cars, 0.07, 20))
    assert pick.loc[1.0, "pv_total"] == pytest.approx(
        pick.loc[1.0, "pv_wires"] + pick.loc[1.0, "pv_substation_units"] + pick.loc[1.0, "pv_cars_programme"])
    assert pick.loc[1.0, "pv_homes_programme"] == 0.0 and pick.loc[1.0, "total_leaves_out"] == ""
    limit = area[(area["strategy"] == "flex_limit") & (area["scope"] == "all") & (area["timing"] == "even")
                 & (area["discount_rate"] == 0.07) & (area["envelope"] == 1.0)].iloc[0]
    homes = 10.0 * 5 + 4.0 * 5
    assert limit["managed_homes"] == homes and limit["homes_programme_option"] == "austin"
    assert limit["pv_homes_programme"] == pytest.approx(
        present_value.programme(30, homes, 0.07, 20) + present_value.programme_once(75, homes, 0.07, 20))
    assert limit["total_leaves_out"] == "" and limit["homes_programme_note"] == ""
    assert limit["pv_total"] == pytest.approx(limit["pv_wires"] + limit["pv_substation_units"]
                                              + limit["pv_cars_programme"] + limit["pv_homes_programme"])
    reinforce = area[area["strategy"] == "reinforce"]
    assert (reinforce["pv_cars_programme"] == 0.0).all() and (reinforce["managed_cars"] == 0.0).all()


def test_the_break_even_payment_of_each_flex_strategy(rule, settings):
    local, _, base, area = _tables(rule, settings)
    table = tables.breakeven_table(area, local)
    assert set(table["strategy"]) == {"flex_expected", "flex_limit"}
    assert len(table) == 2 * 2 * len(rule["envelope"]) * len(rule["discount_rates"])
    row = table[(table["strategy"] == "flex_limit") & (table["scope"] == "all") & (table["envelope"] == 1.0)
                & (table["discount_rate"] == 0.07)].iloc[0]
    reference = 10.0 * 300.0 + 4.0 * 50.0
    avoided_wires = present_value.wires(reference * 0.5, 0.07, 20)
    assert row["pv_wires_avoided"] == pytest.approx(avoided_wires)
    assert row["pv_substation_units_avoided"] == pytest.approx(0.0)
    devices = (10.0 * 3 + 4.0 * 1) + (10.0 * 5 + 4.0 * 5)
    assert row["managed_devices"] == devices
    assert row["break_even_payment"] == pytest.approx(avoided_wires / (devices * present_value.ramp_factor(0.07, 20)))
    assert row["programme_cost_per_cars_year"] == 440.92
    assert row["programme_cost_per_homes_year"] == 30.0 and row["programme_cost_per_homes_once"] == 75.0
    expected = table[(table["strategy"] == "flex_expected") & (table["scope"] == "all") & (table["envelope"] == 1.0)
                     & (table["discount_rate"] == 0.07)].iloc[0]
    assert expected["managed_homes"] == 0.0 and expected["programme_cost_per_cars_year"] == 111.95


def test_the_sentences_table_holds_every_sentence_of_the_cost_blocks_word_for_word(settings):
    table = tables.sentences(settings).set_index("key")["sentence"]
    assert table["costs.envelope_assumption"] == settings["costs"]["envelope_assumption"]
    assert table["costs.programmes.cars.limit_assumption"].startswith("ASSUMPTION: under Flex at its limit")
    assert table["strategies.cases.reinforce.strategy_assumption"].startswith("ASSUMPTION: under Reinforce")
    assert table["substation_check.curves_assumption"].endswith("a substation's peak is on the high side.")
    assert table["costs.prices.low_voltage_below_kv_assumption"].startswith("ASSUMPTION: a line row")
    assert table.str.startswith("ASSUMPTION: ").all()
    for key in ("dollar_year", "envelope", "line", "transformer", "regulator", "substation_unit", "rebalance",
                "seasons", "timing", "discount_rate", "programme_timing", "scaling"):
        assert f"costs.{key}_assumption" in table.index


# ---------------------------------------------------------------- customers and peak relief
def test_cost_per_customer_is_empty_without_customers():
    assert tables.per_customer(100.0, 4.0) == 25.0
    assert tables.per_customer(0.0, 4.0) == 0.0
    assert tables.per_customer(100.0, 0.0) is None and tables.per_customer(100.0, -4.0) is None
    assert tables.per_customer(100.0, None) is None and tables.per_customer(100.0, float("nan")) is None


def test_peak_relief_and_the_value_per_kw_of_relief_with_zero_and_negative_relief():
    assert tables.peak_relief(1000.0, 800.0) == 200.0
    assert tables.peak_relief(1000.0, 1000.0) == 0.0
    assert tables.peak_relief(1000.0, 1100.0) == -100.0
    assert tables.peak_relief(None, 800.0) is None and tables.peak_relief(1000.0, float("nan")) is None
    assert tables.per_kw_of_relief(600.0, 200.0) == 3.0
    assert tables.per_kw_of_relief(600.0, 0.0) is None and tables.per_kw_of_relief(600.0, -100.0) is None
    assert tables.per_kw_of_relief(0.0, 200.0) is None and tables.per_kw_of_relief(-600.0, 200.0) is None
    assert tables.per_kw_of_relief(600.0, None) is None


def test_area_customers_leave_out_the_feeders_of_a_representative():
    shares = pd.DataFrame({"substation": ["s1", "s2", "s2"], "representative": ["f1", "f1", "f2"],
                           "customers": [20, 10, 30]})
    assert tables.area_customers(shares, ["f2"]) == {"all": 60.0, "without": 30.0}
    assert tables.area_customers(shares, []) == {"all": 60.0, "without": 60.0}
    assert tables.area_customers(shares.drop(columns="customers"), ["f2"]) == {"all": None, "without": None}


def test_area_peaks_take_both_scopes_of_the_gates_table():
    gates = pd.DataFrame([{"mix": "stress", "area_peak_kw": 10.0, "own_peaks_sum_kw": 12.0,
                           "area_peak_kw_without": 9.0, "own_peaks_sum_kw_without": 11.0}])
    peaks = tables.area_peaks("reinforce", gates).set_index("scope")
    assert peaks.loc["all", "area_peak_kw"] == 10.0 and peaks.loc["without", "own_peaks_sum_kw"] == 11.0
    assert (peaks["strategy"] == "reinforce").all() and (peaks["mix"] == "stress").all()


def test_the_area_table_gives_the_cost_per_customer_and_the_peaks_in_both_scopes(rule, settings):
    local, substations, base, area = _tables(rule, settings)
    pick = area[(area["strategy"] == "reinforce") & (area["timing"] == "even") & (area["discount_rate"] == 0.07)
                & (area["envelope"] == 1.0)].set_index("scope")
    assert pick.loc["all", "area_customers"] == 60.0 and pick.loc["without", "area_customers"] == 30.0
    for scope in ("all", "without"):
        row = pick.loc[scope]
        assert row["cost_per_customer"] == pytest.approx(
            (row["wires_cost"] + row["substation_units_cost"]) / row["area_customers"])
        assert row["pv_cost_per_customer"] == pytest.approx(
            (row["pv_wires"] + row["pv_substation_units"]) / row["area_customers"])
    assert pick.loc["all", "cost_per_customer"] == pytest.approx((10.0 * 300.0 + 4.0 * 50.0 + 4685000 * 14 / 28) / 60.0)
    assert pick.loc["without", "cost_per_customer"] == pytest.approx(10.0 * 300.0 / 30.0)
    assert pick.loc["all", "area_peak_kw"] == 1000.0 and pick.loc["without", "own_peaks_sum_kw"] == 1100.0
    customers = area.groupby("scope")["area_customers"].nunique()
    assert (customers == 1).all()


def test_the_breakeven_table_gives_the_peak_relief_and_leaves_zero_and_negative_relief_empty(rule, settings):
    local, _, base, area = _tables(rule, settings)
    table = tables.breakeven_table(area, local)
    pick = table[(table["envelope"] == 1.0) & (table["discount_rate"] == 0.07)].set_index(["strategy", "scope"])
    limit = pick.loc[("flex_limit", "all")]
    assert limit["area_peak_relief_kw"] == 200.0 and limit["own_peaks_relief_kw"] == -100.0
    assert limit["pv_avoided_per_kw_area_relief"] == pytest.approx(limit["pv_avoided"] / 200.0)
    assert pd.isna(limit["pv_avoided_per_kw_own_peaks_relief"])
    assert pick.loc[("flex_limit", "without"), "area_peak_relief_kw"] == 100.0
    expected = pick.loc[("flex_expected", "all")]
    assert expected["area_peak_relief_kw"] == 0.0 and expected["own_peaks_relief_kw"] == 0.0
    assert pd.isna(expected["pv_avoided_per_kw_area_relief"]) and pd.isna(expected["pv_avoided_per_kw_own_peaks_relief"])


def test_the_sentences_table_holds_the_sentence_of_the_representatives_left_out(settings):
    table = tables.sentences(settings).set_index("key")["sentence"]
    assert table["costs.report_without_assumption"] == settings["costs"]["report_without_assumption"]
    assert table["costs.report_without_assumption"].startswith("ASSUMPTION: two representatives are left out")
    assert len(settings["costs"]["report_without"]) == 2
    assert settings["costs"]["programmes"]["cars"]["cost_per_device_year"]["flex_limit"] == 440.92
