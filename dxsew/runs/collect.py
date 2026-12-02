"""Tables of a pass: circuits, built quantities, built items, customers and feeder-head curves (decision K91).

Run from the repository::

    uv run python -m dxsew.runs.collect --stamp <stamp> --name <pass> --runs-root <folder> \\
        --batch <batch csv> [--repeat <csv>] [--weights <representatives_real parquet>] \\
        [--out <folder>] [--setup <id>]

A pass is one batch of ``dxsew.runs.batch``: every case of the batch table, in
its order, in every season of the coupling. For each case-season workspace
(``<runs_root>/<case>/<season>/workspace``) of DeltaE/dss-eulp-coupling the
command reads the files named in the setup block ``passes`` and writes, in the
folder given (default ``<data_root>/<output_folder>``):

- ``pass_circuits_<name>_<stamp>.csv``: one row per representative, season and
  mix: the rows of ``dxsew.runs.results`` (head power, load voltages, loads
  outside the band, counts), the new customers, the buildings per heating
  group, the cars per charging group, the homes whose heat pump keeps its fuel
  backup, the homes with a battery, and the file that holds the head curve;
- ``pass_curves_<name>_<stamp>.csv``: the feeder-head curve of every circuit run
  after its last round, kW and kvar per step, from the monitor m2 totals;
- ``pass_quantities_<name>_<stamp>.csv``: per circuit run what network growth
  built and the limits over before (round 0) and after the last round;
- ``pass_items_<name>_<stamp>.csv``: one row per built item, with the level,
  phases, construction and ampacity of a line item's new line code read from the
  run's catalog, its voltage, and the phases and winding voltages of a
  transformer item;
- ``pass_customers_<name>_<stamp>.csv``: per representative and season the
  customers of the growth plan;
- ``pass_summary_<name>_<stamp>.csv``: per mix the items, line items, line
  kilometres and transformer units of all circuit runs and, with ``--weights``,
  the weighted items (items of the larger of the two seasons, times the weight,
  summed over the representatives).

A case-season whose batch recorded a failed call gets one row with its failing
phase in the circuits and quantities tables, unless the repeat table given
with ``--repeat`` took it to the last phase. docs/passes.md describes every
column and rule.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import deque
from pathlib import Path

import pandas as pd

from dxsew import config
from dxsew.config import Paths, load_local, load_sample_settings
from dxsew.curves import year
from dxsew.frame.sample import write_csv
from dxsew.runs import coupling as coupling_module
from dxsew.runs.batch import FAILED, OK, coupling_order
from dxsew.runs.results import DATA_ROW, P_COLUMN, workspace_rows
from dxsew.sources import smartds_dss as dss

Q_COLUMN = "Q_3ph (kVAr)"
STEP_COLUMN = "timestep"
KEY_SEPARATOR = "|"
LEG = re.compile(r"_\d+$")
OVER = "_over"
ITEM_EXTRA = ("level", "phases", "construction", "ampacity", "voltage_kv", "catalog_keys",
              "primary_kv", "secondary_kv")
SUMMARY_COUNTS = ("n_loads_new", "n_evs_new", "n_pv_new", "n_storage_new", "heads", "network_growth_rounds")
CUSTOMER_COLUMNS = ("homes", "businesses", "factor_homes", "factor_businesses", "new_homes", "companions",
                    "new_customers", "blocks_built")


def read_table(path: Path) -> pd.DataFrame:
    """A CSV table with its empty cells kept as empty strings."""
    return pd.read_csv(path, keep_default_na=False, encoding="utf-8-sig")


def case_states(batch: pd.DataFrame, repeat: pd.DataFrame | None, last_phase: str) -> dict:
    """Per (case, season) of a batch table: the failing phase, and whether the last phase ended ok.

    A row of the repeat table with ``repeat_last_phase_ok`` true counts as the last phase ended ok.
    """
    states = {}
    for (case, season), rows in batch.groupby(["case", "season"], sort=False):
        failed = rows[rows["status"] == FAILED]
        reached = bool(((rows["phase"].astype(str) == last_phase) & (rows["status"] == OK)).any())
        repeated = False
        if repeat is not None and len(repeat):
            mine = repeat[(repeat["case"] == case) & (repeat["season"] == season)]
            repeated = bool(mine["repeat_last_phase_ok"].astype(str).eq(str(True)).any())
        states[(case, season)] = {"failed_phase": str(failed["phase"].iloc[0]) if len(failed) else "",
                                  "reached_last": reached or repeated, "repeated": repeated}
    return states


def head_curves(aggregate: pd.DataFrame) -> pd.DataFrame:
    """``circuit_folder``, ``step``, ``kw``, ``kvar`` of the data rows of the monitor m2 totals."""
    data = aggregate[aggregate["row_type"] == DATA_ROW] if "row_type" in aggregate else aggregate
    step = data[STEP_COLUMN] if STEP_COLUMN in data else data.groupby("circuit_folder").cumcount() + 1
    return pd.DataFrame({"circuit_folder": data["circuit_folder"].to_numpy(), "step": step.astype(int).to_numpy(),
                         "kw": data[P_COLUMN].astype(float).to_numpy(),
                         "kvar": data[Q_COLUMN].astype(float).to_numpy()})


def catalog_codes(catalog: dict) -> dict[tuple[str, str], list[dict]]:
    """``(feeder, line code in lower case) -> entries`` of a run's ``network_catalog.json``.

    An entry holds the phases, level and construction of the catalog key that lists the code
    (``<phases>|<level>|<construction>``) and the code's ``normamps``.
    """
    codes: dict[tuple[str, str], list[dict]] = {}
    for feeder, entry in catalog.get("feeders", {}).items():
        for key, listed in entry.get("lines", {}).items():
            phases, level, construction = key.split(KEY_SEPARATOR)
            for code in listed:
                codes.setdefault((feeder, str(code["linecode"]).lower()), []).append(
                    {"phases": int(phases), "level": level, "construction": construction,
                     "ampacity": float(code["normamps"]), "key": key})
    return codes


def code_entry(entries: list[dict], line_level: str | None) -> dict | None:
    """The catalog entry of a line code; under several keys, the one at the level of the line itself."""
    if not entries:
        return None
    if len(entries) > 1 and line_level:
        same = [entry for entry in entries if entry["level"] == line_level]
        if same:
            return same[0]
    return entries[0]


def bus_voltages(lines: list[dss.Line], transformers: list[dss.Transformer]) -> dict[str, float]:
    """kV of every bus reached from a transformer winding through lines.

    A winding gives its bus its ``kv`` (the first winding seen on a bus wins); the value then
    spreads along the lines to every bus not yet set, breadth first in file order.
    """
    kv: dict[str, float] = {}
    for transformer in transformers:
        for winding in transformer.windings:
            if winding.bus and winding.kv is not None:
                kv.setdefault(winding.bus, float(winding.kv))
    neighbours: dict[str, list[str]] = {}
    for line in lines:
        neighbours.setdefault(line.bus1, []).append(line.bus2)
        neighbours.setdefault(line.bus2, []).append(line.bus1)
    queue = deque(kv)
    while queue:
        bus = queue.popleft()
        for other in neighbours.get(bus, []):
            if other not in kv:
                kv[other] = kv[bus]
                queue.append(other)
    return kv


class Circuit:
    """The files of one circuit folder that describe its final solve, read when first asked for."""

    def __init__(self, folder: Path, rule: dict, default_windings: int):
        self.data = Path(folder) / rule["circuit_data_folder"]
        self.folder, self.rule, self.default_windings = Path(folder), rule, default_windings
        self._cache: dict[str, object] = {}

    def text(self, key: str) -> str:
        path = self.data / self.rule["circuit_files"][key]
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""

    def lines(self) -> dict[str, dss.Line]:
        if "lines" not in self._cache:
            self._cache["lines"] = {line.name.lower(): line for line in dss.parse_lines(self.text("lines"))}
        return self._cache["lines"]

    def transformers(self) -> dict[str, dss.Transformer]:
        if "transformers" not in self._cache:
            found = dss.parse_transformers(self.text("transformers"), self.default_windings)
            self._cache["transformers"] = {transformer.name.lower(): transformer for transformer in found}
        return self._cache["transformers"]

    def voltages(self) -> dict[str, float]:
        if "voltages" not in self._cache:
            self._cache["voltages"] = bus_voltages(list(self.lines().values()), list(self.transformers().values()))
        return self._cache["voltages"]

    def line_levels(self) -> dict[str, str]:
        if "levels" not in self._cache:
            path = self.data / self.rule["line_table_file"]
            table = read_table(path) if path.is_file() else pd.DataFrame(columns=["line", "level"])
            self._cache["levels"] = dict(zip(table["line"].astype(str).str.lower(), table["level"].astype(str)))
        return self._cache["levels"]


def item_details(item: dict, circuit: Circuit, codes: dict, feeder: str, rule: dict) -> dict:
    """The columns a price needs, for one row of ``network_growth.csv``.

    A line item (``passes.line_steps``): the phases, level, construction and ampacity of its new
    line code (column ``now``) in the run's catalog, and the kV of the line's first bus. A
    transformer item (``passes.transformer_steps``): its phases and its highest and lowest winding kV
    in the circuit's final ``Transformers.dss``.
    """
    details = dict.fromkeys(ITEM_EXTRA, "")
    element = str(item["element"]).lower()
    if item["step"] in rule["line_steps"]:
        entries = codes.get((feeder, str(item["now"]).lower()), [])
        entry = code_entry(entries, circuit.line_levels().get(element))
        if entry:
            details.update({key: entry[key] for key in ("level", "phases", "construction", "ampacity")})
        details["catalog_keys"] = len(entries)
        line = circuit.lines().get(element)
        if line is not None:
            voltages = circuit.voltages()
            details["voltage_kv"] = voltages.get(line.bus1, voltages.get(line.bus2, ""))
    elif item["step"] in rule["transformer_steps"]:
        transformer = circuit.transformers().get(element)
        if transformer is not None:
            kvs = [winding.kv for winding in transformer.windings if winding.kv is not None]
            details.update({"phases": transformer.phases if transformer.phases is not None else "",
                            "primary_kv": max(kvs) if kvs else "", "secondary_kv": min(kvs) if kvs else ""})
    return details


def device_counts(circuit: Circuit, heating: dict[str, str], rule: dict) -> dict:
    """Cars per charging group and homes per managed device of one circuit folder.

    ``cars_<group>``: rows of the car table per ``group``. ``homes``: customers whose load shape
    starts with ``passes.home_shape_prefix`` (a customer is a load name without its leg number).
    ``homes_<group>`` for each heating group of ``heating`` (load shape to group). ``homes_storage``:
    storage hosts of the home segment. ``homes_fuel_backup_or_storage``: homes in
    ``passes.fuel_backup_group`` or with a battery, each counted once.
    """
    counts: dict[str, int] = {}
    cars_path = circuit.folder / rule["cars_file"]
    cars = read_table(cars_path) if cars_path.is_file() else pd.DataFrame(columns=["group"])
    for group in rule["car_groups"]:
        counts[f"cars_{group}"] = int((cars["group"] == group).sum())
    counts["cars"] = len(cars)
    homes: dict[str, str] = {}
    for row in circuit.text("loads").splitlines():
        parts = row.split()
        if len(parts) <= 1 or parts[0].lower() != "new" or not parts[1].lower().startswith("load."):
            continue
        shape = dss.properties(row).get(rule["load_shape_property"], "")
        if shape.lower().startswith(rule["home_shape_prefix"]):
            homes[LEG.sub("", parts[1].split(".", 1)[1].lower())] = shape
    counts["homes"] = len(homes)
    groups = sorted(set(heating.values()))
    by_group = {group: {home for home, shape in homes.items() if heating.get(shape) == group} for group in groups}
    for group in groups:
        counts[f"homes_{group}"] = len(by_group[group])
    hosts_path = circuit.data / rule["hosts_file"]
    hosts = read_table(hosts_path) if hosts_path.is_file() else pd.DataFrame(
        columns=["base", "segment", "storage_host"])
    with_battery = set(hosts[(hosts["segment"] == rule["home_segment"])
                             & (hosts["storage_host"].astype(str) == str(True))]["base"].astype(str).str.lower())
    counts["homes_storage"] = len(with_battery)
    counts["homes_fuel_backup_or_storage"] = len(by_group.get(rule["fuel_backup_group"], set()) | with_battery)
    return counts


def workspace_tables(workspace: Path, season: str, settings: dict) -> dict[str, list[dict] | pd.DataFrame]:
    """The rows of one case-season workspace for the five tables (keys circuits, curves, quantities, items, customers)."""
    curves_rule, rule = settings["curves"], settings["passes"]
    default_windings = settings["release"]["opendss_default_windings"]
    workspace = Path(workspace)
    circuits = workspace_rows(workspace, curves_rule, season)
    results = workspace / curves_rule["results_folder"]
    summary = read_table(results / curves_rule["circuit_summary_file"]).set_index("circuit_folder")
    curves = head_curves(pd.read_csv(results / curves_rule["aggregate_file"]))
    instantiation = workspace / rule["instantiation_folder"]
    heating_path = instantiation / rule["heating_file"]
    heating_table = read_table(heating_path) if heating_path.is_file() else pd.DataFrame(
        columns=["circuit_folder", "daily_name", "scenario"])
    summary_path = instantiation / rule["heating_summary_file"]
    heating_summary = (read_table(summary_path).set_index("circuit_folder") if summary_path.is_file()
                       else pd.DataFrame())
    catalog_path = workspace / rule["growth_folder"] / rule["catalog_file"]
    codes = catalog_codes(json.loads(catalog_path.read_text(encoding="utf-8"))) if catalog_path.is_file() else {}
    built_path = instantiation / rule["built_summary_file"]
    built = read_table(built_path).set_index("circuit_folder") if built_path.is_file() else pd.DataFrame()
    quantities, items = [], []
    for row in circuits:
        folder = row["circuit_folder"]
        circuit = Circuit(instantiation / folder, rule, default_windings)
        if folder in summary.index:
            row.update({column: summary.at[folder, column] for column in SUMMARY_COUNTS if column in summary})
        if folder in heating_summary.index:
            row.update({f"buildings_{column.rsplit('_', 1)[-1]}": int(heating_summary.at[folder, column])
                        for column in heating_summary.columns if column.startswith(rule["building_count_prefix"])})
        mine = heating_table[heating_table["circuit_folder"] == folder]
        row.update(device_counts(circuit, dict(zip(mine["daily_name"], mine["scenario"])), rule))
        quantity = {key: row[key] for key in ("feeder", "circuit", "circuit_folder", "mix", "season")}
        if folder in built.index:
            quantity.update({column: built.at[folder, column] for column in built.columns
                             if column not in ("substation", "feeder", "scenario")})
        rounds_path = circuit.data / rule["rounds_file"]
        if rounds_path.is_file():
            rounds = read_table(rounds_path)
            over = [column for column in rounds.columns if column.endswith(OVER)]
            first, last = rounds.iloc[0], rounds.iloc[-1]
            quantity.update({f"round0_{column}": int(first[column]) for column in over})
            quantity.update({f"last_{column}": int(last[column]) for column in over})
            quantity.update({"last_round": last["round"], "last_round_note": last.get("note", "")})
        quantities.append(quantity)
        items_path = circuit.data / rule["items_file"]
        if items_path.is_file():
            for item in read_table(items_path).to_dict("records"):
                items.append({**{key: row[key] for key in ("feeder", "mix", "season", "circuit_folder")}, **item,
                              **item_details(item, circuit, codes, row["feeder"], rule)})
    customers_path = workspace / rule["growth_folder"] / rule["customers_summary_file"]
    customers = []
    if customers_path.is_file():
        for row in read_table(customers_path).to_dict("records"):
            customers.append({"feeder": row["Feeder"], "season": season,
                              **{column: row.get(column, "") for column in CUSTOMER_COLUMNS}})
    return {"circuits": circuits, "curves": curves, "quantities": quantities, "items": items,
            "customers": customers}


def item_units(items: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """``is_line`` and ``is_transformer`` of every item, by its step."""
    table = items.copy()
    table["is_line"] = table["step"].isin(rule["line_steps"])
    table["is_transformer"] = table["step"].isin(rule["transformer_steps"])
    return table


def summary_table(quantities: pd.DataFrame, items: pd.DataFrame, weights: pd.Series | None, rule: dict,
                  units: dict) -> pd.DataFrame:
    """Per mix: circuit runs, items, line items and their km, transformer units, and the weighted items."""
    rows = []
    marked = item_units(items, rule) if len(items) else pd.DataFrame(
        columns=["mix", "is_line", "is_transformer", "length_m"])
    good = quantities[quantities["mix"].astype(str) != ""] if len(quantities) else quantities
    for mix, runs in good.groupby("mix", sort=False):
        mine = marked[marked["mix"] == mix]
        lines = mine[mine["is_line"]]
        row = {"mix": mix, "circuit_runs": len(runs), "items": len(mine), "line_items": len(lines),
               "line_km": float(pd.to_numeric(lines["length_m"], errors="coerce").sum()) * units["length_km_per_unit"]["m"],
               "transformer_units": int(mine["is_transformer"].sum())}
        if weights is not None:
            count = pd.to_numeric(runs["items"], errors="coerce").fillna(0)
            larger = count.groupby(runs["feeder"]).max()
            weight = larger.index.map(weights)
            row["representatives_without_weight"] = int(pd.isna(weight).sum())
            row["weighted_items"] = float((larger.to_numpy() * pd.Series(weight).fillna(0).to_numpy()).sum())
        rows.append(row)
    return pd.DataFrame(rows)


def read_weights(path: Path, rule: dict) -> pd.Series:
    """Weight by real load of each representative at the rule and number of the setup block ``passes``."""
    table = pd.read_parquet(path)
    table = table[(table["rule"].astype(str) == rule["weight_rule"]) & (table["n"] == rule["representatives"])]
    return table.set_index(table["representative"].astype(str))["weight"].astype(float)


def collect(name: str, runs_root: Path, batch: pd.DataFrame, repeat: pd.DataFrame | None, seasons: list[str],
            last_phase: str, settings: dict, curve_file: str) -> dict[str, pd.DataFrame]:
    """The tables of one pass, keyed circuits, curves, quantities, items and customers."""
    states = case_states(batch, repeat, last_phase)
    found = {key: [] for key in ("circuits", "quantities", "items", "customers")}
    curves = []
    for case in dict.fromkeys(batch["case"]):
        for season in seasons:
            front = {"pass": name, "case": case, "season": season}
            state = states.get((case, season), {"failed_phase": "", "reached_last": False, "repeated": False})
            if state["failed_phase"] and not state["reached_last"]:
                for key in ("circuits", "quantities"):
                    found[key].append({**front, "failed_phase": state["failed_phase"]})
                continue
            try:
                tables = workspace_tables(year.workspace_of(Path(runs_root), case, season), season, settings)
            except (OSError, KeyError, ValueError) as error:
                for key in ("circuits", "quantities"):
                    found[key].append({**front, "failed_phase": "", "note": f"no results: {error}"})
                continue
            for row in tables["circuits"]:
                found["circuits"].append({**front, "representative": row["feeder"], **row, "failed_phase": "",
                                          "repeated": state["repeated"], "head_curve_file": curve_file})
            for key in ("quantities", "items", "customers"):
                found[key] += [{**front, "representative": row["feeder"], **row} for row in tables[key]]
            folders = {row["circuit_folder"]: row for row in tables["circuits"]}
            part = tables["curves"]
            part = part[part["circuit_folder"].isin(folders)]
            part.insert(0, "mix", part["circuit_folder"].map(lambda folder: folders[folder]["mix"]))
            part.insert(0, "season", season)
            part.insert(0, "representative", part["circuit_folder"].map(lambda folder: folders[folder]["feeder"]))
            part.insert(0, "pass", name)
            curves.append(part.drop(columns=["circuit_folder"]))
    out = {key: pd.DataFrame(rows) for key, rows in found.items()}
    out["curves"] = pd.concat(curves, ignore_index=True) if curves else pd.DataFrame(
        columns=["pass", "representative", "season", "mix", "step", "kw", "kvar"])
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--stamp", required=True)
    parser.add_argument("--name", required=True, help="name of the pass in the output file names")
    parser.add_argument("--runs-root", type=Path, required=True, help="runs folder of the pass")
    parser.add_argument("--batch", type=Path, required=True, help="batch table of the pass (dxsew.runs.batch)")
    parser.add_argument("--repeat", type=Path, default=None,
                        help="table of case-seasons run again, columns case, season, repeat_last_phase_ok")
    parser.add_argument("--weights", type=Path, default=None,
                        help="representatives_real_<stamp>.parquet, for the weighted items of the summary")
    parser.add_argument("--out", type=Path, default=None, help="output folder; default <data_root>/<output_folder>")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    rule = settings["passes"]
    out = args.out or Paths(load_local(), settings).output
    phases, seasons = coupling_order(Path(coupling_module.read_local()["coupling_repo"]))
    repeat = pd.read_csv(args.repeat) if args.repeat and args.repeat.is_file() else None
    curve_file = f"pass_curves_{args.name}_{args.stamp}.csv"
    tables = collect(args.name, args.runs_root, pd.read_csv(args.batch), repeat, seasons, phases[-1], settings,
                     curve_file)
    weights = read_weights(args.weights, rule) if args.weights else None
    tables["summary"] = summary_table(tables["quantities"], tables["items"], weights, rule, config.load_units())
    tables["summary"].insert(0, "pass", args.name)
    for key, table in tables.items():
        path = out / f"pass_{key}_{args.name}_{args.stamp}.csv"
        write_csv(table, path)
        print(f"{key}: {len(table)} rows, {path}")
    print(tables["summary"].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
