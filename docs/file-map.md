# File map

Every tracked file of the repository and every kind of generated file, with what writes it and what reads it. Generated files live in the workspace, the folder `data_root` of `config/local.yaml`, and under `smart_ds_base` for the staged circuits; none is tracked. `<out>` below is `<data_root>/<output_folder>`, with `output_folder` taken from the setup (`texas` for `ercot_2018`).

## Tracked files

### Root

| File | What it is | Read by |
|---|---|---|
| `README.md` | Overview, layout, commands | people |
| `AGENTS.md` | Rules for coding agents | coding agents |
| `CONTRIBUTING.md` | Branches, commits, tests | people |
| `CITATION.cff` | How to cite the software | GitHub, citation tools |
| `LICENSE` | Apache License 2.0 | people |
| `pyproject.toml` | Package metadata, dependencies, build backend (`module-root = ""`) | uv; `dxsew.config.project_root` looks for this file |
| `uv.lock` | Locked dependency versions | uv |
| `.gitignore` | Files git leaves out (`config/local.yaml`, environments, data, parquet and zip files) | git |

### config/

| File | What it is | Read by |
|---|---|---|
| `config/setups/registry.json` | Setup ids, the file of each, the default id | `dxsew.config` |
| `config/setups/ercot_2018.yaml` | Every value of ERCOT in 2018, with sources and ASSUMPTION sentences | every entry point, through `dxsew.config` |
| `config/areas.yaml` | Names, states, RTO, balancing authority code and map prefix of each area | `dxsew.config` (setup check), `dxsew.frame.veto` |
| `config/units.yaml` | Unit conversions and calendar facts | `dxsew.config.load_units` and the modules that convert |
| `config/runtime.yaml` | Retries, timeouts, chunk sizes, worker counts, print widths, key names | `dxsew.config.load_runtime` |
| `config/scan.yaml` | Terms the scan test bans from strings in code | `tests/regression/test_no_data_in_code.py` |
| `config/sources.yaml` | Every URL the code downloads, with where it was found | `dxsew.sources`, `dxsew.costs.prices`, `dxsew.costs.list_prices`, `dxsew.runs.growth_rates` |
| `config/coupling_pin.yaml` | Repository and commit of DeltaE/dss-eulp-coupling | `dxsew.runs.coupling` |
| `config/weather_pin.yaml` | Repository and commit of luviga/eulp-weather-events | `dxsew.runs.weather` |
| `config/local.yaml.example` | Template of `config/local.yaml` | people |

### inputs/

| File | What it is | Written by | Read by |
|---|---|---|---|
| `inputs/smartds_zone_codes.csv` | Two-digit code of each zone ending of the SMART-DS load shape names | `dxsew.sources.smartds_names` (main) | `dxsew.runs.stage`, `dxsew.runs.cases`, `dxsew.frame.trust` |
| `inputs/state_fips.csv` | State FIPS code by postal code (U.S. Census Bureau) | by hand from the source named in the setup | `dxsew.frame.veto` (report) |
| `inputs/disco_prices.csv` | Rows of the NREL DISCO generic cost table that a built item can take, each with its price, unit, permalink, sheet and row | `dxsew.costs.prices` (main) | `dxsew.costs.items`, `dxsew.costs.tables`, `dxsew.costs.repair` |
| `inputs/nlr_transformer_prices.csv` | Rows of the transformer table of NLR's Distribution Asset and Cost Database (https://doi.org/10.7799/17402408, Creative Commons Attribution 4.0), each with its phases, kVA, primary voltage, mounting, list price and source | `dxsew.costs.list_prices` (main) | `dxsew.costs.items`, `dxsew.costs.tables`, `dxsew.costs.repair` |
| `inputs/nlr_transformer_prices_NOTICE.txt` | NLR's data notice (https://data.nlr.gov/node/339/license), word for word under the title, authors, DOI and pages of the database, which goes with every copy of `inputs/nlr_transformer_prices.csv` | by hand from the page named in it | people |
| `inputs/aeo2026_growth_rates.csv` | Yearly growth rates of the four quantities of the coupling's growth file, for the nation and each census division in three cases of the Annual Energy Outlook 2026, each with its values, file, sheet and cells | `dxsew.runs.growth_rates` (main) | `dxsew.runs.strategy` |

### dxsew/

| Module | Role | Writes |
|---|---|---|
| `dxsew/__init__.py` | Version | |
| `dxsew/config.py` | Project root, registry, setups, shared settings, local paths, `--setup` | |
| `dxsew/sources/__init__.py` | Download of one source file | `<data_root>/eia/` |
| `dxsew/sources/eia861.py` | EIA-861 sales and customers by class | |
| `dxsew/sources/eia930.py` | EIA-930 hourly demand | |
| `dxsew/sources/eia_state_profile.py` | EIA State Electricity Profile, Table 10 | |
| `dxsew/sources/oedi.py` | Listing and download of the OEDI data lake | `<data_root>/oedi/` |
| `dxsew/sources/smartds_dss.py` | Readers of the SMART-DS OpenDSS text files | |
| `dxsew/sources/smartds_names.py` | Digit-only load shape names, zone codes, name map and checks | `inputs/smartds_zone_codes.csv` (main) |
| `dxsew/frame/veto.py` | EIA-861 veto of any area and its report | `<out>/veto_area_<area>_<stamp>.csv`, `veto_lookups_<area>_<stamp>.csv` |
| `dxsew/frame/ba_map.py` | Balancing area of a point on the map | `<data_root>/geo/` (map files) |
| `dxsew/frame/geo.py` | Counties, RTO status, climate zones | `<data_root>/census/` |
| `dxsew/frame/frame.py` | Frame of whole substations | `<data_root>/oedi/files/` |
| `dxsew/frame/sample.py` | Frame, geography, veto and the stratified sample | see generated files |
| `dxsew/frame/trust.py` | Four checks of the map | `<out>/trust_*_<stamp>.csv` |
| `dxsew/frame/features.py` | Features of every frame feeder | `<out>/features_<stamp>.parquet` |
| `dxsew/frame/groups.py` | Groups, dial, typical feeders | see generated files |
| `dxsew/frame/representatives.py` | Order of the representatives, their groups and weights by load kW, checks with no building run, head start (decision K76); the representative choice (decision K77) | see generated files |
| `dxsew/frame/representatives_scout.py` | Scout of the representative choice, the order rule and a regulator feature (decision K77) | see generated files |
| `dxsew/frame/sample_order.py` | Seeded random order of each stratum's feeders and the list of feeders to match (decision K80) | see generated files |
| `dxsew/frame/error_curve.py` | Error curve of the weighted representatives on the sample, its bootstrap band and the stop rule (decision K80), under the weight of record (decision K85) | see generated files |
| `dxsew/frame/real_load.py` | Fitted real load of every feeder, the weight of record by real load, the count checks under it, the number of representatives and the fit error (decision K85) | see generated files |
| `dxsew/curves/year.py` | Year curves of the run feeders and common days | `<out>/curves_<stamp>/` |
| `dxsew/curves/mix.py` | Baseline reproduction, mix curves and their checks for the trial | `<out>/trial_<stamp>/` |
| `dxsew/assembly/substations.py` | Substation transformers and ratings; baseline assembly, loading, apartment bands, check set | `<out>/substation_*_<stamp>.csv`, `substations_`, `overload_counts_`, `loading_bands_`, `loading_band_summary_`, `check_set_` |
| `dxsew/fit/target.py` | Hourly fit target | `<data_root>/derived/` |
| `dxsew/fit/weights.py` | Fit of the weights and sector factors | `<out>/fit_<stamp>/` |
| `dxsew/fit/building_search.py` | Draws, caps, search and checks of the building choice (decision K111); reads no file | none |
| `dxsew/fit/buildings.py` | Choice of each customer's building inside its matched set: inputs, outputs and the command (decision K111) | `<out>/buildings/` |
| `dxsew/runs/stage.py` | Staging with digit-only names | `<smart_ds_base>/<staging.folder>/`, `<out>/` |
| `dxsew/runs/settings.py` | Settings folder and cases of staged substations | `<out>/coupling_settings_<stamp>/`, `<out>/cases_<stamp>/` |
| `dxsew/runs/cases.py` | Run feeders alone: staging, alone trees, settings, cases, dry run | `<smart_ds_base>/<runs.*_folder>/`, `<out>/` |
| `dxsew/runs/coupling.py` | Pin check and runs of the coupling | the log file given |
| `dxsew/runs/weather.py` | Event release of one named weather event: pins, names, metadata folders, the injection job, event settings folder | `<eulp_metadata_root>/<event metadata folders>/`, `<parquet root>/<event download folders>/`, `<settings folder>_<event>/`, `<out>/weather_<event>_<stamp>.csv`, `.json`, `weather_job_<event>_<stamp>.json`, `dry_run_weather_<event>_<stamp>.txt` |
| `dxsew/runs/weather_job.py` | The injection job, run by the interpreter of the weather package: one `inject_folder` call per sector and upgrade | the event download folders, `<out>/weather_job_<event>_<stamp>.csv` |
| `dxsew/runs/trial.py` | Settings folders and cases of the trial, one set per pass; dry runs | `<out>/coupling_settings_trial_<pass>_<stamp>/`, `<out>/cases_trial_<pass>_<stamp>/`, `<out>/trial_cases_<stamp>.csv` |
| `dxsew/runs/batch.py` | Batches of coupling calls under schedule C | `<out>/batch_<name>_<stamp>.csv`, `batch_<name>_<stamp>_machine.csv`, per-call logs |
| `dxsew/runs/results.py` | Feeder results of the trial's power flows | `<out>/trial_feeders_<stamp>.csv` |
| `dxsew/runs/strategy.py` | Settings folder and mixes file of one strategy; the growth file of a pass with the rates of the area's census division; the coupling settings of a pass and its building list, copied into the folder as `buildings.csv` | `<folder given>/settings_<strategy>/`, `mixes_<strategy>.yaml`, `strategy_<strategy>.json` |
| `dxsew/runs/growth_rates.py` | The table of growth rates from the workbooks and the bulk file of the Annual Energy Outlook; the rates of one region and case | `inputs/aeo2026_growth_rates.csv` |
| `dxsew/runs/collect.py` | Tables of a pass: circuits, head curves, built quantities, built items, customers, summary | `<out>/pass_<table>_<pass>_<stamp>.csv` |
| `dxsew/assembly/substation_check.py` | Peak of every substation and the transformer units it needs, per pass and mix | `<out>/substation_check_<pass>_<stamp>.csv`, `substation_ratios_<stamp>.csv`, the two gate tables |
| `dxsew/costs/prices.py` | The price file from the DISCO workbook; the row of a line and of a transformer; the voltage class and the median list price of a transformer | `inputs/disco_prices.csv` |
| `dxsew/costs/list_prices.py` | The list price file from the transformer table of the NLR database | `inputs/nlr_transformer_prices.csv` |
| `dxsew/costs/items.py` | Price of every built item: metres or units, price row, escalation factor, base cost, cost at each envelope end | the CSV given |
| `dxsew/costs/present_value.py` | Present values of wires and programmes, of a payment made once, break-even payment | |
| `dxsew/costs/tables.py` | Cost tables of the passes: items, representatives, substations, area, break-even, checks, the costs under every combination of the settings, sentences | `<out>/costs_<table>_<stamp>.csv`, `breakeven_<stamp>.csv` |
| `dxsew/costs/repair.py` | The one-time repair of a circuit before any adoption: the items of the baseline review of each season, priced and summed as their own line | `<out>/costs_repair_items_<stamp>.csv`, `costs_repair_<stamp>.csv` |
| `dxsew/frame/__init__.py`, `dxsew/curves/__init__.py`, `dxsew/fit/__init__.py`, `dxsew/runs/__init__.py`, `dxsew/assembly/__init__.py`, `dxsew/costs/__init__.py` | Package markers | |

### docs/

| File | What it is |
|---|---|
| `docs/file-map.md` | This page |
| `docs/configuration.md` | Every key of the setup and the shared settings |
| `docs/adapting.md` | How to run another balancing area |
| `docs/glossary.md` | Terms used across the code and notes |
| `docs/frame_procedure.md` | Frame procedure for any balancing area |
| `docs/texas_sample.md` | Sample, trust checks, staging and coupling settings of the ERCOT setup |
| `docs/groups.md` | Features, groups, dial, typical feeders |
| `docs/representatives.md` | Order of the representatives, their weights by load kW, checks and head start (decision K76); the representative choice and the scout (decision K77); the choice of record (decision K78); the weight by real load and the number of representatives (decision K85) |
| `docs/error_curve.md` | Sample order, match list, error curve, bootstrap band and stop rule (decision K80) |
| `docs/runs.md` | Run feeders alone through the coupling |
| `docs/coupling.md` | The coupling pin and how it is run |
| `docs/weather.md` | Event releases: the weather adapter, its pin, the order of a batch, its limits |
| `docs/curves.md` | Year curves and common days |
| `docs/trial.md` | The power-flow trial: cases, passes, settings, schedule C, batch table |
| `docs/strategies.md` | Adoption levels, strategies and the settings of a pass (decisions K89 and K91) |
| `docs/growth.md` | Growth rates by census division: the four rates, what the Annual Energy Outlook publishes by division, the rule of a division, the table of rates and the growth file of a pass (decision K110) |
| `docs/passes.md` | The tables of a pass and the checks across passes (decision K91) |
| `docs/substation_check.md` | The substation check: summed curves, peak, transformer units (decision K90) |
| `docs/costs.md` | The price files, the three settings, the price of an item, present values, the dollar year of the DISCO table, the repair, the cost tables and the known limitations (decisions K87 to K92 and K113 to K116) |
| `docs/assembly.md` | Substation ratings, baseline assembly, loading, apartment bands, check set |
| `docs/fit_target.md` | Fit target |
| `docs/fit.md` | Fit of the weights and sector factors |
| `docs/buildings.md` | Choice of each customer's building inside its matched set, its settings, its random draws, its checks and its outputs (decision K111) |
| `docs/problem_log.csv` | Problems found while running the coupling or building its inputs |

### tests/regression/

One test file per module or step, run with `uv run pytest`: `test_ba.py`, `test_config.py`, `test_coupling.py`, `test_curves.py`, `test_dss.py`, `test_features.py`, `test_fit.py`, `test_fit_target.py`, `test_frame_veto.py`, `test_geo.py`, `test_groups.py`, `test_import.py`, `test_names.py`, `test_representatives.py`, `test_representatives_scout.py`, `test_runs.py`, `test_sample.py`, `test_sample_order.py`, `test_error_curve.py`, `test_real_load.py`, `test_settings.py`, `test_trust.py`, `test_veto.py`, `test_batch.py`, `test_trial.py`, `test_strategy.py`, `test_growth_rates.py`, `test_collect.py`, `test_substation_check.py`, `test_costs.py`, `test_cost_settings.py`, `test_buildings.py`, and `test_no_data_in_code.py`, the scan that fails if any `.py` file of `dxsew/` holds data.

`tests/regression/test_weather.py` covers the weather adapter (`dxsew/runs/weather.py`, `dxsew/runs/weather_job.py`). It runs with the other test files and needs no weather package.

## Generated files

Every name carries the UTC stamp of its run (`<stamp>`, `YYYYMMDDTHHMMSSZ`) except the fit target, whose name is fixed.

| File kind | Written by | Read by |
|---|---|---|
| `<data_root>/oedi/<release.listing_file>` | `dxsew.frame.sample` | `sample`, `features`, `trust`, `stage`, `cases`, `smartds_names` |
| `<data_root>/oedi/files/<key>` (release objects) | `frame`, `features` | `sample`, `features`, `trust` |
| `<data_root>/eia/`, `census/`, `geo/` (source files) | `dxsew.sources`, `sample`, `fit.target` | `sample`, `veto`, `trust`, `fit.target`, `fit.weights` |
| `<out>/listing_by_top_folder_<stamp>.csv`, `listing_by_subregion_<stamp>.csv` | `sample` | people |
| `<out>/frame_<stamp>.parquet`, `references_<stamp>.parquet` | `sample` | `features`, `trust` |
| `<out>/counties_outside_frame_<stamp>.csv`, `ba_summary_<stamp>.csv`, `ba_none_overlap_<stamp>.csv` | `sample` | people |
| `<out>/veto_counties_<stamp>.csv`, `veto_lookups_<stamp>.csv`, `veto_frame_removed_<stamp>.csv` | `sample` | people |
| `<out>/sample_<stamp>.csv`, `sizes_<stamp>.csv` | `sample` | `stage`, `settings`, `groups` |
| `<out>/veto_area_<area>_<stamp>.csv`, `veto_lookups_<area>_<stamp>.csv` | `veto` | people |
| `<out>/trust_zone_agreement_<stamp>.csv`, `trust_zone_table_`, `trust_county_shares_`, `trust_puct_counties_`, `trust_eia861_`, `trust_edges_` | `trust` | people |
| `<out>/released_<stamp>/` (untouched copies) | `stage`, `cases` | `stage` checks |
| `<smart_ds_base>/<staging.folder>/` (staged tree, parquets, `name_map.csv`) | `stage` | the coupling |
| `<out>/name_map_<stamp>.csv`, `staging_<stamp>.csv`, `checks_<stamp>.csv`, `left_sample_<stamp>.csv`, `parquets_shared_with_left_<stamp>.csv` | `stage` | `settings`, people |
| `<out>/coupling_settings_<stamp>/`, `<out>/cases_<stamp>/` | `settings` | `runs.coupling` |
| `<out>/features_<stamp>.parquet`, `missing_network_files_<stamp>.csv` | `features` | `groups`, `representatives`, `representatives_scout`, `sample_order`, `error_curve`, `real_load`, `cases`, `curves.year`, `fit.weights`, `assembly.substation_check` (customers) |
| `<out>/groups_<stamp>.parquet`, `group_table_`, `explained_`, `dial_`, `small_groups_`, `typical_feeders_`, `check_set_candidates_` | `groups` | `cases`, `curves.year`, `fit.weights` (typical feeders) |
| `<out>/representatives_steps_<stamp>.csv`, `representatives_<stamp>.parquet`, `representatives_groups_<stamp>.parquet`, `representatives_errors_<stamp>.csv`, `representatives_pin_<stamp>.csv`, `head_start_feeders_<stamp>.csv`, `head_start_summary_<stamp>.csv`, `head_start_errors_<stamp>.csv`, `representatives_assumptions_<stamp>.csv` | `representatives` | people, later jobs; `representatives_scout` (`representatives_`, `representatives_errors_` and `head_start_errors_` of the reference stamp); `sample_order`, `error_curve` and `real_load` (`representatives_` and `representatives_groups_`) |
| `<out>/sample_order_<stamp>.csv`, `match_list_<stamp>.csv` | `sample_order` | people, the job that matches the feeders; `error_curve` and `real_load` (`--sample`) |
| `<out>/error_curve_<stamp>.csv`, `error_stop_<stamp>.csv`, `error_curve_assumptions_<stamp>.csv` | `error_curve` | people |
| `<out>/real_load_<stamp>.parquet`, `real_load_fit_<stamp>.csv`, `real_load_fit_error_<stamp>.csv`, `representatives_real_<stamp>.parquet`, `representatives_real_errors_<stamp>.csv`, `number_of_record_<stamp>.csv`, `real_load_assumptions_<stamp>.csv` | `real_load` | people, later jobs (the weights of record and the number of representatives) |
| `<out>/scout_representatives_<stamp>.parquet`, `scout_errors_<stamp>.csv`, `scout_steps_<stamp>.csv`, `scout_head_start_<stamp>.csv`, `scout_repick_<stamp>.csv`, `scout_assumptions_<stamp>.csv` | `representatives_scout` | people |
| `<smart_ds_base>/<runs.staging_folder>/`, `<smart_ds_base>/<runs.alone_folder>/` | `cases` | the coupling |
| `<out>/staging_runs_<stamp>.csv`, `checks_runs_`, `name_map_runs_`, `runs_`, `dry_run_runs_<stamp>.txt` | `cases` | people |
| `<out>/coupling_settings_runs_<stamp>/`, `<out>/cases_runs_<stamp>/` | `cases` | `runs.coupling`, `curves.year` (copied into each run folder) |
| runs folder of the coupling (`runs_root`) | the coupling | `curves.year` |
| `<eulp_metadata_root>/<event metadata folders>/`, `<parquet root>/<event download folders>/` | `runs.weather` (metadata copies), `runs.weather_job` (building files) | the coupling, in the event runs |
| `<settings folder>_<event>/` | `runs.weather` | `runs.coupling`, `runs.batch` (the event runs) |
| `<out>/weather_<event>_<stamp>.csv`, `weather_<event>_<stamp>.json`, `weather_job_<event>_<stamp>.json`, `.csv`, `.log`, `dry_run_weather_<event>_<stamp>.txt` | `runs.weather`, `runs.weather_job` | people |
| `<out>/curves_<stamp>/curves_check.csv`, `timestamps.csv`, `feeder_curves.parquet`, `strata.csv`, `stratum_curves.parquet`, `feeder_peaks.csv`, `common_days.csv`, `given_days_A_<stamp>.csv`, `given_days_B_<stamp>.csv` | `curves.year` | `fit.weights` (curves), `representatives` and `representatives_scout` (head start, feeder curves), `error_curve` (feeder curves), the coupling (given days) |
| `<out>/coupling_settings_trial_<pass>_<stamp>/`, `<out>/cases_trial_<pass>_<stamp>/`, `trial_cases_<stamp>.csv`, `dry_run_trial_<pass>_<case>_<stamp>.txt` | `runs.trial` | `runs.batch`, the coupling, `curves.mix`, `runs.results` |
| `<out>/batch_<name>_<stamp>.csv`, `batch_<name>_<stamp>_machine.csv` | `runs.batch` | `runs.results`, people |
| `<out>/trial_<stamp>/curves_repro.csv`, `baseline_curves.parquet`, `mix_curves.parquet`, `mix_checks.csv`, `mix_days.csv` | `curves.mix` | `assembly.substations` (check set), people |
| `<out>/trial_feeders_<stamp>.csv` | `runs.results` | `assembly.substations` (context only), people |
| `<folder given>/settings_<strategy>/`, `mixes_<strategy>.yaml`, `strategy_<strategy>.json` | `runs.strategy` | `runs.batch`, the coupling, people |
| `<out>/pass_circuits_<pass>_<stamp>.csv`, `pass_curves_`, `pass_quantities_`, `pass_items_`, `pass_customers_`, `pass_summary_` | `runs.collect` | `assembly.substation_check` (curves), `costs.items`, `costs.tables`, people |
| `<out>/substation_check_<pass>_<stamp>.csv`, `substation_check_gates_<pass>_<stamp>.csv`, `substation_ratios_<stamp>.csv`, `substation_ratio_gate_<stamp>.csv` | `assembly.substation_check` | `costs.tables`, people |
| `<out>/costs_items_<stamp>.csv`, `costs_representatives_`, `costs_substations_`, `costs_area_`, `breakeven_`, `costs_checks_`, `costs_settings_`, `costs_assumptions_` | `costs.tables` | people |
| `<out>/costs_repair_items_<stamp>.csv`, `costs_repair_<stamp>.csv` | `costs.repair`, `costs.tables` with `--repair` | people |
| `<out>/substation_transformers_<stamp>.csv`, `substation_ratings_`, `substation_rating_counts_` | `assembly.substations ratings` | `assembly.substations assemble`, people |
| `<data_root>/census/<tract boundary zip>` | `assembly.substations assemble` | `assembly.substations assemble` |
| `<out>/substations_<stamp>.csv`, `overload_counts_`, `loading_bands_`, `loading_band_summary_`, `check_set_` | `assembly.substations assemble` | people |
| `<data_root>/derived/<balancing_area>_<year>_fit_target.parquet`, `.csv`, `_summary.json` | `fit.target` | `curves.year`, `fit.weights` |
| `<out>/fit_<stamp>/hourly.parquet`, `weights.csv`, `errors.csv`, `months.csv`, `hours_left_out.csv`, `sector_factors.csv`, `summary.json` | `fit.weights` | people, later jobs |
| `<out>/buildings/inputs/hourly_matrix.npy`, `hourly_matrix.json`, `shapes.parquet`, `buildings.csv`, `buildings_not_read.csv` | `fit.buildings` | `fit.buildings` (the matrix of hourly building curves, read again by a later run), people |
| `<out>/buildings/<series>/allocation.csv`, `recipe.csv`, `area_series.csv`, `run.json` | `fit.buildings` | people |
| `<out>/buildings/<series>/lists/<case>.csv` | `fit.buildings` | the coupling (the building list of a case, read from phase 4 on) |
