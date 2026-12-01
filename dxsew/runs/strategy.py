"""Settings folder and mixes file of one strategy (decisions K89 and K91).

Run from the repository::

    uv run python -m dxsew.runs.strategy --strategy <name> --base-settings <folder> \\
        --runs-root <absolute folder> --out <folder> [--setup <id>]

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
  --settings`` (coupling README, "Settings from a caller"). ``topology_registry.yaml``,
  ``given_days.csv`` and ``growth.yaml`` are byte copies of the base folder's files.
  ``local.yaml`` holds the base keys with ``runs_root`` set to the folder given.
  ``pipeline_config.yaml`` holds the base keys with ``ev_control`` and
  ``der_sizing.storage_view`` of the strategy. ``defaults.yaml`` holds ``mixes_file``,
  the absolute path of the mixes file.
- ``<out>/strategy_<name>.json``: the strategy, its sentence and the sentence of the
  adoption levels, word for word, and the files written.
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path

from dxsew import config
from dxsew.config import load_runtime, load_sample_settings
from dxsew.runs.settings import _dump, _read_yaml, local_settings

COPIED_FILES = ("topology_registry.yaml", "given_days.csv", "growth.yaml")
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


def sentences(settings: dict, name: str) -> dict:
    """The sentences of the adoption block and of the strategy, word for word, keyed by their setup key."""
    suffix = load_runtime()["names"]["note_suffix"]
    found = {f"adoption.{key}": value for key, value in settings["adoption"].items() if key.endswith(suffix)}
    found.update({f"strategies.cases.{name}.{key}": value
                  for key, value in strategy_of(settings, name).items() if key.endswith(suffix)})
    return found


def write_strategy(settings: dict, name: str, base: Path, runs_root: Path, out: Path) -> dict[str, Path]:
    """Write the mixes file, the settings folder and the record of one strategy; returns the paths."""
    base, out = Path(base), Path(out)
    strategy = strategy_of(settings, name)
    folder, mixes_path = out / f"settings_{name}", out / f"mixes_{name}.yaml"
    record_path = out / f"strategy_{name}.json"
    present = [path for path in (folder, mixes_path, record_path) if path.exists()]
    if present:
        raise FileExistsError(f"nothing is overwritten: {', '.join(str(path) for path in present)}")
    missing = [file for file in (*COPIED_FILES, LOCAL_FILE, PIPELINE_FILE) if not (base / file).is_file()]
    if missing:
        raise FileNotFoundError(f"{base} lacks {', '.join(missing)}")
    local = local_settings(_read_yaml(base / LOCAL_FILE), {}, runs_root)
    pipeline = pipeline_settings(_read_yaml(base / PIPELINE_FILE), strategy)
    folder.mkdir(parents=True)
    _dump(mixes(settings, name), mixes_path)
    for file in COPIED_FILES:
        shutil.copyfile(base / file, folder / file)
    _dump(local, folder / LOCAL_FILE)
    _dump(pipeline, folder / PIPELINE_FILE)
    _dump({"mixes_file": mixes_path.resolve().as_posix()}, folder / DEFAULTS_FILE)
    runtime = load_runtime()
    record = {"strategy": name, **{key: strategy[key] for key in STRATEGY_KEYS},
              "adoption_source": settings["adoption"]["source"], "strategies_source": settings["strategies"]["source"],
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
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    config.use_setup(args.setup)
    settings = load_sample_settings()
    written = write_strategy(settings, args.strategy, args.base_settings, args.runs_root, args.out)
    for text in sentences(settings, args.strategy).values():
        print(text)
    for path in written.values():
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
