"""Price of every built item of a pass (decisions K87 and K88).

Run from the repository::

    uv run python -m dxsew.costs.items --items <pass_items csv> --out <csv> [--setup <id>]

``pass_items_<pass>_<stamp>.csv`` of ``dxsew.runs.collect`` holds one row per
built item, with the level, phases, construction, ampacity and voltage of a
line item and the phases and winding voltages of a transformer item. Each
item is priced by the kind of its step (setup key ``costs.steps``):

- ``line``: a rebuilt line or second circuits. A line whose line code changed
  is rebuilt over its length times the circuits it had; every added circuit is
  a new line of its length. Each part takes the row of the price file chosen by
  ``dxsew.costs.prices.line_row``.
- ``feeder``: a new feeder, a new line of ``costs.new_feeder`` phases and level
  over its length.
- ``transformer``: a replaced or parallel service transformer. A unit whose kVA
  changed is bought ``count`` times; a parallel unit of the same kVA
  ``count - count_before`` times. The row is chosen by ``transformer_row``.
- ``regulator``: a voltage regulator replaced by a larger one, at
  ``costs.regulator.price_usd``.
- ``none``: priced at zero.

The base cost of an item is its metres or units times the printed price, times
the dollar-year factor for a price of the price file (the ratio of the two
index values of ``costs.dollar_year``). Its cost at an envelope end is the base
cost times that end. An item with no row, or with a step that has no kind, is
marked ``priced`` false with a note and has no cost.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from dxsew import config
from dxsew.config import load_sample_settings
from dxsew.costs import prices as price_module
from dxsew.frame.sample import write_csv

LINE, FEEDER, TRANSFORMER, REGULATOR, NONE = "line", "feeder", "transformer", "regulator", "none"
ADDED = ("price_kind", "rebuilt_m", "new_m", "units", "price_rows", "printed_price", "price_unit", "base_cost",
         "priced", "price_note")


def dollar_factor(rule: dict) -> float:
    """Index value of the report year over that of the price year (``costs.dollar_year``)."""
    year, index = rule["dollar_year"], rule["dollar_year"]["index_annual_average"]
    return index[year["report_year"]] / index[year["price_year"]]


def envelope_column(end: float) -> str:
    """Name of the cost column of one envelope end."""
    return f"cost_at_{end:g}"


def _number(value) -> float | None:
    number = pd.to_numeric(value, errors="coerce")
    return None if pd.isna(number) else float(number)


def _same(was, now) -> bool:
    """Whether the old and the new line code or rating are the same."""
    a, b = _number(was), _number(now)
    if a is not None and b is not None:
        return a == b
    return str(was).strip().lower() == str(now).strip().lower()


def _reference(row: pd.Series) -> str:
    return f"{row['sheet']}:{int(row['row'])}"


def price_item(item: dict, prices: pd.DataFrame, rule: dict, factor: float) -> dict:
    """The price columns of one item (the keys of ``ADDED``)."""
    out = {"price_kind": rule["steps"].get(item["step"], ""), "rebuilt_m": 0.0, "new_m": 0.0, "units": 0.0,
           "price_rows": "", "printed_price": "", "price_unit": "", "base_cost": None, "priced": False,
           "price_note": ""}
    kind = out["price_kind"]
    before, after = _number(item.get("count_before")) or 0.0, _number(item.get("count")) or 0.0
    if kind == NONE:
        out.update(base_cost=0.0, priced=True)
    elif kind in (LINE, FEEDER):
        length = _number(item.get("length_m")) or 0.0
        level, phases = item.get("level"), _number(item.get("phases"))
        if kind == FEEDER:
            level, phases = rule["new_feeder"]["level"], rule["new_feeder"]["phases"]
            out["new_m"] = length
        else:
            out["rebuilt_m"] = 0.0 if _same(item["was"], item["now"]) else length * before
            out["new_m"] = length * (after - before)
        construction = rule["prices"]["constructions"].get(str(item.get("construction")))
        ampacity = _number(item.get("ampacity"))
        if phases is None or ampacity is None or construction is None or not level or pd.isna(level):
            out["price_note"] = "the line code is not in the catalog of the run"
            return out
        parts, cost = [], 0.0
        for name, metres in (("rebuilt", out["rebuilt_m"]), ("new", out["new_m"])):
            if not metres:
                continue
            row = price_module.line_row(prices, rule["prices"]["line_kinds"][name], level, int(phases), construction,
                                        ampacity, _number(item.get("voltage_kv")))
            if row is None:
                out["price_note"] = f"no {name} line row of level {level}, {int(phases)} phases, {construction}"
                return out
            parts.append(row)
            cost += metres * float(row["price"]) * factor
        out.update(base_cost=cost, priced=True, price_rows=";".join(_reference(row) for row in parts))
        if parts:
            out.update(printed_price=float(parts[0]["price"]), price_unit=parts[0]["unit"])
    elif kind == TRANSFORMER:
        out["units"] = (after - before) if _same(item["was"], item["now"]) else after
        phases, kva = _number(item.get("phases")), _number(item.get("kva"))
        if phases is None or kva is None:
            out["price_note"] = "the transformer is not in the circuit files of the run"
            return out
        row = price_module.transformer_row(prices, int(phases), kva, _number(item.get("primary_kv")),
                                           _number(item.get("secondary_kv")))
        if row is None:
            out["price_note"] = f"no transformer row of {int(phases)} phases at or above {kva:g} kVA"
            return out
        out.update(base_cost=out["units"] * float(row["price"]) * factor, priced=True, price_rows=_reference(row),
                   printed_price=float(row["price"]), price_unit=row["unit"])
    elif kind == REGULATOR:
        out.update(units=1.0, base_cost=float(rule["regulator"]["price_usd"]), priced=True,
                   price_rows=rule["regulator"]["source"], printed_price=float(rule["regulator"]["price_usd"]))
    else:
        out["price_note"] = f"step {item['step']} has no price rule"
    return out


def price_items(items: pd.DataFrame, prices: pd.DataFrame, rule: dict) -> pd.DataFrame:
    """The items table with the price columns and the cost at every envelope end."""
    factor = dollar_factor(rule)
    priced = pd.DataFrame([price_item(item, prices, rule, factor) for item in items.to_dict("records")],
                          columns=list(ADDED), index=items.index)
    table = pd.concat([items, priced], axis=1)
    table["base_cost"] = pd.to_numeric(table["base_cost"], errors="coerce")
    for end in rule["envelope"]:
        table[envelope_column(end)] = table["base_cost"] * end
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--items", type=Path, required=True, help="pass_items_<pass>_<stamp>.csv")
    parser.add_argument("--out", type=Path, required=True, help="CSV that receives the priced items")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    rule = settings["costs"]
    prices = price_module.read_prices(price_module.price_path(settings), rule["prices"])
    table = price_items(pd.read_csv(args.items), prices, rule)
    write_csv(table, args.out)
    print(f"dollar-year factor {dollar_factor(rule):.4f}")
    print(table.groupby(["price_kind", "priced"]).size().to_string())
    print(f"items {len(table)}, priced {int(table['priced'].sum())}, without a price {int((~table['priced']).sum())}")
    print(f"written: {args.out}")
    return 0 if table["priced"].all() else 1


if __name__ == "__main__":
    sys.exit(main())
