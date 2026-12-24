"""Price of every built item of a pass (decisions K87, K88 and K113 to K116).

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
  ``count - count_before`` times. Under ``costs.transformer_price_source``
  ``disco`` the row is chosen by ``transformer_row``; under ``nlr_list`` the
  price is the median list price of ``dxsew.costs.prices.list_price``, and an
  item with no list price row keeps the row of the price file (``price_fallback``).
- ``regulator``: a voltage regulator replaced by a larger one, at
  ``costs.regulator.price_usd``.
- ``regulator_bank``: a line voltage regulator bank that is built, at the row
  of ``costs.regulator_bank.rows`` whose voltage is nearest plus one controller,
  times its units over ``units_per_bank``.
- ``none``: priced at zero.

The base cost of an item is its metres or units times the printed price, times
the escalation factor of its kind: the annual average of the report year over
that of the price's dollar year, in the series ``costs.escalation_series``
gives its kind under ``costs.escalation``. A list price takes no factor. The
cost at an envelope end is the base cost times that end. An item with no row,
or with a step that has no kind, is marked ``priced`` false with a note and
has no cost.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from dxsew import config
from dxsew.config import load_sample_settings, load_units
from dxsew.costs import prices as price_module
from dxsew.frame.sample import write_csv

LINE, FEEDER, TRANSFORMER, REGULATOR, BANK, NONE = "line", "feeder", "transformer", "regulator", "regulator_bank", "none"
SUBSTATION_UNIT = "substation_unit"
ADDED = ("price_kind", "rebuilt_m", "new_m", "units", "price_rows", "printed_price", "price_unit", "base_cost",
         "priced", "price_note")
SETTING_COLUMNS = ("transformer_price_source", "escalation")
TRACE = ("escalation_series", "escalation_factor", "price_fallback", "list_rows", "list_price_pole",
         "list_price_pad")
DETAIL_SEPARATOR, DETAIL_ASSIGN = ";", "="


def escalation_series(rule: dict, kind: str) -> str:
    """The index series of a kind of price under the setting ``costs.escalation``."""
    return rule["escalation_series"][rule["escalation"]][kind]


def escalation_factor(rule: dict, kind: str, from_year=None) -> float:
    """Index value of the report year over that of ``from_year`` in the series of ``kind``.

    ``from_year`` is the dollar year of the price, by default ``costs.dollar_year.price_year``.
    A price already in dollars of the report year has the factor 1.
    """
    year = rule["dollar_year"]
    start = year["price_year"] if from_year is None else from_year
    if start == year["report_year"]:
        return 1.0
    index = rule["price_indexes"][escalation_series(rule, kind)]["annual_average"]
    return index[year["report_year"]] / index[start]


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


def _reference(row) -> str:
    return f"{row['sheet']}:{int(row['row'])}"


def detail_value(detail, key: str) -> float | None:
    """The number a detail text gives under ``key`` (parts ``<key>=<value>`` joined by ``;``), or None."""
    for part in str(detail).split(DETAIL_SEPARATOR):
        name, found, value = part.partition(DETAIL_ASSIGN)
        if found and name.strip() == key:
            return _number(value)
    return None


def bank_voltage(item: dict, rule: dict, units: dict) -> float | None:
    """Line-to-line kV of a regulator bank item.

    The voltage class of its units, which the item's detail gives line to neutral under
    ``costs.regulator_bank.unit_class_key``, times the square root of ``wye_voltage_ratio_squared``;
    without it, the item's ``voltage_kv`` as it is.
    """
    unit_class = detail_value(item.get("detail"), rule["regulator_bank"]["unit_class_key"])
    if unit_class is not None:
        return unit_class * units["wye_voltage_ratio_squared"] ** 0.5
    return _number(item.get("voltage_kv"))


def bank_row(rule: dict, voltage_kv: float) -> dict:
    """The row of ``costs.regulator_bank.rows`` whose voltage is nearest (the first on a tie)."""
    return min(rule["regulator_bank"]["rows"], key=lambda row: abs(row["voltage_kv"] - voltage_kv))


def price_item(item: dict, prices: pd.DataFrame, rule: dict, list_prices: pd.DataFrame | None = None,
               found_list: dict | None = None) -> dict:
    """The price columns of one item (the keys of ``ADDED`` and ``TRACE``).

    ``list_prices`` is the list price file, needed under the list price source; ``found_list``
    keeps the list prices already looked up, by phases, kVA and primary voltage.
    """
    out = {"price_kind": rule["steps"].get(item["step"], ""), "rebuilt_m": 0.0, "new_m": 0.0, "units": 0.0,
           "price_rows": "", "printed_price": "", "price_unit": "", "base_cost": None, "priced": False,
           "price_note": "", "escalation_series": "", "escalation_factor": None, "price_fallback": False,
           "list_rows": None, "list_price_pole": None, "list_price_pad": None}
    kind = out["price_kind"]
    before, after = _number(item.get("count_before")) or 0.0, _number(item.get("count")) or 0.0
    if kind == NONE:
        out.update(base_cost=0.0, priced=True)
    elif kind in (LINE, FEEDER):
        factor = escalation_factor(rule, kind)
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
        out.update(base_cost=cost, priced=True, price_rows=";".join(_reference(row) for row in parts),
                   escalation_series=escalation_series(rule, kind), escalation_factor=factor)
        if parts:
            out.update(printed_price=float(parts[0]["price"]), price_unit=parts[0]["unit"])
    elif kind == TRANSFORMER:
        out["units"] = (after - before) if _same(item["was"], item["now"]) else after
        phases, kva = _number(item.get("phases")), _number(item.get("kva"))
        if phases is None or kva is None:
            out["price_note"] = "the transformer is not in the circuit files of the run"
            return out
        primary = _number(item.get("primary_kv"))
        listed = None
        if rule["transformer_price_source"] == price_module.LIST_SOURCE:
            key = (int(phases), kva, primary)
            if found_list is None or key not in found_list:
                listed = price_module.list_price(list_prices, int(phases), kva, primary, rule[price_module.LIST_SOURCE],
                                                 load_units())
                if found_list is not None:
                    found_list[key] = listed
            else:
                listed = found_list[key]
        if listed is not None:
            mine = rule[price_module.LIST_SOURCE]
            out.update(base_cost=out["units"] * listed["price"], priced=True,
                       price_rows=f"{mine['table']}:{listed['rows']} rows of class {listed['class']}",
                       printed_price=listed["price"], price_unit=mine["unit"], list_rows=listed["rows"],
                       list_price_pole=listed.get("pole"), list_price_pad=listed.get("pad"))
            return out
        row = price_module.transformer_row(prices, int(phases), kva, primary, _number(item.get("secondary_kv")))
        if row is None:
            out["price_note"] = f"no transformer row of {int(phases)} phases at or above {kva:g} kVA"
            return out
        factor = escalation_factor(rule, kind)
        out.update(base_cost=out["units"] * float(row["price"]) * factor, priced=True, price_rows=_reference(row),
                   printed_price=float(row["price"]), price_unit=row["unit"],
                   escalation_series=escalation_series(rule, kind), escalation_factor=factor)
        if rule["transformer_price_source"] == price_module.LIST_SOURCE:
            out.update(price_fallback=True,
                       price_note=f"no list price row of {int(phases)} phases, {kva:g} kVA and its class: the row of the price file")
    elif kind == REGULATOR:
        mine = rule["regulator"]
        factor = escalation_factor(rule, kind, mine["dollar_year"])
        out.update(units=1.0, base_cost=float(mine["price_usd"]) * factor, priced=True,
                   price_rows=mine["source"], printed_price=float(mine["price_usd"]),
                   escalation_series=escalation_series(rule, kind), escalation_factor=factor)
    elif kind == BANK:
        mine = rule["regulator_bank"]
        out["units"] = after - before
        voltage = bank_voltage(item, rule, load_units())
        if voltage is None:
            out["price_note"] = "the regulator bank has no voltage class and no voltage"
            return out
        row, controller = bank_row(rule, voltage), mine["controller"]
        whole = float(row["price_usd"] + controller["price_usd"])
        factor = escalation_factor(rule, kind)
        out.update(base_cost=whole * out["units"] / mine["units_per_bank"] * factor, priced=True,
                   price_rows=f"{_reference(row)};{_reference(controller)}", printed_price=whole,
                   price_unit=mine["unit"], escalation_series=escalation_series(rule, kind),
                   escalation_factor=factor)
    else:
        out["price_note"] = f"step {item['step']} has no price rule"
    return out


def price_items(items: pd.DataFrame, prices: pd.DataFrame, rule: dict,
                list_prices: pd.DataFrame | None = None) -> pd.DataFrame:
    """The items table with the price columns, the cost at every envelope end and the settings of the run."""
    if rule["transformer_price_source"] == price_module.LIST_SOURCE and list_prices is None:
        raise ValueError("the list price source needs the list price file")
    found: dict = {}
    priced = pd.DataFrame([price_item(item, prices, rule, list_prices, found) for item in items.to_dict("records")],
                          columns=[*ADDED, *TRACE], index=items.index)
    table = pd.concat([items, priced[list(ADDED)]], axis=1)
    table["base_cost"] = pd.to_numeric(table["base_cost"], errors="coerce")
    for end in rule["envelope"]:
        table[envelope_column(end)] = table["base_cost"] * end
    for column in SETTING_COLUMNS:
        table[column] = rule[column]
    table = pd.concat([table, priced[list(TRACE)]], axis=1)
    table["price_fallback"] = table["price_fallback"].astype(bool)
    return table


def read_list_prices(settings: dict) -> pd.DataFrame | None:
    """The list price file when the setup's source of transformer prices can need it and the file is there."""
    path = price_module.list_price_path(settings)
    return price_module.read_list_prices(path) if path.is_file() else None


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
    table = price_items(pd.read_csv(args.items), prices, rule, read_list_prices(settings))
    write_csv(table, args.out)
    print(f"transformer price source {rule['transformer_price_source']}, escalation {rule['escalation']}")
    factors = table.dropna(subset=["escalation_factor"]).groupby(["price_kind", "escalation_series"])
    print(factors["escalation_factor"].first().to_string())
    print(table.groupby(["price_kind", "priced"]).size().to_string())
    print(f"items {len(table)}, priced {int(table['priced'].sum())}, without a price {int((~table['priced']).sum())}, "
          f"transformers on the row of the price file for want of a list price {int(table['price_fallback'].sum())}")
    print(f"written: {args.out}")
    return 0 if table["priced"].all() else 1


if __name__ == "__main__":
    sys.exit(main())
