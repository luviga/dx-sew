"""Settings folder and mixes file of one strategy (decisions K89 and K91).

Run from the repository::

    uv run python -m dxsew.runs.strategy --strategy <name> --base-settings <folder> \\
        --runs-root <absolute folder> --out <folder> [--growth-division <region>] [--setup <id>]

A strategy is one way of running the devices of a circuit; a pass is the set of
cases run under one strategy. The setup block ``adoption`` holds the adoption
levels of the mixes, the same under every strategy, and the block ``strategies``
the settings that differ between strategies (docs/strategies.md).

The command writes, and never overwrites:

- ``<out>/mixes_<name>.yaml``: one mix per adoption level, in the form of the
  mixes file of DeltaE/dss-eulp-coupling. ``shares`` gives the strategy's heat
  pump group the level's share of buildings with a heat pump, the group without a
  heat pump the rest and every other group 0; ``ev_split.controlled`` is the
  strategy's controlled share. Every other key and every seed is the same for
  every strategy.
- ``<out>/settings_<name>/``: a complete settings folder for ``run_case.py
  --settings`` (coupling README, "Settings from a caller"). ``topology_registry.yaml``
  and ``given_days.csv`` are byte copies of the base folder's files.
  ``growth.yaml`` is the base folder's file with ``case`` set to the case of record
  and the keys of ``rates`` set to the rounded rates of the area's census division
  (setup block ``growth_rates``, docs/growth.md); every other line stays, and a base
  file that already sets a rate stops the command. With ``--growth-division <region>``
  the rates are those of that region of the table for this run only; the region is
  the division of the setup or one of ``growth_rates.sensitivity_divisions``, and any
  other region stops the command before anything is written.
  ``local.yaml`` holds the base keys with ``runs_root`` set to the folder given.
  ``pipeline_config.yaml`` holds the base keys with ``ev_control`` and
  ``der_sizing.storage_view`` of the strategy. ``defaults.yaml`` holds ``mixes_file``,
  the absolute path of the mixes file.
- ``<out>/strategy_<name>.json``: the strategy, its sentence, the sentence of the
  adoption levels and those of the growth rates, word for word, the region and the
  rates written with the row of each in the table of rates, and the files written.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import yaml

from dxsew import config
from dxsew.config import load_runtime, load_sample_settings
from dxsew.runs.growth_rates import rates_of, read_rates
from dxsew.runs.settings import _dump, _read_yaml, local_settings

COPIED_FILES = ("topology_registry.yaml", "given_days.csv")
GROWTH_FILE = "growth.yaml"
CASE_KEY, RATES_KEY = "case", "rates"
TOP_KEY = re.compile(r"(?P<key>[A-Za-z_]\w*)[ \t]*:(?P<rest>.*)")
ENTRY_KEY = re.compile(r"[ \t]+(?P<key>[A-Za-z_]\w*)[ \t]*:")
INDENT, COMMENT = "  ", "#"
LOCAL_FILE, PIPELINE_FILE, DEFAULTS_FILE = "local.yaml", "pipeline_config.yaml", "defaults.yaml"
SHARE_KEY = "heat_pump_share"
STRATEGY_KEYS = ("heat_pump_group", "ev_controlled_share", "ev_control", "storage_view")
ONE = Decimal(1)


def _rest(share) -> float:
    """1 minus a share, exact in decimal digits (1 - 0.8 is 0.2)."""
    return float(ONE - Decimal(str(share)))


def strategy_of(settings: dict, name: str) -> dict:
    """The settings of one strategy, checked against the heat pump groups of the adoption block."""
    cases = settings["strategies"]["cases"]
    if name not in cases:
        raise KeyError(f"unknown strategy {name!r}; strategies: {', '.join(cases)}")
    strategy = cases[name]
    missing = [key for key in STRATEGY_KEYS if key not in strategy]
    if missing:
        raise KeyError(f"strategy {name}: missing {', '.join(missing)}")
    if strategy["heat_pump_group"] not in settings["adoption"]["heat_pump_groups"]:
        raise ValueError(f"strategy {name}: {strategy['heat_pump_group']!r} is not a heat pump group")
    if not 0 <= strategy["ev_controlled_share"] <= 1:
        raise ValueError(f"strategy {name}: ev_controlled_share must be from 0 to 1")
    return strategy


def mixes(settings: dict, name: str) -> dict:
    """The mixes of one strategy, one per adoption level, keyed by mix name in the setup's order."""
    adoption, strategy = settings["adoption"], strategy_of(settings, name)
    groups = [adoption["no_heat_pump_group"], *adoption["heat_pump_groups"]]
    out = {}
    for mix, level in adoption["levels"].items():
        share = level[SHARE_KEY]
        if not 0 <= share <= 1:
            raise ValueError(f"adoption level {mix}: {SHARE_KEY} must be from 0 to 1")
        shares = {group: 0.0 for group in groups}
        shares[adoption["no_heat_pump_group"]] = _rest(share)
        shares[strategy["heat_pump_group"]] = float(share)
        entry = {"shares": shares}
        entry.update({key: value for key, value in level.items() if key != SHARE_KEY})
        entry.update({key: adoption["seed"] for key in adoption["seed_keys"]})
        controlled = strategy["ev_controlled_share"]
        entry["ev_split"] = {"controlled": float(controlled), "uncontrolled": _rest(controlled)}
        out[mix] = entry
    return out


def pipeline_settings(base: dict, strategy: dict) -> dict:
    """``pipeline_config.yaml`` of a strategy: the base keys and the two keys of the strategy."""
    pipeline = copy.deepcopy(base)
    pipeline["ev_control"] = strategy["ev_control"]
    pipeline.setdefault("der_sizing", {})["storage_view"] = strategy["storage_view"]
    return pipeline


def growth_region(settings: dict, division: str | None = None) -> str:
    """The region of the table of rates a run takes: the division of the setup, or ``division`` when given.

    ``division`` must be the division of the setup or one of ``growth_rates.sensitivity_divisions``;
    any other region stops with a ValueError.
    """
    block = settings["growth_rates"]
    if division is None:
        return block["division"]
    allowed = [block["division"], *block["sensitivity_divisions"]]
    if division not in allowed:
        raise ValueError(f"growth division {division!r} is neither growth_rates.division nor one of "
                         f"growth_rates.sensitivity_divisions of the setup ({', '.join(allowed)}); "
                         "nothing is written")
    return division


def growth_settings(settings: dict, table: Path | None = None, division: str | None = None) -> dict:
    """The region, the case of record and its rounded rates, each with its row in the table of rates.

    ``table`` is the table file; default: ``growth_rates.table_file`` under the project root.
    ``division`` is the region whose rates are taken (``growth_region``); default: the census
    division of the setup.
    """
    block = settings["growth_rates"]
    region = growth_region(settings, division)
    path = Path(table) if table is not None else config.input_path(block["table_file"])
    rates = rates_of(read_rates(path), region, block["case"], block["table"]["quantities"])
    return {"division": region, "case": block["case"], "source": block["source"],
            "table_file": block["table_file"] if table is None else path.as_posix(), "rates": rates}


def _tail(rest: str) -> str:
    """The comment at the end of a line of YAML, with the space before it; empty when there is none."""
    _, mark, comment = rest.partition(COMMENT)
    return f"{INDENT}{mark}{comment}" if mark else ""


def growth_text(text: str, case: str, rates: dict, note: str) -> str:
    """The text of a base ``growth.yaml`` with ``case`` and the keys of ``rates`` set.

    ``rates`` maps each key to its value as text. The line of ``case`` and the entries of
    ``rates`` are replaced where they stand, or added at the end when the base has none;
    ``note`` goes in a comment line above ``rates``. Every other line stays as it is. A base
    that already sets a rate stops with a ValueError, and so does a result whose other keys
    differ from the base.
    """
    base = yaml.safe_load(text) or {}
    held = base.get(RATES_KEY) or {} if isinstance(base, dict) else None
    if not isinstance(held, dict):
        raise ValueError(f"{GROWTH_FILE}: the file or its key {RATES_KEY} is not a mapping")
    already = [key for key, value in held.items() if value is not None]
    if already:
        raise ValueError(f"the base {GROWTH_FILE} already sets {RATES_KEY}: {', '.join(already)}; "
                         "nothing is overwritten")
    ending = "\r\n" if "\r\n" in text else "\n"
    block = [f"{COMMENT} {note}", f"{RATES_KEY}:", *(f"{INDENT}{key}: {value}" for key, value in rates.items())]
    lines, seen, inside = [], set(), False
    for line in text.splitlines():
        top = TOP_KEY.match(line)
        if top:
            seen.add(top["key"])
            inside = top["key"] == RATES_KEY
            if inside:
                head, *entries = block[1:]
                lines += [block[0], f"{head}{_tail(top['rest'])}", *entries]
                continue
            if top["key"] == CASE_KEY:
                line = f"{CASE_KEY}: {case}{_tail(top['rest'])}"
        elif inside:
            entry = ENTRY_KEY.match(line)
            if entry and entry["key"] in rates:
                continue
        lines.append(line)
    added = ([f"{CASE_KEY}: {case}"] if CASE_KEY not in seen else []) + (block if RATES_KEY not in seen else [])
    if added:
        lines += ["", *added]
    result = ending.join(lines) + ending
    new = yaml.safe_load(result)
    kept = {key: value for key, value in new.items() if key not in (CASE_KEY, RATES_KEY)}
    if (kept != {key: value for key, value in base.items() if key not in (CASE_KEY, RATES_KEY)}
            or new.get(CASE_KEY) != case
            or new.get(RATES_KEY) != {**held, **{key: float(value) for key, value in rates.items()}}):
        raise ValueError(f"{GROWTH_FILE}: the text with {CASE_KEY} and {RATES_KEY} set does not keep the base keys")
    return result


def sentences(settings: dict, name: str) -> dict:
    """The sentences of the adoption block, of the strategy and of the growth rates, word for word.

    Each is keyed by its setup key.
    """
    suffix = load_runtime()["names"]["note_suffix"]
    found = {f"adoption.{key}": value for key, value in settings["adoption"].items() if key.endswith(suffix)}
    found.update({f"strategies.cases.{name}.{key}": value
                  for key, value in strategy_of(settings, name).items() if key.endswith(suffix)})
    growth = settings["growth_rates"]
    found.update({f"growth_rates.{key}": value for key, value in growth.items() if key.endswith(suffix)})
    found.update({f"growth_rates.table.{key}": value
                  for key, value in growth["table"].items() if key.endswith(suffix)})
    return found


def write_strategy(settings: dict, name: str, base: Path, runs_root: Path, out: Path,
                   table: Path | None = None, division: str | None = None) -> dict[str, Path]:
    """Write the mixes file, the settings folder and the record of one strategy; returns the paths.

    ``table`` is the table of growth rates; default: the table file of the setup. ``division`` is
    the region of the table whose rates this run takes in place of those of the division of the
    setup (``growth_region``); a region the setup does not list stops before anything is written.
    """
    base, out = Path(base), Path(out)
    record_division = settings["growth_rates"]["division"]
    region = growth_region(settings, division)
    strategy = strategy_of(settings, name)
    folder, mixes_path = out / f"settings_{name}", out / f"mixes_{name}.yaml"
    record_path = out / f"strategy_{name}.json"
    present = [path for path in (folder, mixes_path, record_path) if path.exists()]
    if present:
        raise FileExistsError(f"nothing is overwritten: {', '.join(str(path) for path in present)}")
    missing = [file for file in (*COPIED_FILES, GROWTH_FILE, LOCAL_FILE, PIPELINE_FILE)
               if not (base / file).is_file()]
    if missing:
        raise FileNotFoundError(f"{base} lacks {', '.join(missing)}")
    growth = growth_settings(settings, table, region)
    held = (f"Rates of the census division {region}" if region == record_division else
            f"Rates of the region {region}, a sensitivity to the census division {record_division}")
    note = (f"{held}, case {growth['case']}, percent a year, "
            f"written by dxsew.runs.strategy from {growth['table_file']} (docs/growth.md).")
    growth_file = growth_text((base / GROWTH_FILE).read_bytes().decode("utf-8"), growth["case"],
                              {key: rate["rate_percent"] for key, rate in growth["rates"].items()}, note)
    local = local_settings(_read_yaml(base / LOCAL_FILE), {}, runs_root)
    pipeline = pipeline_settings(_read_yaml(base / PIPELINE_FILE), strategy)
    folder.mkdir(parents=True)
    _dump(mixes(settings, name), mixes_path)
    for file in COPIED_FILES:
        shutil.copyfile(base / file, folder / file)
    (folder / GROWTH_FILE).write_bytes(growth_file.encode("utf-8"))
    _dump(local, folder / LOCAL_FILE)
    _dump(pipeline, folder / PIPELINE_FILE)
    _dump({"mixes_file": mixes_path.resolve().as_posix()}, folder / DEFAULTS_FILE)
    runtime = load_runtime()
    record = {"strategy": name, **{key: strategy[key] for key in STRATEGY_KEYS},
              "adoption_source": settings["adoption"]["source"], "strategies_source": settings["strategies"]["source"],
              "growth_rates": growth,
              runtime["names"]["texts_key"]: sentences(settings, name),
              "settings_folder": folder.resolve().as_posix(), "mixes_file": mixes_path.resolve().as_posix(),
              "base_settings": base.resolve().as_posix()}
    record_path.write_text(json.dumps(record, indent=runtime["json_indent"]) + "\n", encoding="utf-8")
    return {"settings": folder, "mixes": mixes_path, "record": record_path}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--strategy", required=True, help="a strategy of the setup block strategies.cases")
    parser.add_argument("--base-settings", type=Path, required=True,
                        help="settings folder whose files and keys the strategy keeps")
    parser.add_argument("--runs-root", type=Path, required=True, help="absolute folder of the coupling runs")
    parser.add_argument("--out", type=Path, required=True, help="folder that receives the files of the strategy")
    parser.add_argument("--growth-division",
                        help="region of the table of growth rates whose rates this run takes in place of those "
                             "of growth_rates.division; one of growth_rates.sensitivity_divisions")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    try:
        growth_region(settings, args.growth_division)
    except ValueError as error:
        parser.error(str(error))
    written = write_strategy(settings, args.strategy, args.base_settings, args.runs_root, args.out,
                             division=args.growth_division)
    for text in sentences(settings, args.strategy).values():
        print(text)
    for path in written.values():
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
