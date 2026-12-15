"""Choose each customer's building inside its matched set and write one building list per case (decision K111).

The coupling runs phases 1 to 3 of every case and leaves, per load shape, the
matched set of buildings. This step sees all cases of a pass at once: it reads
the matched sets, the customers of each shape and the building files, searches
for the counts that make the weighted sum of the representatives follow the
area's hourly target (``dxsew.fit.building_search``), checks the result and
writes one list per case for the coupling to continue from. Method note:
docs/buildings.md.

Inputs
------
cases       ``<cases-root>/<case>/<season>/workspace`` of every case, with the
            files of the setup key ``buildings.workspace_files``. The
            representative of a case is the one ``Feeder`` of its recipe.
target      hourly target, a parquet or CSV file with the hour ending in Central
            Standard Time (``cst_hour_ending`` or ``hour_ending_cst``) and
            ``target_mw`` (``dxsew.fit.target`` writes the parquet).
weights     CSV with ``representative`` and ``weight``, one weight per
            representative (a table with several rows per representative is
            accepted when its weights agree).
buildings   ``<building_files_root>/<sector folder>/<building file>`` (key
            ``building_files_root`` of config/local.yaml) and the baseline
            metadata of both sectors under ``eulp_metadata_root``.

Hourly curve of a building: its 15-minute energy column times points_per_hour
(kW), summed over the points of each Central Standard Time hour ending
(``dxsew.fit.weights.cst_hour_ending``), divided by points_per_hour and by
kw_per_mw: MW of one customer. Hours of the target that the building files do
not cover with every point are left out.

Run: uv run python -m dxsew.fit.buildings --cases-root <folder> --target <file>
     --weights <csv> [--season <name>] [--seed <n>] [--holdout] [--out <folder>]
     [--inputs <folder>] [--building-files <folder>] [--workers <n>] [--setup <id>]

Setup values: the block ``buildings`` with the sentence beside each value, and
``fit.last_fit_day``.
"""

from __future__ import annotations

import argparse
import ast
import datetime
import hashlib
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from dxsew import config
from dxsew.config import load_local, load_runtime, load_units
from dxsew.fit import building_search as bs
from dxsew.fit import weights as fw

UNITS = load_units()
POINTS_PER_HOUR = UNITS["points_per_hour"]
KW_PER_MW = UNITS["kw_per_mw"]
HOURS_PER_DAY = UNITS["hours_per_day"]
PERCENT = UNITS["percent_per_unit"]

BLOCK = "buildings"
LOCAL_KEY = "building_files_root"
SECTORS = ("res", "com")
STAMP_COLUMN = "timestamp"
TOTAL_COLUMN = "out.electricity.total.energy_consumption"
ID_COLUMN = "bldg_id"
TARGET_HOUR_COLUMNS = ("cst_hour_ending", "hour_ending_cst")
TARGET_COLUMN = "target_mw"
SHAPE_TABLE_COLUMNS = ["Feeder", "Yearly_Type", "REAL_LOAD_COUNT", "Parquet_Name", "bldg_id"]
ALLOCATION_FILE = "allocation.csv"
RECIPE_FILE = "recipe.csv"
LISTS_FOLDER = "lists"
SERIES_FILE = "area_series.csv"
RUN_FILE = "run.json"
INPUTS_FOLDER = "inputs"
MATRIX_FILE = "hourly_matrix.npy"
MATRIX_RECORD = "hourly_matrix.json"
SHAPES_FILE = "shapes.parquet"
BUILDINGS_FILE = "buildings.csv"
MISSING_FILE = "buildings_not_read.csv"


def _rule() -> dict:
    """The block ``buildings`` of the setup of this process."""
    return config.setup()[BLOCK]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(load_runtime()["hash_block_bytes"]), b""):
            digest.update(block)
    return digest.hexdigest()


# 1. Cases and shapes.

def load_cases(cases_root: Path, season: str, rule: dict) -> list[dict]:
    """The cases under ``cases_root``, sorted by folder name: case, representative, workspace.

    A case is a folder that holds ``<season>/workspace``. Its representative is
    the one ``Feeder`` of its recipe; a recipe with several feeders stops the run.
    """
    cases = []
    for folder in sorted(p for p in Path(cases_root).iterdir() if (p / season / "workspace").is_dir()):
        workspace = folder / season / "workspace"
        recipe = pd.read_csv(workspace / rule["workspace_files"]["recipe"])
        feeders = sorted(recipe["Feeder"].astype(str).unique())
        if len(feeders) != 1:
            raise bs.ChoiceError(f"case {folder.name}: its recipe holds {len(feeders)} feeders ({', '.join(feeders)}); "
                                 "the building choice needs cases of one feeder each")
        cases.append({"case": folder.name, "representative": feeders[0], "workspace": workspace,
                      "recipe_customers": int(recipe["REAL_LOAD_COUNT"].sum())})
    if not cases:
        raise bs.ChoiceError(f"no case with a {season}/workspace folder under {cases_root}")
    names = [c["representative"] for c in cases]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        raise bs.ChoiceError(f"representatives in more than one case: {', '.join(twice)}")
    return cases


def load_shapes(cases: list[dict], rule: dict) -> pd.DataFrame:
    """One row per load shape of every case, with its matched set and its sample.

    Shapes and customers come from the shape table (customers: the sum of
    ``REAL_LOAD_COUNT`` over the shape's rows; chosen: its one ``bldg_id``), the
    matched set from the ``Matched_Buildings`` of the shape's row in the match
    file of its sector. A shape without a match row, without exactly one building
    in the shape table, or whose building is outside its matched set stops the run.
    """
    files = rule["workspace_files"]
    rows = []
    for case in cases:
        rep, workspace = case["representative"], case["workspace"]
        smap = pd.read_csv(workspace / files["shape_table"], usecols=SHAPE_TABLE_COLUMNS)
        smap = smap[smap["Feeder"] == rep]
        matches = {}
        for sector in SECTORS:
            table = pd.read_csv(workspace / files["matches"][sector])
            for r in table.itertuples(index=False):
                matches[r.Source_File] = (sector, [int(b) for b in ast.literal_eval(r.Matched_Buildings)])
        for shape, g in smap.groupby("Parquet_Name", sort=True):
            chosen = g[ID_COLUMN].dropna().astype(int).unique()
            if shape not in matches:
                raise bs.ChoiceError(f"case {case['case']}: shape {shape} has no row in the match files of phase 3")
            if len(chosen) != 1:
                raise bs.ChoiceError(f"case {case['case']}: shape {shape} has {len(chosen)} buildings in the shape table")
            sector, candidates = matches[shape]
            if int(chosen[0]) not in set(candidates):
                raise bs.ChoiceError(f"case {case['case']}: shape {shape}: building {int(chosen[0])} of the shape table "
                                     "is outside the shape's matched set")
            rows.append({"case": case["case"], "representative": rep, "shape": shape, "sector": sector,
                         "customers": int(g["REAL_LOAD_COUNT"].sum()), "chosen": int(chosen[0]),
                         "candidates": candidates})
    shapes = pd.DataFrame(rows)
    subset = rule["subset"]
    shapes["subset"] = [bs.sample_of(r.candidates, r.chosen, r.customers, subset["minimum"], subset["seed"],
                                     r.representative, r.shape) for r in shapes.itertuples(index=False)]
    return shapes


def shape_energy(cases: list[dict], rule: dict, year: int) -> dict:
    """{(representative, shape): yearly kWh}: the sum over the months of Monthly_Average x hours of the month."""
    months = pd.period_range(start=pd.Period(year=year, freq="Y").start_time,
                             end=pd.Period(year=year, freq="Y").end_time, freq="M")
    hours = {p.month: HOURS_PER_DAY * p.days_in_month for p in months}
    out = {}
    for case in cases:
        review = pd.read_csv(case["workspace"] / rule["workspace_files"]["shape_averages"])
        pivot = review.pivot(index="Source_File", columns="Month", values="Monthly_Average")
        for source, r in pivot.iterrows():
            out[(case["representative"], source)] = float(np.nansum([r.get(m, np.nan) * hours[m] for m in hours]))
    return out


# 2. Buildings: files, metadata and hourly curves.

def building_table(shapes: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """The buildings of every sample, homes first then businesses, each sector by rising id."""
    rows = []
    for sector in SECTORS:
        ids = sorted({b for s, sub in zip(shapes["sector"], shapes["subset"]) if s == sector for b in sub})
        folder = rule["sector_folders"][sector]
        rows += [{"sector": sector, "folder": folder, "file": rule["building_file"].format(bldg_id=b), ID_COLUMN: b}
                 for b in ids]
    return pd.DataFrame(rows, columns=["sector", "folder", "file", ID_COLUMN])


def heating_shares(reference: dict, classes: list[str]) -> dict:
    """Reference share of each heating class (setup key ``buildings.heating.reference``).

    The homes of a class are the first quantity of its ``class_homes`` entry less
    the ones after it, in the order written; its share is its homes over ``total``.
    """
    homes = reference["homes_million"]
    millions = {}
    for name in classes:
        first, *rest = reference["class_homes"][name]
        value = homes[first]
        for other in rest:
            value = value - homes[other]
        millions[name] = value
    return {name: millions[name] / homes["total"] for name in classes}


def heat_class(fuel, kind, classes: list[dict]) -> str:
    """The first class whose stated fuel and type both equal the home's (setup key ``buildings.heating.classes``)."""
    for entry in classes:
        if ("fuel" not in entry or fuel == entry["fuel"]) and ("type" not in entry or kind == entry["type"]):
            return entry["name"]
    raise bs.ChoiceError(f"no heating class takes fuel {fuel!r} and type {kind!r}")


def add_metadata(table: pd.DataFrame, metadata_root: Path, rule: dict, state: str) -> pd.DataFrame:
    """``annual_meta_kwh`` and ``heat_class`` of every building of ``table`` from the baseline metadata."""
    meta, heating = rule["metadata"], rule["heating"]
    res_column, com_column = meta["res"]["annual_kwh_column"], meta["com"]["annual_kwh_column"]
    res = pd.read_csv(Path(metadata_root) / meta["res"]["file"], low_memory=False,
                      usecols=[ID_COLUMN, res_column, heating["fuel_column"], heating["type_column"]]).set_index(ID_COLUMN)
    com = pd.read_csv(Path(metadata_root) / meta["com"]["file"], low_memory=False,
                      usecols=[ID_COLUMN, meta["com"]["state_column"], com_column])
    com = com[com[meta["com"]["state_column"]] == state].drop_duplicates(ID_COLUMN).set_index(ID_COLUMN)
    absent = [f"{r.sector} {r.bldg_id}" for r in table.itertuples(index=False)
              if r.bldg_id not in (res.index if r.sector == bs.HOMES else com.index)]
    if absent:
        raise bs.ChoiceError(f"{len(absent)} buildings are not in the baseline metadata, first {absent[0]}")
    annual, classes = [], []
    for r in table.itertuples(index=False):
        if r.sector == bs.HOMES:
            m = res.loc[r.bldg_id]
            annual.append(float(m[res_column]))
            classes.append(heat_class(m[heating["fuel_column"]], m[heating["type_column"]], heating["classes"]))
        else:
            m = com.loc[r.bldg_id]
            annual.append(float(m[com_column]))
            classes.append("")
    out = table.copy()
    out["annual_meta_kwh"] = annual
    out["heat_class"] = classes
    return out


def read_building(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """(kW of every 15-minute point, timestamps) of one building file."""
    table = pq.read_table(path, columns=[STAMP_COLUMN, TOTAL_COLUMN])
    stamps = np.asarray(table.column(STAMP_COLUMN).to_numpy(), dtype="datetime64[ns]")
    kw = table.column(TOTAL_COLUMN).to_numpy().astype(float) * POINTS_PER_HOUR
    return kw, stamps


def point_hours(timestamps, hours) -> np.ndarray:
    """Position in ``hours`` of each 15-minute point (``cst_hour_ending``), -1 outside ``hours``."""
    labels = fw.cst_hour_ending(pd.DatetimeIndex(timestamps))
    return pd.Index(hours).get_indexer(labels)


def hourly_of_points(values, where: np.ndarray, n_hours: int) -> np.ndarray:
    """MW per hour of point arrays in kW: the points of each hour summed in file order, over points_per_hour and kw_per_mw."""
    values = np.atleast_2d(np.asarray(values, dtype=float))
    keep = where >= 0
    out = np.zeros((values.shape[0], n_hours))
    np.add.at(out.T, where[keep], values[:, keep].T)
    return out / POINTS_PER_HOUR / KW_PER_MW


_READER: dict = {}


def _start_reader(stamps: np.ndarray, where: np.ndarray, n_hours: int) -> None:
    _READER.update(stamps=stamps, where=where, n_hours=n_hours)


def _hourly_of_file(path: str) -> tuple[str, np.ndarray | None, str]:
    """Worker: (path, hourly MW of the building or None, the reason it was not read)."""
    try:
        kw, stamps = read_building(Path(path))
        reference = _READER["stamps"]
        if len(stamps) != len(reference) or not np.array_equal(stamps, reference):
            raise ValueError("timestamps differ from the first file's")
        if np.isnan(kw).any():
            raise ValueError(f"{int(np.isnan(kw).sum())} points are missing")
        return path, hourly_of_points(kw, _READER["where"], _READER["n_hours"])[0], ""
    except Exception as error:  # noqa: BLE001 - an unreadable file is listed and leaves every sample
        return path, None, f"{type(error).__name__}: {error}"


def covered_hours(stamps: np.ndarray, hours: pd.DatetimeIndex) -> np.ndarray:
    """True for the hours of ``hours`` that the timestamps cover with every point of the hour."""
    where = point_hours(stamps, hours)
    counts = np.bincount(where[where >= 0], minlength=len(hours))
    return counts == POINTS_PER_HOUR


def hourly_matrix(table: pd.DataFrame, files_root: Path, hours: pd.DatetimeIndex, year: int, folder: Path,
                  workers: int, key: dict) -> tuple[np.ndarray, pd.DatetimeIndex, pd.DataFrame, dict]:
    """Hourly MW of one customer per building of ``table`` (rows) on the covered hours of ``hours``.

    Returns the matrix, the covered hours, the table of buildings that could not
    be read and the record of the matrix. The matrix is kept in ``folder`` with a
    record of what it was built from (``key``: the buildings, the hours and the
    files' root) and is read again when a later run asks for the same; a file
    that is missing or unreadable, whose timestamps differ from the first file's
    or that has missing points leaves the matrix and every sample.
    """
    folder.mkdir(parents=True, exist_ok=True)
    matrix_path, record_path = folder / MATRIX_FILE, folder / MATRIX_RECORD
    if matrix_path.is_file() and record_path.is_file():
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if record["key"] == key:
            kept = pd.DatetimeIndex(pd.to_datetime(record["hours"]))
            missing = pd.DataFrame(record["not_read"], columns=["sector", ID_COLUMN, "file", "reason"])
            return np.load(matrix_path, mmap_mode="r"), kept, missing, record
    paths = [str(Path(files_root) / r.folder / r.file) for r in table.itertuples(index=False)]
    first = next((p for p in paths if Path(p).is_file()), None)
    if first is None:
        raise bs.ChoiceError(f"no building file of the samples is under {files_root}")
    _kw, stamps = read_building(Path(first))
    days = (pd.Timestamp(year=year + 1, month=1, day=1) - pd.Timestamp(year=year, month=1, day=1)).days
    if len(stamps) != days * HOURS_PER_DAY * POINTS_PER_HOUR:
        raise bs.ChoiceError(f"{first}: {len(stamps)} points, not the {days * HOURS_PER_DAY * POINTS_PER_HOUR} of the year")
    kept = hours[covered_hours(stamps, hours)]
    where = point_hours(stamps, kept)
    rows, missing = {}, []
    chunk = load_runtime()["chunksize"][BLOCK]

    def keep(results) -> None:
        for path, values, reason in results:
            if values is None:
                missing.append((path, reason))
            else:
                rows[path] = values

    if workers == 1:
        # One worker reads in this process, with no pool.
        _start_reader(stamps, where, len(kept))
        keep(map(_hourly_of_file, paths))
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_start_reader,
                                 initargs=(stamps, where, len(kept))) as pool:
            keep(pool.map(_hourly_of_file, paths, chunksize=chunk))
    not_read = {p: reason for p, reason in missing}
    kept_rows = [i for i, p in enumerate(paths) if p in rows]
    temporary = matrix_path.with_name(f"{matrix_path.name}.{os.getpid()}.part")
    matrix = np.lib.format.open_memmap(temporary, mode="w+", dtype=np.float64, shape=(len(kept_rows), len(kept)))
    for j, i in enumerate(kept_rows):
        matrix[j] = rows[paths[i]]
    matrix.flush()
    del matrix
    temporary.replace(matrix_path)
    missing_rows = [[table["sector"].iloc[i], int(table[ID_COLUMN].iloc[i]), table["file"].iloc[i], not_read[p]]
                    for i, p in enumerate(paths) if p in not_read]
    record = {"key": key, "hours": [h.strftime("%Y-%m-%d %H:%M") for h in kept], "not_read": missing_rows,
              "rows": len(kept_rows), "sha256": sha256_of(matrix_path)}
    record_path.write_text(json.dumps(record, indent=load_runtime()["json_indent"]), encoding="utf-8")
    missing_table = pd.DataFrame(missing_rows, columns=["sector", ID_COLUMN, "file", "reason"])
    return np.load(matrix_path, mmap_mode="r"), kept, missing_table, record


# 3. Target, weights, masks.

def load_target(path: Path) -> pd.Series:
    """The target in MW on its naive Central Standard Time hour-ending index."""
    path = Path(path)
    table = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
    column = next((c for c in TARGET_HOUR_COLUMNS if c in table.columns), None)
    if column is None or TARGET_COLUMN not in table.columns:
        raise bs.ChoiceError(f"{path}: needs {TARGET_COLUMN} and one of {', '.join(TARGET_HOUR_COLUMNS)}")
    hours = pd.DatetimeIndex(pd.to_datetime(table[column]))
    if hours.tz is not None:
        hours = hours.tz_localize(None)
    return pd.Series(table[TARGET_COLUMN].astype(float).to_numpy(), index=hours)


def load_weights(path: Path) -> pd.Series:
    """The weight of each representative, sorted by name; weights that differ inside one representative stop the run."""
    table = pd.read_csv(path)
    table["representative"] = table["representative"].astype(str)
    grouped = table.groupby("representative")["weight"]
    if float((grouped.max() - grouped.min()).max()) != 0:
        raise bs.ChoiceError(f"{path}: a representative has more than one weight")
    return grouped.first().astype(float).sort_index()


def month_of_start(hours) -> np.ndarray:
    """Month of each hour by its start (its hour-ending stamp less one hour)."""
    return np.asarray((pd.DatetimeIndex(hours) - fw.HOUR).month)


def fit_mask(hours, last_fit_day: int) -> np.ndarray:
    return fw.split_of(hours, last_fit_day) == "fit"


def holdout_mask(hours, last_fit_day: int, months) -> np.ndarray:
    """The fit hours less every hour whose start falls in one of ``months``."""
    return fit_mask(hours, last_fit_day) & ~np.isin(month_of_start(hours), list(months))


def fit_arrays(d: bs.Data, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """The only arrays the search sees: hourly MW of the buildings and the target, both on the hours of ``mask``."""
    return np.ascontiguousarray(d.hourly[:, mask]), d.target.to_numpy()[mask].astype(float), int(mask.sum())


# 4. The data of a run.

def assemble(shapes: pd.DataFrame, buildings: pd.DataFrame, hourly: np.ndarray, target: pd.Series, weights: pd.Series,
             energy: dict, cases: list[dict], rule: dict) -> bs.Data:
    """The ``Data`` of the search from the step's tables."""
    b = buildings.reset_index(drop=True)
    row = {(s, int(i)): k for k, (s, i) in enumerate(zip(b["sector"], b[ID_COLUMN]))}
    sh = shapes.copy()
    sh["subset"] = [[x for x in sub if (sec, x) in row] for sec, sub in zip(sh["sector"], sh["subset"])]
    empty = sh[sh["subset"].map(len) == 0]
    if len(empty):
        raise bs.ChoiceError(f"{len(empty)} shapes have no readable building in their sample, first "
                             f"{empty['representative'].iloc[0]} {empty['shape'].iloc[0]}")
    absent = sorted(set(sh["representative"]) - set(weights.index))
    if absent:
        raise bs.ChoiceError(f"representatives without a weight: {', '.join(absent)}")
    sh["w"] = weights.loc[sh["representative"]].to_numpy()
    sh["shape_annual_kwh"] = [energy[(r, s)] for r, s in zip(sh["representative"], sh["shape"])]
    sh = sh.sort_values(["representative", "shape"]).reset_index(drop=True)
    classes = tuple(entry["name"] for entry in rule["heating"]["classes"])
    return bs.Data(sh=sh, b=b, row=row,
                   cls=dict(zip(zip(b["sector"], b[ID_COLUMN]), b["heat_class"].fillna(""))),
                   recs=heating_shares(rule["heating"]["reference"], list(classes)), classes=classes,
                   hourly=hourly, target=target, weights=weights,
                   recipe_customers={c["representative"]: c["recipe_customers"] for c in cases},
                   folders=dict(rule["sector_folders"]))


# 5. Outputs.

def recipe_table(allocation: pd.DataFrame, d: bs.Data, rule: dict) -> pd.DataFrame:
    """The coupling's recipe of the allocation, with the sector of each row kept beside it."""
    recipe = allocation.groupby(["representative", "sector", ID_COLUMN], sort=True)["count"].sum().reset_index()
    recipe["Parquet_Folder"] = recipe["sector"].map(d.folders)
    recipe["Parquet_File"] = [rule["building_file"].format(bldg_id=b) for b in recipe[ID_COLUMN]]
    return recipe.rename(columns={"representative": "Feeder", "count": "REAL_LOAD_COUNT"})


def representative_curves(recipe: pd.DataFrame, d: bs.Data) -> pd.DataFrame:
    """Hourly MW of each representative: its recipe rows, count x building curve, summed row after row."""
    hourly = {}
    for rep, g in recipe.groupby("Feeder", sort=True):
        total = np.zeros(len(d.target))
        for x in g.itertuples(index=False):
            total += x.REAL_LOAD_COUNT * d.hourly[d.row[(x.sector, int(x.bldg_id))]]
        hourly[rep] = total
    return pd.DataFrame(hourly, index=d.target.index)


def area_series(matrix: pd.DataFrame, weights: pd.Series, target: pd.Series, mask: np.ndarray) -> dict:
    """The plain and scaled area series; the scale is ``fit_common_scale`` on the hours of ``mask``."""
    reps = list(matrix.columns)
    w = weights.loc[reps].to_numpy()
    values = matrix.to_numpy()
    t = target.loc[matrix.index]
    scale = fw.fit_common_scale((values * w)[mask], t.to_numpy()[mask])
    return {"plain": pd.Series(values @ w, index=matrix.index), "scaled": pd.Series(values @ (scale * w), index=matrix.index),
            "scale": scale, "target": t}


def scores(series: dict, check: np.ndarray, months) -> dict:
    """The scale and the errors of the scaled series against the target.

    On the check hours (``check``): the mean over the months of the absolute
    monthly peak error and the root mean square error over the mean target. For
    each month of ``months``: the peak error over every hour of the month. The
    month of an hour is that of its start.
    """
    model, target = series["scaled"], series["target"]
    m, t = model[check], target[check]
    month = month_of_start(m.index)
    top = t.groupby(month).max()
    peak = (m.groupby(month).max() - top) / top
    out = {"scale": series["scale"],
           "check_peak_error_monthly_mean_abs": float(peak.abs().mean()),
           "check_cv_rmse": float(np.sqrt(np.mean((m.to_numpy() - t.to_numpy()) ** 2)) / t.mean()),
           "peak_error_all_hours_of_month": {}}
    every = month_of_start(target.index)
    for number in months:
        sel = every == number
        out["peak_error_all_hours_of_month"][str(number)] = float((model[sel].max() - target[sel].max()) / target[sel].max())
    return out


def case_lists(allocation: pd.DataFrame, d: bs.Data, cases: list[dict]) -> dict:
    """{case: its building list}, rows in allocation order, each list checked by ``check_list``."""
    lists = {}
    for case in cases:
        rep = case["representative"]
        table = allocation.loc[allocation["representative"] == rep, bs.LIST_COLUMNS].reset_index(drop=True)
        bs.check_list(table, d.sh[d.sh["representative"] == rep], f"list of case {case['case']}")
        lists[case["case"]] = table
    return lists


def _write_csv(table: pd.DataFrame, path: Path) -> None:
    temporary = path.with_name(f"{path.name}.{os.getpid()}.part")
    table.to_csv(temporary, index=False, lineterminator="\n", date_format="%Y-%m-%d %H:%M")
    temporary.replace(path)


def write_run(folder: Path, allocation: pd.DataFrame, recipe: pd.DataFrame, lists: dict, series: dict, mask: np.ndarray,
              record: dict) -> None:
    """The files of one run in ``folder`` (see the module's method note for each)."""
    (folder / LISTS_FOLDER).mkdir(parents=True, exist_ok=True)
    _write_csv(allocation, folder / ALLOCATION_FILE)
    _write_csv(recipe[["Feeder", "Parquet_Folder", "Parquet_File", "REAL_LOAD_COUNT"]], folder / RECIPE_FILE)
    for case, table in lists.items():
        _write_csv(table, folder / LISTS_FOLDER / f"{case}.csv")
    hours = series["plain"].index
    _write_csv(pd.DataFrame({TARGET_HOUR_COLUMNS[0]: hours, TARGET_COLUMN: series["target"].to_numpy(),
                             "area_mw": series["plain"].to_numpy(), "area_scaled_mw": series["scaled"].to_numpy(),
                             "fit_hour": mask.astype(int)}), folder / SERIES_FILE)
    (folder / RUN_FILE).write_text(json.dumps(record, indent=load_runtime()["json_indent"], default=str), encoding="utf-8")


# Driver.

def run(d: bs.Data, cases: list[dict], seed: int, holdout: bool, rule: dict, last_fit_day: int, log=None) -> dict:
    """One run on the step's data: start, search, checks, tables and scores. Nothing is written."""
    hours = d.target.index
    fit = fit_mask(hours, last_fit_day)
    mask = holdout_mask(hours, last_fit_day, rule["holdout_months"]) if holdout else fit
    h_fit, t_fit, fit_hours = fit_arrays(d, mask)
    heating, share = rule["heating"], rule["diversity_share"]
    start = bs.start_allocation(d, seed, rule["start_buildings"])
    alloc, info = bs.search(d, start, seed, h_fit, t_fit, rule["minimum_gain"], rule["time_limit_s"],
                            heating["tolerance"], heat=True, share=share, log=log)
    checks = bs.gate(d, alloc, heating["tolerance"], True, share)
    bs.require_gate(checks)
    allocation = bs.allocation_table(d, alloc)
    lists = case_lists(allocation, d, cases)
    recipe = recipe_table(allocation, d, rule)
    series = area_series(representative_curves(recipe, d), d.weights, d.target, mask)
    return {"allocation": allocation, "recipe": recipe, "lists": lists, "series": series, "mask": mask,
            "info": info, "checks": checks, "fit_hours": fit_hours,
            "scores": scores(series, ~fit, rule["holdout_months"])}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--cases-root", type=Path, required=True, help="folder of the cases, each <case>/<season>/workspace")
    parser.add_argument("--target", type=Path, required=True, help="hourly target, the parquet of dxsew.fit.target or a CSV")
    parser.add_argument("--weights", type=Path, required=True, help="CSV with representative and weight")
    parser.add_argument("--season", default=None, help="season folder read, default buildings.season of the setup")
    parser.add_argument("--seed", type=int, default=None, help="seed of the run, default buildings.seed of the setup")
    parser.add_argument("--holdout", action="store_true", help="the hold-out check: leave buildings.holdout_months out of the fit")
    parser.add_argument("--out", type=Path, default=None, help="default <data_root>/<output_folder of the setup>/buildings")
    parser.add_argument("--inputs", type=Path, default=None, help="folder of the step's input tables, default <out>/inputs")
    parser.add_argument("--building-files", type=Path, default=None, help=f"default {LOCAL_KEY} of config/local.yaml")
    most = load_runtime()["workers"]["curves_processes"]
    parser.add_argument("--workers", type=int, default=most, help=f"reader processes (at most {most})")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    if not 1 <= args.workers <= most:
        parser.error(f"--workers must be 1 to {most}")
    config.use_setup(args.setup)
    setup, local, runtime = config.setup(), load_local(), load_runtime()
    rule = setup[BLOCK]
    files_root = args.building_files or local.get(LOCAL_KEY)
    if not files_root:
        parser.error(f"config/local.yaml lacks {LOCAL_KEY} and --building-files is not given")
    season = args.season or rule["season"]
    seed = rule["seed"] if args.seed is None else args.seed
    out_root = args.out or Path(local["data_root"]) / setup["output_folder"] / BLOCK
    inputs_dir = args.inputs or out_root / INPUTS_FOLDER
    name = rule["series_name"].format(seed=seed) + (rule["holdout_suffix"] if args.holdout else "")
    folder = out_root / name
    if folder.exists():
        parser.error(f"{folder} exists; a run never writes over another")

    started = time.time()
    cases = load_cases(args.cases_root, season, rule)
    shapes = load_shapes(cases, rule)
    target = load_target(args.target)
    weights = load_weights(args.weights)
    table = building_table(shapes, rule)
    key = {"buildings": [[s, int(b)] for s, b in zip(table["sector"], table[ID_COLUMN])],
           "files_root": Path(files_root).as_posix(), "folders": dict(rule["sector_folders"]),
           "target_hours": hashlib.sha256("\n".join(h.strftime("%Y-%m-%d %H:%M") for h in target.index).encode()).hexdigest()}
    hourly, hours, not_read, matrix_record = hourly_matrix(table, Path(files_root), target.index, setup["year"],
                                                           inputs_dir, args.workers, key)
    lost = set(zip(not_read["sector"], not_read[ID_COLUMN]))
    read = np.array([(s, b) not in lost for s, b in zip(table["sector"], table[ID_COLUMN])], dtype=bool)
    state = setup["geography"]["balancing_area"]["state"]
    buildings = add_metadata(table[read].reset_index(drop=True), Path(local["eulp_metadata_root"]), rule, state)
    d = assemble(shapes, buildings, hourly, target.loc[hours], weights, shape_energy(cases, rule, setup["year"]),
                 cases, rule)
    written = shapes.copy()
    for column in ("candidates", "subset"):
        written[column] = written[column].map(json.dumps)
    written.to_parquet(inputs_dir / SHAPES_FILE, index=False)
    _write_csv(buildings, inputs_dir / BUILDINGS_FILE)
    _write_csv(not_read, inputs_dir / MISSING_FILE)

    print(f"{len(cases)} cases, {len(d.sh)} shapes, {int(d.sh['customers'].sum())} customers, {len(d.b)} buildings "
          f"({len(not_read)} not read), {len(hours)} of {len(target)} target hours; run {name}", flush=True)
    result = run(d, cases, seed, args.holdout, rule, setup["fit"]["last_fit_day"], log=lambda text: print(text, flush=True))
    info, suffix = result["info"], runtime["names"]["note_suffix"]
    metadata = rule["metadata"]
    case_files = [case["workspace"] / relative for case in cases
                  for relative in (*rule["workspace_files"]["matches"].values(), rule["workspace_files"]["shape_averages"],
                                   rule["workspace_files"]["shape_table"], rule["workspace_files"]["recipe"])]
    inputs = {"cases_root": Path(args.cases_root).as_posix(), "season": season, "cases": [c["case"] for c in cases],
              "files": {Path(p).as_posix(): sha256_of(p) for p in (
                  args.target, args.weights, *(Path(local["eulp_metadata_root"]) / metadata[s]["file"] for s in SECTORS),
                  *case_files)},
              "building_files_root": Path(files_root).as_posix(),
              "building_files": {s: int((d.b["sector"] == s).sum()) for s in SECTORS},
              "hourly_matrix_sha256": matrix_record["sha256"], "buildings_not_read": len(not_read)}
    record = {
        "series": name, "seed": seed, "holdout": bool(args.holdout),
        "holdout_months": list(rule["holdout_months"]) if args.holdout else [],
        "settings": rule,
        runtime["names"]["texts_key"]: {k: v for k, v in _notes(rule, suffix).items()},
        "last_fit_day": setup["fit"]["last_fit_day"], "target_hours": len(target), "hours": len(hours),
        "fit_hours": result["fit_hours"], "shapes": len(d.sh), "customers": int(d.sh["customers"].sum()),
        "passes": info["passes"], "moves": info["moves"], "repair_moves": info["repair_moves"],
        "repair_compensating_moves": info["repair_compensating_moves"],
        "repair_shapes_stuck": info["repair_shapes_stuck"], "stop": info["stop"],
        "fit_sse_start": info["fit_sse_start"], "fit_sse_after_repair": info["fit_sse_after_repair"],
        "fit_sse_end": info["fit_sse_end"], "heat_gap_end_pp": info["heat_gap_end_pp"],
        "scale": result["scores"]["scale"], "checks": result["checks"], "scores": result["scores"],
        "history": [[moves, error] for _seconds, moves, error in info["history"]],
        "inputs": inputs,
        "time": {"written_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "search_seconds": info["seconds"], "seconds": time.time() - started,
                 "pass_seconds": [seconds for seconds, _moves, _error in info["history"]]},
    }
    write_run(folder, result["allocation"], result["recipe"], result["lists"], result["series"], result["mask"], record)
    print(json.dumps({k: record[k] for k in ("series", "passes", "moves", "stop", "scale", "checks", "scores")},
                     indent=runtime["json_indent"]), flush=True)
    return 0


def _notes(block: dict, suffix: str, prefix: str = "") -> dict:
    """Every sentence of the block: the keys that end in the note suffix, at any depth."""
    found = {}
    for key, value in block.items():
        if isinstance(value, dict):
            found.update(_notes(value, suffix, f"{prefix}{key}."))
        elif str(key).endswith(suffix):
            found[f"{prefix}{key}"] = value
    return found


if __name__ == "__main__":
    raise SystemExit(main())
