"""The building choice (decision K111) on small made-up data: draws, caps, limits, lists and equal bytes."""

import copy
import json
import math

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from dxsew import config
from dxsew.fit import building_search as bs
from dxsew.fit import buildings

CLASSES = ("heat_pump", "electric", "gas", "other")
REPS = ("a--1", "b--2")


def made_up_data(seed: int = 0, homes_per_shape=(5, 12, 1), businesses=3) -> tuple[bs.Data, list[dict]]:
    """Two representatives with a few shapes each, sixty homes and twelve businesses with made-up curves."""
    rng = np.random.default_rng(seed)
    hours = pd.date_range("2018-01-01 01:00", periods=24 * 365, freq="h")
    day = np.sin(np.arange(len(hours)) * 2 * np.pi / 24)
    year = np.cos(np.arange(len(hours)) * 2 * np.pi / len(hours))
    rows, curves = [], []
    for sector, ids in (("res", range(1, 61)), ("com", range(1, 13))):
        for b in ids:
            cls = CLASSES[b % len(CLASSES)] if sector == "res" else ""
            lean = {"heat_pump": 0.8, "electric": 0.4, "gas": -0.3, "other": 0.0, "": 0.1}[cls]
            rows.append({"sector": sector, "bldg_id": b, "annual_meta_kwh": 1000.0 + b, "heat_class": cls})
            curves.append((1.0 + 0.3 * day * rng.uniform(0.5, 1.5) + lean * year + rng.uniform(0, 0.2, len(hours))) / 1000)
    b = pd.DataFrame(rows)
    hourly = np.array(curves)
    shapes = []
    for i, rep in enumerate(REPS):
        for j, n in enumerate(homes_per_shape):
            candidates = sorted(int(x) for x in rng.choice(np.arange(1, 61), size=30, replace=False))
            shapes.append({"representative": rep, "shape": f"res_{i}{j}.parquet", "sector": "res", "customers": n,
                           "chosen": candidates[0], "candidates": candidates})
        candidates = list(range(1, 13))
        shapes.append({"representative": rep, "shape": f"com_{i}.parquet", "sector": "com", "customers": businesses,
                       "chosen": candidates[i], "candidates": candidates})
    sh = pd.DataFrame(shapes)
    sh["subset"] = [bs.sample_of(r.candidates, r.chosen, r.customers, 10, 0, r.representative, r.shape)
                    for r in sh.itertuples(index=False)]
    weights = pd.Series({"a--1": 100.0, "b--2": 40.0})
    sh["w"] = weights.loc[sh["representative"]].to_numpy()
    sh["shape_annual_kwh"] = 5000.0
    sh = sh.sort_values(["representative", "shape"]).reset_index(drop=True)
    row = {(s, int(i)): k for k, (s, i) in enumerate(zip(b["sector"], b["bldg_id"]))}
    target = pd.Series(1.0 + 0.2 * day + 0.5 * year + rng.uniform(0, 0.05, len(hours)), index=hours)
    d = bs.Data(sh=sh, b=b, row=row, cls=dict(zip(zip(b["sector"], b["bldg_id"]), b["heat_class"])),
                recs={c: 1 / len(CLASSES) for c in CLASSES}, classes=CLASSES, hourly=hourly, target=target,
                weights=weights, recipe_customers=sh.groupby("representative")["customers"].sum().to_dict(),
                folders={"res": "homes_folder", "com": "businesses_folder"})
    cases = [{"case": f"case_{rep}", "representative": rep} for rep in REPS]
    return d, cases


def loose_rule(tolerance: float = 0.9) -> dict:
    rule = copy.deepcopy(config.load_setup()["buildings"])
    rule["heating"]["tolerance"] = tolerance
    return rule


def class_customers(d: bs.Data, alloc: dict) -> dict:
    sector = d.sh.set_index(["representative", "shape"])["sector"]
    out = {c: 0 for c in d.classes}
    for key, items in alloc.items():
        if sector.loc[key] == "res":
            for b, n in items:
                out[d.cls[("res", b)]] += n
    return out


def test_shape_generator_gives_one_order_per_seed():
    d, _ = made_up_data()
    r = next(d.sh.itertuples(index=False))
    other = list(d.sh.itertuples(index=False))[-1]
    first = bs.order(r, 5)
    bs.order(other, 5)
    assert bs.order(r, 5) == first
    assert sorted(first) == sorted(r.subset)
    assert bs.order(r, 6) != first
    assert bs.shape_rng(5, "a--1", "x.parquet").random() == bs.shape_rng(5, "a--1", "x.parquet").random()
    assert bs.shape_rng(5, "a--1", "x.parquet").random() != bs.shape_rng(5, "a--1", "y.parquet").random()


def test_sample_keeps_the_chosen_building_and_its_size_rule():
    candidates = list(range(100, 140))
    few = bs.sample_of(candidates, 117, 3, 10, 0, "a--1", "s.parquet")
    many = bs.sample_of(candidates, 117, 25, 10, 0, "a--1", "s.parquet")
    whole = bs.sample_of(candidates, 117, 90, 10, 0, "a--1", "s.parquet")
    assert few[0] == 117 and len(few) == 10 and len(set(few)) == 10 and few[1:] == sorted(few[1:])
    assert many[0] == 117 and len(many) == 25
    assert sorted(whole) == candidates
    assert few == bs.sample_of(candidates, 117, 3, 10, 0, "a--1", "s.parquet")
    assert few != bs.sample_of(candidates, 117, 3, 10, 0, "a--1", "t.parquet")


def test_cap_is_nominal_or_the_even_spread_when_the_sample_is_short():
    sh = pd.DataFrame({"representative": ["a--1"] * 4, "shape": ["p", "q", "r", "s"], "customers": [10, 10, 1, 41],
                       "subset": [list(range(10)), [1, 2], list(range(10)), list(range(41))]})
    d = bs.Data(sh=sh, b=pd.DataFrame(), row={}, cls={}, recs={}, classes=(), hourly=np.zeros((0, 0)),
                target=pd.Series(dtype=float), weights=pd.Series(dtype=float))
    caps = bs.caps_of(d, "0.25")
    assert caps[("a--1", "p")] == (3, 3, False)            # ceil(0.25 x 10) = 3, ten buildings are enough
    assert caps[("a--1", "q")] == (5, 3, True)             # two buildings: ceil(10 / 2) = 5, below the limit
    assert caps[("a--1", "r")] == (1, 1, False)
    assert caps[("a--1", "s")] == (11, 11, False)          # ceil(10.25) = 11
    assert bs.caps_of(d, "0.10")[("a--1", "p")] == (1, 1, False)
    for (cap, nominal, short), r in zip(caps.values(), sh.itertuples(index=False)):
        assert nominal == math.ceil(r.customers / 4) and cap * len(r.subset) >= r.customers and short == (cap > nominal)


def test_start_places_every_customer_in_its_sample():
    d, _ = made_up_data()
    start = bs.start_allocation(d, 3, 20)
    for r in d.sh.itertuples(index=False):
        items = start[(r.representative, r.shape)]
        assert sum(n for _b, n in items) == r.customers and all(b in r.subset for b, _n in items)
    assert start == bs.start_allocation(d, 3, 20)
    assert start != bs.start_allocation(d, 4, 20)


def test_a_move_that_breaks_the_heating_limit_is_never_taken():
    d, _ = made_up_data(homes_per_shape=(8, 12, 6))
    mask = buildings.fit_mask(d.target.index, 21)
    h_fit, t_fit, _n = buildings.fit_arrays(d, mask)
    start = bs.start_allocation(d, 1, 20)
    before = class_customers(d, start)
    # The reference is the start's own weighted mix and the tolerance is smaller than one customer's share,
    # so every move between two classes would break the limit.
    weight = d.sh.set_index(["representative", "shape"])["w"]
    mix = {c: 0.0 for c in d.classes}
    for key, items in start.items():
        if key[1].startswith("res"):
            for b, n in items:
                mix[d.cls[("res", b)]] += n * weight.loc[key]
    d.recs = {c: mix[c] / sum(mix.values()) for c in d.classes}
    tolerance = 0.5 * weight.min() / sum(mix.values())
    free, free_info = bs.search(d, start, 1, h_fit, t_fit, 1e-12, 60, tolerance, heat=False)
    held, held_info = bs.search(d, start, 1, h_fit, t_fit, 1e-12, 60, tolerance, heat=True)
    assert class_customers(d, free) != before                       # without the limit the mix moves
    assert class_customers(d, held) == before                       # with it no customer changes class
    assert held_info["moves"] > 0 and held_info["fit_sse_end"] < held_info["fit_sse_start"]
    assert max(abs(g) for g in held_info["heat_gap_end_pp"]) <= 100 * tolerance
    assert free_info["fit_sse_end"] <= held_info["fit_sse_end"]
    assert bs.gate(d, held, tolerance, True, None)["passed"]
    assert not bs.gate(d, free, tolerance, True, None)["passed"]
    with pytest.raises(bs.ChoiceError, match="heating"):
        bs.require_gate(bs.gate(d, free, tolerance, True, None))
    d.recs = {c: float(i == 0) for i, c in enumerate(d.classes)}
    with pytest.raises(bs.ChoiceError, match="start breaks the heating limit"):
        bs.search(d, start, 1, h_fit, t_fit, 1e-12, 60, tolerance, heat=True)


def test_search_keeps_every_building_under_its_cap():
    d, _ = made_up_data()
    mask = buildings.fit_mask(d.target.index, 21)
    h_fit, t_fit, _n = buildings.fit_arrays(d, mask)
    alloc, info = bs.search(d, bs.start_allocation(d, 2, 20), 2, h_fit, t_fit, 1e-12, 60, 0.9, heat=True, share="0.25")
    caps = bs.caps_of(d, "0.25")
    assert all(max(n for _b, n in items) <= caps[key][0] for key, items in alloc.items())
    assert info["stop"] == "no move helps" and info["repair_shapes_stuck"] == 0
    assert (info["fit_sse_start"] == info["fit_sse_after_repair"]) == (info["repair_moves"] == 0)
    assert info["fit_sse_end"] <= info["fit_sse_after_repair"]
    row = bs.gate(d, alloc, 0.9, True, "0.25")
    assert row["passed"] and row["shapes_over_cap"] == 0 and row["customers"] == int(d.sh["customers"].sum())


def test_list_format_and_the_three_stops():
    d, cases = made_up_data()
    result = buildings.run(d, cases, 7, False, loose_rule(), 21)
    lists = result["lists"]
    assert sorted(lists) == [c["case"] for c in cases]
    for case in cases:
        table = lists[case["case"]]
        mine = d.sh[d.sh["representative"] == case["representative"]]
        assert list(table.columns) == ["representative", "shape", "sector", "bldg_id", "count"]
        assert set(table["representative"]) == {case["representative"]} and set(table["sector"]) <= {"res", "com"}
        assert set(table["shape"]) == set(mine["shape"])
        assert table.groupby("shape")["count"].sum().to_dict() == mine.set_index("shape")["customers"].to_dict()
        bs.check_list(table, mine, "list")
    rep = cases[0]["representative"]
    mine = d.sh[d.sh["representative"] == rep]
    good = lists[cases[0]["case"]]
    outside = good.copy()
    shape = outside["shape"].iloc[0]
    known = set(mine.set_index("shape").loc[shape, "candidates"])
    outside.loc[0, "bldg_id"] = next(b for b in range(1, 200) if b not in known)
    with pytest.raises(bs.ChoiceError, match="not in the shape's matched set"):
        bs.check_list(outside, mine, "list")
    short = good.copy()
    at = short["count"].idxmax()
    assert short.loc[at, "count"] > 1
    short.loc[at, "count"] -= 1
    with pytest.raises(bs.ChoiceError, match="customers"):
        bs.check_list(short, mine, "list")
    with pytest.raises(bs.ChoiceError, match="not listed"):
        bs.check_list(good[good["shape"] != shape].reset_index(drop=True), mine, "list")
    with pytest.raises(bs.ChoiceError, match="columns"):
        bs.check_list(good[["shape", "representative", "sector", "bldg_id", "count"]], mine, "list")
    # The same three faults in an allocation stop the run before anything is written.
    alloc = {(r, s): list(zip(g["bldg_id"], g["count"])) for (r, s), g in result["allocation"].groupby(["representative", "shape"])}
    assert bs.gate(d, alloc, 0.9, True, "0.25")["passed"]
    key = next(iter(alloc))
    for broken, text in (({**alloc, key: [(10 ** 6, n) for _b, n in alloc[key]]}, "outside the matched set"),
                         ({**alloc, key: alloc[key] + [(alloc[key][0][0], 1)]}, "do not add up"),
                         ({k: v for k, v in alloc.items() if k != key}, "without a building")):
        with pytest.raises(bs.ChoiceError, match=text):
            bs.require_gate(bs.gate(d, broken, 0.9, True, None))


def test_two_runs_with_one_seed_write_equal_bytes(tmp_path):
    files = {}
    for name in ("one", "two"):
        d, cases = made_up_data()
        result = buildings.run(d, cases, 11, False, loose_rule(), 21)
        record = {"seed": 11, "scores": result["scores"], "checks": result["checks"], "moves": result["info"]["moves"]}
        buildings.write_run(tmp_path / name, result["allocation"], result["recipe"], result["lists"], result["series"],
                            result["mask"], record)
        files[name] = {p.relative_to(tmp_path / name).as_posix(): p.read_bytes() for p in sorted((tmp_path / name).rglob("*"))
                       if p.is_file()}
    assert set(files["one"]) == {"allocation.csv", "recipe.csv", "area_series.csv", "run.json",
                                 "lists/case_a--1.csv", "lists/case_b--2.csv"}
    assert files["one"] == files["two"]
    assert files["one"]["lists/case_a--1.csv"].startswith(b"representative,shape,sector,bldg_id,count\n")
    assert files["one"]["allocation.csv"].startswith(
        b"representative,shape,sector,bldg_id,count,building_annual_meta_kwh,shape_annual_kwh,heat_class\n")
    assert files["one"]["recipe.csv"].startswith(b"Feeder,Parquet_Folder,Parquet_File,REAL_LOAD_COUNT\n")
    d, cases = made_up_data()
    other = buildings.run(d, cases, 12, False, loose_rule(), 21)
    assert other["allocation"].to_csv(index=False).encode() != files["one"]["allocation.csv"]


def test_holdout_leaves_its_months_out_of_the_fit_and_scores_them():
    d, cases = made_up_data()
    hours = d.target.index
    fit = buildings.fit_mask(hours, 21)
    hold = buildings.holdout_mask(hours, 21, [1, 7])
    month = buildings.month_of_start(hours)
    assert fit.sum() == 21 * 24 * 12 and hold.sum() == 21 * 24 * 10
    assert not hold[np.isin(month, [1, 7])].any() and (hold[~np.isin(month, [1, 7])] == fit[~np.isin(month, [1, 7])]).all()
    assert month[0] == 1 and month[-1] == 12                 # the hour ending at midnight belongs to the day before
    result = buildings.run(d, cases, 3, True, loose_rule(), 21)
    assert result["fit_hours"] == hold.sum() and (result["mask"] == hold).all()
    scores = result["scores"]
    assert set(scores["peak_error_all_hours_of_month"]) == {"1", "7"} and scores["scale"] > 0
    series = result["series"]
    check = ~fit
    peaks = [(series["scaled"][check & (month == m)].max() - series["target"][check & (month == m)].max())
             / series["target"][check & (month == m)].max() for m in range(1, 13)]
    assert scores["check_peak_error_monthly_mean_abs"] == pytest.approx(np.mean(np.abs(peaks)), rel=1e-12)


def test_heating_shares_and_classes_of_the_setup():
    heating = config.load_setup()["buildings"]["heating"]
    names = [entry["name"] for entry in heating["classes"]]
    shares = buildings.heating_shares(heating["reference"], names)
    homes = heating["reference"]["homes_million"]
    assert list(shares) == names and sum(shares.values()) == pytest.approx(1.0, abs=1e-12)
    assert shares[names[0]] == homes["central_heat_pump"] / homes["total"]
    assert shares[names[1]] == (homes["electricity"] - homes["central_heat_pump"]) / homes["total"]
    assert buildings.heat_class("Electricity", "Ducted Heat Pump", heating["classes"]) == names[0]
    assert buildings.heat_class("Electricity", "Non-Ducted Heat Pump", heating["classes"]) == names[1]
    assert buildings.heat_class("Natural Gas", "Ducted Heat Pump", heating["classes"]) == names[2]
    assert buildings.heat_class("Propane", "Ducted Heating", heating["classes"]) == names[3]
    assert buildings.heat_class(float("nan"), float("nan"), heating["classes"]) == names[3]


def test_hourly_curve_sums_the_points_of_each_hour():
    stamps = pd.date_range("2018-01-01 00:15", periods=12, freq="15min")       # period ending, Eastern Standard Time
    hours = pd.DatetimeIndex(["2017-12-31 23:00", "2018-01-01 00:00", "2018-01-01 01:00", "2018-01-01 02:00",
                              "2018-01-01 03:00"])                             # hour ending, Central Standard Time
    covered = buildings.covered_hours(stamps.to_numpy(), hours)
    assert covered.tolist() == [False, True, True, True, False]
    where = buildings.point_hours(stamps, hours[covered])
    assert where.tolist() == [0] * 4 + [1] * 4 + [2] * 4
    kw = np.arange(1.0, 13.0) * 4                                              # energy per point times points per hour
    assert buildings.hourly_of_points(kw, where, 3)[0].tolist() == [10 / 1000, 26 / 1000, 42 / 1000]


def test_block_keys_and_local_key_are_declared():
    assert config.SETUP_KEYS[buildings.BLOCK] == {key for key in config.load_setup()[buildings.BLOCK]
                                                  if not key.endswith("_assumption")}
    root = config.project_root()
    assert f"{buildings.LOCAL_KEY}:" in (root / "config" / "local.yaml.example").read_text(encoding="utf-8")
    assert buildings.BLOCK in config.load_runtime()["chunksize"]


def _workspace(folder, rule, rep, shapes, recipe_rows):
    files = rule["workspace_files"]
    for sector in ("res", "com"):
        path = folder / files["matches"][sector]
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame([{"Source_File": s["shape"], "State": "TX", "Matched_Buildings": str(s["candidates"]), "Tolerance": 5}
                      for s in shapes if s["sector"] == sector],
                     columns=["Source_File", "State", "Matched_Buildings", "Tolerance"]).to_csv(path, index=False)
    pd.DataFrame([{"Month": m, "Monthly_Average": 1.0 + m / 10, "Source_File": s["shape"], "Type": s["sector"]}
                  for s in shapes for m in range(1, 13)]).to_csv(folder / files["shape_averages"], index=False)
    table = folder / files["shape_table"]
    table.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"Feeder": rep, "Yearly_Type": s["sector"], "REAL_LOAD_COUNT": n, "Parquet_Name": s["shape"],
                   "bldg_id": float(s["chosen"])} for s in shapes for n in s["rows"]]).to_csv(table, index=False)
    pd.DataFrame(recipe_rows).to_csv(folder / files["recipe"], index=False)


def test_command_reads_cases_and_writes_one_list_per_case(tmp_path, monkeypatch):
    setup = config.load_setup()
    setup["buildings"]["heating"]["tolerance"] = 0.9
    rule = setup["buildings"]
    monkeypatch.setattr(buildings.config, "setup", lambda: copy.deepcopy(setup))
    pool, meta_root = tmp_path / "pool", tmp_path / "meta"
    local = {"data_root": str(tmp_path / "data"), "smart_ds_base": str(tmp_path), "eulp_metadata_root": str(meta_root),
             "building_files_root": str(pool)}
    monkeypatch.setattr(buildings, "load_local", lambda: local)
    rng = np.random.default_rng(0)
    stamps = pd.date_range("2018-01-01 00:15", periods=365 * 96, freq="15min").astype("datetime64[ns]")
    day = np.sin(np.arange(len(stamps)) * 2 * np.pi / 96)
    ids = {"res": list(range(1, 13)), "com": list(range(1, 5))}             # the same ids in both sectors
    for sector, numbers in ids.items():
        folder = pool / rule["sector_folders"][sector]
        folder.mkdir(parents=True)
        for b in numbers:
            energy = 0.2 + 0.1 * day * rng.uniform(0.2, 1.5) + rng.uniform(0, 0.05, len(stamps))
            pq.write_table(pa.table({"timestamp": stamps, buildings.TOTAL_COLUMN: energy.astype("float32")}),
                           folder / rule["building_file"].format(bldg_id=b))
    fuels = [("Electricity", "Ducted Heat Pump"), ("Electricity", "Ducted Heating"), ("Natural Gas", "Ducted Heating"),
             ("Propane", "Ducted Heating")]
    for sector, table in (("res", pd.DataFrame({"bldg_id": ids["res"],
                                                rule["metadata"]["res"]["annual_kwh_column"]: [9000.5 + b for b in ids["res"]],
                                                rule["heating"]["fuel_column"]: [fuels[b % 4][0] for b in ids["res"]],
                                                rule["heating"]["type_column"]: [fuels[b % 4][1] for b in ids["res"]]})),
                          ("com", pd.DataFrame({"bldg_id": ids["com"] * 2,
                                                rule["metadata"]["com"]["state_column"]: ["TX"] * 4 + ["OK"] * 4,
                                                rule["metadata"]["com"]["annual_kwh_column"]: [5e4 + b for b in ids["com"]] * 2}))):
        path = meta_root / rule["metadata"][sector]["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        table.to_csv(path, index=False)
    cases_root = tmp_path / "cases"
    plan = {"case_one": ("f1--a", [{"shape": "res_1.parquet", "sector": "res", "chosen": 3, "candidates": ids["res"][:8], "rows": [2, 1]},
                                   {"shape": "res_2.parquet", "sector": "res", "chosen": 9, "candidates": ids["res"][4:], "rows": [1]},
                                   {"shape": "com_1.parquet", "sector": "com", "chosen": 2, "candidates": ids["com"], "rows": [2]}]),
            "case_two": ("f2--b", [{"shape": "res_1.parquet", "sector": "res", "chosen": 5, "candidates": ids["res"], "rows": [4]},
                                   {"shape": "com_9.parquet", "sector": "com", "chosen": 4, "candidates": ids["com"][1:], "rows": [1]}])}
    for case, (rep, shapes) in plan.items():
        recipe = [{"Feeder": rep, "Parquet_Folder": rule["sector_folders"][s["sector"]],
                   "Parquet_File": rule["building_file"].format(bldg_id=s["chosen"]), "REAL_LOAD_COUNT": sum(s["rows"])}
                  for s in shapes]
        _workspace(cases_root / case / "summer" / "workspace", rule, rep, shapes, recipe)
    (cases_root / "not_a_case").mkdir()
    hours = pd.date_range("2018-01-01 01:00", periods=365 * 24, freq="h")
    target = tmp_path / "target.csv"
    pd.DataFrame({"cst_hour_ending": hours, "target_mw": 1.0 + 0.3 * np.sin(np.arange(len(hours)) * 2 * np.pi / 24)
                  }).to_csv(target, index=False)
    weights = tmp_path / "weights.csv"
    pd.DataFrame({"representative": ["f1--a", "f2--b"], "weight": [30.0, 12.5]}).to_csv(weights, index=False)

    def call(out, *extra):
        return buildings.main(["--cases-root", str(cases_root), "--target", str(target), "--weights", str(weights),
                               "--seed", "4", "--out", str(out), "--workers", "1", *extra])

    assert call(tmp_path / "out1") == 0
    assert call(tmp_path / "out2", "--inputs", str(tmp_path / "out1" / "inputs")) == 0
    assert call(tmp_path / "out1", "--holdout") == 0
    name = rule["series_name"].format(seed=4)
    one, two = tmp_path / "out1" / name, tmp_path / "out2" / name
    names = sorted(p.relative_to(one).as_posix() for p in one.rglob("*") if p.is_file())
    assert names == ["allocation.csv", "area_series.csv", "lists/case_one.csv", "lists/case_two.csv", "recipe.csv", "run.json"]
    for relative in names[:-1]:
        assert (one / relative).read_bytes() == (two / relative).read_bytes()
    records = [json.loads((folder / "run.json").read_text(encoding="utf-8")) for folder in (one, two)]
    for record in records:
        record.pop("time")
    assert records[0] == records[1]
    record = records[0]
    assert record["target_hours"] == 365 * 24 and record["hours"] == 365 * 24 - 1     # the last hour lacks its points
    assert record["shapes"] == 5 and record["customers"] == 11 and record["checks"]["passed"]
    assert record["inputs"]["cases"] == ["case_one", "case_two"] and record["inputs"]["building_files"] == {"res": 12, "com": 4}
    assert any(key.endswith("_assumption") for key in record["assumptions"])
    listed = pd.read_csv(one / "lists" / "case_one.csv")
    assert set(listed["representative"]) == {"f1--a"} and listed["count"].sum() == 6
    assert listed.groupby("shape")["count"].sum().to_dict() == {"com_1.parquet": 2, "res_1.parquet": 3, "res_2.parquet": 1}
    allocation = pd.read_csv(one / "allocation.csv")
    homes = allocation[allocation["sector"] == "res"]
    assert (homes["building_annual_meta_kwh"] == 9000.5 + homes["bldg_id"]).all()
    assert (allocation.loc[allocation["sector"] == "com", "building_annual_meta_kwh"] > 4e4).all()
    assert (tmp_path / "out1" / (name + rule["holdout_suffix"]) / "run.json").is_file()
    with pytest.raises(SystemExit):
        call(tmp_path / "out1")                                    # a run never writes over another
    (cases_root / "case_two" / "summer" / "workspace" / rule["workspace_files"]["recipe"]).write_text(
        "Feeder,Parquet_Folder,Parquet_File,REAL_LOAD_COUNT\nf2--b,x,1-0.parquet,3\nf3--c,x,2-0.parquet,2\n", encoding="utf-8")
    with pytest.raises(bs.ChoiceError, match="2 feeders"):
        call(tmp_path / "out3")
