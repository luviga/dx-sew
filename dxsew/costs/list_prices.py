"""The list price file: the transformer rows of a public equipment database (decision K113).

Run from the repository::

    uv run python -m dxsew.costs.list_prices [--database <local copy>] [--setup <id>]

The command downloads the SQLite file named by ``costs.nlr_list.source_key`` in
``config/sources.yaml`` (or reads the local copy given) and writes
``costs.nlr_list.file`` under the project root: one row per row of the table
``costs.nlr_list.table``, with the columns of ``costs.nlr_list.columns`` under
the names of that mapping, and two more, ``source`` (the DOI of the database)
and ``table``. Nothing is computed: a cell is the cell as the database holds it.

``dxsew.costs.prices.list_price`` takes the median of the rows of an item's
phases, kVA and primary voltage class; docs/costs.md gives the rule.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import pandas as pd

from dxsew import config
from dxsew.config import load_sample_settings
from dxsew.costs import prices as price_module
from dxsew.frame.sample import write_csv
from dxsew.sources import source_url

MEMORY = ":memory:"


def build(content: bytes, rule: dict) -> pd.DataFrame:
    """The list price table from the bytes of the SQLite file, by the table and column names of ``costs.nlr_list``."""
    connection = sqlite3.connect(MEMORY)
    try:
        connection.deserialize(content)
        raw = pd.read_sql(f'select * from "{rule["table"]}"', connection)
    finally:
        connection.close()
    table = pd.DataFrame({name: raw[column] for name, column in rule["columns"].items()})
    table["source"] = rule["source"]
    table["table"] = rule["table"]
    table = table[list(price_module.LIST_COLUMNS)]
    price_module.check_list(table)
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--database", type=Path, default=None, help="local copy of the SQLite file; default: download")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    rule = settings["costs"][price_module.LIST_SOURCE]
    content = args.database.read_bytes() if args.database else price_module.fetch(source_url(rule["source_key"]))
    table = build(content, rule)
    path = price_module.list_price_path(settings)
    write_csv(table, path)
    print(table.groupby(["phases", "mounting"], dropna=False).size().to_string())
    print(f"written: {path} ({len(table)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
