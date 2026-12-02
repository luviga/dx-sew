"""Year-20 peak of every substation and the transformer units it needs, per pass and mix (decision K90).

Run from the repository::

    uv run python -m dxsew.assembly.substation_check --stamp <stamp> --name <pass> --curves <pass_curves csv> \\
        --ratings <substation_ratings csv> --real-load <real_load parquet> \\
        --representatives <representatives_real parquet> --groups <representatives_groups parquet> \\
        [--features <features parquet>] [--out <folder>] [--setup <id>]

The substation transformer is in no solved circuit of a pass, so its loading is
checked here, on every substation of the frame, from the feeder-head curves of
the representatives (``pass_curves_<pass>_<stamp>.csv`` of ``dxsew.runs.collect``).

1. Every feeder in grouping takes its representative's kW and kvar curve of
   each season's day, times its ratio: the feeder's fitted real load over the
   representative's real load (the setup's scaling sentence). The groups and
   representatives are those of ``passes.weight_rule`` at ``passes.representatives``.
2. A substation's curve is the sum over its feeders, kW and kvar apart. Its
   peak is the highest apparent power, the root of kW squared plus kvar
   squared, over the days of all seasons.
3. The units follow ``network_growth.substation_units`` of the coupling: a
   substation is over when its peak exceeds its rating times
   ``substation_limit_percent``; the units in all are then the peak over (the
   largest unit's kVA times ``sizing_percent``), rounded up, at least the
   existing units; the units added are the difference, each of the largest
   unit's kVA. A substation with no unit in its files gets no check and is
   listed.

Every figure is computed twice: with every representative, and without the
representatives of ``costs.report_without`` (their feeders add nothing).

Per mix and scope it also gives two peaks of the area in kW: the largest value
over the steps of the sum of every substation's kW curve, and the sum over the
substations of each one's kW at its own peak.

Writes ``substation_check_<pass>_<stamp>.csv`` (one row per mix and substation),
``substation_ratios_<stamp>.csv`` (per substation and representative: feeders,
the sum of their ratios and, with ``--features``, the sum of their customers of
the frame) and ``substation_check_gates_<pass>_<stamp>.csv`` (the checks of the
ratios and of the summed curves, and the two peaks of the area).
docs/substation_check.md describes the columns.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from dxsew import config
from dxsew.config import Paths, load_local, load_runtime, load_sample_settings, load_units
from dxsew.frame.sample import write_csv

SEPARATOR = "--"
KEYS = ["subregion", "substation"]
ALL, WITHOUT = "all", "without"


def read_groups(path: Path, rule: str, number: int) -> pd.DataFrame:
    """``feeder``, ``stratum``, ``group`` of the order rule at the number of representatives given."""
    table = pd.read_parquet(path, filters=[("rule", "==", rule), ("n", "==", number)])
    return table[["feeder", "stratum", "group"]].astype({"feeder": str, "stratum": str})


def read_representatives(path: Path, rule: str, number: int) -> pd.DataFrame:
    """The rows of ``representatives_real`` of the order rule at the number of representatives given."""
    table = pd.read_parquet(path)
    table = table[(table["rule"].astype(str) == rule) & (table["n"] == number)]
    return table.astype({"stratum": str, "representative": str}).reset_index(drop=True)


def feeder_ratios(groups: pd.DataFrame, representatives: pd.DataFrame, real_load: pd.DataFrame) -> pd.DataFrame:
    """Per feeder in grouping: its representative, its substation and its ratio.

    ``ratio`` is the feeder's ``fitted_real_kw`` over its representative's
    ``representative_real_kw``. The substation is the part of the feeder name before ``--``.
    """
    table = groups.merge(representatives[["stratum", "group", "representative", "representative_real_kw", "weight"]],
                         on=["stratum", "group"], how="left", validate="many_to_one")
    table = table.merge(real_load[["feeder", "fitted_real_kw"]].astype({"feeder": str}), on="feeder", how="left",
                        validate="one_to_one")
    if table[["representative", "fitted_real_kw"]].isna().any().any():
        raise ValueError("a feeder in grouping has no representative or no fitted real load")
    table["ratio"] = table["fitted_real_kw"] / table["representative_real_kw"]
    table["substation"] = table["feeder"].str.split(SEPARATOR).str[0]
    return table


def attach_customers(ratios: pd.DataFrame, features: pd.DataFrame) -> pd.DataFrame:
    """The feeder ratios with ``customers``, the frame's customers of each feeder (``features_<stamp>.parquet``)."""
    table = ratios.merge(features[["feeder", "customers"]].astype({"feeder": str}), on="feeder", how="left",
                         validate="one_to_one")
    if table["customers"].isna().any():
        raise ValueError("a feeder in grouping has no row in the features table")
    return table


def substation_ratios(ratios: pd.DataFrame, ratings: pd.DataFrame) -> pd.DataFrame:
    """Per substation and representative: the feeders, the sum of their ratios and of their customers, with the subregion.

    The column ``customers`` is there only when the feeder ratios carry the customers of the frame.
    """
    sums = {"feeders": ("feeder", "size"), "ratio": ("ratio", "sum")}
    if "customers" in ratios:
        sums["customers"] = ("customers", "sum")
    table = ratios.groupby(["substation", "representative"], sort=True).agg(**sums).reset_index()
    table = table.merge(ratings[KEYS], on="substation", how="left", validate="many_to_one")
    if table["subregion"].isna().any():
        raise ValueError("a feeder in grouping sits on a substation the ratings table lacks")
    return table[[*KEYS, "representative", *sums]]


def ratio_gate(ratios: pd.DataFrame, representatives: pd.DataFrame, tolerance: float) -> pd.DataFrame:
    """Per representative: the sum of its feeders' ratios against its weight, and whether they agree."""
    sums = ratios.groupby("representative")["ratio"].sum()
    table = representatives[["representative", "weight"]].copy()
    table["ratio_sum"] = table["representative"].map(sums).fillna(0.0)
    table["relative_difference"] = (table["ratio_sum"] - table["weight"]).abs() / table["weight"].abs()
    table["within_tolerance"] = table["relative_difference"] <= tolerance
    return table


def units_needed(peak_kva: float, rating_kva: float, units_existing: int, unit_kva: float, limit_percent: float,
                 sizing_percent: float, percent: float) -> dict:
    """``over``, ``units_in_all`` and ``units_added`` of one substation, by the coupling's rule."""
    over = peak_kva > rating_kva * limit_percent / percent
    total = units_existing
    if over:
        total = max(total, int(math.ceil(peak_kva / (unit_kva * sizing_percent / percent))))
    return {"over": bool(over), "units_in_all": int(total), "units_added": int(total - units_existing)}


def curve_matrix(curves: pd.DataFrame, representatives: list[str], seasons: list[str]) -> tuple[np.ndarray, np.ndarray, list]:
    """kW and kvar of one mix as arrays (representative, season and step), and the (season, step) labels."""
    labels = sorted({(season, int(step)) for season, step in zip(curves["season"], curves["step"])},
                    key=lambda item: (seasons.index(item[0]), item[1]))
    position = {label: index for index, label in enumerate(labels)}
    row = {name: index for index, name in enumerate(representatives)}
    kw = np.zeros((len(representatives), len(labels)))
    kvar = np.zeros_like(kw)
    seen = np.zeros_like(kw, dtype=bool)
    for name, season, step, p, q in zip(curves["representative"], curves["season"], curves["step"], curves["kw"],
                                         curves["kvar"]):
        if name in row:
            at = (row[name], position[(season, int(step))])
            kw[at], kvar[at], seen[at] = p, q, True
    missing = [representatives[index] for index in np.where(~seen.all(axis=1))[0]]
    if missing:
        raise ValueError(f"representatives without a full head curve: {', '.join(missing)}")
    return kw, kvar, labels


def check_mix(curves: pd.DataFrame, shares: pd.DataFrame, ratings: pd.DataFrame, representatives: pd.DataFrame,
              rule: dict, without: list[str], seasons: list[str], percent: float) -> tuple[pd.DataFrame, dict]:
    """The rows of one mix (one per substation of ``ratings``) and the gate of its summed curves."""
    names = representatives["representative"].tolist()
    kw, kvar, labels = curve_matrix(curves, names, seasons)
    index = {name: position for position, name in enumerate(names)}
    substations = ratings["substation"].tolist()
    place = {name: position for position, name in enumerate(substations)}
    matrix = np.zeros((len(substations), len(names)))
    matrix[[place[name] for name in shares["substation"]], [index[name] for name in shares["representative"]]] = \
        shares["ratio"].to_numpy()
    kept = np.array([name not in without for name in names], dtype=float)
    rows = {}
    for scope, weights in ((ALL, matrix), (WITHOUT, matrix * kept)):
        p, q = weights @ kw, weights @ kvar
        s = np.sqrt(p * p + q * q)
        at = s.argmax(axis=1)
        rows[scope] = {"peak_kva": s.max(axis=1), "peak_kw": p[np.arange(len(at)), at],
                       "peak_kvar": q[np.arange(len(at)), at], "at": at, "p": p}
    feeders = shares.groupby("substation")["feeders"].sum()
    out = []
    for position, rating in enumerate(ratings.to_dict("records")):
        row = {key: rating[key] for key in KEYS}
        row.update({"feeders": int(feeders.get(rating["substation"], 0)), "rating_kva": rating["rating_kva"],
                    "units_existing": int(rating["units"]), "unit_kva": rating["largest_unit_kva"],
                    "limit_percent": rule["substation_limit_percent"], "sizing_percent": rule["sizing_percent"]})
        checked = row["units_existing"] > 0 and pd.notna(row["rating_kva"]) and pd.notna(row["unit_kva"])
        row["checked"] = bool(checked)
        for scope, suffix in ((ALL, ""), (WITHOUT, f"_{WITHOUT}")):
            found = rows[scope]
            season, step = labels[int(found["at"][position])]
            row.update({f"peak_kva{suffix}": float(found["peak_kva"][position]),
                        f"peak_kw{suffix}": float(found["peak_kw"][position]),
                        f"peak_kvar{suffix}": float(found["peak_kvar"][position]),
                        f"peak_season{suffix}": season, f"peak_step{suffix}": step})
            needed = (units_needed(row[f"peak_kva{suffix}"], row["rating_kva"], row["units_existing"], row["unit_kva"],
                                   rule["substation_limit_percent"], rule["sizing_percent"], percent)
                      if checked else {"over": "", "units_in_all": "", "units_added": ""})
            row.update({f"{key}{suffix}": value for key, value in needed.items()})
        out.append(row)
    weight = representatives.set_index("representative")["weight"].reindex(names).to_numpy()
    direct = weight @ kw
    summed = rows[ALL]["p"].sum(axis=0)
    floor = load_runtime()["relative_floor"]
    difference = float((np.abs(summed - direct) / np.maximum(np.abs(direct), floor)).max())
    gate = {"steps": len(labels), "largest_relative_difference": difference,
            "within_tolerance": difference <= rule["curve_sum_tolerance"],
            "sum_of_substation_kw_at_peak": float(summed.max()), "weighted_head_kw_at_peak": float(direct.max())}
    for scope, suffix in ((ALL, ""), (WITHOUT, f"_{WITHOUT}")):
        gate.update(area_peaks(rows[scope]["p"], rows[scope]["peak_kw"], suffix))
    return pd.DataFrame(out), gate


def area_peaks(kw: np.ndarray, own_kw: np.ndarray, suffix: str = "") -> dict:
    """The two peaks of the area in kW from the substations' kW curves (substation by step).

    ``area_peak_kw`` is the largest value over the steps of the sum of the curves;
    ``own_peaks_sum_kw`` the sum of each substation's kW at its own peak (``own_kw``).
    """
    return {f"area_peak_kw{suffix}": float(kw.sum(axis=0).max()), f"own_peaks_sum_kw{suffix}": float(own_kw.sum())}


def check_pass(curves: pd.DataFrame, shares: pd.DataFrame, ratings: pd.DataFrame, representatives: pd.DataFrame,
               rule: dict, without: list[str], seasons: list[str], percent: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The check of every mix of a pass, and one gate row per mix."""
    tables, gates = [], []
    for mix, part in curves.groupby("mix", sort=False):
        table, gate = check_mix(part, shares, ratings, representatives, rule, without, seasons, percent)
        table.insert(0, "mix", mix)
        tables.append(table)
        gates.append({"mix": mix, **gate})
    return pd.concat(tables, ignore_index=True), pd.DataFrame(gates)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--stamp", required=True)
    parser.add_argument("--name", required=True, help="name of the pass in the output file names")
    parser.add_argument("--curves", type=Path, required=True, help="pass_curves_<pass>_<stamp>.csv")
    parser.add_argument("--ratings", type=Path, required=True, help="substation_ratings_<stamp>.csv")
    parser.add_argument("--real-load", type=Path, required=True, help="real_load_<stamp>.parquet")
    parser.add_argument("--representatives", type=Path, required=True, help="representatives_real_<stamp>.parquet")
    parser.add_argument("--groups", type=Path, required=True, help="representatives_groups_<stamp>.parquet")
    parser.add_argument("--features", type=Path, default=None,
                        help="features_<stamp>.parquet of the frame; adds the customers to the ratios table")
    parser.add_argument("--out", type=Path, default=None, help="output folder; default <data_root>/<output_folder>")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    rule, passes = settings["substation_check"], settings["passes"]
    out = args.out or Paths(load_local(), settings).output
    representatives = read_representatives(args.representatives, passes["weight_rule"], passes["representatives"])
    groups = read_groups(args.groups, passes["weight_rule"], passes["representatives"])
    ratings = pd.read_csv(args.ratings)
    ratios = feeder_ratios(groups, representatives, pd.read_parquet(args.real_load))
    if args.features is not None:
        ratios = attach_customers(ratios, pd.read_parquet(args.features, columns=["feeder", "customers"]))
    shares = substation_ratios(ratios, ratings)
    gate = ratio_gate(ratios, representatives, rule["ratio_sum_tolerance"])
    curves = pd.read_csv(args.curves)
    seasons = list(dict.fromkeys(curves["season"]))
    table, gates = check_pass(curves, shares, ratings, representatives, rule, settings["costs"]["report_without"],
                              seasons, load_units()["percent_per_unit"])
    table.insert(0, "pass", args.name)
    gates.insert(0, "pass", args.name)
    gates["representatives"] = len(gate)
    gates["representatives_within_ratio_tolerance"] = int(gate["within_tolerance"].sum())
    gates["ratio_sum"] = float(ratios["ratio"].sum())
    gates["weight_sum"] = float(representatives["weight"].sum())
    gates["substations"] = len(ratings)
    gates["substations_without_unit"] = int((~table[table["mix"] == table["mix"].iloc[0]]["checked"]).sum())
    write_csv(table, out / f"substation_check_{args.name}_{args.stamp}.csv")
    write_csv(shares, out / f"substation_ratios_{args.stamp}.csv")
    write_csv(gates, out / f"substation_check_gates_{args.name}_{args.stamp}.csv")
    write_csv(gate, out / f"substation_ratio_gate_{args.stamp}.csv")
    print(gates.to_string(index=False))
    checked = table[table["checked"]]
    print(checked.groupby("mix", sort=False)[["units_added", f"units_added_{WITHOUT}"]].sum().to_string())
    ok = bool(gate["within_tolerance"].all() and gates["within_tolerance"].all())
    print("gates:", "passed" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
