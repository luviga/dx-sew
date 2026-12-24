"""Cost tables of the passes: items, representatives, substations, the area and the break-even payment (decisions K87 to K92 and K113 to K116).

Run from the repository::

    uv run python -m dxsew.costs.tables --stamp <stamp> --strategy <strategy>=<pass> [--strategy ...] \\
        --weights <representatives_real parquet> [--tables <folder>] [--tables-stamp <stamp>] \\
        [--out <folder>] [--transformer-price-source <source>] [--escalation <rule>] \\
        [--home-programme <option>] [--repair <season>=<review folder> ...] \\
        [--repair-catalog <season>=<catalog json> ...] [--setup <id>]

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
  present value avoided per kW of each relief, then the totals and the
  difference in cost against the reference strategy;
- ``costs_checks_<stamp>.csv``: the checks of the sums;
- ``costs_settings_<stamp>.csv``: per strategy, mix, scope and envelope end the
  area wires cost, the programme cost and the difference in cost against the
  reference strategy under every combination of the three settings
  ``costs.transformer_price_source``, ``costs.escalation`` and
  ``costs.programmes.homes.option``;
- ``costs_<texts key>_<stamp>.csv`` (the texts key of ``config/runtime.yaml``): every
  sentence of the setup blocks the costs rest on, word for word;
- with ``--repair``, ``costs_repair_items_<stamp>.csv`` and ``costs_repair_<stamp>.csv``
  of ``dxsew.costs.repair``: the one-time repair, its own line, which enters no
  other table.

Every table of costs names, in the columns ``transformer_price_source`` and
``escalation``, the settings its rows were priced under; the area and the
break-even tables also name the option of the home programme. The three
command-line options set them for one run, in place of the setup's values.

The scope ``all`` holds every representative; ``without`` leaves out the term of
the representatives of ``costs.report_without`` and changes no weight. The rules
and formulas are in docs/costs.md.
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import pandas as pd

from dxsew import config
from dxsew.config import Paths, load_local, load_runtime, load_sample_settings, load_units
from dxsew.costs import items as items_module
from dxsew.costs import present_value
from dxsew.costs import prices as price_module
from dxsew.costs import repair as repair_module
from dxsew.frame.sample import write_csv
from dxsew.runs.collect import read_weights

ALL, WITHOUT = "all", "without"
SCOPES = (ALL, WITHOUT)
UNDER, ABOVE = "last_voltage_low_over", "last_voltage_high_over"
KEYS = ["subregion", "substation"]
HOMES = "homes"
SENTENCE_BLOCKS = ("adoption", "strategies", "passes", "substation_check", "costs")
PEAKS = ("area_peak_kw", "own_peaks_sum_kw")
SETTING_COLUMNS = items_module.SETTING_COLUMNS
FALLBACK = "transformer_fallback_items"
YEARLY, ONCE, PER_KW = "per_device_year_usd", "per_device_once_usd", "per_kw_season_usd"


def with_settings(rule: dict, source: str | None = None, escalation: str | None = None,
                  options: dict | None = None) -> dict:
    """A copy of the block ``costs`` with the settings given in place of the setup's.

    ``source`` is a value of ``costs.transformer_price_source``, ``escalation`` one of
    ``costs.escalation`` and ``options`` the option of a programme by its kind. A value the setup
    does not define stops the run.
    """
    out = copy.deepcopy(rule)
    if source is not None:
        if source not in price_module.SOURCES:
            raise ValueError(f"not a transformer price source: {source}; one of {', '.join(price_module.SOURCES)}")
        out["transformer_price_source"] = source
    if escalation is not None:
        if escalation not in out["escalation_series"]:
            raise ValueError(f"not an escalation: {escalation}; one of {', '.join(out['escalation_series'])}")
        out["escalation"] = escalation
    for kind, name in (options or {}).items():
        programme = out["programmes"][kind]
        if name not in programme.get("options", {}):
            raise ValueError(f"not an option of the {kind} programme: {name}")
        programme["option"] = name
    return out


def option_kinds(rule: dict) -> list[str]:
    """The kinds of programme whose cost is chosen among options."""
    return [kind for kind, programme in rule["programmes"].items() if "options" in programme]


def reduction_columns(programme: dict) -> list[str]:
    """The columns of the circuits table that the options of a programme read a reduction from."""
    return list(dict.fromkeys(option["reduction_column"] for option in programme.get("options", {}).values()
                              if "reduction_column" in option))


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
    devices and the customers outside the band also take the larger of the seasons. A reduction
    column an option of a programme names is taken from the run of the option's season, when the
    circuits table holds it.
    """
    runs = circuits[circuits["mix"].notna() & (circuits["mix"].astype(str) != "")].copy()
    seasons = list(dict.fromkeys(runs["season"]))
    keys = ["mix", "representative", "season"]
    cost = items.groupby(keys)["base_cost"].sum() if len(items) else pd.Series(dtype=float)
    unpriced = items[~items["priced"].astype(bool)].groupby(keys).size() if len(items) else pd.Series(dtype=float)
    kept = (items[items["price_fallback"].astype(bool)].groupby(keys).size()
            if len(items) and "price_fallback" in items else pd.Series(dtype=float))
    index = pd.MultiIndex.from_frame(runs[keys])
    runs["wires_cost"] = cost.reindex(index).fillna(0.0).to_numpy()
    runs["items_without_price"] = unpriced.reindex(index).fillna(0).to_numpy()
    runs[FALLBACK] = kept.reindex(index).fillna(0).to_numpy()
    limits = quantities.set_index(keys)
    for column in (UNDER, ABOVE):
        runs[column] = pd.to_numeric(limits[column].reindex(index), errors="coerce").to_numpy() \
            if column in limits else float("nan")
    out = _season_wide(runs, "wires_cost", "wires_cost", seasons)
    for column, name in ((UNDER, "customers_under"), (ABOVE, "customers_above")):
        out = out.join(_season_wide(runs, column, name, seasons))
    pairs = runs.groupby(["mix", "representative"], sort=False)
    out["items_without_price"] = pairs["items_without_price"].sum()
    for kind, programme in rule["programmes"].items():
        managed = strategy in programme["managed_under"] and programme["count_column"] in runs
        count = pairs[programme["count_column"]].max() if managed else 0.0
        out[f"managed_{kind}"] = count
    out[FALLBACK] = pairs[FALLBACK].sum()
    for programme in rule["programmes"].values():
        for option in programme.get("options", {}).values():
            column = option.get("reduction_column")
            if column is None or column not in runs or column in out:
                continue
            if strategy not in programme["managed_under"]:
                out[column] = 0.0
                continue
            mine = runs[runs["season"] == option["season"]]
            out[column] = pd.to_numeric(mine[column], errors="coerce").groupby(
                [mine["mix"], mine["representative"]], sort=False).sum()
    out = out.reset_index()
    out.insert(0, "strategy", strategy)
    out.insert(out.columns.get_loc("representative") + 1, "weight", out["representative"].map(weights))
    for end in rule["envelope"]:
        out[f"wires_{items_module.envelope_column(end)}"] = out["wires_cost"] * end
    for column in SETTING_COLUMNS:
        out[column] = rule[column]
    return out


def substation_costs(strategy: str, representatives: pd.DataFrame, shares: pd.DataFrame, check: pd.DataFrame,
                     rule: dict, units: dict) -> pd.DataFrame:
    """Per mix and substation of one pass: the wires cost of its feeders, the units added and their cost.

    A feeder's wires cost is its representative's times the feeder's ratio (the setup's scaling
    sentence), so a substation's is the sum over its representatives of ratio x cost. A unit costs
    ``costs.substation_unit.price_usd`` times its MVA over ``size_mva``, times the escalation factor
    from the unit's dollar year.
    """
    without = set(rule["report_without"])
    unit = rule["substation_unit"]
    factor = items_module.escalation_factor(rule, items_module.SUBSTATION_UNIT, unit["dollar_year"])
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
        each = unit["price_usd"] * table["unit_kva"] / units["kva_per_mva"] / unit["size_mva"] * factor
        for suffix in ("", f"_{WITHOUT}"):
            added = pd.to_numeric(table[f"units_added{suffix}"], errors="coerce").fillna(0.0)
            table[f"units_cost{suffix}"] = added * each
        rows.append(table)
    out = pd.concat(rows, ignore_index=True)
    out.insert(0, "strategy", strategy)
    for end in rule["envelope"]:
        out[f"wires_{items_module.envelope_column(end)}"] = out["wires_cost"] * end
        out[f"units_{items_module.envelope_column(end)}"] = out["units_cost"] * end
    for column in SETTING_COLUMNS:
        out[column] = rule[column]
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
            row[FALLBACK] = float(mine[FALLBACK].sum()) if FALLBACK in mine else 0.0
            for kind, programme in rule["programmes"].items():
                row[f"managed_{kind}"] = float((mine[f"managed_{kind}"] * mine["weight"]).sum())
                for column in reduction_columns(programme):
                    row[column] = float((mine[column] * mine["weight"]).sum()) if column in mine else None
            row["area_customers"] = customers.get(scope)
            for name in PEAKS:
                value = found.loc[(strategy, mix, scope), name] if (strategy, mix, scope) in found.index else None
                row[name] = None if _missing(value) else float(value)
            rows.append(row)
    return pd.DataFrame(rows)


def programme_cost(programme: dict, strategy: str, item: dict, kind: str, rate: float, years: int,
                   option: str | None = None) -> tuple[float | None, float | None, str]:
    """Present value of one programme under a strategy, its upper value and a note.

    A programme without options costs ``cost_per_device_year`` of the strategy on its managed
    devices. A programme with options costs the parts of the option named (default the setup's
    ``option``): ``per_device_year_usd`` on the managed devices each year, ``per_device_once_usd``
    once for each device when it joins, and ``per_kw_season_usd`` each year on the kW of the
    option's ``reduction_column``. The values are None, with the reason as the note, when the
    setup holds no cost or the pass tables hold no such column. A strategy that does not manage
    the kind costs zero.
    """
    if strategy not in programme["managed_under"]:
        return 0.0, 0.0, ""
    devices = item[f"managed_{kind}"]
    if "options" not in programme:
        cost = programme["cost_per_device_year"].get(strategy)
        if cost is None:
            return None, None, f"the setup holds no cost per managed device of the {kind} programme"
        return (present_value.programme(cost, devices, rate, years),
                present_value.programme(cost, devices, rate, years, full_count=True), "")
    mine = programme["options"][option or programme["option"]]
    value, upper = 0.0, 0.0
    if PER_KW in mine:
        reduction = item.get(mine["reduction_column"])
        if _missing(reduction):
            return None, None, (f"the pass tables hold no column {mine['reduction_column']}: they do not separate "
                                f"the reduction of the managed {kind} from that of the other managed devices")
        value += present_value.programme(mine[PER_KW], reduction, rate, years)
        upper += present_value.programme(mine[PER_KW], reduction, rate, years, full_count=True)
    yearly, once = sum(mine.get(YEARLY, {}).values()), sum(mine.get(ONCE, {}).values())
    value += present_value.programme(yearly, devices, rate, years)
    upper += present_value.programme(yearly, devices, rate, years, full_count=True)
    value += present_value.programme_once(once, devices, rate, years)
    upper += present_value.programme_once(once, devices, rate, years, full_count=True)
    return value, upper, ""


def cost_per_device(programme: dict, strategy: str, part: str = YEARLY) -> float | None:
    """The cost per managed device of a programme under a strategy: per year, or once with ``part``."""
    if strategy not in programme["managed_under"]:
        return None
    if "options" not in programme:
        return programme["cost_per_device_year"].get(strategy) if part == YEARLY else None
    mine = programme["options"][programme["option"]]
    return float(sum(mine[part].values())) if part in mine else None


def area_table(base: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """Per strategy, mix, scope, envelope end, timing and discount rate: the present values and their total.

    The envelope applies to the wires and to the substation units, not to a programme. The total
    adds the programmes that have a cost; ``total_leaves_out`` names the kinds of managed device
    whose programme has no cost. A programme with options takes the option of the setup, named in
    ``<kind>_programme_option``; the present value of the programme and the total are also written
    under each option, in ``pv_<kind>_programme_<option>`` and ``pv_total_<kind>_<option>``.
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
                    upper, left_out, notes = total, [], {}
                    for kind, programme in rule["programmes"].items():
                        row[f"managed_{kind}"] = item[f"managed_{kind}"]
                        value, high, notes[kind] = programme_cost(programme, item["strategy"], item, kind, rate, years)
                        row[f"pv_{kind}_programme"], row[f"pv_{kind}_programme_upper"] = value, high
                        if value is None:
                            left_out.append(kind)
                        elif item["strategy"] in programme["managed_under"]:
                            total += value
                            upper += high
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
                    row.update({column: rule[column] for column in SETTING_COLUMNS})
                    for kind in option_kinds(rule):
                        programme = rule["programmes"][kind]
                        row[f"{kind}_programme_option"] = programme["option"]
                        row[f"{kind}_programme_note"] = notes[kind]
                        rest = row["pv_total"] - (row[f"pv_{kind}_programme"] or 0.0)
                        for name in programme["options"]:
                            value, _, _ = programme_cost(programme, item["strategy"], item, kind, rate, years, name)
                            row[f"pv_{kind}_programme_{name}"] = value
                            row[f"pv_total_{kind}_{name}"] = rest + (value or 0.0)
                    rows.append(row)
    return pd.DataFrame(rows)


def breakeven_table(area: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """Per Flex strategy, mix, scope, envelope end and discount rate: the present value avoided and the payment.

    The present value avoided is that of the wires and substation units under the reference
    strategy minus that under the Flex strategy, both at the first timing of ``costs.timings``. The
    payment is the present value avoided over the sum over the years of the managed devices, in
    dollars per managed device per year. ``delta_c`` is the total of the reference strategy less
    that of the Flex strategy, wires, substation units and programmes together, positive when the
    Flex strategy costs less in all; it is also written under each option of a programme with
    options, in ``delta_c_<kind>_<option>``.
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
            row[f"programme_cost_per_{kind}_year"] = cost_per_device(programme, item["strategy"])
            devices += item[f"managed_{kind}"]
        row["managed_devices"] = devices
        row["break_even_payment"] = present_value.break_even(row["pv_avoided"], devices, item["discount_rate"], years)
        for name, relief in (("area_peak_kw", "area_peak_relief_kw"), ("own_peaks_sum_kw", "own_peaks_relief_kw")):
            row[relief] = peak_relief(ref.get(name), item.get(name))
        row["pv_avoided_per_kw_area_relief"] = per_kw_of_relief(row["pv_avoided"], row["area_peak_relief_kw"])
        row["pv_avoided_per_kw_own_peaks_relief"] = per_kw_of_relief(row["pv_avoided"], row["own_peaks_relief_kw"])
        row.update({column: rule[column] for column in SETTING_COLUMNS})
        row.update({"pv_total_reference": float(ref["pv_total"]), "pv_total": item["pv_total"],
                    "total_leaves_out": item["total_leaves_out"],
                    "delta_c": float(ref["pv_total"] - item["pv_total"])})
        for kind in option_kinds(rule):
            programme = rule["programmes"][kind]
            row[f"{kind}_programme_option"] = programme["option"]
            row[f"{kind}_programme_note"] = item[f"{kind}_programme_note"]
            row[f"programme_cost_per_{kind}_once"] = cost_per_device(programme, item["strategy"], ONCE)
            for name in programme["options"]:
                row[f"pv_{kind}_programme_{name}"] = item[f"pv_{kind}_programme_{name}"]
                row[f"pv_total_{kind}_{name}"] = item[f"pv_total_{kind}_{name}"]
                row[f"delta_c_{kind}_{name}"] = float(ref[f"pv_total_{kind}_{name}"] - item[f"pv_total_{kind}_{name}"])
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
        row.update({column: rule[column] for column in SETTING_COLUMNS})
        row[FALLBACK] = item.get(FALLBACK)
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


def read_passes(strategies: dict[str, str], folder: Path, stamp: str) -> dict:
    """The tables of every pass and of its substation check, as they are on disk."""
    passes = {}
    for strategy, name in strategies.items():
        gates = folder / f"substation_check_gates_{name}_{stamp}.csv"
        passes[strategy] = {"items": pd.read_csv(folder / f"pass_items_{name}_{stamp}.csv"),
                            "circuits": pd.read_csv(folder / f"pass_circuits_{name}_{stamp}.csv"),
                            "quantities": pd.read_csv(folder / f"pass_quantities_{name}_{stamp}.csv"),
                            "check": pd.read_csv(folder / f"substation_check_{name}_{stamp}.csv"),
                            "gates": pd.read_csv(gates) if gates.exists() else None}
    return {"passes": passes, "shares": pd.read_csv(folder / f"substation_ratios_{stamp}.csv")}


def wires_tables(read: dict, weights: pd.Series, rule: dict, prices: pd.DataFrame,
                 list_prices: pd.DataFrame | None) -> dict[str, pd.DataFrame]:
    """The items, representatives and substations tables and the area sums under the settings of ``rule``."""
    units, shares = load_units(), read["shares"]
    items, representatives, substations, peaks = [], [], [], []
    for strategy, one in read["passes"].items():
        priced = items_module.price_items(one["items"], prices, rule, list_prices)
        priced.insert(0, "strategy", strategy)
        mine = representative_costs(strategy, priced, one["circuits"], one["quantities"], weights, rule)
        items.append(priced)
        representatives.append(mine)
        substations.append(substation_costs(strategy, mine, shares, one["check"], rule, units))
        if one["gates"] is not None:
            peaks.append(area_peaks(strategy, one["gates"]))
    tables = {"costs_items": pd.concat(items, ignore_index=True),
              "costs_representatives": pd.concat(representatives, ignore_index=True),
              "costs_substations": pd.concat(substations, ignore_index=True)}
    tables["base"] = area_base(tables["costs_representatives"], tables["costs_substations"], rule,
                               area_customers(shares, rule["report_without"]),
                               pd.concat(peaks, ignore_index=True) if peaks else None)
    return tables


def settings_rows(base: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """Per strategy, mix, scope and envelope end under the settings of ``rule``: the costs and the difference.

    The rows are those of the first timing of ``costs.timings`` and of ``costs.central_rate``. The
    programme cost is the present value of the programmes that have a cost; ``delta_c`` is the
    total of the reference strategy less that of the strategy.
    """
    area = area_table(base, rule)
    area = area[(area["timing"] == rule["timings"][0]) & (area["discount_rate"] == rule["central_rate"])]
    keys = ["mix", "scope", "envelope"]
    reference = area[area["strategy"] == rule["reference_strategy"]].set_index(keys)["pv_total"]
    rows = []
    for item in area.to_dict("records"):
        row = {key: item[key] for key in ("strategy", *keys)}
        row.update({column: rule[column] for column in SETTING_COLUMNS})
        programmes = 0.0
        for kind, programme in rule["programmes"].items():
            if "options" in programme:
                row[f"{kind}_programme_option"] = programme["option"]
            programmes += 0.0 if _missing(item[f"pv_{kind}_programme"]) else item[f"pv_{kind}_programme"]
        row.update({"wires_cost": item["wires_cost"], "substation_units_cost": item["substation_units_cost"],
                    "pv_wires": item["pv_wires"], "pv_substation_units": item["pv_substation_units"],
                    "pv_programmes": programmes, "pv_total": item["pv_total"],
                    "total_leaves_out": item["total_leaves_out"],
                    "delta_c": float(reference[tuple(item[key] for key in keys)] - item["pv_total"]),
                    "timing": item["timing"], "discount_rate": item["discount_rate"]})
        for kind in option_kinds(rule):
            row[f"{kind}_programme_note"] = item[f"{kind}_programme_note"]
        rows.append(row)
    return pd.DataFrame(rows)


def settings_table(read: dict, weights: pd.Series, rule: dict, prices: pd.DataFrame,
                   list_prices: pd.DataFrame | None, done: dict | None = None) -> pd.DataFrame:
    """The compact table: the costs under every combination of the three settings.

    The combinations are every transformer price source that can be priced (the list price source
    needs its file), every escalation of ``costs.escalation_series`` and every option of each
    programme with options. ``done`` holds the area sums already computed, by source and escalation.
    """
    done = dict(done or {})
    rows = []
    sources = [source for source in price_module.SOURCES
               if source != price_module.LIST_SOURCE or list_prices is not None]
    for source in sources:
        for escalation in rule["escalation_series"]:
            if (source, escalation) not in done:
                mine = with_settings(rule, source, escalation)
                done[(source, escalation)] = wires_tables(read, weights, mine, prices, list_prices)["base"]
            choices = [{}]
            for kind in option_kinds(rule):
                choices = [{**choice, kind: name} for choice in choices for name in rule["programmes"][kind]["options"]]
            for choice in choices:
                rows.append(settings_rows(done[(source, escalation)], with_settings(rule, source, escalation, choice)))
    return pd.concat(rows, ignore_index=True)


def run(strategies: dict[str, str], folder: Path, stamp: str, weights: pd.Series, settings: dict,
        repairs: dict | None = None, catalogs: dict | None = None) -> dict[str, pd.DataFrame]:
    """Every table of the command, keyed by the start of its file name.

    ``repairs`` (season to review folder) adds the two tables of the one-time repair; they rest on
    no other table and no other table rests on them.
    """
    rule = settings["costs"]
    prices = price_module.read_prices(price_module.price_path(settings), rule["prices"])
    list_prices = items_module.read_list_prices(settings)
    read = read_passes(strategies, folder, stamp)
    tables = wires_tables(read, weights, rule, prices, list_prices)
    base = tables.pop("base")
    tables["costs_area"] = area_table(base, rule)
    tables["breakeven"] = breakeven_table(tables["costs_area"], rule)
    tables["costs_checks"] = checks_table(base, tables["costs_area"], rule)
    tables["costs_settings"] = settings_table(read, weights, rule, prices, list_prices,
                                              {(rule["transformer_price_source"], rule["escalation"]): base})
    tables[f"costs_{load_runtime()['names']['texts_key']}"] = sentences(settings)
    if repairs:
        tables.update(repair_module.repair_tables(repairs, settings, catalogs, prices, list_prices))
    return tables


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--stamp", required=True)
    parser.add_argument("--strategy", action="append", required=True, help="<strategy>=<pass name>")
    parser.add_argument("--weights", type=Path, required=True, help="representatives_real_<stamp>.parquet")
    parser.add_argument("--tables", type=Path, default=None, help="folder of the pass tables; default <data_root>/<output_folder>")
    parser.add_argument("--tables-stamp", default=None, help="stamp of the pass tables; default --stamp")
    parser.add_argument("--out", type=Path, default=None, help="output folder; default the folder of the pass tables")
    parser.add_argument("--transformer-price-source", default=None, choices=price_module.SOURCES,
                        help="in place of costs.transformer_price_source, for this run")
    parser.add_argument("--escalation", default=None, help="in place of costs.escalation, for this run")
    parser.add_argument("--home-programme", default=None,
                        help="in place of costs.programmes.homes.option, for this run")
    parser.add_argument("--repair", action="append", default=[], help="<season>=<folder of the baseline review>")
    parser.add_argument("--repair-catalog", action="append", default=[],
                        help="<season>=<catalog json>; default the catalog of the review's workspace")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    settings["costs"] = with_settings(settings["costs"], args.transformer_price_source, args.escalation,
                                      {HOMES: args.home_programme} if args.home_programme else None)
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
    repairs = {season: Path(path) for season, path in (item.split("=", 1) for item in args.repair)}
    catalogs = {season: Path(path) for season, path in (item.split("=", 1) for item in args.repair_catalog)}
    tables = run(strategies, folder, args.tables_stamp or args.stamp, weights, settings, repairs, catalogs)
    for key, table in tables.items():
        path = out / f"{key}_{args.stamp}.csv"
        write_csv(table, path)
        print(f"{key}: {len(table)} rows, {path}")
    checks = tables["costs_checks"]
    print(checks.to_string(index=False))
    unpriced = int((~tables["costs_items"]["priced"].astype(bool)).sum())
    print(f"items without a price: {unpriced}")
    print(f"transformer price source {rule['transformer_price_source']}, escalation {rule['escalation']}; "
          f"transformer items on the row of the price file for want of a list price: "
          f"{int(tables['costs_items']['price_fallback'].sum())}")
    ok = bool(checks["sums_within_tolerance"].all() and checks["envelope_within_tolerance"].all())
    print("gates:", "passed" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
