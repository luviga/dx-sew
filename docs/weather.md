# Event releases: building files of a named weather event

The runs use building files of the weather year 2018. To run the same cases under the weather of a named event, such as the cold of February 2021, dx-sew builds an event release: a copy of the building files whose heating and cooling are recomputed for the days of the event. The recomputing is done by the package eulp-weather-events (https://github.com/luviga/eulp-weather-events). dx-sew calls it through a small adapter at one pinned commit. The code is in `dxsew/runs/weather.py` and `dxsew/runs/weather_job.py`, and its tests are in `tests/regression/test_weather.py`.

## Words

- Base release: the building files the runs use today. Homes: ResStock 2024 release 2 on AMY2018 weather, `resstock_amy2018_release_2`. Businesses: ComStock 2024 release 1, `comstock_amy2018_release_1`, the coupling's current commercial release.
- Event release: a copy of a base release whose heating and cooling are recomputed by the package for the days of one named event. Its name is the base release name, an underscore and the event name, for example `resstock_amy2018_release_2_february_2021`.
- Injection: one call of the package's `inject_folder` on all building files of one sector and one upgrade.
- Base run and event run: the same case through the coupling, with the base release and with the event release.
- Download folder: the folder where the coupling's phase 5a puts building files, `<parquet root>/<folder name>`.

## The pin

`config/weather_pin.yaml` is tracked and holds `repository` and `commit`, the one commit of the package that dx-sew runs. The package clone is named by `weather_repo` in `config/local.yaml`, and the interpreter that has the package installed from that clone by `weather_python`. The package has its own environment, separate from dx-sew's and from the coupling's. dx-sew never imports the package.

The adapter checks the pin before and after every injection with the same check as the coupling pin ([coupling.md](coupling.md)): it stops when the clone is at another commit or has a modified, added, deleted or untracked file. The pin moves only by a recorded decision, in its own commit.

## How the coupling finds a release

The coupling names the release of each sector in `eulp_release` of its `pipeline_config.yaml`. For its current releases the metadata folder and the download folder carry no release in their names. For any other release both names end in `_<year>_<release>`:

- phase 1 reads `Metadata_<state>_Residential<suffix>` and `Metadata_<state>_Commercial<suffix>` under `eulp_metadata_root` and stops when a folder of a release other than the current one is missing;
- phase 5a lists the release on OEDI, downloads the files it finds that are not yet in the download folder, `parquet_residential_short_<date>_<state><suffix>` or `parquet_commercial_<date>_comm_<state><suffix>` under the parquet root, and phases 5b and 5d read the same folders.

An event release is not on OEDI, so phase 5a finds nothing to download and the later phases read the files the adapter wrote. A case therefore runs on an event release when the metadata folders and the download folders of the event release exist before phase 1 and its settings folder names the event releases. The adapter prepares exactly that. The setup block `weather_injection` holds the name rules with the permalink of the coupling line each one follows ([configuration.md](configuration.md)).

## The command

```
uv run python -m dxsew.runs.weather --settings <coupling settings folder> --case <one case of it> --event <event name> --runs-root <folder> --stamp <stamp> [--setup <id>]
```

`--settings` is the settings folder of the base cases, written by `dxsew.runs.cases` ([runs.md](runs.md)). `--case` is any one case of it; it tells the adapter the state, the download date and the folders of the batch. `--event` is the name of one event of the package at the pin, for example `february_2021`. `--runs-root` is the folder of the coupling runs of the event cases. Before it writes anything the command stops when that folder, made absolute, is the base settings folder's `runs_root` or has more characters than it, and the message gives both lengths.

The command:

1. checks the package pin and the coupling pin;
2. runs the coupling's dry run of the case and reads the state, the download date, the parquet root and `eulp_metadata_root` it prints. A value the dry run does not print is read from the settings folder's `topology_registry.yaml` and `local.yaml` and the coupling clone's `configs/donor_registry.yaml`;
3. reads the base release of each sector from `eulp_release` of the coupling's `pipeline_config.yaml` with the settings folder's file merged over it, and derives the names of the event releases and of all metadata and download folders;
4. stops when an event metadata folder, an event download folder or the event settings folder exists and is not empty. An injection never writes over an event release;
5. copies each base metadata folder to its event name;
6. writes a job file and runs `weather_job.py` with `weather_python`, in isolated mode and with no byte-code files, so nothing is written into the package clone. The job makes one call of `inject_folder` per sector and upgrade present in the base download folder, over every building file of that upgrade, and writes the files under the same names into the event download folder;
7. checks that each event download folder holds exactly the file names of its base folder;
8. writes the event settings folder `<settings folder>_<event>`: a copy of the base one whose `pipeline_config.yaml` names the two event releases and whose `local.yaml` has `runs_root` the folder of `--runs-root`, made absolute. Nothing else differs;
9. writes the two output files below and checks both pins again.

On the event hours the package changes the heating and cooling part columns of a file, every total that holds them, and their `_intensity` twins. The event days are placed on the same month and day of the base year (`placement: same_dates`), so a file keeps its 2018 calendar and the coupling reads it as before.

## Order of a batch

1. Base cases. Prepare the cases with `dxsew.runs.cases` and run every case and season through phase `5a`, the serial part of `dxsew.runs.batch` ([trial.md](trial.md)). After phase 5a of the last case the base download folders hold every building file of the batch. The later phases of the base cases read the base folders only and can run before or after the injection.
2. One injection per event, with the command above.
3. Event cases. Run the same case files with `--settings <settings folder>_<event>`, from phase `pre`. Their workspaces go under the folder given with `--runs-root`. Phase 5a of an event case downloads nothing.

A case added to the batch later brings new building files into the base download folders. The event release then has to be built again: delete its metadata folders, its download folders and its settings folder, and run the injection again.

## Outputs

In `<data_root>/<output_folder>/`:

- `weather_<event>_<stamp>.csv`: one row per sector and upgrade with the files written, the buildings, the building-hours of the event, the building-hours kept at base-year values because no station temperature was found, the station-hours missing in the NOAA files, the station-hours filled by interpolation and from a neighbour station, the buildings on a stand-in station with those stations, and the seconds taken;
- `weather_<event>_<stamp>.json`: both pins, the package settings, the state and download date, the names of the base and event releases and of their folders, the number of building files per sector, the inputs used, the two settings folders and the ASSUMPTION sentences of the setup block;
- `weather_job_<event>_<stamp>.json`, `.csv` and `.log`: the job file, the rows the job wrote and its output;
- `dry_run_weather_<event>_<stamp>.txt`: the output of the coupling's dry run.

Under `eulp_metadata_root`: the event metadata folders. Under the parquet root: the event download folders. Beside the base settings folder: `<settings folder>_<event>/`.

## Settings

The setup block `weather_injection` ([configuration.md](configuration.md)) holds the package settings without the event, the name rules and two ASSUMPTION sentences:

- `pool_assumption`: ASSUMPTION: the package's forests are trained, for each sector and upgrade, on every building file in the run's download folder at once, because the package trains them on all buildings passed in one call and a call with few buildings trains weaker forests (eulp-weather-events README, section Pooled pieces, https://github.com/luviga/eulp-weather-events/blob/c22ff06d3133ae911d2c634890577945c3386b57/README.md#L61-L62). Every case of a batch therefore finishes phase 5a before the injection, and a case added later needs the injection to be run again.
- `upgrades_assumption`: ASSUMPTION: every upgrade the coupling downloads is injected, homes 0, 1, 2 and 4 and businesses 0, 1, 2, 3, 8, 9, 19 and 20, so that no building file of an event release keeps base-year weather on the event days. The package's hold-out test covers homes on upgrades 0, 1, 2 and 4 and businesses on upgrades 0, 1 and 2 (eulp-weather-events, validation/holdout_run.py, https://github.com/luviga/eulp-weather-events/blob/c22ff06d3133ae911d2c634890577945c3386b57/validation/holdout_run.py#L1-L8); businesses on upgrades 3, 8, 9, 19 and 20 use the same rules untested.

The machine paths are in `config/local.yaml`: `weather_repo`, `weather_python`, `weather_noaa_dirs` (folders of NOAA Global Hourly files, `<year>/<station>.csv`), `weather_county_weather_dir` (NREL county weather files of the businesses), `weather_res_meta` and `weather_com_meta` (the baseline metadata files of the base metadata folders) and `weather_res_upgrade_meta_dir` (the homes' metadata files of the upgrades other than 0).

## Known limits

- From version 0.3.0 the package moves the totals that hold the replaced parts by the same change (package README, https://github.com/luviga/eulp-weather-events/blob/c22ff06d3133ae911d2c634890577945c3386b57/README.md#L49-L59), and the coupling reads the electricity total, `out.electricity.total.energy_consumption`, so the event reaches its results.
- Every path of an event workspace starts with the event runs root, so the command stops when `--runs-root` has more characters than the base `runs_root`. On Windows a program that does not use long paths cannot write a file whose full path has 260 characters or more (https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation). Phase 7c of the coupling writes OpenDSS monitor files with long names several folders below the workspace and stops when one is missing, so it fails when the workspaces are near that limit. Keep both runs roots short, and give the event one no more characters than the base one.
- The package reads every building file of one call into memory before it writes any, so the memory of an injection grows with the number of buildings in the download folder.
- Homes are supported on upgrades 0, 1, 2 and 4 only. A home file of another upgrade stops the injection.
- A sector with one building, or very few, trains its forests on those buildings alone (`pool_assumption`).
- Phase 5a of an event case downloads nothing. The event cases must be the cases whose phase 5a filled the base download folders, with the same selection of buildings.
- An injection that fails leaves the event metadata folders, and the event download folders written so far, in place. Delete them before the next injection.
- The coupling chooses the day it simulates by its own peak-day rule. Nothing forces that day into the event window.
- Phase 5d of the coupling picks the upgrade of each business from its yearly demand, again from the total column. Once that column follows the event, the yearly demand changes a little and a pick can differ between a base run and an event run, in both seasons.

## Sources

- eulp-weather-events at the pin, README (settings, events, pooled pieces, known limits): https://github.com/luviga/eulp-weather-events/blob/c22ff06d3133ae911d2c634890577945c3386b57/README.md
- `inject_folder` of the package: https://github.com/luviga/eulp-weather-events/blob/c22ff06d3133ae911d2c634890577945c3386b57/src/eulp_weather_events/inject.py#L285-L330
- Hold-out test of the package: https://github.com/luviga/eulp-weather-events/blob/c22ff06d3133ae911d2c634890577945c3386b57/validation/holdout_run.py#L1-L8
- The coupling's current releases and the names of its metadata and download folders: https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/pipeline_utils.py#L931-L957
- Phase 1, metadata folders: https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/1_data_provenance/src/eulp_metadata/build.py#L132-L157
- Phase 5a, downloads and upgrades: https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/5a_eulp_downloads/download_parquets_residential_impl.py#L164-L227 and https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/5a_eulp_downloads/download_parquets_commercial_impl.py#L41
- Phase 5d, the pick of each business's upgrade: https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/5d_scenario_controls/combine_scenarios.py#L200-L240
- The column the coupling reads from a building file: phase 5b https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/5b_profile_generation/find_max_day_curve_impl.py#L294, phase 5c https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/5c_csv_conversion/parquet_to_csv.py#L207, phase 5d https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/5d_scenario_controls/combine_scenarios.py#L141
- The columns the package leaves as they are: https://github.com/luviga/eulp-weather-events/blob/c22ff06d3133ae911d2c634890577945c3386b57/README.md#L49-L59
- Phase 7c, the check of the monitor files: https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/7_circuit_instantiation/power_flow_sim_daily_EV_STO_DG_deploy.py#L1010-L1033
- The settings folder of a caller: coupling README, "Settings from a caller", https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/README.md
