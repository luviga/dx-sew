"""The price file: the rows of the DISCO generic cost table that a built item can take (decision K88).

Run from the repository::

    uv run python -m dxsew.costs.prices [--workbook <local copy>] [--setup <id>]

The command downloads the workbook named by ``costs.prices.source_key`` in
``config/sources.yaml`` (or reads the local copy given) and writes
``costs.price_file`` under the project root, one row per row of the workbook
that a line item or a service transformer item can take:

- every row of the sheet of lines: ``category`` line, ``kind`` (the upgrade
  type as printed), ``phases``, ``voltage_kv``, ``ampacity``, ``construction``,
  ``price`` (the cost per metre as printed) and ``unit``;
- every row of the sheet of transformers whose secondary voltage is below its
  primary voltage: ``category`` transformer, ``phases``, ``voltage_kv`` (primary),
  ``secondary_kv``, ``kva``, ``price`` and ``unit`` as printed. Rows with equal
  voltages are voltage regulators and are left out.

Each row carries ``source`` (the permalink of the workbook), ``sheet`` and
``row`` (the row number in the sheet, the header being row 1). Nothing is
computed: a price is the cell as the workbook holds it.

``line_row`` and ``transformer_row`` choose the row of an item by the rules of
docs/costs.md; their sentences are in the setup block ``costs``.

A second source prices service transformers when ``costs.transformer_price_source``
names it (decision K113): the list prices of ``costs.nlr_list``, a file that
``dxsew.costs.list_prices`` writes. ``read_list_prices`` reads it, ``primary_class``
gives the voltage class of an item and ``list_price`` the median of the rows
of an item's phases, kVA and class.
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import openpyxl
import pandas as pd
import requests

from dxsew import config
from dxsew.config import load_runtime, load_sample_settings
from dxsew.frame.sample import write_csv
from dxsew.sources import USER_AGENT, source_url

LINE, TRANSFORMER = "line", "transformer"
COLUMNS = ("category", "kind", "phases", "voltage_kv", "secondary_kv", "ampacity", "kva", "construction",
           "price", "unit", "source", "sheet", "row")
REQUIRED = ("price", "unit", "source", "sheet", "row")
LOW, MEDIUM = "lv", "mv"
FILE_SOURCE, LIST_SOURCE = "disco", "nlr_list"
SOURCES = (FILE_SOURCE, LIST_SOURCE)
LIST_COLUMNS = ("id", "phases", "kva", "primary_v", "mounting", "price", "price_type", "source", "table")
LIST_REQUIRED = ("phases", "kva", "price", "source", "table")


def fetch(url: str) -> bytes:
    """The bytes of the workbook at ``url``."""
    runtime = load_runtime()["download"]
    answer = requests.get(url, timeout=runtime["get_timeout_s"], headers={"User-Agent": USER_AGENT})
    answer.raise_for_status()
    return answer.content


def sheet_rows(book, name: str) -> list[dict]:
    """The rows of one sheet as dicts keyed by the header cells, each with its row number under ``row``."""
    rows = book[name].iter_rows()
    header = [cell.value for cell in next(rows)]
    found = []
    for cells in rows:
        values = [cell.value for cell in cells]
        if all(value is None for value in values):
            continue
        found.append({**dict(zip(header, values)), "row": cells[0].row})
    return found


def build(content: bytes, rule: dict) -> pd.DataFrame:
    """The price table from the bytes of the workbook, by the sheet and column names of ``costs.prices``."""
    book = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    lines, units = rule["line_columns"], rule["transformer_columns"]
    rows = []
    for item in sheet_rows(book, rule["line_sheet"]):
        rows.append({"category": LINE, "kind": item[lines["kind"]], "phases": item[lines["phases"]],
                     "voltage_kv": item[lines["voltage_kv"]], "ampacity": item[lines["ampacity"]],
                     "construction": item[lines["construction"]], "price": item[lines["price"]],
                     "unit": f"{item[lines['currency']]}/{rule['line_unit_length']}",
                     "source": rule["permalink"], "sheet": rule["line_sheet"], "row": item["row"]})
    for item in sheet_rows(book, rule["transformer_sheet"]):
        if not item[units["secondary_kv"]] < item[units["voltage_kv"]]:
            continue
        rows.append({"category": TRANSFORMER, "phases": item[units["phases"]],
                     "voltage_kv": item[units["voltage_kv"]], "secondary_kv": item[units["secondary_kv"]],
                     "kva": item[units["kva"]], "price": item[units["price"]], "unit": item[units["unit"]],
                     "source": rule["permalink"], "sheet": rule["transformer_sheet"], "row": item["row"]})
    table = pd.DataFrame(rows, columns=list(COLUMNS))
    check(table)
    return table


def check(table: pd.DataFrame) -> None:
    """Stop unless every row has a price, a unit, the source, a sheet and a row."""
    missing = [column for column in REQUIRED if column not in table or table[column].isna().any()
               or (table[column].astype(str).str.strip() == "").any()]
    if missing or not len(table):
        raise ValueError(f"price file: empty, or rows without {', '.join(missing)}")
    if not (pd.to_numeric(table["price"], errors="coerce") > 0).all():
        raise ValueError("price file: a price is not a positive number")


def read_prices(path: Path, rule: dict) -> pd.DataFrame:
    """The price file, checked, with the level of every line row.

    A line row is low voltage when its voltage is below ``costs.prices.low_voltage_below_kv``
    and medium voltage otherwise.
    """
    table = pd.read_csv(path)
    check(table)
    table["level"] = ""
    is_line = table["category"] == LINE
    table.loc[is_line, "level"] = [LOW if kv < rule["low_voltage_below_kv"] else MEDIUM
                                   for kv in table.loc[is_line, "voltage_kv"]]
    return table


def line_row(prices: pd.DataFrame, kind: str, level: str, phases: int, construction: str, ampacity: float,
             voltage_kv: float | None) -> pd.Series | None:
    """The row of a line: its kind, level, phases and construction, then ampacity, then voltage.

    The smallest ampacity at or above ``ampacity``, or the largest when none is above; among rows
    of that ampacity the one whose voltage is nearest (the first in file order on a tie or when the
    line's voltage is not known). None when no row has the kind, level, phases and construction.
    """
    rows = prices[(prices["category"] == LINE) & (prices["kind"] == kind) & (prices["level"] == level)
                  & (prices["phases"] == phases) & (prices["construction"] == construction)]
    if not len(rows):
        return None
    above = rows[rows["ampacity"] >= ampacity]
    chosen = above["ampacity"].min() if len(above) else rows["ampacity"].max()
    rows = rows[rows["ampacity"] == chosen]
    if voltage_kv is None or pd.isna(voltage_kv):
        return rows.iloc[0]
    return rows.loc[(rows["voltage_kv"] - voltage_kv).abs().idxmin()]


def transformer_row(prices: pd.DataFrame, phases: int, kva: float, primary_kv: float | None,
                    secondary_kv: float | None) -> pd.Series | None:
    """The row of a service transformer: its phases, then kVA, then voltages.

    The rows of the same phases and kVA, or of the next larger kVA when the kVA has no row; among
    them the one whose voltages are nearest, by the sum of the absolute differences of the primary
    and of the secondary voltage in kV (the first in file order on a tie). None when no row of
    these phases is at or above the kVA.
    """
    rows = prices[(prices["category"] == TRANSFORMER) & (prices["phases"] == phases) & (prices["kva"] >= kva)]
    if not len(rows):
        return None
    rows = rows[rows["kva"] == rows["kva"].min()]
    distance = pd.Series(0.0, index=rows.index)
    if primary_kv is not None and not pd.isna(primary_kv):
        distance += (rows["voltage_kv"] - primary_kv).abs()
    if secondary_kv is not None and not pd.isna(secondary_kv):
        distance += (rows["secondary_kv"] - secondary_kv).abs()
    return rows.loc[distance.idxmin()]


def price_path(settings: dict) -> Path:
    return config.input_path(settings["costs"]["price_file"])


def list_price_path(settings: dict) -> Path:
    return config.input_path(settings["costs"][LIST_SOURCE]["file"])


def check_list(table: pd.DataFrame) -> None:
    """Stop unless the list price file has its columns and every row a phase count, a kVA, a price and its source."""
    absent = [column for column in LIST_COLUMNS if column not in table]
    if absent or not len(table):
        raise ValueError(f"list price file: empty, or without the columns {', '.join(absent)}")
    missing = [column for column in LIST_REQUIRED if table[column].isna().any()]
    if missing:
        raise ValueError(f"list price file: rows without {', '.join(missing)}")
    if not (pd.to_numeric(table["price"], errors="coerce") > 0).all():
        raise ValueError("list price file: a price is not a positive number")


def read_list_prices(path: Path) -> pd.DataFrame:
    """The list price file, checked."""
    table = pd.read_csv(path)
    check_list(table)
    return table


def primary_class(phases: int, primary_kv: float | None, rule: dict, units: dict) -> str | None:
    """The primary voltage class of a transformer item (``costs.nlr_list.primary_classes``), or None.

    The item's primary voltage is taken line to line: the winding voltage of a unit of more than
    one phase, and the winding voltage of a single-phase unit times the square root of
    ``wye_voltage_ratio_squared`` of ``config/units.yaml``. The class is the first whose lowest and
    highest value hold it.
    """
    if primary_kv is None or pd.isna(primary_kv):
        return None
    voltage = primary_kv * units["wye_voltage_ratio_squared"] ** 0.5 if phases == 1 else primary_kv
    for name, (low, high) in rule["primary_classes"].items():
        if low <= voltage <= high:
            return name
    return None


def list_price(table: pd.DataFrame, phases: int, kva: float, primary_kv: float | None, rule: dict,
               units: dict) -> dict | None:
    """The list price of a service transformer: the median of the rows of its phases, kVA and class.

    The rows are those of the mountings of ``price_mountings`` together; ``price`` is their median
    and ``rows`` their number. The median of each mounting of ``mountings`` alone is given under
    its key, None when it has no row. None when the item has no class or no row.
    """
    name = primary_class(phases, primary_kv, rule, units)
    if name is None:
        return None
    low, high = rule["primary_classes"][name]
    voltage = table["primary_v"] / units["volts_per_kv"]
    rows = table[(table["phases"] == phases) & (table["kva"] == kva) & (voltage >= low) & (voltage <= high)]
    mountings = rule["mountings"]
    together = rows[rows["mounting"].isin([mountings[key] for key in rule["price_mountings"]])]
    if not len(together):
        return None
    found = {"price": float(together["price"].median()), "rows": len(together), "class": name}
    for key, value in mountings.items():
        alone = rows[rows["mounting"] == value]["price"]
        found[key] = float(alone.median()) if len(alone) else None
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--workbook", type=Path, default=None, help="local copy of the workbook; default: download")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    rule = settings["costs"]["prices"]
    content = args.workbook.read_bytes() if args.workbook else fetch(source_url(rule["source_key"]))
    table = build(content, rule)
    path = price_path(settings)
    write_csv(table, path)
    print(table.groupby(["category", "sheet"]).size().to_string())
    print(f"written: {path} ({len(table)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
