"""The cost settings of decisions K113 to K116, on made-up data. No test opens the network."""

import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest
import yaml

from dxsew import config
from dxsew.costs import items, list_prices, present_value, prices, repair, tables

FEEDER = "s1--f1"
STRATEGIES = {"reinforce": "pa", "flex_expected": "pb", "flex_limit": "pc"}
STAMP = "T0"
WEIGHTS = pd.Series({"f1": 10.0, "f2": 4.0})
RATE, YEARS = 0.07, 20


@pytest.fixture(scope="module")
def settings():
    return config.load_setup()


@pytest.fixture(scope="module")
def rule(settings):
    return settings["costs"]


@pytest.fixture(scope="module")
def price_table(settings, rule):
    return prices.read_prices(prices.price_path(settings), rule["prices"])


def _list_table(rows) -> pd.DataFrame:
    """A made-up list price table: (phases, kVA, primary volts, mounting, price) per row."""
    return pd.DataFrame([{"id": number, "phases": phases, "kva": kva, "primary_v": volts, "mounting": mounting,
                          "price": price, "price_type": "PER_EACH", "source": "made up", "table": "T"}
                         for number, (phases, kva, volts, mounting, price) in enumerate(rows, start=1)],
                        columns=list(prices.LIST_COLUMNS))


LISTED = _list_table([
    (1, 50.0, 12470.0, "POLE_MOUNTED", 100.0), (1, 50.0, 13200.0, "POLE_MOUNTED", 300.0),
    (1, 50.0, 12470.0, "PAD_MOUNTED", 1000.0), (1, 50.0, 12470.0, "VAULT", 9000.0),
    (1, 50.0, 34500.0, "PAD_MOUNTED", 7000.0), (3, 50.0, 12470.0, "PAD_MOUNTED", 5000.0),
    (1, 25.0, 24940.0, "PAD_MOUNTED", 800.0)])


def _line(**values):
    item = {"step": "reconductor", "element": "l(a-b)", "was": "CODE_A", "now": "CODE_B", "count_before": 1,
            "count": 1, "length_m": 100.0, "kva": "", "level": "lv", "phases": 2, "construction": "OH",
            "ampacity": 205.0, "voltage_kv": 0.12, "primary_kv": "", "secondary_kv": "", "detail": ""}
    item.update(values)
    return item


def _unit(**values):
    item = {"step": "service_transformer", "element": "tr(a)", "was": 25.0, "now": 50.0, "count_before": 1,
            "count": 1, "length_m": "", "kva": 50.0, "level": "", "phases": 1, "construction": "", "ampacity": "",
            "voltage_kv": "", "primary_kv": 7.2, "secondary_kv": 0.12, "detail": ""}
    item.update(values)
    return item


def _bank(units: int, unit_class: float = 7.96, **values):
    item = {"step": "regulator", "element": "l(x-y)", "was": "busx", "now": "busx_ngreg1", "count_before": 0,
            "count": units, "length_m": "", "kva": 2361.0,
            "detail": f"head 1;customers=4;unit_amps=328;class_kv={unit_class};line_amps=325"}
    item.update(values)
    return item


# ---------------------------------------------------------------- the settings of the setup

def test_the_setup_holds_the_three_settings_with_their_defaults_and_their_sources(rule):
    assert rule["transformer_price_source"] == "disco" and set(prices.SOURCES) == {"disco", "nlr_list"}
    assert rule["escalation"] == "item_ppi" and set(rule["escalation_series"]) == {"item_ppi", "cpi_u"}
    homes = rule["programmes"]["homes"]
    assert homes["option"] == "austin" and set(homes["options"]) == {"austin", "brattle", "oncor_per_kw"}
    for option in homes["options"].values():
        assert option["source"].startswith("https://") and option["covers"] and option["leaves_out"]
        assert isinstance(option["dollar_year"], int)
    year = rule["dollar_year"]
    for kinds in rule["escalation_series"].values():
        assert set(kinds) == {"line", "feeder", "transformer", "regulator", "regulator_bank", "substation_unit"}
        for series in kinds.values():
            index = rule["price_indexes"][series]
            assert index["source"] == f"https://data.bls.gov/timeseries/{series}"
            assert {year["price_year"], year["report_year"], year["other_end_year"]} <= set(index["annual_average"])
    assert set(rule["escalation_series"]["cpi_u"].values()) == {"CUUR0000SA0"}


def test_with_settings_changes_a_copy_and_stops_on_a_value_the_setup_does_not_define(rule):
    changed = tables.with_settings(rule, "nlr_list", "cpi_u", {"homes": "brattle"})
    assert (changed["transformer_price_source"], changed["escalation"]) == ("nlr_list", "cpi_u")
    assert changed["programmes"]["homes"]["option"] == "brattle"
    assert rule["transformer_price_source"] == "disco" and rule["programmes"]["homes"]["option"] == "austin"
    for call in (lambda: tables.with_settings(rule, "other"), lambda: tables.with_settings(rule, None, "other"),
                 lambda: tables.with_settings(rule, None, None, {"homes": "other"}),
                 lambda: tables.with_settings(rule, None, None, {"cars": "austin"})):
        with pytest.raises(ValueError):
            call()


# ---------------------------------------------------------------- the list price file and the list price

def test_every_row_of_the_list_price_file_has_its_source_and_the_columns_of_the_setup(settings, rule):
    table = prices.read_list_prices(prices.list_price_path(settings))
    assert list(table.columns) == list(prices.LIST_COLUMNS) and len(table) > 0
    assert (table["source"] == rule["nlr_list"]["source"]).all() and (table["table"] == rule["nlr_list"]["table"]).all()
    assert (table["price"] > 0).all() and not table["id"].duplicated().any()
    assert set(rule["nlr_list"]["mountings"].values()) <= set(table["mounting"].dropna())
    assert set(rule["nlr_list"]["columns"]) | {"source", "table"} == set(prices.LIST_COLUMNS)


def test_build_copies_the_cells_of_the_table_of_the_database(rule):
    connection = sqlite3.connect(":memory:")
    columns = rule["nlr_list"]["columns"]
    connection.execute(f'create table "{rule["nlr_list"]["table"]}" ({", ".join(columns.values())}, other)')
    connection.execute(f'insert into "{rule["nlr_list"]["table"]}" values (7, 1, 50.0, 12470.0, "POLE_MOUNTED", 1234.5, '
                       f'"PER_EACH", "x")')
    connection.execute(f'insert into "{rule["nlr_list"]["table"]}" values (9, 3, 75.0, null, null, 99.0, "PER_EACH", "y")')
    connection.commit()
    table = list_prices.build(connection.serialize(), rule["nlr_list"])
    assert list(table.columns) == list(prices.LIST_COLUMNS) and len(table) == 2
    first = table.iloc[0]
    assert (first["id"], first["phases"], first["kva"], first["primary_v"], first["price"]) == (7, 1, 50.0, 12470.0, 1234.5)
    assert first["mounting"] == "POLE_MOUNTED" and first["source"] == rule["nlr_list"]["source"]
    assert pd.isna(table.iloc[1]["primary_v"]) and table.iloc[1]["price"] == 99.0


def test_check_list_stops_on_a_row_without_a_price_and_on_a_missing_column():
    table = LISTED.copy()
    table.loc[0, "price"] = None
    with pytest.raises(ValueError):
        prices.check_list(table)
    with pytest.raises(ValueError):
        prices.check_list(LISTED.drop(columns="mounting"))


def test_the_primary_class_takes_a_single_phase_winding_line_to_line(rule):
    mine, units = rule["nlr_list"], config.load_units()
    assert prices.primary_class(1, 7.2, mine, units) == "12.47 kV"
    assert prices.primary_class(3, 12.47, mine, units) == "12.47 kV"
    assert prices.primary_class(1, 14.434, mine, units) == "25 kV" and prices.primary_class(3, 25.0, mine, units) == "25 kV"
    assert prices.primary_class(1, 2.309, mine, units) == "4 kV"
    assert prices.primary_class(3, 7.2, mine, units) is None and prices.primary_class(1, 19.92, mine, units) is None
    assert prices.primary_class(1, None, mine, units) is None


def test_the_list_price_is_the_median_of_pole_and_pad_rows_together_with_each_alone_as_the_range(rule):
    found = prices.list_price(LISTED, 1, 50.0, 7.2, rule["nlr_list"], config.load_units())
    assert found["rows"] == 3 and found["price"] == 300.0 and found["class"] == "12.47 kV"
    assert found["pole"] == 200.0 and found["pad"] == 1000.0
    one = prices.list_price(LISTED, 1, 25.0, 14.434, rule["nlr_list"], config.load_units())
    assert one["price"] == 800.0 and one["pole"] is None and one["pad"] == 800.0
    assert prices.list_price(LISTED, 1, 75.0, 7.2, rule["nlr_list"], config.load_units()) is None
    assert prices.list_price(LISTED, 1, 50.0, 14.434, rule["nlr_list"], config.load_units()) is None


# ---------------------------------------------------------------- each setting changes only what it should

def test_the_transformer_price_source_moves_transformer_rows_only(price_table, rule):
    raw = pd.DataFrame([_line(), _unit(), _bank(3)])
    disco = items.price_items(raw, price_table, rule, LISTED)
    listed = items.price_items(raw, price_table, tables.with_settings(rule, "nlr_list"), LISTED)
    assert disco["base_cost"].iloc[0] == listed["base_cost"].iloc[0]
    assert disco["base_cost"].iloc[2] == listed["base_cost"].iloc[2]
    row = prices.transformer_row(price_table, 1, 50.0, 7.2, 0.12)
    assert disco["base_cost"].iloc[1] == pytest.approx(row["price"] * items.escalation_factor(rule, "transformer"))
    assert listed["base_cost"].iloc[1] == 300.0 and listed["printed_price"].iloc[1] == 300.0
    assert listed["list_rows"].iloc[1] == 3 and listed["list_price_pole"].iloc[1] == 200.0
    assert listed["list_price_pad"].iloc[1] == 1000.0 and listed["price_unit"].iloc[1] == rule["nlr_list"]["unit"]
    assert pd.isna(listed["escalation_factor"].iloc[1]) and not listed["price_fallback"].any()
    assert (disco["transformer_price_source"] == "disco").all() and (listed["transformer_price_source"] == "nlr_list").all()
    assert (disco["escalation"] == "item_ppi").all() and disco["list_rows"].isna().all()


def test_a_transformer_with_no_list_price_row_keeps_the_row_of_the_price_file_and_is_counted(price_table, rule):
    listed = tables.with_settings(rule, "nlr_list")
    raw = pd.DataFrame([_unit(), _unit(kva=75.0, now=75.0), _unit(primary_kv=19.92)])
    table = items.price_items(raw, price_table, listed, LISTED)
    assert table["price_fallback"].tolist() == [False, True, True] and table["priced"].all()
    row = prices.transformer_row(price_table, 1, 75.0, 7.2, 0.12)
    assert table["base_cost"].iloc[1] == pytest.approx(row["price"] * items.escalation_factor(rule, "transformer"))
    assert table["price_rows"].iloc[1] == f"transformers:{int(row['row'])}"
    assert "no list price row" in table["price_note"].iloc[1] and table["price_note"].iloc[0] == ""
    priced = table.assign(mix="stress", representative="f1", season="summer")
    circuits = pd.DataFrame([{"mix": "stress", "representative": "f1", "season": "summer", "cars_controlled": 0,
                              "homes_fuel_backup_or_storage": 0}])
    quantities = circuits.assign(last_voltage_low_over=0, last_voltage_high_over=0)
    found = tables.representative_costs("reinforce", priced, circuits, quantities, WEIGHTS, listed)
    assert found["transformer_fallback_items"].tolist() == [2] and found["items_without_price"].tolist() == [0]
    with pytest.raises(ValueError):
        items.price_items(raw, price_table, listed, None)


def test_the_escalation_moves_every_price_of_the_price_file_by_its_index_ratio(price_table, rule):
    raw = pd.DataFrame([_line(), _line(step="new_feeder", count_before=0, length_m=500.0, ampacity=525.0,
                                       voltage_kv=12.47), _unit(), _bank(3),
                        {"step": "regulator_rating", "element": "reg", "was": 100.0, "now": 200.0, "count_before": 1,
                         "count": 1, "kva": 200.0}, {"step": "rebalance_phases", "element": "bus", "was": 1, "now": 2}])
    producer = items.price_items(raw, price_table, rule, LISTED)
    consumer = items.price_items(raw, price_table, tables.with_settings(rule, escalation="cpi_u"), LISTED)
    index = rule["price_indexes"]
    ratio = {name: index[name]["annual_average"][2025] / index[name]["annual_average"][2022] for name in index}
    lines, units, cpi = ratio["WPU1026"], ratio["WPU117409"], ratio["CUUR0000SA0"]
    expected = [lines / cpi, lines / cpi, units / cpi, units / cpi, 1.0]
    for position, value in enumerate(expected):
        assert producer["base_cost"].iloc[position] / consumer["base_cost"].iloc[position] == pytest.approx(value)
    assert producer["escalation_series"].tolist() == ["WPU1026", "WPU1026", "WPU117409", "WPU117409", "WPU117409", ""]
    assert consumer["escalation_series"].tolist()[:5] == ["CUUR0000SA0"] * 5
    assert producer["escalation_factor"].iloc[0] == pytest.approx(lines) and consumer["escalation_factor"].iloc[2] == pytest.approx(cpi)
    assert producer["base_cost"].iloc[5] == 0.0 and consumer["base_cost"].iloc[5] == 0.0
    listed = tables.with_settings(rule, "nlr_list")
    one = items.price_items(raw.iloc[[2]], price_table, listed, LISTED)
    two = items.price_items(raw.iloc[[2]], price_table, tables.with_settings(listed, escalation="cpi_u"), LISTED)
    assert one["base_cost"].iloc[0] == two["base_cost"].iloc[0] == 300.0


def test_the_substation_unit_takes_the_factor_from_its_own_dollar_year(rule):
    representatives = pd.DataFrame([{"mix": "stress", "representative": "f1", "wires_cost": 100.0}])
    shares = pd.DataFrame([{"subregion": "A", "substation": "s1", "representative": "f1", "ratio": 2.0}])
    check = pd.DataFrame([{"mix": "stress", "subregion": "A", "substation": "s1", "feeders": 1, "checked": True,
                           "unit_kva": 28000.0, "units_added": 1, "units_added_without": 1}])
    same = tables.substation_costs("reinforce", representatives, shares, check, rule, config.load_units())
    assert same["units_cost"].iloc[0] == 4685000.0
    older = tables.with_settings(rule)
    older["substation_unit"]["dollar_year"] = 2022
    moved = tables.substation_costs("reinforce", representatives, shares, check, older, config.load_units())
    assert moved["units_cost"].iloc[0] == pytest.approx(4685000.0 * 352.944 / 312.641)
    assert (same["escalation"] == "item_ppi").all() and (same["transformer_price_source"] == "disco").all()


# ---------------------------------------------------------------- the regulator bank

def test_a_bank_of_three_units_costs_the_row_of_its_voltage_plus_one_controller(price_table, rule):
    factor = items.escalation_factor(rule, "regulator_bank")
    found = items.price_item(_bank(3), price_table, rule)
    assert found["price_kind"] == "regulator_bank" and found["priced"] and found["units"] == 3.0
    assert found["base_cost"] == pytest.approx((150000 + 15000) * factor)
    assert found["printed_price"] == 165000.0 and found["price_rows"] == "voltage_regulators:3;control_changes:5"
    higher = items.price_item(_bank(3, unit_class=14.4), price_table, rule)
    assert higher["base_cost"] == pytest.approx((220000 + 15000) * factor)
    assert higher["price_rows"] == "voltage_regulators:2;control_changes:5"


def test_a_bank_of_fewer_than_three_units_costs_its_units_over_three(price_table, rule):
    factor = items.escalation_factor(rule, "regulator_bank")
    one = items.price_item(_bank(1), price_table, rule)
    two = items.price_item(_bank(2), price_table, rule)
    assert one["units"] == 1.0 and one["base_cost"] == pytest.approx((150000 + 15000) / 3 * factor)
    assert two["base_cost"] == pytest.approx((150000 + 15000) * 2 / 3 * factor)
    assert one["base_cost"] * 3 == pytest.approx(items.price_item(_bank(3), price_table, rule)["base_cost"])


def test_a_bank_without_a_unit_class_takes_its_voltage_and_without_either_has_no_price(price_table, rule):
    by_voltage = items.price_item(_bank(3, detail="head 1", voltage_kv=24.9), price_table, rule)
    assert by_voltage["priced"] and by_voltage["price_rows"].startswith("voltage_regulators:2")
    none = items.price_item(_bank(3, detail="head 1"), price_table, rule)
    assert not none["priced"] and none["base_cost"] is None and "no voltage" in none["price_note"]
    assert items.detail_value("a=1;class_kv=7.96;b=x", "class_kv") == 7.96
    assert items.detail_value("for voltage;gain_pu=0.01", "class_kv") is None and items.detail_value("", "k") is None


def test_the_comparison_values_of_the_bank_are_in_the_setup_with_their_sources(rule):
    values = {entry["price_usd"] for entry in rule["regulator_bank"]["comparison"]}
    assert values == {452300, 1530300, 309000, 472000, 304520}
    assert all(entry["source"].startswith("https://") for entry in rule["regulator_bank"]["comparison"])
    assert rule["regulator"]["price_usd"] == 452300 and rule["steps"]["regulator_rating"] == "regulator"
    assert rule["steps"]["regulator"] == "regulator_bank"


# ---------------------------------------------------------------- the home programme options

def _item(**values):
    item = {"strategy": "flex_limit", "managed_cars": 7.0, "managed_homes": 40.0}
    item.update(values)
    return item


def test_the_three_home_programme_options(rule):
    homes = rule["programmes"]["homes"]
    austin, upper, note = tables.programme_cost(homes, "flex_limit", _item(), "homes", RATE, YEARS)
    assert austin == pytest.approx(present_value.programme(30, 40.0, RATE, YEARS)
                                   + present_value.programme_once(75, 40.0, RATE, YEARS))
    assert upper == pytest.approx(present_value.programme(30, 40.0, RATE, YEARS, full_count=True)
                                  + 75 * 40.0 / (1 + RATE)) and note == ""
    brattle, _, _ = tables.programme_cost(homes, "flex_limit", _item(), "homes", RATE, YEARS, "brattle")
    assert brattle == pytest.approx(present_value.programme(27.0 + 6, 40.0, RATE, YEARS))
    assert homes["options"]["brattle"]["incentive_bring_your_own_usd"] == 21.8
    assert tables.programme_cost(homes, "reinforce", _item(), "homes", RATE, YEARS, "brattle") == (0.0, 0.0, "")
    assert tables.cost_per_device(homes, "flex_limit") == 30.0
    assert tables.cost_per_device(homes, "flex_limit", tables.ONCE) == 75.0
    assert tables.cost_per_device(homes, "flex_expected") is None
    other = tables.with_settings(rule, options={"homes": "brattle"})["programmes"]["homes"]
    assert tables.cost_per_device(other, "flex_limit") == 33.0
    assert tables.cost_per_device(other, "flex_limit", tables.ONCE) is None


def test_a_payment_made_once_is_paid_as_homes_join_and_in_year_one_in_the_upper_value():
    ramp = sum(75 * (40.0 / YEARS) / (1 + RATE) ** t for t in range(1, YEARS + 1))
    assert present_value.programme_once(75, 40.0, RATE, YEARS) == pytest.approx(ramp)
    assert present_value.programme_once(75, 40.0, RATE, YEARS, full_count=True) == pytest.approx(75 * 40.0 / 1.07)
    assert present_value.programme_once(75, 40.0, 0.0, YEARS) == pytest.approx(75 * 40.0)


def test_the_option_per_kw_is_empty_with_its_reason_until_the_pass_tables_hold_the_reduction(rule):
    homes = rule["programmes"]["homes"]
    column = homes["options"]["oncor_per_kw"]["reduction_column"]
    value, upper, note = tables.programme_cost(homes, "flex_limit", _item(), "homes", RATE, YEARS, "oncor_per_kw")
    assert value is None and upper is None and column in note and "do not separate" in note
    value, upper, note = tables.programme_cost(homes, "flex_limit", _item(**{column: 12.0}), "homes", RATE, YEARS,
                                               "oncor_per_kw")
    assert value == pytest.approx(present_value.programme(35, 12.0, RATE, YEARS)) and note == ""
    assert upper == pytest.approx(present_value.programme(35, 12.0, RATE, YEARS, full_count=True))
    missing, _, _ = tables.programme_cost(homes, "flex_limit", _item(**{column: float("nan")}), "homes", RATE, YEARS,
                                          "oncor_per_kw")
    assert missing is None


# ---------------------------------------------------------------- the tables of a run, on files

def _write_passes(folder: Path, reduction: bool = False) -> None:
    """Made-up tables of three passes: two representatives, one mix, two seasons."""
    for strategy, name in STRATEGIES.items():
        scale = {"reinforce": 1.0, "flex_expected": 0.8, "flex_limit": 0.5}[strategy]
        rows = []
        for representative in ("f1", "f2"):
            for season in ("summer", "winter"):
                keys = {"mix": "stress", "representative": representative, "season": season}
                rows.append({**keys, **_line(length_m=100.0 * scale)})
                if season == "winter":
                    rows.append({**keys, **_unit()})
                    rows.append({**keys, **_unit(kva=75.0, now=75.0)})
        pd.DataFrame(rows).to_csv(folder / f"pass_items_{name}_{STAMP}.csv", index=False)
        circuits = [{"mix": "stress", "representative": representative, "season": season, "cars_controlled": 3,
                     "homes_fuel_backup_or_storage": 5} for representative in ("f1", "f2")
                    for season in ("summer", "winter")]
        if reduction:
            for row in circuits:
                row["homes_event_reduction_kw"] = 2.0 if row["season"] == "summer" else 50.0
        pd.DataFrame(circuits).to_csv(folder / f"pass_circuits_{name}_{STAMP}.csv", index=False)
        pd.DataFrame([{key: row[key] for key in ("mix", "representative", "season")} for row in circuits]).assign(
            last_voltage_low_over=1, last_voltage_high_over=0).to_csv(
            folder / f"pass_quantities_{name}_{STAMP}.csv", index=False)
        pd.DataFrame([{"mix": "stress", "subregion": "A", "substation": "s1", "feeders": 3, "checked": True,
                       "unit_kva": 14000.0, "units_added": 1, "units_added_without": 0}]).to_csv(
            folder / f"substation_check_{name}_{STAMP}.csv", index=False)
    pd.DataFrame([{"subregion": "A", "substation": "s1", "representative": "f1", "feeders": 2, "ratio": 10.0,
                   "customers": 20},
                  {"subregion": "A", "substation": "s1", "representative": "f2", "feeders": 1, "ratio": 4.0,
                   "customers": 30}]).to_csv(folder / f"substation_ratios_{STAMP}.csv", index=False)


LINES = """New Line.l(a-b) Units=m Length=30 bus1=lv1.1.2 bus2=lv2.1.2 phases=2 Linecode=1P_OH_SMALL_2
New Line.l(m-n) Units=m Length=40 bus1=mv1.1.2.3 bus2=mv2.1.2.3 phases=3 Linecode=3P_OH_BIG
New Line.ng_express_2 Units=m Length=500 bus1=mv1.1.2.3 bus2=mv9.1.2.3 phases=3 Linecode=3P_OH_BIG
"""
TRANSFORMERS = ("New Transformer.tr(b) phases=1 windings=3 wdg=1 conn=wye bus=mv1.1 Kv=7.2 kva=50.0 "
                "wdg=2 conn=wye bus=lv1.1.0 Kv=0.12 kva=50.0 wdg=3 conn=wye bus=lv1.0.2 Kv=0.12 kva=50.0\n")
CATALOG = {"catalog": "made up", "feeders": {FEEDER: {
    "lines": {"2|lv|OH": [{"linecode": "1P_OH_SMALL_2", "normamps": 115.0},
                          {"linecode": "1P_OH_LARGE_2", "normamps": 205.0}],
              "3|mv|OH": [{"linecode": "3P_OH_BIG", "normamps": 525.0}]},
    "transformers": {}}}}
REVIEW = {
    "winter": [
        {"round": 1, "step": "reconductor", "element": "l(a-b)", "was": "1P_OH_SMALL_2", "now": "1P_OH_LARGE_2",
         "count_before": 1, "count": 1, "length_m": 30.0, "kva": "", "peak": 150.0, "detail": "circuits_before=1"},
        {"round": 2, "step": "service_transformer", "element": "tr(b)", "was": 25.0, "now": 50.0, "count_before": 1,
         "count": 1, "length_m": "", "kva": 50.0, "peak": 40.0, "detail": "units_before=1"},
        {"round": 3, "step": "new_feeder", "element": "ng_express_2", "was": "l(m-n)_disconnect", "now": "3P_OH_BIG",
         "count_before": 0, "count": 1, "length_m": 500.0, "kva": "", "peak": 400.0, "detail": "for=voltage;head=1"},
        {"round": 4, "step": "regulator", "element": "l(m-n)", "was": "mv2", "now": "mv2_ngreg1", "count_before": 0,
         "count": 1, "length_m": "", "kva": 2361.0, "peak": 0.9,
         "detail": "head 1;customers=4;unit_amps=328;class_kv=7.96;line_amps=325"},
        {"round": 5, "step": "reconductor", "element": "l(gone)", "was": "X", "now": "NOT_IN_THE_CATALOG",
         "count_before": 1, "count": 1, "length_m": 10.0, "kva": "", "peak": 1.0, "detail": ""}],
    "summer": [
        {"round": 1, "step": "regulator", "element": "l(m-n)", "was": "mv2", "now": "mv2_ngreg1", "count_before": 0,
         "count": 3, "length_m": "", "kva": 4809.0, "peak": 0.9,
         "detail": "head 1;customers=9;unit_amps=668;class_kv=7.96;line_amps=1500"},
        {"round": 2, "step": "reconductor", "element": "l(a-b)", "was": "1P_OH_SMALL_2", "now": "1P_OH_LARGE_2",
         "count_before": 1, "count": 1, "length_m": 30.0, "kva": "", "peak": 150.0, "detail": "for voltage"}],
}


def _write_reviews(root: Path, settings: dict) -> dict:
    """A made-up workspace per season with the review folder the coupling writes, as far as the repair reads it."""
    mine, passes = settings["costs"]["repair"], settings["passes"]
    folders = {}
    for season, rows in REVIEW.items():
        workspace = root / season / "workspace"
        review = workspace / "baseline_review" / "s1_circuit_1_baseline"
        data = review / passes["circuit_data_folder"]
        data.mkdir(parents=True)
        (workspace / passes["growth_folder"]).mkdir()
        (workspace / passes["growth_folder"] / passes["catalog_file"]).write_text(json.dumps(CATALOG), encoding="utf-8")
        (data / passes["circuit_files"]["lines"]).write_text(LINES, encoding="utf-8")
        (data / passes["circuit_files"]["transformers"]).write_text(TRANSFORMERS, encoding="utf-8")
        pd.DataFrame([{"line": "l(a-b)", "level": "lv"}, {"line": "l(m-n)", "level": "mv"}]).to_csv(
            data / passes["line_table_file"], index=False)
        pd.DataFrame(rows).to_csv(review / mine["items_file"], index=False)
        built = [{"feeder": FEEDER, "mix": "all", "step": row["step"]} for row in rows]
        (review / mine["built_file"]).write_text(yaml.safe_dump(built), encoding="utf-8")
        folders[season] = review
    return folders


@pytest.fixture(scope="module")
def run_folder(tmp_path_factory):
    folder = tmp_path_factory.mktemp("passes")
    _write_passes(folder)
    return folder


@pytest.fixture(scope="module")
def run_tables(run_folder, settings):
    return tables.run(STRATEGIES, run_folder, STAMP, WEIGHTS, settings)


def test_the_tables_of_a_run_name_the_settings_they_were_priced_under(run_tables):
    for name in ("costs_items", "costs_representatives", "costs_substations", "costs_area", "breakeven",
                 "costs_checks", "costs_settings"):
        table = run_tables[name]
        assert (table["transformer_price_source"] == "disco").all() or name == "costs_settings", name
        assert (table["escalation"] == "item_ppi").all() or name == "costs_settings", name
    for name in ("costs_area", "breakeven"):
        assert (run_tables[name]["homes_programme_option"] == "austin").all()
    assert (run_tables["costs_checks"]["transformer_fallback_items"] == 0).all()


def test_the_settings_table_holds_every_combination_of_the_three_settings(run_tables, rule):
    table = run_tables["costs_settings"]
    combos = table.groupby(["transformer_price_source", "escalation", "homes_programme_option"]).size()
    assert len(combos) == 2 * 2 * 3
    assert (combos == len(STRATEGIES) * 2 * len(rule["envelope"])).all()
    assert (table["timing"] == rule["timings"][0]).all() and (table["discount_rate"] == rule["central_rate"]).all()
    reference = table[table["strategy"] == rule["reference_strategy"]]
    assert (reference["delta_c"] == 0.0).all() and (reference["pv_programmes"] == 0.0).all()
    keys = ["strategy", "mix", "scope", "envelope", "transformer_price_source", "escalation", "homes_programme_option"]
    assert not table.duplicated(keys).any()
    area = run_tables["costs_area"]
    central = area[(area["timing"] == "even") & (area["discount_rate"] == 0.07)]
    mine = table[(table["transformer_price_source"] == "disco") & (table["escalation"] == "item_ppi")
                 & (table["homes_programme_option"] == "austin")]
    merged = mine.merge(central, on=["strategy", "mix", "scope", "envelope"], suffixes=("", "_area"))
    assert len(merged) == len(mine)
    assert (merged["pv_total"] == merged["pv_total_area"]).all() and (merged["wires_cost"] == merged["wires_cost_area"]).all()
    oncor = table[table["homes_programme_option"] == "oncor_per_kw"]
    limit = oncor[oncor["strategy"] == "flex_limit"]
    assert (limit["total_leaves_out"] == "homes").all() and limit["homes_programme_note"].str.contains("no column").all()
    assert (oncor[oncor["strategy"] != "flex_limit"]["total_leaves_out"].fillna("") == "").all()


def test_in_the_settings_table_each_setting_moves_only_what_it_should(run_tables, rule):
    table = run_tables["costs_settings"]
    keys = ["strategy", "mix", "scope", "envelope"]

    def pick(source, escalation, option):
        return table[(table["transformer_price_source"] == source) & (table["escalation"] == escalation)
                     & (table["homes_programme_option"] == option)].set_index(keys)

    start = pick("disco", "cpi_u", "austin")
    homes = pick("disco", "cpi_u", "brattle")
    assert (start["wires_cost"] == homes["wires_cost"]).all() and (start["pv_wires"] == homes["pv_wires"]).all()
    moved = start["pv_programmes"] != homes["pv_programmes"]
    assert set(start.index[moved].get_level_values("strategy")) == {"flex_limit"}
    assert (start["delta_c"] != homes["delta_c"]).equals(moved)
    escalated = pick("disco", "item_ppi", "austin")
    assert (escalated["pv_programmes"] == start["pv_programmes"]).all()
    assert (escalated["wires_cost"] > start["wires_cost"]).all()
    listed = pick("nlr_list", "cpi_u", "austin")
    assert (listed["pv_programmes"] == start["pv_programmes"]).all()
    assert (listed["wires_cost"] != start["wires_cost"]).all()
    assert (listed["substation_units_cost"] == start["substation_units_cost"]).all()


def test_the_break_even_table_gives_every_flex_total_under_each_home_programme_option(run_tables, rule):
    table = run_tables["breakeven"]
    row = table[(table["strategy"] == "flex_limit") & (table["scope"] == "all") & (table["envelope"] == 1.0)
                & (table["discount_rate"] == 0.07)].iloc[0]
    homes = 10.0 * 5 + 4.0 * 5
    assert row["pv_homes_programme_austin"] == pytest.approx(
        present_value.programme(30, homes, 0.07, 20) + present_value.programme_once(75, homes, 0.07, 20))
    assert row["pv_homes_programme_brattle"] == pytest.approx(present_value.programme(33.0, homes, 0.07, 20))
    assert pd.isna(row["pv_homes_programme_oncor_per_kw"])
    assert row["pv_total_homes_austin"] == pytest.approx(row["pv_total"])
    assert row["pv_total_homes_brattle"] - row["pv_total_homes_oncor_per_kw"] == pytest.approx(
        row["pv_homes_programme_brattle"])
    assert row["delta_c"] == pytest.approx(row["pv_total_reference"] - row["pv_total"])
    assert row["delta_c_homes_austin"] == pytest.approx(row["delta_c"])
    assert row["delta_c_homes_austin"] - row["delta_c_homes_brattle"] == pytest.approx(
        row["pv_homes_programme_brattle"] - row["pv_homes_programme_austin"])
    cars = 10.0 * 3 + 4.0 * 3
    assert row["delta_c"] == pytest.approx(row["pv_avoided"] - present_value.programme(440.92, cars, 0.07, 20)
                                           - row["pv_homes_programme_austin"])
    assert row["break_even_payment"] == pytest.approx(
        row["pv_avoided"] / ((cars + homes) * present_value.ramp_factor(0.07, 20)))
    expected = table[(table["strategy"] == "flex_expected") & (table["scope"] == "all") & (table["envelope"] == 1.0)
                     & (table["discount_rate"] == 0.07)].iloc[0]
    assert expected["delta_c_homes_brattle"] == pytest.approx(expected["delta_c"])
    assert pd.isna(expected["programme_cost_per_homes_year"])


def test_delta_c_is_the_reference_total_less_the_strategy_total_and_positive_when_the_strategy_costs_less(
        run_tables, rule):
    table = run_tables["breakeven"]
    less = table["pv_total"] < table["pv_total_reference"]
    assert less.any()
    assert (table.loc[less, "delta_c"] > 0).all() and (table.loc[~less, "delta_c"] <= 0).all()
    assert (table["delta_c"] == table["pv_total_reference"] - table["pv_total"]).all()
    area = run_tables["costs_area"]
    keys = ["mix", "scope", "envelope", "discount_rate"]
    names = [f"pv_total_homes_{name}" for name in rule["programmes"]["homes"]["options"]]
    reference = area[(area["strategy"] == rule["reference_strategy"]) & (area["timing"] == rule["timings"][0])]
    merged = table.merge(reference[keys + names], on=keys, suffixes=("", "_reference"))
    assert len(merged) == len(table)
    for name in names:
        delta = merged[name.replace("pv_total", "delta_c")]
        assert (delta == merged[f"{name}_reference"] - merged[name]).all()
    compact = run_tables["costs_settings"]
    keys = ["mix", "scope", "envelope", "transformer_price_source", "escalation", "homes_programme_option"]
    reference = compact[compact["strategy"] == rule["reference_strategy"]]
    merged = compact.merge(reference[keys + ["pv_total"]], on=keys, suffixes=("", "_reference"))
    assert len(merged) == len(compact)
    assert (merged["delta_c"] == merged["pv_total_reference"] - merged["pv_total"]).all()
    less = merged["pv_total"] < merged["pv_total_reference"]
    assert less.any() and (merged.loc[less, "delta_c"] > 0).all()


def test_the_option_per_kw_is_computed_when_the_circuits_table_holds_the_reduction(tmp_path, settings):
    _write_passes(tmp_path, reduction=True)
    chosen = dict(settings, costs=tables.with_settings(settings["costs"], options={"homes": "oncor_per_kw"}))
    found = tables.run(STRATEGIES, tmp_path, STAMP, WEIGHTS, chosen)
    area = found["costs_area"]
    row = area[(area["strategy"] == "flex_limit") & (area["scope"] == "all") & (area["envelope"] == 1.0)
               & (area["timing"] == "even") & (area["discount_rate"] == 0.07)].iloc[0]
    reduction = 10.0 * 2.0 + 4.0 * 2.0
    assert row["pv_homes_programme"] == pytest.approx(present_value.programme(35, reduction, 0.07, 20))
    assert row["total_leaves_out"] == "" and row["homes_programme_note"] == ""
    representatives = found["costs_representatives"]
    assert set(representatives[representatives["strategy"] == "flex_limit"]["homes_event_reduction_kw"]) == {2.0}
    assert set(representatives[representatives["strategy"] == "reinforce"]["homes_event_reduction_kw"]) == {0.0}


# ---------------------------------------------------------------- the repair

def test_the_repair_prices_the_review_items_by_the_rules_of_the_growth_items(tmp_path, settings, price_table, rule):
    folders = _write_reviews(tmp_path, settings)
    found = repair.repair_tables(folders, settings)
    priced = found["costs_repair_items"]
    assert len(priced) == 7 and (priced["feeder"] == FEEDER).all()
    assert priced[priced["season"] == "winter"]["built_entries"].eq(5).all()
    winter = priced[priced["season"] == "winter"].set_index("element")
    line = prices.line_row(price_table, rule["prices"]["line_kinds"]["rebuilt"], "lv", 2, "overhead", 205.0, 0.12)
    assert winter.loc["l(a-b)", "base_cost"] == pytest.approx(
        30.0 * line["price"] * items.escalation_factor(rule, "line"))
    unit = prices.transformer_row(price_table, 1, 50.0, 7.2, 0.12)
    assert winter.loc["tr(b)", "base_cost"] == pytest.approx(unit["price"] * items.escalation_factor(rule, "transformer"))
    feeder = prices.line_row(price_table, rule["prices"]["line_kinds"]["new"], "mv", 3, "overhead", 525.0, 12.47)
    assert winter.loc["ng_express_2", "price_kind"] == "feeder"
    assert winter.loc["ng_express_2", "base_cost"] == pytest.approx(
        500.0 * feeder["price"] * items.escalation_factor(rule, "feeder"))
    assert winter.loc["l(m-n)", "price_kind"] == "regulator_bank"
    assert winter.loc["l(m-n)", "base_cost"] == pytest.approx(
        165000 / 3 * items.escalation_factor(rule, "regulator_bank"))
    assert not winter.loc["l(gone)", "priced"] and "catalog" in winter.loc["l(gone)", "price_note"]


def test_the_repair_is_the_sum_over_both_seasons_as_its_own_line(tmp_path, settings, rule):
    folders = _write_reviews(tmp_path, settings)
    found = repair.repair_tables(folders, settings)
    priced, line = found["costs_repair_items"], found["costs_repair"]
    total = line[(line["season"] == "all") & (line["price_kind"] == "all")].iloc[0]
    by_season = priced.groupby("season")["base_cost"].sum()
    assert total["base_cost"] == pytest.approx(by_season["winter"] + by_season["summer"])
    assert total["base_cost"] > max(by_season) and total["items"] == 7
    assert total["priced"] == 6 and total["without_price"] == 1
    assert total["cost_at_0.71"] == pytest.approx(0.71 * total["cost_at_1"])
    banks = line[(line["season"] == "all") & (line["price_kind"] == "regulator_bank")].iloc[0]
    assert banks["items"] == 2 and banks["units"] == 4.0
    assert banks["base_cost"] == pytest.approx(165000 * 4 / 3 * items.escalation_factor(rule, "regulator_bank"))
    both = line[(line["season"] == "all") & (line["price_kind"] == "line")].iloc[0]
    assert both["items"] == 3 and both["priced"] == 2 and both["rebuilt_m"] == 30.0 + 30.0 + 10.0
    assert set(line["season"]) == {"winter", "summer", "all"}
    assert (line["transformer_price_source"] == "disco").all() and (line["escalation"] == "item_ppi").all()


def test_the_repair_enters_no_other_table(tmp_path, run_folder, run_tables, settings):
    folders = _write_reviews(tmp_path, settings)
    found = tables.run(STRATEGIES, run_folder, STAMP, WEIGHTS, settings, folders)
    assert set(found) == set(run_tables) | {"costs_repair_items", "costs_repair"}
    for name, table in run_tables.items():
        pd.testing.assert_frame_equal(found[name], table)
    repaired = found["costs_repair"]
    total = repaired[(repaired["season"] == "all") & (repaired["price_kind"] == "all")]["base_cost"].iloc[0]
    assert total > 0
    for name in ("costs_area", "breakeven", "costs_settings"):
        assert not any("repair" in column for column in found[name].columns)
    assert found["breakeven"]["delta_c"].equals(run_tables["breakeven"]["delta_c"])


def test_the_sentences_table_holds_the_sentences_of_the_new_settings(settings):
    table = tables.sentences(settings).set_index("key")["sentence"]
    for key in ("costs.escalation_assumption", "costs.dollar_year_assumption", "costs.regulator_bank_assumption",
                "costs.repair_assumption", "costs.nlr_list.match_assumption",
                "costs.nlr_list.primary_classes_assumption", "costs.nlr_list.dollar_year_assumption",
                "costs.programmes.homes.options.austin.payment_assumption",
                "costs.programmes.homes.options.brattle.payment_assumption",
                "costs.programmes.homes.options.oncor_per_kw.value_assumption"):
        assert table[key].startswith("ASSUMPTION: "), key
    assert "units over 3" in table["costs.regulator_bank_assumption"]
    assert "sum over both seasons" in table["costs.repair_assumption"]
    assert "2018 is reported as the other end" in table["costs.dollar_year_assumption"]
