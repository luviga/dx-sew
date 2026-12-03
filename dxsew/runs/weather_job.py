"""One injection job of ``dxsew.runs.weather``, run by the interpreter of the weather package.

    <weather_python> -I -B weather_job.py <job file>

This script uses the standard library, pandas and the package
luviga/eulp-weather-events (https://github.com/luviga/eulp-weather-events) only;
it imports nothing of dx-sew. Every name and value comes from the job file
(JSON) that ``dxsew.runs.weather`` writes:

- ``settings``: the package settings with the event;
- ``base_year``: the year of the base building files;
- ``noaa_dirs``, ``county_weather_dir``: the weather inputs of the package;
- ``rows_file``: the CSV this script writes, one row per call;
- ``calls``: one entry per sector and upgrade with ``sector``, ``upgrade``,
  ``in_dir`` (base download folder), ``out_dir`` (event download folder),
  ``base_meta`` (baseline metadata file) and ``upgrade_meta`` (metadata file
  of the upgrade, homes on an upgrade other than the baseline, else null).

Each call is one ``inject_folder`` of the package over every building file
``<building>-<upgrade>.parquet`` of that upgrade in ``in_dir``, so the package
trains its pooled forests on all of them at once. The row of a call holds the
files written, the buildings, the building-hours kept at base-year values, the
station-hours missing, interpolated and taken from a neighbour station, the
buildings on a stand-in station with those stations, and the seconds taken.
"""

from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path

BUILDING_FILE = re.compile(r"(?P<building>\d+)-(?P<upgrade>\d+)\.parquet")
ID_COLUMN = "bldg_id"
GAP_COLUMNS = ("building_hours", "building_hours_kept_base_year", "station_hours_missing_raw",
               "station_hours_interpolated", "station_hours_from_neighbour", "buildings_on_stand_in_station")
ROW_COLUMNS = ("sector", "upgrade", "files", "buildings", *GAP_COLUMNS, "stand_in_stations", "seconds")


def building_ids(folder: str, upgrade: int) -> list[int]:
    """Building ids of the files ``<building>-<upgrade>.parquet`` of one upgrade in a folder, sorted."""
    found = []
    for path in Path(folder).iterdir():
        match = BUILDING_FILE.fullmatch(path.name)
        if match and int(match["upgrade"]) == int(upgrade):
            found.append(int(match["building"]))
    return sorted(found)


def by_building(frame):
    """The metadata table indexed by building id."""
    if frame.index.name != ID_COLUMN and ID_COLUMN in frame.columns:
        frame = frame.set_index(ID_COLUMN)
    return frame


def write_rows(rows: list[dict], path: str) -> None:
    with Path(path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ROW_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    import pandas as pd
    from eulp_weather_events import from_dict, inject_folder

    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: weather_job.py <job file>")
        return 1
    job = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    settings = from_dict(dict(job["settings"]))
    if not settings.active:
        print("the settings name no event: nothing to inject")
        return 1
    print(f"event {settings.event}: {settings.window.start} to {settings.window.end}, {len(job['calls'])} calls")
    metadata, rows = {}, []
    for call in job["calls"]:
        started = time.monotonic()
        sector, upgrade = call["sector"], int(call["upgrade"])
        ids = building_ids(call["in_dir"], upgrade)
        if call["base_meta"] not in metadata:
            metadata[call["base_meta"]] = by_building(
                pd.read_csv(call["base_meta"], keep_default_na=False, low_memory=False))
        base = metadata[call["base_meta"]]
        unknown = [building for building in ids if building not in base.index]
        if unknown:
            print(f"[FAIL] {sector} upgrade {upgrade}: {len(unknown)} buildings of {call['in_dir']} are not in "
                  f"{call['base_meta']}, for example {unknown[0]}")
            return 1
        upgrade_meta = None
        if call.get("upgrade_meta"):
            upgrade_meta = {upgrade: by_building(pd.read_parquet(call["upgrade_meta"]))}
        report = inject_folder(call["in_dir"], call["out_dir"], sector, settings, base.loc[ids], job["noaa_dirs"],
                               upgrade_of=upgrade, upgrade_meta=upgrade_meta,
                               county_weather_dir=job["county_weather_dir"], base_year=int(job["base_year"]))
        stations = report.stations
        stand_ins = sorted(set(stations.loc[stations["stand_in"].astype(bool), "station"].astype(str)))
        row = {"sector": sector, "upgrade": upgrade, "files": report.files, "buildings": len(ids),
               **{name: report.gap_counts[name] for name in GAP_COLUMNS},
               "stand_in_stations": " ".join(stand_ins), "seconds": round(time.monotonic() - started)}
        rows.append(row)
        write_rows(rows, job["rows_file"])
        print(f"{sector} upgrade {upgrade}: {report.files} files, "
              f"{row['building_hours_kept_base_year']} building-hours kept at base-year values, "
              f"{row['seconds']} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
