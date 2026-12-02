"""The tables of a pass, on a hand-made workspace of one feeder, one season and two mixes."""

import json
from pathlib import Path

import pandas as pd
import pytest

from dxsew import config
from dxsew.runs import collect
from dxsew.sources import smartds_dss as dss

FEEDER = "s1--f1"
CASE = "ZZ_A_s1_f1__ZZ"
MIXES = ("baseline", "stress")
LINES = """New Line.l(a-b) Units=km Length=0.01 bus1=hv1.1.2.3 bus2=mv1.1.2.3 phases=3 Linecode=3P_OH_BIG
New Line.l(b-c) Units=km Length=0.02 bus1=lv1.1.2 bus2=lv2.1.2 phases=2 Linecode=1P_OH_SMALL_2
New Line.l(b-c)_gh1 Units=km Length=0.02 bus1=lv2.1.2 bus2=lv3.1.2 phases=2 Linecode=1P_OH_SMALL_2
"""
TRANSFORMERS = ("New Transformer.tr(b) phases=1 windings=3 wdg=1 conn=wye bus=mv1.1 Kv=7.2 kva=25.0 "
                "wdg=2 conn=wye bus=lv1.1.0 Kv=0.12 kva=25.0 wdg=3 conn=wye bus=lv1.0.2 Kv=0.12 kva=25.0\n")
LOADS = """New Load.load_h1_1 bus1=lv2.1 kV=0.12 kW=1 Phases=1 daily=res_kw_1_pu
New Load.load_h1_2 bus1=lv2.2 kV=0.12 kW=1 Phases=1 daily=res_kw_1_pu
New Load.load_h2_1 bus1=lv3.1 kV=0.12 kW=1 Phases=1 daily=res_kw_2_pu
New Load.load_h3_1 bus1=lv3.1 kV=0.12 kW=1 Phases=1 daily=res_kw_3_pu
New Load.load_b1 bus1=lv3 kV=0.208 kW=5 Phases=3 daily=com_kw_9_pu
New Load.EVc_load_h1_1 bus1=lv2.1 kV=0.12 kW=3 Phases=1 daily=EVc_0
"""
CATALOG = {"catalog": "region", "feeders": {FEEDER: {
    "lines": {"2|lv|OH": [{"linecode": "1P_OH_SMALL_2", "normamps": 115.0},
                          {"linecode": "1P_OH_LARGE_2", "normamps": 205.0}],
              "3|lv|OH": [{"linecode": "3P_OH_BIG", "normamps": 525.0}],
              "3|mv|OH": [{"linecode": "3P_OH_BIG", "normamps": 525.0}]},
    "transformers": {}}}}
ITEMS = {
    "baseline": [],
    "stress": [
        {"round": 1, "step": "reconductor", "element": "l(b-c)", "was": "1P_OH_SMALL_2", "now": "1P_OH_LARGE_2",
         "count_before": 1, "count": 1, "length_m": 20.0, "kva": "", "peak": 150.0, "detail": ""},
        {"round": 1, "step": "reconductor", "element": "l(b-c)_gh1", "was": "1P_OH_SMALL_2", "now": "1P_OH_SMALL_2",
         "count_before": 1, "count": 3, "length_m": 20.0, "kva": "", "peak": 300.0, "detail": ""},
        {"round": 1, "step": "reconductor", "element": "l(a-b)", "was": "3P_OH_BIG", "now": "3P_OH_BIG",
         "count_before": 1, "count": 2, "length_m": 10.0, "kva": "", "peak": 600.0, "detail": ""},
        {"round": 2, "step": "service_transformer", "element": "tr(b)", "was": 25.0, "now": 50.0,
         "count_before": 1, "count": 1, "length_m": "", "kva": 50.0, "peak": 40.0, "detail": ""},
    ],
}
GROUPS = {"baseline": {"res_kw_1_pu": "baseline", "res_kw_2_pu": "baseline", "res_kw_3_pu": "baseline",
                       "com_kw_9_pu": "baseline"},
          "stress": {"res_kw_1_pu": "dm", "res_kw_2_pu": "un", "res_kw_3_pu": "baseline", "com_kw_9_pu": "dm"}}


def folder_of(mix: str) -> str:
    return f"s1_circuit_1_{mix}"


def write_workspace(runs_root: Path, settings: dict, season: str = "summer") -> Path:
    """A workspace with the files the collection reads, named by the setup."""
    curves, rule = settings["curves"], settings["passes"]
    workspace = runs_root / CASE / season / "workspace"
    results = workspace / curves["results_folder"]
    results.mkdir(parents=True)
    (workspace / curves["feeder_registry_file"]).write_text(
        json.dumps({"reverse_circuit_map": {"circuit_1": FEEDER}}), encoding="utf-8")
    days = workspace / curves["mix_days_folder"]
    days.mkdir()
    pd.DataFrame([{"Feeder": FEEDER, "Season": season, "Mix": mix, "Month": 7, "Day": 19, "Peak_kW": 41.0}
                  for mix in MIXES]).to_csv(days / curves["circuit_days_file"], index=False)
    pd.DataFrame([{"circuit_folder": folder_of(mix), "substation": "s1", "feeder": "circuit_1", "scenario": mix,
                   "n_loads": 6, "n_evs": 1, "n_storage": 1, "n_pv": 1, "n_loads_new": 2, "n_evs_new": 0,
                   "n_storage_new": 0, "n_pv_new": 0, "feeder_head_kva": 100.0, "heads": 1,
                   "network_growth_rounds": 2} for mix in MIXES]
                 ).to_csv(results / curves["circuit_summary_file"], index=False)
    aggregate = []
    for number, mix in enumerate(MIXES, start=1):
        for step, (p, q) in enumerate([(30.0, 5.0), (40.0 * number, 10.0), (20.0, 4.0)], start=1):
            aggregate.append({"P_3ph (kW)": p, "Q_3ph (kVAr)": q, "S_3ph (kVA)": (p * p + q * q) ** 0.5,
                              "timestep": step, "circuit_folder": folder_of(mix), "row_type": "data"})
        aggregate.append({"P_3ph (kW)": 999.0, "Q_3ph (kVAr)": 999.0, "S_3ph (kVA)": 999.0, "timestep": 0,
                          "circuit_folder": folder_of(mix), "row_type": "summary"})
    pd.DataFrame(aggregate).to_csv(results / curves["aggregate_file"], index=False)
    pd.DataFrame([{"circuit_folder": folder_of(mix), "v_pu_min": 0.94, "v_pu_max": 1.02, "n_loads_below": 2,
                   "n_loads_above": 0, "n_load_steps_outside": 7} for mix in MIXES]
                 ).to_csv(results / curves["voltage_summary_file"], index=False)
    growth = workspace / rule["growth_folder"]
    growth.mkdir()
    (growth / rule["catalog_file"]).write_text(json.dumps(CATALOG), encoding="utf-8")
    pd.DataFrame([{"Feeder": FEEDER, "homes": 3, "businesses": 1, "factor_homes": 0.9, "factor_businesses": 0.8,
                   "new_homes": 1, "companions": 0, "new_customers": 1, "blocks_built": 0}]
                 ).to_csv(growth / rule["customers_summary_file"], index=False)
    instantiation = workspace / rule["instantiation_folder"]
    instantiation.mkdir()
    pd.DataFrame([{"circuit_folder": folder_of(mix), "substation": "s1", "feeder": "circuit_1", "scenario": mix,
                   "rounds": 2, "items": len(ITEMS[mix]), "rebuilt_km": 0.02 if ITEMS[mix] else 0.0}
                  for mix in MIXES]).to_csv(instantiation / rule["built_summary_file"], index=False)
    pd.DataFrame([{"circuit_folder": folder_of(mix), "daily_name": shape, "scenario": group}
                  for mix in MIXES for shape, group in GROUPS[mix].items()]
                 ).to_csv(instantiation / rule["heating_file"], index=False)
    pd.DataFrame([{"circuit_folder": folder_of(mix), "n_daily_baseline": list(GROUPS[mix].values()).count("baseline"),
                   "n_daily_dm": list(GROUPS[mix].values()).count("dm"),
                   "n_daily_un": list(GROUPS[mix].values()).count("un"), "N_daily_total": 4}
                  for mix in MIXES]).to_csv(instantiation / rule["heating_summary_file"], index=False)
    for mix in MIXES:
        folder = instantiation / folder_of(mix)
        data = folder / rule["circuit_data_folder"]
        data.mkdir(parents=True)
        (data / rule["circuit_files"]["lines"]).write_text(LINES, encoding="utf-8")
        (data / rule["circuit_files"]["transformers"]).write_text(TRANSFORMERS, encoding="utf-8")
        (data / rule["circuit_files"]["loads"]).write_text(LOADS, encoding="utf-8")
        pd.DataFrame(ITEMS[mix], columns=["round", "step", "element", "was", "now", "count_before", "count",
                                          "length_m", "kva", "peak", "detail"]
                     ).to_csv(data / rule["items_file"], index=False)
        pd.DataFrame([{"round": 0, "step": "", "voltage_low_over": 3, "line_over": 2, "transformer_over": 1,
                       "note": ""},
                      {"round": 2, "step": "service_transformer", "voltage_low_over": 1, "line_over": 0,
                       "transformer_over": 0, "note": "done"}]).to_csv(data / rule["rounds_file"], index=False)
        pd.DataFrame([{"line": "l(a-b)", "level": "mv"}, {"line": "l(b-c)", "level": "lv"},
                      {"line": "l(b-c)_gh1", "level": "lv"}]).to_csv(data / rule["line_table_file"], index=False)
        pd.DataFrame([{"base": "load_h3", "segment": "residential", "storage_host": True},
                      {"base": "load_h1", "segment": "residential", "storage_host": mix == "stress"},
                      {"base": "load_b1", "segment": "commercial", "storage_host": True}]
                     ).to_csv(data / rule["hosts_file"], index=False)
        cars = folder / rule["cars_file"]
        cars.parent.mkdir(parents=True)
        pd.DataFrame([{"car": "EVc_0", "host": "load_h1", "group": "controlled"},
                      {"car": "EVu_0", "host": "load_h2", "group": "uncontrolled"},
                      {"car": "EVu_1", "host": "load_h3", "group": "uncontrolled"}]).to_csv(cars, index=False)
    return workspace


@pytest.fixture()
def settings():
    return config.load_setup()


@pytest.fixture()
def tables(tmp_path, settings):
    write_workspace(tmp_path, settings, "summer")
    write_workspace(tmp_path, settings, "winter")
    batch = pd.DataFrame([{"case": CASE, "season": season, "phase": phase, "status": "ok"}
                          for season in ("summer", "winter") for phase in ("pre", "8")])
    return collect.collect("p", tmp_path, batch, None, ["summer", "winter"], "8", settings, "curves.csv")


def test_one_row_per_representative_season_and_mix(tables):
    circuits = tables["circuits"]
    assert len(circuits) == 4
    assert set(zip(circuits["season"], circuits["mix"])) == {(s, m) for s in ("summer", "winter") for m in MIXES}
    row = circuits[(circuits["season"] == "summer") & (circuits["mix"] == "stress")].iloc[0]
    assert row["representative"] == FEEDER and row["pass"] == "p" and row["case"] == CASE
    assert row["max_p_kw"] == 80.0 and row["v_pu_min"] == 0.94 and row["n_loads_below"] == 2
    assert row["head_curve_file"] == "curves.csv" and row["failed_phase"] == ""
    assert row["n_loads_new"] == 2 and row["network_growth_rounds"] == 2


def test_counts_of_buildings_cars_and_homes(tables):
    circuits = tables["circuits"].set_index(["season", "mix"])
    stress, base = circuits.loc[("summer", "stress")], circuits.loc[("summer", "baseline")]
    assert (stress["buildings_baseline"], stress["buildings_dm"], stress["buildings_un"]) == (1, 2, 1)
    assert (stress["cars_controlled"], stress["cars_uncontrolled"], stress["cars"]) == (1, 2, 3)
    assert stress["homes"] == 3
    assert (stress["homes_baseline"], stress["homes_dm"], stress["homes_un"]) == (1, 1, 1)
    assert stress["homes_storage"] == 2
    # load_h1 is in the fuel backup group and has a battery, load_h3 has a battery: two homes, each once
    assert stress["homes_fuel_backup_or_storage"] == 2
    assert base["homes_storage"] == 1 and base["homes_fuel_backup_or_storage"] == 1
    assert base["homes_baseline"] == 3


def test_head_curves_hold_the_data_rows_only(tables):
    curves = tables["curves"]
    assert list(curves.columns) == ["pass", "representative", "season", "mix", "step", "kw", "kvar"]
    assert len(curves) == 4 * 3
    mine = curves[(curves["season"] == "winter") & (curves["mix"] == "baseline")]
    assert mine["step"].tolist() == [1, 2, 3]
    assert mine["kw"].tolist() == [30.0, 40.0, 20.0] and mine["kvar"].tolist() == [5.0, 10.0, 4.0]


def test_quantities_hold_what_was_built_and_the_limits_before_and_after(tables):
    quantities = tables["quantities"].set_index(["season", "mix"])
    row = quantities.loc[("summer", "stress")]
    assert row["items"] == 4 and row["rebuilt_km"] == 0.02
    assert (row["round0_voltage_low_over"], row["round0_line_over"], row["round0_transformer_over"]) == (3, 2, 1)
    assert (row["last_voltage_low_over"], row["last_line_over"], row["last_transformer_over"]) == (1, 0, 0)
    assert row["last_round"] == 2 and row["last_round_note"] == "done"


def test_items_read_level_phases_and_ampacity_from_the_catalog(tables):
    items = tables["items"]
    items = items[items["season"] == "summer"].set_index("element")
    assert len(items) == 4
    rebuilt = items.loc["l(b-c)"]
    assert (rebuilt["level"], rebuilt["phases"], rebuilt["construction"], rebuilt["ampacity"]) == ("lv", 2, "OH", 205.0)
    assert rebuilt["voltage_kv"] == 0.12 and rebuilt["catalog_keys"] == 1
    second = items.loc["l(b-c)_gh1"]
    assert second["ampacity"] == 115.0 and second["voltage_kv"] == 0.12
    # the code 3P_OH_BIG sits under a low and a medium voltage key; the line itself is medium voltage
    both = items.loc["l(a-b)"]
    assert (both["level"], both["phases"], both["catalog_keys"]) == ("mv", 3, 2)
    assert both["voltage_kv"] == 7.2
    unit = items.loc["tr(b)"]
    assert (unit["phases"], unit["primary_kv"], unit["secondary_kv"]) == (1, 7.2, 0.12)
    assert unit["level"] == "" and rebuilt["primary_kv"] == ""


def test_customers_table(tables):
    customers = tables["customers"]
    assert len(customers) == 2
    assert customers["new_homes"].tolist() == [1, 1] and customers["representative"].tolist() == [FEEDER, FEEDER]


def test_summary_counts_items_and_weighs_the_larger_season(tables, settings):
    quantities = tables["quantities"].copy()
    quantities.loc[(quantities["season"] == "winter") & (quantities["mix"] == "stress"), "items"] = 7
    weights = pd.Series({FEEDER: 10.0})
    summary = collect.summary_table(quantities, tables["items"], weights, settings["passes"], config.load_units())
    summary = summary.set_index("mix")
    assert summary.loc["stress", "circuit_runs"] == 2
    assert summary.loc["stress", "items"] == 8 and summary.loc["stress", "line_items"] == 6
    assert summary.loc["stress", "line_km"] == pytest.approx(2 * 0.05)
    assert summary.loc["stress", "transformer_units"] == 2
    assert summary.loc["stress", "weighted_items"] == 70.0
    assert summary.loc["baseline", "items"] == 0 and summary.loc["baseline", "weighted_items"] == 0.0


def test_a_failed_case_season_gets_one_row_unless_it_was_repeated(tmp_path, settings):
    write_workspace(tmp_path, settings, "summer")
    batch = pd.DataFrame([{"case": CASE, "season": "summer", "phase": "5a", "status": "failed"},
                          {"case": CASE, "season": "summer", "phase": "8", "status": "skipped"}])
    failed = collect.collect("p", tmp_path, batch, None, ["summer"], "8", settings, "c.csv")
    assert len(failed["circuits"]) == 1 and failed["circuits"]["failed_phase"].iloc[0] == "5a"
    assert len(failed["items"]) == 0 and len(failed["curves"]) == 0
    repeat = pd.DataFrame([{"case": CASE, "season": "summer", "repeat_last_phase_ok": True}])
    again = collect.collect("p", tmp_path, batch, repeat, ["summer"], "8", settings, "c.csv")
    assert len(again["circuits"]) == 2 and again["circuits"]["repeated"].all()


def test_a_missing_workspace_is_noted(tmp_path, settings):
    batch = pd.DataFrame([{"case": CASE, "season": "summer", "phase": "8", "status": "ok"}])
    found = collect.collect("p", tmp_path, batch, None, ["summer"], "8", settings, "c.csv")
    assert found["circuits"]["note"].iloc[0].startswith("no results")


def test_bus_voltages_spread_from_windings_along_lines():
    lines = dss.parse_lines(LINES)
    transformers = dss.parse_transformers(TRANSFORMERS, 2)
    kv = collect.bus_voltages(lines, transformers)
    assert kv == {"mv1": 7.2, "lv1": 0.12, "hv1": 7.2, "lv2": 0.12, "lv3": 0.12}


def test_code_entry_prefers_the_level_of_the_line():
    entries = [{"level": "lv", "key": "3|lv|OH"}, {"level": "mv", "key": "3|mv|OH"}]
    assert collect.code_entry(entries, "mv")["key"] == "3|mv|OH"
    assert collect.code_entry(entries, None)["key"] == "3|lv|OH"
    assert collect.code_entry(entries, "hv")["key"] == "3|lv|OH"
    assert collect.code_entry([], "mv") is None
