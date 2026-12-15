"""Yearly growth rates of a pass by census division, from the Annual Energy Outlook (decision K110).

Run from the repository::

    uv run python -m dxsew.runs.growth_rates [--copies <folder>] [--setup <id>]

The command downloads the files the setup block ``growth_rates.table`` names by
their keys of ``config/sources.yaml`` (or reads local copies) and writes
``growth_rates.table_file`` under the project root: one row per region (the
nation and each census division), case and quantity. The quantities are the
four rates of ``configs/growth.yaml`` of DeltaE/dss-eulp-coupling, and a rate is
``(value of the end year / value of the start year) ^ (1 / years) - 1`` in
percent, as in that file.

- For the nation a quantity is the sum of its national rows (``add`` less
  ``subtract``), divided by the quantity named by ``per`` where there is one.
  The rows are read from the national workbooks of each case by the code of
  their first column.
- For a census division the same sum is multiplied, year by year, by the
  division's share of the nation in the series named by ``share``, read from
  the bulk file of the outlook. The sentences of this rule are in the setup.

Columns: ``region``, ``case``, ``quantity``, ``method`` (published for the
nation, share_of_nation for a division), ``start_year``, ``end_year``,
``value_start``, ``value_end``, ``unit``, ``rate_percent`` (before rounding),
``rate_percent_rounded`` (the rate a pass takes), ``rate_percent_series_alone``
(a division only: the rate of its own series of ``share``, over that of ``per``
where there is one, with no national row), and ``inputs``, ``file``, ``sheet``
and ``cell``: every value read, in the same order in the four columns, parts
joined by a semicolon. ``file`` is the address of the file, ``sheet`` the sheet
of a workbook or the member of the bulk file, ``cell`` the two cells of a
workbook or the series id followed by the two years.

``read_rates`` and ``rates_of`` give ``dxsew.runs.strategy`` the rounded rates
of one region and case, each with its row in the table file.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import openpyxl
import pandas as pd

from dxsew import config
from dxsew.config import load_sample_settings, load_units
from dxsew.costs.prices import fetch
from dxsew.sources import load_sources, source_url

PUBLISHED, SHARE = "published", "share_of_nation"
COLUMNS = ("region", "case", "quantity", "method", "start_year", "end_year", "value_start", "value_end", "unit",
           "rate_percent", "rate_percent_rounded", "rate_percent_series_alone", "inputs", "file", "sheet", "cell")
REQUIRED = ("region", "case", "quantity", "value_start", "value_end", "rate_percent", "rate_percent_rounded",
            "inputs", "file", "sheet", "cell")
PARTS = ("inputs", "file", "sheet", "cell")
ROUNDED, ROW = "rate_percent_rounded", "row"
SERIES_FIELD = b'"series_id"'
JOIN = "; "


def annual_rate(start: float, end: float, years: int, percent: float) -> float:
    """Average yearly change from ``start`` to ``end`` over ``years`` years, in percent."""
    if not (start > 0 and end > 0 and years > 0):
        raise ValueError(f"a rate needs positive values and years: {start}, {end}, {years}")
    return ((end / start) ** (1 / years) - 1) * percent


def workbook_rows(content: bytes, years: tuple) -> tuple[str, dict]:
    """The first sheet of a national workbook: its name, and per row code the value and cell of each year.

    The header is the first row that holds every year; the code of a row is its first cell.
    """
    sheet = openpyxl.load_workbook(io.BytesIO(content), data_only=True).worksheets[0]
    columns, rows = None, {}
    for cells in sheet.iter_rows():
        values = [cell.value for cell in cells]
        if columns is None:
            if all(year in values for year in years):
                columns = {year: values.index(year) for year in years}
            continue
        code = values[0] if values else None
        if isinstance(code, str) and code.strip():
            rows[code] = {year: (cells[at].value, cells[at].coordinate) for year, at in columns.items()}
    if columns is None:
        raise ValueError(f"sheet {sheet.title}: no row holds the years {', '.join(str(year) for year in years)}")
    return sheet.title, rows


def series_values(content: bytes, member: str, wanted: set, years: tuple) -> dict:
    """Per wanted series id of the bulk file, the value of each year; a missing series or year stops."""
    found = {}
    with zipfile.ZipFile(io.BytesIO(content)) as archive, archive.open(member) as handle:
        for line in handle:
            if SERIES_FIELD not in line:
                continue
            record = json.loads(line)
            if record.get("series_id") in wanted:
                data = {str(year): value for year, value in record["data"]}
                found[record["series_id"]] = {year: data.get(str(year)) for year in years}
    missing = sorted(wanted - set(found))
    missing += sorted(series for series, values in found.items() if any(value is None for value in values.values()))
    if missing:
        raise KeyError(f"{member}: no series or no value of the years for {', '.join(missing)}")
    return found


def _national_inputs(books: dict, rule: dict, years: tuple) -> dict:
    """Per national row name, the values of the years and where they were read (one case)."""
    sheets = {table: (book["url"], *workbook_rows(book["content"], years)) for table, book in books.items()}
    inputs = {}
    for name, row in rule["national_rows"].items():
        url, title, rows = sheets[row["table"]]
        if row["code"] not in rows:
            raise KeyError(f"{url}, sheet {title}: no row with the code {row['code']}")
        read = rows[row["code"]]
        if any(not isinstance(read[year][0], (int, float)) for year in years):
            raise ValueError(f"{url}, sheet {title}, row {row['code']}: a year holds no number")
        inputs[name] = {"name": name, "file": url, "sheet": title,
                        "cell": " ".join(read[year][1] for year in years),
                        "values": {year: float(read[year][0]) for year in years}}
    return inputs


def build(books: dict, series: dict, rule: dict, percent: float) -> pd.DataFrame:
    """The table of rates.

    ``books`` holds, per case and table name, the ``url`` and the ``content`` of the national
    workbook; ``series`` the ``url`` and the ``content`` of the bulk file; ``rule`` is the setup
    block ``growth_rates.table`` and ``percent`` the percent in one.
    """
    years = (rule["start_year"], rule["end_year"])
    first, last = years
    span, nation, decimals = last - first, rule["nation"], rule["decimals"]
    ids = {(case, name, region): pattern.format(case=entry["series_code"], region=code)
           for case, entry in rule["cases"].items() for name, pattern in rule["series"].items()
           for region, code in rule["regions"].items()}
    read = series_values(series["content"], rule["series_member"], set(ids.values()), years)

    def series_input(case, name, region):
        series_id = ids[(case, name, region)]
        return {"name": f"{name} ({region})", "file": series["url"], "sheet": rule["series_member"],
                "cell": " ".join([series_id, *(str(year) for year in years)]),
                "values": {year: float(value) for year, value in read[series_id].items()}}

    rows = []
    for case in rule["cases"]:
        national = _national_inputs(books[case], rule, years)
        for region in rule["regions"]:
            levels, alone, used = {}, {}, {}
            for quantity, entry in rule["quantities"].items():
                parts = [national[name] for name in (*entry["add"], *entry["subtract"])]
                level = {year: sum(national[name]["values"][year] for name in entry["add"])
                         - sum(national[name]["values"][year] for name in entry["subtract"]) for year in years}
                if region != nation:
                    part, whole = (series_input(case, entry["share"], place) for place in (region, nation))
                    parts += [part, whole]
                    level = {year: level[year] * part["values"][year] / whole["values"][year] for year in years}
                    alone[quantity] = dict(part["values"])
                levels[quantity], used[quantity] = level, parts
                value, own, per = level, alone.get(quantity), entry["per"]
                if per is not None:
                    value = {year: level[year] / levels[per][year] for year in years}
                    parts = parts + used[per]
                    if own is not None:
                        own = {year: own[year] / alone[per][year] for year in years}
                rate = annual_rate(value[first], value[last], span, percent)
                rows.append({
                    "region": region, "case": case, "quantity": quantity,
                    "method": PUBLISHED if region == nation else SHARE,
                    "start_year": first, "end_year": last, "value_start": value[first], "value_end": value[last],
                    "unit": entry["unit"], "rate_percent": rate,
                    ROUNDED: f"{round(rate, decimals) or 0.0:.{decimals}f}",
                    "rate_percent_series_alone": None if own is None
                    else annual_rate(own[first], own[last], span, percent),
                    "inputs": JOIN.join(part["name"] for part in parts),
                    "file": JOIN.join(part["file"] for part in parts),
                    "sheet": JOIN.join(part["sheet"] for part in parts),
                    "cell": JOIN.join(part["cell"] for part in parts)})
    table = pd.DataFrame(rows, columns=list(COLUMNS))
    check(table)
    return table


def check(table: pd.DataFrame) -> None:
    """Stop unless every row has its values, its rates and where each value was read."""
    missing = [column for column in REQUIRED if column not in table or table[column].isna().any()
               or (table[column].astype(str).str.strip() == "").any()]
    if missing or not len(table):
        raise ValueError(f"table of growth rates: empty, or rows without {', '.join(missing)}")
    if table.duplicated(["region", "case", "quantity"]).any():
        raise ValueError("table of growth rates: a region, case and quantity has two rows")
    uneven = [column for column in PARTS
              if (table[column].str.count(JOIN) != table[PARTS[0]].str.count(JOIN)).any()]
    if uneven:
        raise ValueError(f"table of growth rates: {', '.join(uneven)} do not list one part per input")


def write_table(table: pd.DataFrame, path: Path, digits: int) -> None:
    """Write the table with ``digits`` significant digits per number, so equal inputs give equal bytes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.part")
    table.to_csv(temporary, index=False, lineterminator="\n", float_format=f"%.{digits}g")
    temporary.replace(path)


def read_rates(path: Path) -> list[dict]:
    """The rows of the table file as text, each with its row number in the file (the header is row 1)."""
    with Path(path).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = [{**row, ROW: reader.line_num} for row in reader]
    missing = [column for column in ("region", "case", "quantity", ROUNDED) if not rows or column not in rows[0]]
    if missing:
        raise ValueError(f"{path}: empty, or without the columns {', '.join(missing)}")
    return rows


def rates_of(rows: list[dict], region: str, case: str, quantities) -> dict:
    """Per quantity, the rounded rate of one region and case as the table prints it, and its row."""
    found = {}
    for quantity in quantities:
        hits = [row for row in rows if (row["region"], row["case"], row["quantity"]) == (region, case, quantity)]
        if len(hits) != 1:
            raise KeyError(f"table of growth rates: {len(hits)} rows for {region}, {case}, {quantity}")
        float(hits[0][ROUNDED])
        found[quantity] = {"rate_percent": hits[0][ROUNDED], ROW: hits[0][ROW]}
    return found


def table_path(settings: dict) -> Path:
    return config.input_path(settings["growth_rates"]["table_file"])


def copy_name(key: str, url: str) -> str:
    """File name of the local copy of a source: its key and the extension of its address."""
    return f"{key}{Path(urlparse(url).path).suffix}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--copies", type=Path, default=None,
                        help="folder of local copies, each named by its key of config/sources.yaml and the "
                             "extension of its address; default: download")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    block = settings["growth_rates"]
    rule, sources = block["table"], load_sources()

    def source(key: str) -> dict:
        url = source_url(key, sources)
        content = (args.copies / copy_name(key, url)).read_bytes() if args.copies else fetch(url)
        return {"url": url, "content": content}

    books = {case: {table: source(key) for table, key in entry["tables"].items()}
             for case, entry in rule["cases"].items()}
    table = build(books, source(rule["series_key"]), rule, load_units()["percent_per_unit"])
    path = table_path(settings)
    write_table(table, path, rule["written_digits"])
    shown = table[table["region"].isin([rule["nation"], block["division"]])]
    print(shown.pivot(index=["region", "quantity"], columns="case", values=ROUNDED)
          .reindex(columns=list(rule["cases"])).to_string())
    print(f"written: {path} ({len(table)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
