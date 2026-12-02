"""Cost tables of the passes: items, representatives, substations, the area and the break-even payment (decisions K87 to K92).

Run from the repository::

    uv run python -m dxsew.costs.tables --stamp <stamp> --strategy <strategy>=<pass> [--strategy ...] \\
        --weights <representatives_real parquet> [--tables <folder>] [--tables-stamp <stamp>] \\
        [--out <folder>] [--setup <id>]

Each ``--strategy`` names a strategy of the setup and the pass that ran it. The
command reads, in ``--tables`` (default ``<data_root>/<output_folder>``), the
tables of each pass (``pass_items_``, ``pass_circuits_`` and ``pass_quantities_<pass>_<stamp>.csv``
of ``dxsew.runs.collect``), its substation check (``substation_check_<pass>_<stamp>.csv``
and, when it is there, ``substation_check_gates_<pass>_<stamp>.csv`` for the two
peaks of the area) and ``substation_ratios_<stamp>.csv`` (``dxsew.assembly.substation_check``;
its column ``customers``, when it is there, gives the customers of the area), and
writes, in ``--out`` (default the same folder):

- ``costs_items_<stamp>.csv``: every item of every pass with its price row, its
  base cost in dollars of the report year and its cost at both envelope ends;
- ``costs_representatives_<stamp>.csv``: per strategy, mix and representative the
  wires cost by season and the larger of the two, the weight, the managed
  devices and the customers left outside the voltage band after the last round;
- ``costs_substations_<stamp>.csv``: per strategy, mix and substation the wires
  cost of its feeders, the transformer units added and their cost;
- ``costs_area_<stamp>.csv``: per strategy, mix, scope, envelope end, timing and
  discount rate the present values, the weighted customers outside the band,
  the customers of the area, the cost per customer and the two peaks of the area;
- ``breakeven_<stamp>.csv``: per Flex strategy, mix, scope, envelope end and
  discount rate the present value avoided against the reference strategy, the
  managed devices, the break-even payment, the peak relief both ways and the
  present value avoided per kW of each relief;
- ``costs_checks_<stamp>.csv``: the checks of the sums;
- ``costs_<texts key>_<stamp>.csv`` (the texts key of ``config/runtime.yaml``): every
  sentence of the setup blocks the costs rest on, word for word.

The scope ``all`` holds every representative; ``without`` leaves out the term of
the representatives of ``costs.report_without`` and changes no weight. The rules
and formulas are in docs/costs.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from dxsew import config
from dxsew.config import Paths, load_local, load_runtime, load_sample_settings, load_units
from dxsew.costs import items as items_module
from dxsew.costs import present_value
from dxsew.costs import prices as price_module
from dxsew.frame.sample import write_csv
from dxsew.runs.collect import read_weights

ALL, WITHOUT = "all", "without"
SCOPES = (ALL, WITHOUT)
UNDER, ABOVE = "last_voltage_low_over", "last_voltage_high_over"
KEYS = ["subregion", "substation"]
SENTENCE_BLOCKS = ("adoption", "strategies", "passes", "substation_check", "costs")
PEAKS = ("area_peak_kw", "own_peaks_sum_kw")


def _season_wide(table: pd.DataFrame, value: str, name: str, seasons: list[str]) -> pd.DataFrame:
    """One column ``<name>_<season>`` per season and ``name``, their largest, per (mix, representative)."""
    wide = table.pivot_table(index=["mix", "representative"], columns="season", values=value, aggfunc="sum",
                             sort=False).reindex(columns=seasons)
    wide.columns = [f"{name}_{season}" for season in seasons]
    wide[name] = wide.max(axis=1)
    return wide


def representative_costs(strategy: str, items: pd.DataFrame, circuits: pd.DataFrame, quantities: pd.DataFrame,
                         weights: pd.Series, rule: dict) -> pd.DataFrame:
    """Per mix and representative of one pass: wires cost, weight, managed devices, customers outside the band.

    The wires cost of a season is the sum of the base costs of the items of that circuit run; the
    representative's cost is the larger of its seasons (the setup's seasons sentence). The managed
    devices and the customers outside the band also take the larger of the seasons.
    """
    runs = circuits[circuits["mix"].notna() & (circuits["mix"].astype(str) != "")].copy()
    seasons = list(dict.fromkeys(runs["season"]))
    keys = ["mix", "representative", "season"]
    cost = items.groupby(keys)["base_cost"].sum() if len(items) else pd.Series(dtype=float)
    unpriced = items[~items["priced"].astype(bool)].groupby(keys).size() if len(items) else pd.Series(dtype=float)
    index = pd.MultiIndex.from_frame(runs[keys])
    runs["wires_cost"] = cost.reindex(index).fillna(0.0).to_numpy()
    runs["items_without_price"] = unpriced.reindex(index).fillna(0).to_numpy()
    limits = quantities.set_index(keys)
    for column in (UNDER, ABOVE):
        runs[column] = pd.to_numeric(limits[column].reindex(index), errors="coerce").to_numpy() \
            if column in limits else float("nan")
    out = _season_wide(runs, "wires_cost", "wires_cost", seasons)
    for column, name in ((UNDER, "customers_under"), (ABOVE, "customers_above")):
        out = out.join(_season_wide(runs, column, name, seasons))
    out["items_without_price"] = runs.groupby(["mix", "representative"], sort=False)["items_without_price"].sum()
    for kind, programme in rule["programmes"].items():
        managed = strategy in programme["managed_under"] and programme["count_column"] in runs
        count = runs.groupby(["mix", "representative"], sort=False)[programme["count_column"]].max() if managed else 0.0
        out[f"managed_{kind}"] = count
    out = out.reset_index()
    out.insert(0, "strategy", strategy)
    out.insert(out.columns.get_loc("representative") + 1, "weight", out["representative"].map(weights))
    for end in rule["envelope"]:
        out[f"wires_{items_module.envelope_column(end)}"] = out["wires_cost"] * end
    return out


def substation_costs(strategy: str, representatives: pd.DataFrame, shares: pd.DataFrame, check: pd.DataFrame,
                     rule: dict, units: dict) -> pd.DataFrame:
    """Per mix and substation of one pass: the wires cost of its feeders, the units added and their cost.

    A feeder's wires cost is its representative's times the feeder's ratio (the setup's scaling
    sentence), so a substation's is the sum over its representatives of ratio x cost. A unit costs
    ``costs.substation_unit.price_usd`` times its MVA over ``size_mva``.
    """
    without = set(rule["report_without"])
    unit = rule["substation_unit"]
    rows = []
    for mix, part in representatives.groupby("mix", sort=False):
        cost = part.set_index("representative")["wires_cost"]
        mine = shares.assign(cost=shares["representative"].map(cost).fillna(0.0) * shares["ratio"])
        wires = mine.groupby("substation")["cost"].sum()
        kept = mine[~mine["representative"].isin(without)].groupby("substation")["cost"].sum()
        table = check[check["mix"] == mix][[*KEYS, "feeders", "checked", "unit_kva", "units_added",
                                            f"units_added_{WITHOUT}"]].copy()
        table.insert(0, "mix", mix)
        table["wires_cost"] = table["substation"].map(wires).fillna(0.0)
        table[f"wires_cost_{WITHOUT}"] = table["substation"].map(kept).fillna(0.0)
        each = unit["price_usd"] * table["unit_kva"] / units["kva_per_mva"] / unit["size_mva"]
        for suffix in ("", f"_{WITHOUT}"):
            added = pd.to_numeric(table[f"units_added{suffix}"], errors="coerce").fillna(0.0)
            table[f"units_cost{suffix}"] = added * each
        rows.append(table)
    out = pd.concat(rows, ignore_index=True)
    out.insert(0, "strategy", strategy)
    for end in rule["envelope"]:
        out[f"wires_{items_module.envelope_column(end)}"] = out["wires_cost"] * end
        out[f"units_{items_module.envelope_column(end)}"] = out["units_cost"] * end
    return out


def area_customers(shares: pd.DataFrame, without) -> dict:
    """Customers of the area per scope, from the ratios table of the substation check.

    The customers of a scope are the sum of the frame's customers over the feeders in grouping;
    the scope ``without`` leaves out the feeders whose representative is in ``without``. Both are
    empty when the ratios table has no column ``customers``.
    """
    if "customers" not in shares:
        return {ALL: None, WITHOUT: None}
    kept = ~shares["representative"].isin(set(without))
    return {ALL: float(shares["customers"].sum()), WITHOUT: float(shares.loc[kept, "customers"].sum())}


def area_peaks(strategy: str, gates: pd.DataFrame) -> pd.DataFrame:
    """Per mix and scope of one pass: the two peaks of the area in kW, from the gates table of its substation check."""
    rows = []
    for item in gates.to_dict("records"):
        for scope, suffix in ((ALL, ""), (WITHOUT, f"_{WITHOUT}")):
            rows.append({"strategy": strategy, "mix": item["mix"], "scope": scope,
                         **{name: item.get(f"{name}{suffix}") for name in PEAKS}})
    return pd.DataFrame(rows, columns=["strategy", "mix", "scope", *PEAKS])


def _missing(value) -> bool:
    return value is None or bool(pd.isna(value))


def per_customer(cost, customers):
    """A cost over the customers of the area; empty when the customers are missing, zero or below."""
    if _missing(cost) or _missing(customers) or customers <= 0:
        return None
    return cost / customers


def per_kw_of_relief(avoided, relief):
    """The present value avoided over a peak relief in kW; empty when either is missing, zero or below."""
    if _missing(avoided) or _missing(relief) or relief <= 0 or avoided <= 0:
        return None
    return avoided / relief


def peak_relief(reference, value):
    """The peak of the reference strategy less that of a Flex strategy, in kW; empty when either is missing."""
    if _missing(reference) or _missing(value):
        return None
    return float(reference - value)


def area_base(representatives: pd.DataFrame, substations: pd.DataFrame, rule: dict, customers: dict | None = None,
              peaks: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per strategy, mix and scope: the undiscounted area sums at envelope end 1.

    Area sums over the representatives are sums of value times weight; the scope ``without`` leaves
    out the representatives of ``costs.report_without``. ``customers`` (per scope, of
    ``area_customers``) and ``peaks`` (of ``area_peaks``) are carried as they are; missing ones stay empty.
    """
    without = set(rule["report_without"])
    customers = customers or {}
    found = (peaks.set_index(["strategy", "mix", "scope"]) if peaks is not None and len(peaks)
             else pd.DataFrame(columns=list(PEAKS)))
    rows = []
    for (strategy, mix), part in representatives.groupby(["strategy", "mix"], sort=False):
        units = substations[(substations["strategy"] == strategy) & (substations["mix"] == mix)]
        for scope in SCOPES:
            mine = part if scope == ALL else part[~part["representative"].isin(without)]
            suffix = "" if scope == ALL else f"_{WITHOUT}"
            row = {"strategy": strategy, "mix": mix, "scope": scope, "representatives": len(mine),
                   "wires_cost": float((mine["wires_cost"] * mine["weight"]).sum()),
                   "wires_cost_by_substations": float(units[f"wires_cost{suffix}"].sum()),
                   "substation_units": float(pd.to_numeric(units[f"units_added{suffix}"], errors="coerce").sum()),
                   "substation_units_cost": float(units[f"units_cost{suffix}"].sum()),
                   "customers_under": float((mine["customers_under"] * mine["weight"]).sum()),
                   "customers_above": float((mine["customers_above"] * mine["weight"]).sum()),
                   "items_without_price": float(mine["items_without_price"].sum())}
            for kind in rule["programmes"]:
                row[f"managed_{kind}"] = float((mine[f"managed_{kind}"] * mine["weight"]).sum())
            row["area_customers"] = customers.get(scope)
            for name in PEAKS:
                value = found.loc[(strategy, mix, scope), name] if (strategy, mix, scope) in found.index else None
                row[name] = None if _missing(value) else float(value)
            rows.append(row)
    return pd.DataFrame(rows)


def area_table(base: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """Per strategy, mix, scope, envelope end, timing and discount rate: the present values and their total.

    The envelope applies to the wires and to the substation units, not to a programme. The total
    adds the programmes that have a cost; ``total_leaves_out`` names the kinds of managed device
    whose programme has no cost.
    """
    years = rule["horizon_years"]
    rows = []
    for item in base.to_dict("records"):
        for end in rule["envelope"]:
            for timing in rule["timings"]:
                for rate in rule["discount_rates"]:
                    row = {key: item[key] for key in ("strategy", "mix", "scope")}
                    row.update({"envelope": end, "timing": timing, "discount_rate": rate,
                                "wires_cost": item["wires_cost"] * end,
                                "substation_units_cost": item["substation_units_cost"] * end})
                    row["pv_wires"] = present_value.wires(row["wires_cost"], rate, years, timing)
                    row["pv_substation_units"] = present_value.wires(row["substation_units_cost"], rate, years, timing)
                    total = row["pv_wires"] + row["pv_substation_units"]
                    upper, left_out = total, []
                    for kind, programme in rule["programmes"].items():
                        devices = item[f"managed_{kind}"]
                        cost = programme["cost_per_device_year"].get(item["strategy"])
                        row[f"managed_{kind}"] = devices
                        if item["strategy"] not in programme["managed_under"]:
                            row[f"pv_{kind}_programme"], row[f"pv_{kind}_programme_upper"] = 0.0, 0.0
                        elif cost is None:
                            row[f"pv_{kind}_programme"], row[f"pv_{kind}_programme_upper"] = None, None
                            left_out.append(kind)
                        else:
                            row[f"pv_{kind}_programme"] = present_value.programme(cost, devices, rate, years)
                            row[f"pv_{kind}_programme_upper"] = present_value.programme(cost, devices, rate, years,
                                                                                         full_count=True)
                            total += row[f"pv_{kind}_programme"]
                            upper += row[f"pv_{kind}_programme_upper"]
                    row.update({"pv_total": total, "pv_total_upper": upper, "total_leaves_out": ";".join(left_out),
                                "substation_units": item["substation_units"],
                                "customers_under": item["customers_under"], "customers_above": item["customers_above"]})
                    customers = item.get("area_customers")
                    row.update({"area_customers": customers,
                                "cost_per_customer": per_customer(
                                    row["wires_cost"] + row["substation_units_cost"], customers),
                                "pv_cost_per_customer": per_customer(
                                    row["pv_wires"] + row["pv_substation_units"], customers)})
                    row.update({name: item.get(name) for name in PEAKS})
                    rows.append(row)
    return pd.DataFrame(rows)


def breakeven_table(area: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """Per Flex strategy, mix, scope, envelope end and discount rate: the present value avoided and the payment.

    The present value avoided is that of the wires and substation units under the reference
    strategy minus that under the Flex strategy, both at the first timing of ``costs.timings``. The
    payment is the present value avoided over the sum over the years of the managed devices, in
    dollars per managed device per year.
    """
    years, reference = rule["horizon_years"], rule["reference_strategy"]
    central = area[area["timing"] == rule["timings"][0]]
    keys = ["mix", "scope", "envelope", "discount_rate"]
    base = central[central["strategy"] == reference].set_index(keys)
    rows = []
    for item in central[central["strategy"] != reference].to_dict("records"):
        ref = base.loc[tuple(item[key] for key in keys)]
        row = {key: item[key] for key in ("strategy", *keys)}
        row["pv_wires_avoided"] = float(ref["pv_wires"] - item["pv_wires"])
        row["pv_substation_units_avoided"] = float(ref["pv_substation_units"] - item["pv_substation_units"])
        row["pv_avoided"] = row["pv_wires_avoided"] + row["pv_substation_units_avoided"]
        devices = 0.0
        for kind, programme in rule["programmes"].items():
            row[f"managed_{kind}"] = item[f"managed_{kind}"]
            row[f"programme_cost_per_{kind}_year"] = programme["cost_per_device_year"].get(item["strategy"])
            devices += item[f"managed_{kind}"]
        row["managed_devices"] = devices
        row["break_even_payment"] = present_value.break_even(row["pv_avoided"], devices, item["discount_rate"], years)
        for name, relief in (("area_peak_kw", "area_peak_relief_kw"), ("own_peaks_sum_kw", "own_peaks_relief_kw")):
            row[relief] = peak_relief(ref.get(name), item.get(name))
        row["pv_avoided_per_kw_area_relief"] = per_kw_of_relief(row["pv_avoided"], row["area_peak_relief_kw"])
        row["pv_avoided_per_kw_own_peaks_relief"] = per_kw_of_relief(row["pv_avoided"], row["own_peaks_relief_kw"])
        rows.append(row)
    return pd.DataFrame(rows)


def checks_table(base: pd.DataFrame, area: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """Per strategy, mix and scope: the two sums of the wires cost, the envelope and the comparison with the reference."""
    floor = load_runtime()["relative_floor"]
    reference = base[base["strategy"] == rule["reference_strategy"]].set_index(["mix", "scope"])["wires_cost"]
    high = max(rule["envelope"])
    rows = []
    for item in base.to_dict("records"):
        row = {key: item[key] for key in ("strategy", "mix", "scope", "wires_cost", "wires_cost_by_substations")}
        row["relative_difference"] = abs(item["wires_cost"] - item["wires_cost_by_substations"]) / max(
            abs(item["wires_cost"]), floor)
        row["sums_within_tolerance"] = row["relative_difference"] <= rule["sum_tolerance"]
        mine = area[(area["strategy"] == item["strategy"]) & (area["mix"] == item["mix"])
                    & (area["scope"] == item["scope"])]
        top = mine[mine["envelope"] == high].set_index(["timing", "discount_rate"])
        worst = 0.0
        for end in rule["envelope"]:
            part = mine[mine["envelope"] == end].set_index(["timing", "discount_rate"])
            for column in ("pv_wires", "pv_substation_units"):
                scaled = top[column] * (end / high)
                worst = max(worst, float(((part[column] - scaled).abs() / scaled.abs().clip(lower=floor)).max()))
        row["envelope_relative_difference"] = worst
        row["envelope_within_tolerance"] = worst <= rule["sum_tolerance"]
        ref = reference.get((item["mix"], item["scope"]))
        if item["strategy"] != rule["reference_strategy"] and ref is not None:
            row["wires_cost_reference"] = float(ref)
            row["wires_against_reference"] = ("below" if item["wires_cost"] < ref
                                              else "above" if item["wires_cost"] > ref else "equal")
        row["items_without_price"] = item["items_without_price"]
        rows.append(row)
    return pd.DataFrame(rows)


def sentences(settings: dict, blocks=SENTENCE_BLOCKS) -> pd.DataFrame:
    """``key`` and ``sentence`` of every key of the blocks, at any depth, that ends in the note suffix."""
    suffix = load_runtime()["names"]["note_suffix"]
    rows = []

    def walk(value, path):
        if isinstance(value, dict):
            for key, inner in value.items():
                if str(key).endswith(suffix) and isinstance(inner, str):
                    rows.append({"key": ".".join([*path, str(key)]), "sentence": inner})
                else:
                    walk(inner, [*path, str(key)])

    for block in blocks:
        walk(settings.get(block, {}), [block])
    return pd.DataFrame(rows, columns=["key", "sentence"])


def run(strategies: dict[str, str], folder: Path, stamp: str, weights: pd.Series, settings: dict) -> dict[str, pd.DataFrame]:
    """Every table of the command, keyed by the start of its file name."""
    rule, units = settings["costs"], load_units()
    prices = price_module.read_prices(price_module.price_path(settings), rule["prices"])
    shares = pd.read_csv(folder / f"substation_ratios_{stamp}.csv")
    items, representatives, substations, peaks = [], [], [], []
    for strategy, name in strategies.items():
        raw = pd.read_csv(folder / f"pass_items_{name}_{stamp}.csv")
        priced = items_module.price_items(raw, prices, rule)
        priced.insert(0, "strategy", strategy)
        circuits = pd.read_csv(folder / f"pass_circuits_{name}_{stamp}.csv")
        quantities = pd.read_csv(folder / f"pass_quantities_{name}_{stamp}.csv")
        mine = representative_costs(strategy, priced, circuits, quantities, weights, rule)
        check = pd.read_csv(folder / f"substation_check_{name}_{stamp}.csv")
        items.append(priced)
        representatives.append(mine)
        substations.append(substation_costs(strategy, mine, shares, check, rule, units))
        gates = folder / f"substation_check_gates_{name}_{stamp}.csv"
        if gates.exists():
            peaks.append(area_peaks(strategy, pd.read_csv(gates)))
    tables = {"costs_items": pd.concat(items, ignore_index=True),
              "costs_representatives": pd.concat(representatives, ignore_index=True),
              "costs_substations": pd.concat(substations, ignore_index=True)}
    base = area_base(tables["costs_representatives"], tables["costs_substations"], rule,
                     area_customers(shares, rule["report_without"]),
                     pd.concat(peaks, ignore_index=True) if peaks else None)
    tables["costs_area"] = area_table(base, rule)
    tables["breakeven"] = breakeven_table(tables["costs_area"], rule)
    tables["costs_checks"] = checks_table(base, tables["costs_area"], rule)
    tables[f"costs_{load_runtime()['names']['texts_key']}"] = sentences(settings)
    return tables


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--stamp", required=True)
    parser.add_argument("--strategy", action="append", required=True, help="<strategy>=<pass name>")
    parser.add_argument("--weights", type=Path, required=True, help="representatives_real_<stamp>.parquet")
    parser.add_argument("--tables", type=Path, default=None, help="folder of the pass tables; default <data_root>/<output_folder>")
    parser.add_argument("--tables-stamp", default=None, help="stamp of the pass tables; default --stamp")
    parser.add_argument("--out", type=Path, default=None, help="output folder; default the folder of the pass tables")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    rule = settings["costs"]
    folder = args.tables or Paths(load_local(), settings).output
    out = args.out or folder
    strategies = dict(item.split("=", 1) for item in args.strategy)
    unknown = [name for name in strategies if name not in settings["strategies"]["cases"]]
    if unknown:
        raise SystemExit(f"not a strategy of the setup: {', '.join(unknown)}")
    if rule["reference_strategy"] not in strategies:
        raise SystemExit(f"the reference strategy {rule['reference_strategy']} must be among the passes")
    weights = read_weights(args.weights, settings["passes"])
    tables = run(strategies, folder, args.tables_stamp or args.stamp, weights, settings)
    for key, table in tables.items():
        path = out / f"{key}_{args.stamp}.csv"
        write_csv(table, path)
        print(f"{key}: {len(table)} rows, {path}")
    checks = tables["costs_checks"]
    print(checks.to_string(index=False))
    unpriced = int((~tables["costs_items"]["priced"].astype(bool)).sum())
    print(f"items without a price: {unpriced}")
    ok = bool(checks["sums_within_tolerance"].all() and checks["envelope_within_tolerance"].all())
    print("gates:", "passed" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
