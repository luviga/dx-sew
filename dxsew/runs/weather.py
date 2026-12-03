"""Event releases: building files with the heating and cooling of one named weather event.

An event release is a copy of a base release whose heating and cooling are
recomputed for the days of one named event by the package
luviga/eulp-weather-events (https://github.com/luviga/eulp-weather-events) at
the commit of ``config/weather_pin.yaml``. dx-sew never imports the package: it
writes a job file and runs ``weather_job.py`` with the interpreter that has the
package installed (``weather_python`` of ``config/local.yaml``).

Run from the repository::

    uv run python -m dxsew.runs.weather --settings <coupling settings folder> --case <one case of it> \\
        --event <event name> --runs-root <folder> --stamp <stamp> [--setup <id>]

``--runs-root`` is the folder of the event cases' coupling runs. Before it
writes anything the command stops when that folder, made absolute, is the base
settings folder's ``runs_root`` or has more characters than it.

The command:

1. checks the package pin (``weather_repo`` against ``config/weather_pin.yaml``)
   and the coupling pin;
2. runs the coupling's dry run of the case and reads the state, the download
   date, the parquet root and ``eulp_metadata_root`` it prints. A value the dry
   run does not print is read from the settings folder's ``topology_registry.yaml``
   and ``local.yaml`` and the coupling clone's ``configs/donor_registry.yaml``;
3. reads the base release of each sector from ``eulp_release`` of the coupling's
   ``pipeline_config.yaml`` with the settings folder's file merged over it, and
   derives the names of the base and event releases, their metadata folders and
   their download folders from the setup block ``weather_injection``;
4. stops when an event metadata folder, an event download folder or the event
   settings folder exists and is not empty;
5. copies each base metadata folder to its event name;
6. writes the job file and runs ``weather_job.py``: one call of the package's
   ``inject_folder`` per sector and upgrade, over every building file of that
   upgrade in the base download folder;
7. checks that each event download folder holds exactly the file names of its
   base folder;
8. writes the event settings folder ``<settings folder>_<event>``, a copy of the
   base one whose ``pipeline_config.yaml`` names the two event releases and
   whose ``local.yaml`` has ``runs_root`` the folder of ``--runs-root``, made
   absolute;
9. writes ``<data_root>/<output_folder>/weather_<event>_<stamp>.csv`` (one row
   per sector and upgrade) and ``weather_<event>_<stamp>.json`` (both pins, the
   package settings, the release and folder names, the inputs used and the
   texts of the setup block), and checks both pins again.

Method note: docs/weather.md.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

from dxsew import config
from dxsew.config import Paths, find_configs, load_local, load_runtime, load_sample_settings, read_yaml
from dxsew.frame.sample import write_csv
from dxsew.runs import cases as cases_module
from dxsew.runs import coupling as coupling_module
from dxsew.runs import settings as settings_module

PIN_FILE = "weather_pin.yaml"
BLOCK = "weather_injection"
BLOCK_KEYS = ("settings", "release_name", "current_releases", "release_year", "metadata_folder", "download_folder",
              "suffix", "res_upgrade_meta_file", "county_weather_file")
JOB_SCRIPT = "weather_job.py"
LOCAL_KEYS = ("weather_repo", "weather_python", "weather_noaa_dirs", "weather_county_weather_dir",
              "weather_res_meta", "weather_com_meta", "weather_res_upgrade_meta_dir")
# Sector names of the coupling and, for each, the sector name of the package and
# the local key of its baseline metadata file.
SECTORS = {"residential": "res", "commercial": "com"}
META_KEYS = {"residential": "weather_res_meta", "commercial": "weather_com_meta"}
HOMES = "residential"
LOCAL_FILE, PIPELINE_FILE, TOPOLOGY_FILE = "local.yaml", "pipeline_config.yaml", "topology_registry.yaml"
DONOR_FILE = "donor_registry.yaml"
CLONE_CONFIGS = "configs"
RELEASE_KEY = "eulp_release"
RUNS_ROOT_KEY = "runs_root"
# Values of the case that the coupling's dry run prints.
RUN_VALUES = {"state": "PIPELINE_STATE", "date": "PIPELINE_EULP_DOWNLOAD_DATE",
              "download_root": "PIPELINE_PARQUET_ROOT", "metadata_root": "PIPELINE_EULP_METADATA_ROOT"}
EVENT_NAME = re.compile(r"[a-z][a-z0-9_]*")
NO_EVENT = "none"
BUILDING_FILE = re.compile(r"(?P<building>\d+)-(?P<upgrade>\d+)\.parquet")
ROW_KEYS = ("sector", "upgrade")


class WeatherError(RuntimeError):
    """An injection that cannot start or whose result is not the expected one."""


def block_of(settings: dict) -> dict:
    """The setup block ``weather_injection``, checked for its keys."""
    block = settings.get(BLOCK) or {}
    missing = [key for key in BLOCK_KEYS if key not in block]
    if missing:
        raise KeyError(f"the setup lacks {BLOCK} keys: {', '.join(missing)}")
    return block


def weather_local(local: dict) -> dict:
    """``config/local.yaml`` checked for the keys of the adapter."""
    missing = [key for key in LOCAL_KEYS if not local.get(key)]
    if missing:
        raise KeyError(f"config/local.yaml lacks the keys: {', '.join(missing)}.")
    return local


def check_weather_pin(repo: Path, pin: dict | None = None) -> str:
    """Stop unless the package clone is at the commit of ``config/weather_pin.yaml`` with no local change."""
    pin = pin or coupling_module.read_pin(find_configs() / PIN_FILE)
    try:
        return coupling_module.check_pin(Path(repo), pin)
    except coupling_module.PinError as error:
        raise coupling_module.PinError(f"Weather package clone (weather_repo), checked like the coupling clone. {error}") from None


def event_release(block: dict, release: str, event: str) -> str:
    """Name of the event release of a base release."""
    return block["release_name"].format(release=release, event=event)


def release_suffix(block: dict, dataset: str, year: int, release: str) -> str:
    """The empty string for the coupling's current release of the sector, else the ending of its folder names."""
    current_year, current_release = block["current_releases"][dataset]
    if (int(year), str(release)) == (int(current_year), str(current_release)):
        return ""
    return block["suffix"].format(year=int(year), release=release)


def folder_names(block: dict, dataset: str, state: str, date: str, year: int, release: str) -> dict:
    """Release, year, metadata folder and download folder of one release of one sector."""
    suffix = release_suffix(block, dataset, year, release)
    return {"release": str(release), "year": int(year),
            "metadata": block["metadata_folder"][dataset].format(state=state, suffix=suffix),
            "download": block["download_folder"][dataset].format(date=date, state=state, suffix=suffix)}


def base_releases(block: dict, clone_pipeline: dict, override: dict) -> dict[str, tuple[int, str]]:
    """Year and name of the base release of each sector: the clone's ``eulp_release`` with the settings folder's over it."""
    merged = {**(clone_pipeline.get(RELEASE_KEY) or {}), **(override.get(RELEASE_KEY) or {})}
    found = {}
    for dataset in SECTORS:
        if not merged.get(dataset):
            raise WeatherError(f"{RELEASE_KEY}.{dataset} is not set in the coupling's {PIPELINE_FILE}")
        found[dataset] = (int(merged.get(f"{dataset}_year", block["release_year"])), str(merged[dataset]))
    return found


def release_plan(block: dict, releases: dict[str, tuple[int, str]], state: str, date: str, event: str) -> dict:
    """``{sector: {"base": names, "event": names}}`` with the names of ``folder_names``."""
    plan = {}
    for dataset, (year, release) in releases.items():
        plan[dataset] = {"base": folder_names(block, dataset, state, date, year, release),
                         "event": folder_names(block, dataset, state, date, year,
                                               event_release(block, release, event))}
    return plan


def run_values(printed: dict, case: dict, settings_folder: Path, repo: Path) -> dict:
    """State, download date, parquet root and metadata root of the case.

    ``printed`` holds the values of the coupling's dry run. A value it lacks is
    read from the files the coupling resolves it from: the donor of the case in
    ``configs/donor_registry.yaml`` of the clone (with the settings folder's
    file over it), and ``local.yaml`` and ``topology_registry.yaml`` of the
    settings folder.
    """
    values = {name: printed.get(key) for name, key in RUN_VALUES.items()}
    if all(values.values()):
        return values
    settings_folder, repo = Path(settings_folder), Path(repo)
    local = read_yaml(settings_folder / LOCAL_FILE)
    donors = dict(read_yaml(repo / CLONE_CONFIGS / DONOR_FILE).get("donors") or {})
    if (settings_folder / DONOR_FILE).is_file():
        for name, entry in (read_yaml(settings_folder / DONOR_FILE).get("donors") or {}).items():
            donors[name] = {**donors.get(name, {}), **entry}
    donor = donors.get(case.get("donor_id")) or {}
    topologies = read_yaml(settings_folder / TOPOLOGY_FILE).get("topologies") if (
        settings_folder / TOPOLOGY_FILE).is_file() else {}
    topology = (topologies or {}).get(case.get("topology_id")) or {}
    from_files = {"state": donor.get("donor_state"), "date": donor.get("eulp_download_date")}
    if local.get("smart_ds_base") and topology.get("parquet_relpath"):
        from_files["download_root"] = (Path(local["smart_ds_base"]) / topology["parquet_relpath"]).as_posix()
    if local.get("eulp_metadata_root"):
        from_files["metadata_root"] = Path(local["eulp_metadata_root"]).as_posix()
    values = {name: values[name] or from_files.get(name) for name in RUN_VALUES}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise WeatherError(f"the case does not resolve: {', '.join(missing)}")
    return {name: str(value) for name, value in values.items()}


def building_files(folder: Path) -> dict[int, list[str]]:
    """File names of a download folder by upgrade; a missing folder holds none.

    A file whose name is not ``<building>-<upgrade>.parquet`` stops the run,
    because the injection would leave it out of the event folder.
    """
    found: dict[int, list[str]] = {}
    folder = Path(folder)
    if not folder.is_dir():
        return found
    for path in sorted(folder.iterdir()):
        match = BUILDING_FILE.fullmatch(path.name)
        if not path.is_file() or not match:
            raise WeatherError(f"{path} is not a building file named <building>-<upgrade>.parquet")
        found.setdefault(int(match["upgrade"]), []).append(path.name)
    return found


def taken(targets: list[Path]) -> list[Path]:
    """The targets that exist and are not empty folders."""
    return [path for path in map(Path, targets) if path.exists() and (not path.is_dir() or any(path.iterdir()))]


def stop_if_taken(targets: list[Path]) -> None:
    found = taken(targets)
    if found:
        raise WeatherError("these folders of the event release exist and are not empty; an injection never "
                           "writes over one:\n  " + "\n  ".join(path.as_posix() for path in found))


def job_calls(block: dict, plan: dict, local: dict, state: str, download_root: Path) -> list[dict]:
    """One call per sector and upgrade present in the base download folder."""
    calls = []
    for dataset, sector in SECTORS.items():
        base_dir = Path(download_root) / plan[dataset]["base"]["download"]
        event_dir = Path(download_root) / plan[dataset]["event"]["download"]
        for upgrade, names in sorted(building_files(base_dir).items()):
            upgrade_meta = None
            if dataset == HOMES and upgrade:
                name = block["res_upgrade_meta_file"].format(state=state, upgrade=upgrade)
                upgrade_meta = (Path(local["weather_res_upgrade_meta_dir"]) / name).as_posix()
            calls.append({"dataset": dataset, "sector": sector, "upgrade": upgrade, "files": len(names),
                          "in_dir": base_dir.as_posix(), "out_dir": event_dir.as_posix(),
                          "base_meta": Path(local[META_KEYS[dataset]]).as_posix(), "upgrade_meta": upgrade_meta})
    return calls


def county_weather_files(block: dict, folder: Path, year: int) -> int:
    """Number of county weather files of the base year in the folder, by the name of the setup block."""
    return len(list(Path(folder).glob(block["county_weather_file"].format(county="*", year=int(year)))))


def job_file(block: dict, event: str, year: int, local: dict, calls: list[dict], rows_file: Path) -> dict:
    """Content of the job file read by ``weather_job.py``."""
    return {"settings": {"event": event, **copy.deepcopy(block["settings"])},
            "base_year": int(year),
            "county_weather_file": block["county_weather_file"],
            "noaa_dirs": [Path(folder).as_posix() for folder in local["weather_noaa_dirs"]],
            "county_weather_dir": Path(local["weather_county_weather_dir"]).as_posix(),
            "rows_file": Path(rows_file).as_posix(),
            "calls": calls}


def job_command(python: Path, job: Path) -> list[str]:
    """Isolated mode, no byte-code files, unbuffered output: the package clone stays as it is."""
    return [str(python), "-I", "-B", "-u", str(Path(__file__).with_name(JOB_SCRIPT)), str(Path(job).resolve())]


def run_job(python: Path, job: Path, log: Path) -> int:
    """Run ``weather_job.py`` on the job file; every output line goes to the console and the log."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
    with Path(log).open("w", encoding="utf-8") as handle:
        process = subprocess.Popen(job_command(python, job), cwd=Path(job).resolve().parent, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                   bufsize=1, env=env)
        for line in process.stdout:
            coupling_module.echo(line)
            handle.write(line)
            handle.flush()
        return process.wait()


def check_event_folders(plan: dict, download_root: Path) -> dict[str, int]:
    """Stop unless each event download folder holds exactly the file names of its base folder; files per sector."""
    counts = {}
    for dataset in SECTORS:
        base = Path(download_root) / plan[dataset]["base"]["download"]
        event = Path(download_root) / plan[dataset]["event"]["download"]
        want = {path.name for path in base.iterdir()} if base.is_dir() else set()
        have = {path.name for path in event.iterdir()} if event.is_dir() else set()
        if want != have:
            raise WeatherError(f"{event} does not hold the file names of {base}: {len(want - have)} missing, "
                               f"{len(have - want)} unexpected")
        counts[dataset] = len(want)
    return counts


def event_runs_root(base: Path, runs_root: Path) -> str:
    """``runs_root`` of the event cases: the folder given, made absolute.

    It stops when that folder is the base folder's ``runs_root`` or has more
    characters than it. Every workspace path of the coupling starts with the
    runs root, and its phase 7c writes files whose full paths come close to the
    Windows path limit, so an event workspace must not be deeper than the base
    one.
    """
    local = read_yaml(Path(base) / LOCAL_FILE)
    if not local.get(RUNS_ROOT_KEY):
        raise WeatherError(f"{Path(base) / LOCAL_FILE} has no {RUNS_ROOT_KEY}")
    base_root = Path(str(local[RUNS_ROOT_KEY])).as_posix()
    event_root = Path(os.path.abspath(runs_root)).as_posix()
    same = os.path.normcase(os.path.abspath(base_root)) == os.path.normcase(os.path.abspath(event_root))
    if same or len(event_root) > len(base_root):
        raise WeatherError(f"the event runs root {event_root} has {len(event_root)} characters and the base "
                           f"{RUNS_ROOT_KEY} {base_root} has {len(base_root)}; give --runs-root another folder "
                           f"with no more characters than the base one")
    return event_root


def write_event_settings(base: Path, target: Path, plan: dict, runs_root: Path) -> list[Path]:
    """The event settings folder: the base files, the two event releases and ``runs_root`` the folder given."""
    base, target = Path(base), Path(target)
    event_root = event_runs_root(base, runs_root)
    stop_if_taken([target])
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for entry in sorted(base.iterdir()):
        if entry.is_file() and entry.name not in (LOCAL_FILE, PIPELINE_FILE):
            shutil.copyfile(entry, target / entry.name)
            written.append(target / entry.name)
    local = read_yaml(base / LOCAL_FILE)
    local[RUNS_ROOT_KEY] = event_root
    pipeline = read_yaml(base / PIPELINE_FILE) if (base / PIPELINE_FILE).is_file() else {}
    pipeline[RELEASE_KEY] = {**(pipeline.get(RELEASE_KEY) or {}),
                             **{dataset: plan[dataset]["event"]["release"] for dataset in SECTORS}}
    settings_module._dump(local, target / LOCAL_FILE)
    settings_module._dump(pipeline, target / PIPELINE_FILE)
    return [*written, target / LOCAL_FILE, target / PIPELINE_FILE]


def texts_of(block: dict) -> dict:
    """The qualifying sentences of the setup block, by the key each one qualifies."""
    suffix = load_runtime()["names"]["note_suffix"]
    return {key[: -len(suffix)]: value for key, value in block.items() if key.endswith(suffix)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--settings", type=Path, required=True, help="coupling settings folder of the base cases")
    parser.add_argument("--case", type=Path, required=True, help="one case file of that folder")
    parser.add_argument("--event", required=True, help="name of one event of the package (its README lists them)")
    parser.add_argument("--runs-root", type=Path, required=True,
                        help="folder of the event cases' coupling runs, written as runs_root of the event settings "
                             "folder; another folder than the base runs_root, with no more characters")
    parser.add_argument("--stamp", required=True, help="stamp of this job, in every output name")
    config.add_setup_argument(parser)
    args = parser.parse_args(argv)
    setup_id = config.use_setup(args.setup)
    if not EVENT_NAME.fullmatch(args.event) or args.event == NO_EVENT:
        parser.error("--event must be an event name of the package in lower case letters, digits and underscores")
    # Before anything is written: the runs root of the event cases.
    event_root = event_runs_root(args.settings, args.runs_root)

    settings = load_sample_settings()
    block = block_of(settings)
    local = weather_local(load_local())
    paths = Paths(local, settings)
    clone = coupling_module.read_local()
    repo, python = Path(clone["coupling_repo"]), Path(clone["coupling_python"])
    weather_repo, weather_python = Path(local["weather_repo"]), Path(local["weather_python"])
    weather_pin = coupling_module.read_pin(find_configs() / PIN_FILE)
    coupling_pin = coupling_module.read_pin()
    print(f"weather pin ok: {check_weather_pin(weather_repo, weather_pin)}")
    print(f"coupling pin ok: {coupling_module.check_pin(repo, coupling_pin)}")

    # The case as the coupling resolves it.
    paths.output.mkdir(parents=True, exist_ok=True)
    name = f"{args.event}_{args.stamp}"
    code, printed = cases_module.dry_run(args.case, args.settings, repo, python,
                                         paths.output / f"dry_run_weather_{name}.txt")
    print(f"coupling pin ok: {coupling_module.check_pin(repo, coupling_pin)}")
    if code != 0:
        raise WeatherError(f"the coupling's dry run of {args.case} exits {code}")
    values = run_values(printed, read_yaml(args.case), args.settings, repo)
    state, date = values["state"], values["date"]
    download_root, metadata_root = Path(values["download_root"]), Path(values["metadata_root"])
    override = read_yaml(args.settings / PIPELINE_FILE) if (args.settings / PIPELINE_FILE).is_file() else {}
    releases = base_releases(block, read_yaml(repo / PIPELINE_FILE), override)
    plan = release_plan(block, releases, state, date, args.event)
    for dataset in SECTORS:
        print(f"{dataset}: {plan[dataset]['base']['release']} -> {plan[dataset]['event']['release']}")

    # Nothing of the event release may exist yet.
    event_settings = args.settings.resolve().with_name(f"{args.settings.resolve().name}_{args.event}")
    stop_if_taken([metadata_root / plan[dataset]["event"]["metadata"] for dataset in SECTORS]
                  + [download_root / plan[dataset]["event"]["download"] for dataset in SECTORS] + [event_settings])
    for dataset in SECTORS:
        source = metadata_root / plan[dataset]["base"]["metadata"]
        if not source.is_dir():
            raise WeatherError(f"base metadata folder missing: {source}")
    calls = job_calls(block, plan, local, state, download_root)
    if not calls:
        raise WeatherError(f"no building file in the base download folders under {download_root}")
    missing = [call["upgrade_meta"] for call in calls if call["upgrade_meta"] and not Path(call["upgrade_meta"]).is_file()]
    if missing:
        raise WeatherError("metadata files of the homes' upgrades are missing: " + ", ".join(missing))
    if any(call["dataset"] != HOMES for call in calls) and not county_weather_files(
            block, local["weather_county_weather_dir"], settings["year"]):
        raise WeatherError(f"no county weather file of {settings['year']} in {local['weather_county_weather_dir']}")

    # Metadata folders of the event release.
    for dataset in SECTORS:
        shutil.copytree(metadata_root / plan[dataset]["base"]["metadata"],
                        metadata_root / plan[dataset]["event"]["metadata"], dirs_exist_ok=True)

    # The injection, in the environment of the package.
    job_path = paths.output / f"weather_job_{name}.json"
    rows_path = paths.output / f"weather_job_{name}.csv"
    job_path.write_text(json.dumps(job_file(block, args.event, settings["year"], local, calls, rows_path),
                                   indent=load_runtime()["json_indent"]) + "\n", encoding="utf-8")
    code = run_job(weather_python, job_path, paths.output / f"weather_job_{name}.log")
    if code != 0:
        raise WeatherError(f"the injection exits {code}; delete the event metadata and download folders "
                           f"before running it again (log: weather_job_{name}.log)")
    rows = pd.read_csv(rows_path)
    done = {(row.sector, int(row.upgrade)): int(row.files) for row in rows.itertuples(index=False)}
    asked = {(call["sector"], call["upgrade"]): call["files"] for call in calls}
    if done != asked:
        raise WeatherError(f"the injection reports other calls or file counts than asked: {done} against {asked}")
    counts = check_event_folders(plan, download_root)

    # Settings folder of the event cases and the two output files.
    written = write_event_settings(args.settings, event_settings, plan, event_root)
    write_csv(rows.sort_values(list(ROW_KEYS), kind="mergesort"), paths.output / f"weather_{name}.csv")
    names = load_runtime()["names"]
    summary = {
        "stamp": args.stamp, "event": args.event, "setup": setup_id,
        "pins": {"weather": weather_pin, "coupling": coupling_pin},
        "package_settings": {"event": args.event, **block["settings"]},
        "state": state, "download_date": date,
        "download_root": download_root.as_posix(), "metadata_root": metadata_root.as_posix(),
        "releases": plan, "building_files": counts,
        "inputs": {key: local[key] for key in LOCAL_KEYS},
        "case": args.case.resolve().as_posix(),
        "base_settings_folder": args.settings.resolve().as_posix(),
        "event_settings_folder": event_settings.as_posix(),
        "event_runs_root": read_yaml(event_settings / LOCAL_FILE)[RUNS_ROOT_KEY],
        names["texts_key"]: texts_of(block),
    }
    (paths.output / f"weather_{name}.json").write_text(
        json.dumps(summary, indent=load_runtime()["json_indent"]) + "\n", encoding="utf-8")
    print(f"weather pin ok: {check_weather_pin(weather_repo, weather_pin)}")
    print(f"coupling pin ok: {coupling_module.check_pin(repo, coupling_pin)}")
    print(rows.to_string(index=False))
    for path in [*written, paths.output / f"weather_{name}.csv", paths.output / f"weather_{name}.json"]:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
