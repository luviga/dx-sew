"""The one-time repair of a circuit before any adoption, priced as its own line (decision K116).

Run from the repository::

    uv run python -m dxsew.costs.repair --stamp <stamp> --review <season>=<review folder> [--review ...] \\
        [--catalog <season>=<catalog json> ...] --out <folder> \\
        [--transformer-price-source <source>] [--escalation <rule>] [--setup <id>]

A review folder is the folder the coupling's baseline review writes for one
feeder and season: it holds ``costs.repair.items_file`` (one row per built
item, in the columns of the items of network growth), ``costs.repair.built_file``
(the built items, each with its feeder) and the circuit data folder of the
repaired circuit. The catalog is the catalog of the run's workspace; by default
it is looked for two folders above the review folder, in the growth folder of
the setup block ``passes``.

Every item gets the columns a price needs by the rules of the pass items
(``dxsew.runs.collect.item_details``) and is priced by the rules of the growth
items (``dxsew.costs.items``). The command writes:

- ``costs_repair_items_<stamp>.csv``: every item of every season with its price;
- ``costs_repair_<stamp>.csv``: per season and kind of price the items, those
  priced and those without a price, the units, the metres and the cost at each
  envelope end; then the same summed over the seasons (season ``all``), and the
  repair as one line (season ``all``, kind ``all``).

The repair is the sum over the seasons. It is its own line: no table of
``dxsew.costs.tables`` takes it into a mix's cost, a present value or a
comparison of strategies. docs/costs.md gives the rule.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd
import yaml

from dxsew import config
from dxsew.config import load_sample_settings
from dxsew.costs import items as items_module
from dxsew.costs import prices as price_module
from dxsew.frame.sample import write_csv
from dxsew.runs import collect

ALL = "all"
SUMS = ("units", "rebuilt_m", "new_m", "base_cost")


def default_catalog(folder: Path, passes: dict) -> Path:
    """The catalog of the workspace a review folder belongs to."""
    return Path(folder).parent.parent / passes["growth_folder"] / passes["catalog_file"]


def review_items(folder: Path, season: str, settings: dict, catalog: Path | None = None) -> pd.DataFrame:
    """The items of one season's review with the columns a price needs.

    The feeder is the one the built file names; ``built_entries`` is the number of entries of the
    built file, the same on every row, so that a reader can set it against the number of items.
    """
    rule, passes = settings["costs"]["repair"], settings["passes"]
    folder = Path(folder)
    items = collect.read_table(folder / rule["items_file"])
    built_path = folder / rule["built_file"]
    built = (yaml.safe_load(built_path.read_text(encoding="utf-8")) or []) if built_path.is_file() else []
    feeders = list(dict.fromkeys(str(entry["feeder"]) for entry in built if "feeder" in entry))
    feeder = feeders[0] if len(feeders) == 1 else ""
    catalog = Path(catalog) if catalog else default_catalog(folder, passes)
    codes = collect.catalog_codes(json.loads(catalog.read_text(encoding="utf-8"))) if catalog.is_file() else {}
    circuit = collect.Circuit(folder, passes, settings["release"]["opendss_default_windings"])
    rows = [{"season": season, "feeder": feeder, **item, **collect.item_details(item, circuit, codes, feeder, passes),
             "built_entries": len(built)} for item in items.to_dict("records")]
    columns = ["season", "feeder", *items.columns, *collect.ITEM_EXTRA, "built_entries"]
    return pd.DataFrame(rows, columns=columns)


def repair_line(priced: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """Per season and kind of price, then over the seasons, then as one line: the items and their cost."""
    ends = [items_module.envelope_column(end) for end in rule["envelope"]]
    table = priced.assign(priced=priced["priced"].astype(bool))
    rows = []

    def add(season: str, kind: str, part: pd.DataFrame) -> None:
        row = {"season": season, "price_kind": kind, "items": len(part), "priced": int(part["priced"].sum()),
               "without_price": int((~part["priced"]).sum())}
        row.update({column: float(pd.to_numeric(part[column], errors="coerce").sum()) for column in (*SUMS, *ends)})
        row.update({column: rule[column] for column in items_module.SETTING_COLUMNS})
        rows.append(row)

    for (season, kind), part in table.groupby(["season", "price_kind"], sort=False):
        add(season, kind, part)
    for kind, part in table.groupby("price_kind", sort=False):
        add(ALL, kind, part)
    add(ALL, ALL, table)
    return pd.DataFrame(rows)


def repair_tables(reviews: dict, settings: dict, catalogs: dict | None = None, prices: pd.DataFrame | None = None,
                  list_prices: pd.DataFrame | None = None) -> dict[str, pd.DataFrame]:
    """The two tables of the repair from the review folder of each season (season to folder)."""
    rule = settings["costs"]
    if prices is None:
        prices = price_module.read_prices(price_module.price_path(settings), rule["prices"])
    if list_prices is None:
        list_prices = items_module.read_list_prices(settings)
    catalogs = catalogs or {}
    raw = pd.concat([review_items(folder, season, settings, catalogs.get(season)) for season, folder in reviews.items()],
                    ignore_index=True)
    priced = items_module.price_items(raw, prices, rule, list_prices)
    return {"costs_repair_items": priced, "costs_repair": repair_line(priced, rule)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--stamp", required=True)
    parser.add_argument("--review", action="append", required=True, help="<season>=<folder of the baseline review>")
    parser.add_argument("--catalog", action="append", default=[],
                        help="<season>=<catalog json>; default the catalog of the review's workspace")
    parser.add_argument("--out", type=Path, required=True, help="output folder")
    parser.add_argument("--transformer-price-source", default=None, choices=price_module.SOURCES,
                        help="in place of costs.transformer_price_source, for this run")
    parser.add_argument("--escalation", default=None, help="in place of costs.escalation, for this run")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    rule = settings["costs"]
    if args.transformer_price_source:
        rule["transformer_price_source"] = args.transformer_price_source
    if args.escalation:
        if args.escalation not in rule["escalation_series"]:
            raise SystemExit(f"not an escalation: {args.escalation}")
        rule["escalation"] = args.escalation
    reviews = {season: Path(path) for season, path in (item.split("=", 1) for item in args.review)}
    catalogs = {season: Path(path) for season, path in (item.split("=", 1) for item in args.catalog)}
    tables = repair_tables(reviews, settings, catalogs)
    for key, table in tables.items():
        path = args.out / f"{key}_{args.stamp}.csv"
        write_csv(table, path)
        print(f"{key}: {len(table)} rows, {path}")
    print(tables["costs_repair"].to_string(index=False))
    unpriced = tables["costs_repair_items"][~tables["costs_repair_items"]["priced"].astype(bool)]
    print(f"items without a price: {len(unpriced)}")
    if len(unpriced):
        print(unpriced.groupby(["season", "step", "price_note"]).size().to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
