"""Fitted real load of every feeder, the weight of record of the representatives and their number (decision K85).

Run from the repository::

    uv run python -m dxsew.frame.real_load --stamp <stamp> --features-stamp <stamp> --representatives-stamp <stamp> --curves <feeder_curves parquet> --sample <csv> [--setup <id>]

Reads ``<data_root>/<output_folder>/features_<features stamp>.parquet``
(``dxsew.frame.features``), ``representatives_<representatives stamp>.parquet``
and ``representatives_groups_<representatives stamp>.parquet``
(``dxsew.frame.representatives``), a long table of year curves ``feeder``,
``timestamp``, ``kw`` (``feeder_curves.parquet`` of ``dxsew.curves.year``), the
sample CSV of ``dxsew.frame.error_curve`` (``match_list_<stamp>.csv`` of
``dxsew.frame.sample_order``: rows of role ``sample`` or ``both``, with their
``rank``) and the settings blocks ``groups``, ``representatives`` and
``error_curve`` of the setup. Method note: docs/representatives.md.

1. Level of a feeder with a curve: the yearly mean of its curve (kW) over its
   ``load_kw``.
2. Fit: ordinary least squares of the level of the sample feeders that are in
   grouping and have a curve on the terms of ``representatives.real_load_terms``:
   ``stratum`` gives one indicator per stratum (so no separate constant),
   ``features`` the scaled grouping features of ``groups.features``, scaled
   over the frame exactly as ``dxsew.frame.representatives.prepare`` scales
   them. R squared is taken about the mean of the levels fitted.
3. Predicted level of every feeder in grouping, from the fit; the run stops
   when any predicted level is zero or negative. Fitted real load: predicted
   level times ``load_kw``.
4. For each rule of ``representatives.order_rules``, every step n up to the
   last step at which every representative has a curve, and every group: the
   group's fitted real load (sum over its members), its representative's real
   load (yearly mean of the representative's curve), the weight by real load
   (the first over the second, ``weight: real_load_share``) and the group's
   share of the fitted real load of all feeders in grouping. The weights times
   the representatives' real loads add up to that total at every n.
5. Count checks of ``representatives.check_quantities`` under the weight by
   real load, as ``dxsew.frame.representatives.errors`` makes them.
6. Number of record: per rule, the smallest n at which the largest group share
   is at or below ``representatives.largest_share_limit``; the same for
   ``representatives.top_up_share_limit``.
7. Fit error of yearly energy: per stratum, over the feeders read, the sum of
   ``load_kw`` times the predicted level over the sum of ``load_kw`` times the
   level, minus 1; the area figure weights the strata by their share of the
   ``load_kw`` of the group rows at the first step (``error_curve.stratum_shares``).
   Read three ways: the fit of record read on every sample feeder, the fit made
   on the sample feeders of odd rank read on those of even rank, and the
   reverse. Under the weight by real load this is also the energy error of the
   error curve at every n.

No curve is scaled or written: the weight multiplies a representative's whole
curve and its results afterwards, as one piece.

Writes, under ``<data_root>/<output_folder>/``: ``real_load_<stamp>.parquet``
(per feeder in grouping), ``real_load_fit_<stamp>.csv`` (per fit and term:
coefficient, feeders, R squared), ``real_load_fit_error_<stamp>.csv``,
``representatives_real_<stamp>.parquet`` (per rule, n and group),
``representatives_real_errors_<stamp>.csv``, ``number_of_record_<stamp>.csv``
and ``real_load_<texts key>_<stamp>.csv``: ``block``, ``key`` and ``sentence``
of every key of the blocks ``groups``, ``representatives`` and ``error_curve``
that ends in the note suffix.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from dxsew import config
from dxsew.config import Paths, load_local, load_runtime, load_sample_settings
from dxsew.frame import error_curve as ec
from dxsew.frame.representatives import Stratum, assumption_table, curve_matrix, errors, prepare
from dxsew.frame.sample import write_csv, write_parquet
from dxsew.frame.sample_order import check_block

REAL_WEIGHT = "real_load_share"
TERMS = ("stratum", "features")
LIMIT_KEYS = ("largest_share_limit", "top_up_share_limit")
ASSUMPTION_BLOCKS = ("groups", "representatives", "error_curve")
FIT_OF_RECORD = "all"
# The two halves of the sample: rank & 1 is 1 for an odd rank and 0 for an even one.
HALVES = {"odd_ranks": 1, "even_ranks": 0}
READ_ALL = "all"


def check_terms(terms: list[str]) -> None:
    """Stop on terms of the fit the module does not know, or on none."""
    unknown = [term for term in terms if term not in TERMS]
    if unknown or not terms:
        raise ValueError(f"real_load_terms must be some of {TERMS}, not {terms!r}")


def check_limits(block: dict) -> dict[str, float]:
    """The share limits of ``LIMIT_KEYS``, each a fraction above 0 and at most 1."""
    limits = {key: float(block[key]) for key in LIMIT_KEYS}
    bad = {key: value for key, value in limits.items() if not 0 < value <= 1}
    if bad:
        raise ValueError(f"share limits must be fractions above 0 and at most 1, not {bad}")
    return limits


def design(strata: list[Stratum], terms: list[str]) -> pd.DataFrame:
    """Terms of the fit for every feeder in grouping, indexed by feeder name (module note, step 2).

    Columns: one indicator per stratum in name order (term ``stratum``), then
    the scaled grouping features in the order of ``groups.features`` (term
    ``features``), the points ``prepare`` gives each stratum.
    """
    check_terms(terms)
    names = [name for stratum in strata for name in stratum.names]
    parts = []
    if "stratum" in terms:
        labels = [stratum.name for stratum in strata for _ in stratum.names]
        parts.append(pd.get_dummies(pd.Series(labels, index=names), dtype="float64")[[s.name for s in strata]])
    if "features" in terms:
        columns = list(strata[0].scaling.mean.index) if strata else []
        points = np.vstack([stratum.points for stratum in strata]) if strata else np.empty((0, 0))
        parts.append(pd.DataFrame(points, index=names, columns=columns))
    found = pd.concat(parts, axis=1)
    return found.sort_index(kind="stable")


def levels(names: list[str], matrix: np.ndarray, load: pd.Series) -> pd.DataFrame:
    """Per feeder with a curve: ``real_kw``, the yearly mean of its curve, and ``level``, that over its ``load_kw``."""
    real = matrix.mean(axis=1)
    return pd.DataFrame({"real_kw": real, "level": real / load.reindex(names).to_numpy(dtype="float64")},
                        index=pd.Index(names, name="feeder"))


def fit_levels(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    """Ordinary least squares with no separate constant; R squared about the mean of ``y`` (empty when ``y`` has no spread)."""
    coefficients, *_ = np.linalg.lstsq(x, y, rcond=None)
    residual = y - x @ coefficients
    spread = float(((y - y.mean()) ** 2).sum())
    r_squared = 1.0 - float((residual ** 2).sum()) / spread if spread else float("nan")
    return coefficients, r_squared


def fit(terms: pd.DataFrame, level: pd.Series, feeders: list[str]) -> dict:
    """The fit on the feeders given (sorted by name): coefficients by term, R squared, feeders."""
    feeders = sorted(feeders)
    coefficients, r_squared = fit_levels(terms.loc[feeders].to_numpy(dtype="float64"),
                                         level.loc[feeders].to_numpy(dtype="float64"))
    return {"coefficients": pd.Series(coefficients, index=terms.columns), "r_squared": r_squared,
            "feeders": feeders}


def predict(terms: pd.DataFrame, coefficients: pd.Series) -> pd.Series:
    """Predicted level of every row of ``terms``."""
    return pd.Series(terms.to_numpy(dtype="float64") @ coefficients.reindex(terms.columns).to_numpy(),
                     index=terms.index, name="predicted_level")


def check_positive(predicted: pd.Series) -> None:
    """Stop when a predicted level is zero, negative or empty: a feeder would get no real load."""
    bad = predicted[~(predicted > 0)]
    if len(bad):
        shown = ", ".join(f"{name} ({value:.6g})" for name, value in bad.sort_values().head().items())
        raise ValueError(f"{len(bad)} feeders in grouping get a predicted level that is zero, negative or empty "
                         f"(lowest: {shown}); the fit cannot give them a real load, so the weights by real load "
                         f"are not written. Check the terms of the fit and the sample.")


def fit_feeders(sample: list[str], terms: pd.DataFrame, level: pd.DataFrame) -> list[str]:
    """Sample feeders that are in grouping and have a curve, by name."""
    return sorted(set(sample) & set(terms.index) & set(level.index))


def fitted(features: pd.DataFrame, settings: dict, names: list[str], matrix: np.ndarray,
           sample: list[str]) -> dict:
    """The fit of record and the fitted real load of every feeder in grouping (module note, steps 1 to 3).

    Returns ``terms``, ``levels`` (of ``levels``), ``fit`` (of ``fit``),
    ``predicted_level`` and ``fitted_real_kw`` (Series by feeder in grouping),
    ``in_grouping`` (the rows ``prepare`` keeps) and ``strata``.
    """
    block = settings["representatives"]
    strata, in_grouping, _ = prepare(features, settings["groups"], block["eligible"])
    terms = design(strata, list(block["real_load_terms"]))
    load = features.set_index("feeder")["load_kw"].astype("float64")
    level = levels(names, matrix, load)
    chosen = fit_feeders(sample, terms, level)
    if not chosen:
        raise ValueError("no sample feeder is in grouping with a curve, so the level cannot be fitted")
    found = fit(terms, level["level"], chosen)
    predicted = predict(terms, found["coefficients"])
    check_positive(predicted)
    real = (predicted * load.reindex(predicted.index)).rename("fitted_real_kw")
    return {"terms": terms, "levels": level, "fit": found, "predicted_level": predicted, "fitted_real_kw": real,
            "in_grouping": in_grouping, "strata": strata}


def real_sizes(table: pd.DataFrame, levels_table: pd.DataFrame) -> pd.DataFrame:
    """The representatives table with ``representative_load_kw`` replaced by the representative's real load.

    Empty where the representative has no curve. Used by ``dxsew.frame.error_curve``
    under the weight of record.
    """
    out = table.copy()
    out["representative_load_kw"] = out["representative"].astype(object).map(levels_table["real_kw"]).astype("float64")
    return out


def _codes_values(column: pd.Series, values: pd.Series) -> np.ndarray:
    """``values`` read at every name of ``column`` (categorical or not)."""
    if isinstance(column.dtype, pd.CategoricalDtype):
        lookup = values.reindex(column.cat.categories.astype(str)).to_numpy(dtype="float64")
        codes = column.cat.codes.to_numpy()
        return np.where(codes >= 0, lookup[np.clip(codes, 0, None)], np.nan)
    return values.reindex(column.astype(str)).to_numpy(dtype="float64")


def last_step_with_curves(part: pd.DataFrame, have: set[str]) -> int | None:
    """Last n, from the first step on, at which every representative of the rule has a curve."""
    last = None
    for n, at in part.groupby("n", sort=True):
        reps = at["representative"]
        if reps.isna().any() or not set(reps.astype(str)) <= have:
            break
        last = int(n)
    return last


def real_table(table: pd.DataFrame, labels: pd.DataFrame, fitted_real: pd.Series, levels_table: pd.DataFrame,
               total: float) -> tuple[pd.DataFrame, dict[str, int | None]]:
    """Per rule, n and group: fitted real load, representative's real load, weight and share (module note, step 4)."""
    have = set(levels_table.index)
    parts, last = [], {}
    for rule in pd.unique(table["rule"].astype(str)):
        part = table[table["rule"].astype(str) == rule]
        last[rule] = last_step_with_curves(part, have)
        if last[rule] is None:
            continue
        part = part[part["n"] <= last[rule]].copy()
        mine = labels[(labels["rule"].astype(str) == rule) & (labels["n"] <= last[rule])]
        sums = pd.DataFrame({"n": mine["n"].to_numpy(dtype=np.int64), "stratum": mine["stratum"].astype(str).to_numpy(),
                             "group": mine["group"].to_numpy(dtype=np.int64),
                             "fitted_real_kw": _codes_values(mine["feeder"], fitted_real)})
        sums = sums.groupby(["n", "stratum", "group"], sort=False)["fitted_real_kw"].sum()
        keys = pd.MultiIndex.from_arrays([part["n"].to_numpy(dtype=np.int64), part["stratum"].astype(str).to_numpy(),
                                          part["group"].to_numpy(dtype=np.int64)])
        part["fitted_real_kw"] = sums.reindex(keys).to_numpy(dtype="float64")
        part["representative_real_kw"] = part["representative"].astype(str).map(levels_table["real_kw"]).to_numpy(
            dtype="float64")
        part["weight"] = part["fitted_real_kw"] / part["representative_real_kw"]
        part["real_share"] = part["fitted_real_kw"] / total
        parts.append(part)
    columns = ["rule", "n", "stratum", "group", "feeders", "customers", "load_kw", "load_share", "representative",
               "representative_load_kw", "fitted_real_kw", "representative_real_kw", "weight", "real_share", "since_n"]
    found = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=columns)
    return found[columns], last


def largest_shares(real: pd.DataFrame) -> pd.DataFrame:
    """Per rule and n: the group with the largest share of the fitted real load, and its representative."""
    ordered = real.sort_values(["rule", "n", "real_share", "stratum", "group"],
                               ascending=[True, True, False, True, True], kind="stable")
    top = ordered.groupby(["rule", "n"], sort=False).head(1)
    return top[["rule", "n", "stratum", "group", "representative", "real_share"]].reset_index(drop=True)


def number_of_record(largest: pd.DataFrame, limits: dict[str, float], last: dict[str, int | None]) -> pd.DataFrame:
    """Per rule and limit: the smallest n whose largest share is at or below the limit (module note, step 6)."""
    rows = []
    for rule in last:
        part = largest[largest["rule"] == rule].sort_values("n")
        for key, limit in limits.items():
            ok = part[part["real_share"] <= float(limit)]
            row = {"rule": rule, "limit_key": key, "limit": float(limit), "last_n_with_curves": last[rule]}
            if len(ok):
                first = ok.iloc[0]
                row.update(n=int(first["n"]), largest_share=float(first["real_share"]), stratum=first["stratum"],
                           group=int(first["group"]), representative=first["representative"])
            rows.append(row)
    table = pd.DataFrame(rows, columns=["rule", "limit_key", "limit", "n", "largest_share", "stratum", "group",
                                        "representative", "last_n_with_curves"])
    for column in ("n", "group", "last_n_with_curves"):
        table[column] = table[column].astype("Int64")
    return table


def energy_error(load: pd.Series, level: pd.Series, predicted: pd.Series, stratum: pd.Series,
                 shares: pd.Series, area: str) -> list[dict]:
    """Fit error of yearly energy per stratum and for the area over the feeders of ``level`` (module note, step 7)."""
    rows, area_value = [], 0.0
    feeders = level.index
    present = sorted(stratum.reindex(feeders).unique())
    total_share = float(shares.reindex(present).sum())
    for name in present:
        members = feeders[stratum.reindex(feeders).to_numpy() == name]
        own = load.reindex(members).to_numpy(dtype="float64")
        ratio = float((own * predicted.reindex(members).to_numpy()).sum() / (own * level.reindex(members).to_numpy()).sum()) - 1.0
        rows.append({"scope": name, "feeders": len(members), "error_energy": ratio})
        area_value += float(shares[name]) / total_share * ratio
    rows.insert(0, {"scope": area, "feeders": len(feeders), "error_energy": area_value})
    return rows


def halves(sample_table: pd.DataFrame, feeders: list[str]) -> dict[str, list[str]]:
    """The fit feeders of odd rank and of even rank."""
    rank = sample_table.drop_duplicates("feeder").set_index("feeder")["rank"]
    rank = rank.reindex(feeders)
    if rank.isna().any():
        raise ValueError("every sample feeder needs a rank to be split into halves")
    parity = rank.astype("int64").to_numpy() & 1
    return {name: sorted(np.asarray(feeders)[parity == bit]) for name, bit in HALVES.items()}


def fit_error_table(found: dict, features: pd.DataFrame, sample_table: pd.DataFrame, shares: pd.Series,
                    area: str) -> tuple[pd.DataFrame, list[dict]]:
    """Fit errors of yearly energy (module note, step 7) and the fit rows of the two halves."""
    load = features.set_index("feeder")["load_kw"].astype("float64")
    stratum = features.set_index("feeder")["stratum"].astype(str)
    level = found["levels"]["level"]
    chosen = found["fit"]["feeders"]
    rows = [{"fit": FIT_OF_RECORD, "read_on": READ_ALL, **row}
            for row in energy_error(load, level.loc[chosen], found["predicted_level"], stratum, shares, area)]
    split = halves(sample_table, chosen)
    fit_rows = []
    for fit_name, read_name in (("odd_ranks", "even_ranks"), ("even_ranks", "odd_ranks")):
        half = fit(found["terms"], level, split[fit_name])
        fit_rows.append({"fit": fit_name, **half})
        predicted = predict(found["terms"].loc[split[read_name]], half["coefficients"])
        rows += [{"fit": fit_name, "read_on": read_name, **row}
                 for row in energy_error(load, level.loc[split[read_name]], predicted, stratum, shares, area)]
    return pd.DataFrame(rows, columns=["fit", "read_on", "scope", "feeders", "error_energy"]), fit_rows


def fit_table(fits: list[dict]) -> pd.DataFrame:
    """Per fit and term: coefficient, feeders fitted and R squared."""
    rows = [{"fit": item["fit"], "term": term, "coefficient": float(value), "feeders": len(item["feeders"]),
             "r_squared": item["r_squared"]}
            for item in fits for term, value in item["coefficients"].items()]
    return pd.DataFrame(rows, columns=["fit", "term", "coefficient", "feeders", "r_squared"])


def feeder_table(found: dict, sample_table: pd.DataFrame) -> pd.DataFrame:
    """Per feeder in grouping: stratum, ``load_kw``, sample role and rank, level, predicted level, fitted real load."""
    rows = found["in_grouping"].sort_values("feeder", kind="stable")
    table = pd.DataFrame({"feeder": rows["feeder"].astype(str).to_numpy(), "stratum": rows["stratum"].astype(str).to_numpy(),
                          "load_kw": rows["load_kw"].to_numpy(dtype="float64")})
    sample = sample_table.drop_duplicates("feeder").set_index("feeder")
    table["in_fit"] = table["feeder"].isin(found["fit"]["feeders"])
    table["sample_rank"] = table["feeder"].map(sample["rank"]).astype("Int64")
    table["real_kw"] = table["feeder"].map(found["levels"]["real_kw"])
    table["level"] = table["feeder"].map(found["levels"]["level"])
    table["predicted_level"] = table["feeder"].map(found["predicted_level"])
    table["fitted_real_kw"] = table["feeder"].map(found["fitted_real_kw"])
    return table


def read_sample_table(path: Path) -> pd.DataFrame:
    """Sample rows (roles of ``error_curve.SAMPLE_ROLES`` when a ``role`` column exists) with ``feeder`` and ``rank``."""
    table = pd.read_csv(path, dtype={"feeder": str})
    if "role" in table.columns:
        table = table[table["role"].isin(ec.SAMPLE_ROLES)]
    if "rank" not in table.columns:
        table = table.assign(rank=pd.NA)
    return table[["feeder", "rank"]].reset_index(drop=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--stamp", required=True, help="UTC stamp of the output names")
    parser.add_argument("--features-stamp", required=True, help="stamp of features_<stamp>.parquet")
    parser.add_argument("--representatives-stamp", required=True,
                        help="stamp of representatives_<stamp>.parquet and representatives_groups_<stamp>.parquet")
    parser.add_argument("--curves", required=True, type=Path, help="long table of year curves: feeder, timestamp, kw")
    parser.add_argument("--sample", required=True, type=Path, help="CSV with a feeder column (and role, rank)")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    started = time.perf_counter()

    settings = load_sample_settings()
    block = settings["representatives"]
    check_block(settings["error_curve"], block)
    check_terms(list(block["real_load_terms"]))
    limits = check_limits(block)
    runtime = load_runtime()
    suffix, texts_key = runtime["names"]["note_suffix"], runtime["names"]["texts_key"]
    pd.set_option("display.width", runtime["print_width"])
    out = Paths(load_local(), settings).output
    area = settings["area"]
    features = pd.read_parquet(out / f"features_{args.features_stamp}.parquet")
    table = pd.read_parquet(out / f"representatives_{args.representatives_stamp}.parquet")
    labels = pd.read_parquet(out / f"representatives_groups_{args.representatives_stamp}.parquet")
    names, matrix, hours = curve_matrix(pd.read_parquet(args.curves))
    sample_table = read_sample_table(args.sample)

    found = fitted(features, settings, names, matrix, ec.read_sample(args.sample))
    total = float(found["fitted_real_kw"].sum())
    shares = ec.stratum_shares(table, settings["error_curve"]["order_rule"])
    fit_errors, half_fits = fit_error_table(found, features, sample_table, shares, area)
    fits = fit_table([{"fit": FIT_OF_RECORD, **found["fit"]}] + half_fits)
    real, last = real_table(table, labels, found["fitted_real_kw"], found["levels"], total)
    counted = errors(real, found["in_grouping"], list(block["check_quantities"]), area)
    largest = largest_shares(real)
    record = number_of_record(largest, limits, last)

    tolerance = float(block["gate_weight_tolerance"])
    sums = (real["weight"] * real["representative_real_kw"]).groupby([real["rule"], real["n"]]).sum()
    gap = float((sums / total - 1.0).abs().max()) if len(sums) else float("nan")

    write_parquet(feeder_table(found, sample_table), out / f"real_load_{args.stamp}.parquet")
    write_csv(fits, out / f"real_load_fit_{args.stamp}.csv")
    write_csv(fit_errors, out / f"real_load_fit_error_{args.stamp}.csv")
    write_parquet(real, out / f"representatives_real_{args.stamp}.parquet")
    write_csv(counted, out / f"representatives_real_errors_{args.stamp}.csv")
    write_csv(record, out / f"number_of_record_{args.stamp}.csv")
    write_csv(assumption_table(settings, ASSUMPTION_BLOCKS, suffix), out / f"real_load_{texts_key}_{args.stamp}.csv")

    print(f"weight of record: {block['weight']}; terms {list(block['real_load_terms'])}; hours per step {hours}")
    print(f"fit: {len(found['fit']['feeders'])} sample feeders, {len(found['terms'].columns)} terms, "
          f"R squared {found['fit']['r_squared']:.6f}")
    print(f"feeders in grouping {len(found['predicted_level'])}, lowest predicted level "
          f"{float(found['predicted_level'].min()):.6f}, fitted real load {total:.3f} kW")
    print(f"last n with a curve for every representative: {last}")
    print(f"gate weights times real loads add to the fitted real load: largest gap {gap:.3g} "
          f"({'pass' if gap <= tolerance else 'FAIL'})")
    print(fit_errors[fit_errors["scope"] == area].to_string(index=False))
    print(record.to_string(index=False))
    print(f"written to {out} with stamp {args.stamp} in {time.perf_counter() - started:.0f} s")
    return 0 if gap <= tolerance else 1


if __name__ == "__main__":
    sys.exit(main())
