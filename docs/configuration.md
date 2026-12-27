# Configuration

Every setting dx-sew reads, file by file, with its meaning. Values and their sources or ASSUMPTION sentences are in the files themselves; this page says what each key does.

## Files and how they are found

`dxsew.config` finds the project root by walking up from its own file to the folder that holds `pyproject.toml`, and reads everything under `config/` and `inputs/` from there.

- `config/setups/registry.json`: schema `dxsew-setup-registry-v1`. Keys `schema`, `default` (the setup id used when no `--setup` is given) and `setups` (a map of setup id to `project:<path from the project root>`). A setup id not in the map stops the run, and so does a path without the `project:` prefix.
- `config/setups/<setup>.yaml`: one balancing area and year. It is checked on load: an unknown block or key, a missing block, or a disagreement with its area in `config/areas.yaml` (`rto`, `ba_code`, `ba_prefix`, state) stops the run.
- `config/areas.yaml`, `config/units.yaml`, `config/runtime.yaml`, `config/scan.yaml`: shared by every setup.
- `config/local.yaml`: the paths of one machine, not tracked.

### Sentences beside values

A key whose name ends in `_assumption` (the suffix `names.note_suffix` of `runtime.yaml`) holds the ASSUMPTION sentence of the key it extends, or of the step it names, for example `groups.cap_assumption` beside `groups.cap` and `fit.hour_day_assumption` for the day of an hour. These keys are allowed in any block. Keys named `assumptions` (`names.texts_key`) hold the ASSUMPTION texts a run fills with its computed values and writes to its summary file. The code never names either word itself, because the scan test bans it from code.

## The setup (`config/setups/ercot_2018.yaml`)

### Top level

| Key | Meaning |
|---|---|
| `setup_id` | Id of the setup; must equal its registry id |
| `area` | Name of its area in `config/areas.yaml` |
| `label` | Lower-case area name in output column and key names (`<label>_peak_on_day_mw` of `common_days.csv`, `<label>_published` of the fit target summary) |
| `year` | Year of the release, building files, EIA-861 and EIA-930 |
| `output_folder` | Folder under `data_root` that receives the outputs |

### `inputs`

| Key | Meaning |
|---|---|
| `zone_codes` | Path of the zone code table from the project root |
| `state_fips` | Path of the state FIPS table from the project root, with its source |

### `release`

| Key | Meaning |
|---|---|
| `bucket_url`, `prefix` | OEDI bucket and the prefix of the SMART-DS release |
| `description` | Name of the release in the descriptions of the coupling's topology registry |
| `opendss_tree` | Tree of one sub-region that holds one folder per substation |
| `not_substations` | Folders of that tree that are not substations |
| `substation_file_parts`, `feeder_file_parts` | Parts of an object key below the tree for a file of a substation folder and of a feeder folder |
| `opendss_default_windings` | Windings of a transformer that names none (the OpenDSS default) |
| `load_data_folder` | Folder of the load-data parquets |
| `listing_file` | Name of the saved listing under `<data_root>/oedi` |

### `geography`

| Key | Meaning |
|---|---|
| `counties.url`, `counties.state_fips` | Census county file and the state code of the setup's state; `coordinates_assumption` gives how bus coordinates are read |
| `balancing_area.url` | EIA-861 zip of the year |
| `balancing_area.state`, `rto`, `ba_code` | State, RTO column and balancing authority code of the area |
| `balancing_area.veto`, `veto_ignore_marks`, `veto_lookups` | The EIA-861 veto (K57), the marks that never count alone, and its two lookups (K58) |
| `balancing_area.territory_file`, `territory_sheet`, `utility_file`, `utility_sheet`, `utility_header_row`, `rto_group` | Layout of the service territory and utility data files |
| `balancing_area_map.ba_shapes`, `companions`, `folder` | URL of the map's `.shp`, the files beside it and the folder under `<data_root>/geo` |
| `balancing_area_map.ba_prefix` | Start of the names of the area's polygons; `coordinates_assumption` as above |
| `climate_zone.metadata_file`, `county_column`, `zone_column` | ResStock metadata under `eulp_metadata_root` and its two columns |

### `eia861`

| Key | Meaning |
|---|---|
| `year` | Year of the EIA-861 files; the veto lookups and the fit read the sales file of it |
| `sales_file`, `sales_sheet` | Name template (`{year}`) and sheet of the sales to ultimate customers |
| `sales_group_row`, `sales_measure_row`, `sales_names_row` | Header rows of that sheet (first row is 0); data start on the row after the names |
| `short_form_file`, `short_form_sheet` | Name template and sheet of the short form file |

### `sample`

| Key | Meaning |
|---|---|
| `selection_rule` | ASSUMPTION text of the systematic selection |
| `seed` | Seed of the random starts |
| `per_stratum` | Substations drawn per stratum |
| `sizes` | Sizes of the size table |
| `minutes_per_feeder` | Run times (`minutes`, with an ASSUMPTION `label`) for the hours of the size table |

### `staging`

| Key | Meaning |
|---|---|
| `folder` | Folder under `smart_ds_base` that receives the sample |
| `parquet_folder` | Flat folder of the load parquets inside it |
| `opendss_relpath` | Layout of one staged substation below the folder |

### `coupling`

| Key | Meaning |
|---|---|
| `topology_state`, `donor_id`, `status` | Values written into the coupling's settings |

### `groups`

| Key | Meaning |
|---|---|
| `feeder_network_files` | Files of a feeder folder read for the network features |
| `line_units_default` | Unit of a line that names none |
| `features` | Grouping features in order; `log(x)` is the natural log of x plus 1 |
| `regulator_max_low_kv` | A transformer with a winding under this voltage is a service transformer |
| `primary_kv_rule`, `primary_kv_decimals`, `primary_kv_fallback` | Rule, rounding and fallback of `primary_kv` |
| `missing_transformers_file` | How a feeder without `Transformers.dss` counts |
| `name_kv` | Voltage of each last part of a substation name |
| `substation_check_rel_tolerance` | Relative tolerance of the check of feeder kW sums against the frame |
| `scaling` | Scaling of the features (`frame_z`) |
| `cap` | Largest number of groups of a stratum |
| `small_share_report` | Customer shares at which small groups are counted |
| `dial_targets`, `dial_choice` | Explained targets of the dial and the one simulated |
| `max_frame_customer_share` | Largest share of all customers one group may hold (null turns it off) |
| `starting_weight` | Starting weight of a group (`customer_share`) |
| `gate_zero_tolerance`, `gate_weight_sum_tolerance` | Tolerances of the gates of the grouping |
| `download_max_gb`, `download_min_free_gb` | Guards of the download of the network files |

Each method key has its sentence beside it (`<key>_assumption`), and `extent_km_assumption` gives the bound of `extent_km`.

### `runs`

| Key | Meaning |
|---|---|
| `staging_folder` | Folder under `smart_ds_base` for the staged substations of the run feeders |
| `alone_folder` | Folder under `smart_ds_base` with one tree per run feeder |
| `parallel` | Coupling processes at once for phase 5b, and for the phases after `serial_through_phase` in a batch ([trial.md](trial.md)) |
| `serial_through_phase` | Last phase of the serial part of a batch: up to it every case runs one call at a time, case by case, because phase 5a is the only phase that downloads building files and writes each under its final name (problem log P7) |
| `pipeline_override` | `pipeline_config.yaml` of the runs (the ResStock release of the weather year and the days simulated per circuit, `horizon_days`) |

### `weather_injection`

Event releases, the building files of one named weather event, command `dxsew.runs.weather`; method note [weather.md](weather.md). The name rules follow the coupling at its pin, and each key has the permalink of the line it follows beside it in the setup.

| Key | Meaning |
|---|---|
| `settings` | Settings of the weather package without the event: `window`, `placement`, `temperature_source`, `gap_fill` (package README, "Settings") |
| `release_name` | Name of an event release, from `{release}` (the base release) and `{event}` |
| `current_releases` | The coupling's current release of each sector, as OEDI year folder and release name; its folders carry no release in their names |
| `release_year` | OEDI year folder of a release whose settings name none |
| `metadata_folder` | Metadata folder of each sector under `eulp_metadata_root`, from `{state}` and `{suffix}` |
| `download_folder` | Download folder of each sector under the coupling's parquet root, from `{date}`, `{state}` and `{suffix}` |
| `suffix` | Ending of both folder names for a release other than the current one, from `{year}` and `{release}` |
| `res_upgrade_meta_file` | Metadata file of one upgrade of the homes in `weather_res_upgrade_meta_dir`, from `{state}` and `{upgrade}` |
| `county_weather_file` | County weather file of the businesses in `weather_county_weather_dir`, from `{county}` and `{year}` (the setup's `year`) |
| `pool_assumption` | ASSUMPTION sentence: the forests of the package are trained on every building file of the download folder at once |
| `upgrades_assumption` | ASSUMPTION sentence: every upgrade the coupling downloads is injected |

### `curves`

| Key | Meaning |
|---|---|
| `recipe_file`, `peak_days_file` | The coupling's recipe and peak days files at its pin |
| `seasons` | Months of each season, in output order |
| `coupling_start` | First point of the coupling's calendar |
| `check_rel_tolerance` | Tolerance of the check of the rebuilt peaks (K66) |
| `top_end_uses` | End uses listed at each common day's peak |
| `timestamp_source`, `timestamp_convention` | Source and ASSUMPTION text written to `timestamps.csv` |
| `mix_days_folder`, `circuit_days_file`, `circuit_weights_file` | Workspace folder and files of the coupling's phase `mix_days`: each mix's day and building-curve peak per feeder and season, and each building's weight per heating group ([trial.md](trial.md)) |
| `mix_group_lists` | Per heating group (`baseline`, `dm`, `un`), the workspace folder and file of its required-parquet list, in the order the mix curve sums them |
| `results_folder`, `aggregate_file`, `circuit_summary_file`, `voltage_summary_file` | Workspace folder and files of the coupling's phase 8: monitor m2 totals per step, the circuit summary and the load voltages |
| `feeder_registry_file` | The workspace's map of circuit ids to feeder folders, written by the coupling's phase 2 |

`end_uses_assumption` gives the rule for the end-use columns.

### `fit_target`

| Key | Meaning |
|---|---|
| `balancing_area`, `year`, `state` | EIA-930 balancing area, year and state of the target |
| `classes_kept`, `classes_removed` | EIA-861 classes kept and taken out |
| `standard_utc_offset_hours` | Offset of the area's standard time from UTC |
| `prevailing_time_zone` | IANA name of the local time of EIA's local-time column |
| `max_interpolated_gap_hours` | Longest gap filled by linear interpolation |
| `consistency_band` | Band that flags the ratio of the target to EIA-861 sales |
| `assumptions` | The two ASSUMPTION texts the run fills |
| `published` | The operator's own published figures, for comparison only; written as `<label>_published` |

### `fit`

| Key | Meaning |
|---|---|
| `last_fit_day` | Days 1 to this of each month are fit hours, the rest test hours |
| `end_use_tolerance`, `starting_tolerance` | Tolerances of the two checks of the sector split |
| `product_tolerance` | Tolerance of the check e x m x c = M |
| `excluded_end_uses` | End uses of the homes curve left out of its sum (the PV column); the rounding gap left is shared in proportion between homes and businesses |
| `assumptions` | The three ASSUMPTION texts of K71 the run fills |
| `sources` | Source texts of E, N_model and N_frame, written to the outputs |

### `buildings`

Read by `dxsew.fit.buildings` (decision K111). Method note: [buildings.md](buildings.md).

| Key | Meaning |
|---|---|
| `seed` | Seed of the run of record, the coupling's `random_seed`; `--seed` gives another |
| `spread_seeds` | Seeds of the runs that show how far the choice moves with the seed |
| `season` | Season folder of a case whose workspace is read |
| `workspace_files` | Files of a case's workspace: the match file of each sector (`matches`), the monthly averages of the load shapes (`shape_averages`), the shape table and the recipe of phase 5b |
| `subset` | The sample of a matched set the search chooses from: `minimum` buildings or the shape's customers, whichever is larger, capped by the set's size, drawn with `seed` |
| `start_buildings` | Buildings a load shape starts from before the search, at most |
| `sector_folders` | Folder of each sector's building files under `building_files_root` |
| `building_file` | File name of one building in its sector folder, with `{bldg_id}` |
| `metadata` | Per sector the baseline metadata file under `eulp_metadata_root` and its yearly electricity column (`annual_kwh_column`); for businesses also the state column, read for the setup's state |
| `heating` | Heating classes of the homes: the two metadata columns (`fuel_column`, `type_column`), the classes in order with the fuel and type each one states (`classes`), the reference mix (`reference`: the two table URLs, the published million homes and the quantities each class is made of) and the largest gap allowed between a weighted share and its reference (`tolerance`) |
| `diversity_share` | Largest share of a load shape's customers on one building, as text; the cap is its product with the customers, rounded up |
| `minimum_gain` | Share of the target's sum of squares a move must gain to be made |
| `time_limit_s` | Seconds after which a search stops |
| `holdout_months` | Months left out of the fit by `--holdout`, and the months whose peak errors every run reports |
| `series_name`, `holdout_suffix` | Folder name of a run with `{seed}`, and the ending a hold-out run adds |

### `trust`

| Key | Meaning |
|---|---|
| `edge_km` | Distance that marks a substation as near another area's edge |
| `puct_served_share` | Share of a served county's substations below which check 2 lists it |

### `veto_report`

| Key | Meaning |
|---|---|
| `eia861`, `counties`, `map` | Dotted paths of the setup's blocks of the three source files |
| `output_folder` | Folder under `data_root` that receives the report |
| `share_threshold` | Share of a county's area in the map that counts as in |
| `share_decimals` | Decimals of `share_in_area` |

### `trial`

| Key | Meaning |
|---|---|
| `check_set` | Substations (`<subregion>/<substation>`) run in full beside the run feeders (decision K73) |
| `passes` | One entry per pass: its `peak_day_rule`, and for a pass that runs every mix on a common day, `given_day` (the option of `common_days.csv`, B, whose given days file is passed on the command line) |
| `timing_cases` | Run-feeder cases nearest the median loads that run their later phases alone in the first pass |

### `assembly`

| Key | Meaning |
|---|---|
| `sum_rel_tolerance` | Tolerance of the gate that the substation curves add to the stratum curves, with its ASSUMPTION sentence |
| `share_bands` | Band edges of the share of housing units in buildings of 5 or more units, with its ASSUMPTION sentence; they group the report only |
| `units_5plus_columns`, `units_total_column` | Columns of ACS table B25024 in the coverage files: units in buildings of 5 or more units, and all units |
| `homes_column`, `occupied_column` | Columns of the coverage files with the frame's homes and the ACS occupied units, for the ratio of each band |
| `tracts_url` | The 2018 cartographic boundary file of the state's census tracts (also in `config/sources.yaml`) |

### `representatives`

The order of the representatives, their groups and their weights (decision K76), the weight of record by real load and the number of representatives (decision K85), commands `dxsew.frame.representatives` and `dxsew.frame.real_load`; method note [representatives.md](representatives.md).

| Key | Meaning |
|---|---|
| `order_rules` | Rules that choose the next group to split: `ward_drop` and `load_weighted_drop` |
| `eligible` | Feeders that can be a representative: `all` (every feeder in grouping) or `runnable_alone`; a feeder whose `load_kw` is 0 never is. With its ASSUMPTION sentence |
| `weight` | Weight of record of a group: `real_load_share`, its fitted real load over its representative's real load (decision K85), or `load_kw_share`, its `load_kw` over its representative's (decision K76). `dxsew.frame.representatives` always writes the `load_kw_share` weight for the checks that need no building run; `dxsew.frame.real_load` writes the other, and `dxsew.frame.error_curve` scores the one named here (`--weight` replaces it for one run) |
| `real_load_terms` | Terms of the fit of a feeder's level (yearly mean kW of its curve over its `load_kw`): some of `stratum` (one indicator per stratum, no separate constant) and `features` (the scaled grouping features of `groups.features`), with its ASSUMPTION sentence |
| `largest_share_limit` | The number of representatives of record is the smallest n of the order at which no group holds more than this share of the fitted real load, with its ASSUMPTION sentence |
| `top_up_share_limit` | The same rule at a lower share, reported as the top-up, with its ASSUMPTION sentence |
| `representative_choice` | Rule that picks a new group's representative, the eligible feeder nearest the group's target point: `centre` (the rule of decision K76, and the code's default when the key is absent), `load_weighted_centre` (the choice of record, decision K78) or `average_feeder` (decision K77) |
| `max_representatives` | Largest number of representatives of the order, with its ASSUMPTION sentence |
| `check_quantities` | Columns of the feature table whose sums the weighted representatives are checked against, with its ASSUMPTION sentence |
| `head_start_curves_stamp` | Stamp of the year curves of the run feeders used by the head start; null skips it |
| `head_start_weights` | Weights compared in the head start: `load_kw` and `customers` of the group over those of its representative |
| `report_steps` | Numbers of representatives at which the pin table is written, with its ASSUMPTION sentence |
| `gate_weight_tolerance`, `gate_zero_tolerance` | Tolerances of the gates: weights times representative load against the stratum's load (relative), and explained not falling and the head start exact with every feeder its own group |

### `representatives_scout`

The scout of the representative choice, the order rule and a regulator feature (decision K77), command `dxsew.frame.representatives_scout`; method note [representatives.md](representatives.md). It measures only; the defaults stay in the block `representatives`.

| Key | Meaning |
|---|---|
| `choices` | Representative choices compared: some of `centre`, `load_weighted_centre`, `average_feeder` |
| `feature_sets` | Map from a feature set's name to the features added to `groups.features` for its sequences (an empty list adds none), with its ASSUMPTION sentence |
| `average_feeder` | How a group's average feeder is built from the feature table, one entry per column a feature reads: `mean` (list of columns), `ratio` (column: `[numerator, denominator]`) and `weighted_mean` (column: weight column), with its ASSUMPTION sentence |
| `head_start_weight` | Weight of the scout's head start, one of `representatives.head_start_weights` |

### `error_curve`

The sample order, the match list, the error curve of the weighted representatives on the sample, its bootstrap band and the stop rule (decision K80), commands `dxsew.frame.sample_order` and `dxsew.frame.error_curve`; method note [error_curve.md](error_curve.md). The number of candidate representatives is `representatives.max_representatives`.

| Key | Meaning |
|---|---|
| `order_rule` | Order rule whose groups and representatives are scored, one of `representatives.order_rules` |
| `sample_per_stratum` | Sample feeders per stratum, the first of the stratum's sample order (all of them when it has fewer), with its ASSUMPTION sentence |
| `sample_per_stratum_by_stratum` | Map from a stratum's name to its own number of sample feeders, in place of `sample_per_stratum` (decision K84), with its ASSUMPTION sentence; strata not named take `sample_per_stratum` |
| `sample_seed` | Seed of the sample order (plus the stratum's position in the sorted list of strata) and of the bootstrap, with its ASSUMPTION sentence |
| `stop_gain` | Gain of the stop rule, a fraction (0.01 is one percentage point), with its ASSUMPTION sentence |
| `power_flow_cap` | Largest number of representatives the stop rule looks at, with its ASSUMPTION sentence; `--cap` replaces it for one run |
| `report_gains` | Other gains at which the stop point is also reported, with its ASSUMPTION sentence |
| `bootstrap_draws` | Resamples of the sample feeders within each stratum, with its ASSUMPTION sentence |
| `band` | Low and high fractions of the bootstrap band, with its ASSUMPTION sentence |

### `adoption`

The adoption levels of the mixes of a pass, the same under every strategy (decision K91), command `dxsew.runs.strategy`, method note [strategies.md](strategies.md).

| Key | Meaning |
|---|---|
| `source` | Permalink of the coupling's example mixes file, the source of every level and seed; `levels_assumption` is the sentence of the levels |
| `no_heat_pump_group` | Heating group of a building without a heat pump |
| `heat_pump_groups` | The heating groups of a building with a heat pump; a strategy names one of them |
| `seed_keys`, `seed` | Keys of a mix that hold a seed, and the seed each takes |
| `levels` | One entry per mix, keyed by the mix name: `heat_pump_share` (share of buildings with a heat pump) and the keys copied into the mix as they are (`ev_perc`, `ev_lvl2_perc`, `pv_res_perc`, `pv_com_perc`, `storage_res_perc`, `storage_com_perc`) |

### `strategies`

The strategies compared in cost (decisions K89 and K91), command `dxsew.runs.strategy`, method note [strategies.md](strategies.md).

| Key | Meaning |
|---|---|
| `source` | Permalink of the coupling's `pipeline_config.yaml`, which defines `ev_control` and `der_sizing.storage_view` |
| `cases` | One entry per strategy, keyed by its name |
| `cases.<name>.heat_pump_group` | Heating group of every building with a heat pump, one of `adoption.heat_pump_groups` |
| `cases.<name>.ev_controlled_share` | `ev_split.controlled` of every mix; the rest of the cars is uncontrolled. `ev_controlled_share_source` names the source of a share where it has one |
| `cases.<name>.ev_control` | `ev_control` of `pipeline_config.yaml`: how the controlled cars charge |
| `cases.<name>.storage_view` | `der_sizing.storage_view` of `pipeline_config.yaml`: the curve a battery's schedule is computed on |
| `cases.<name>.strategy_assumption` | The sentence of the strategy |

### `growth_rates`

The yearly growth rates of a pass by census division (decision K110), commands `dxsew.runs.growth_rates` and `dxsew.runs.strategy`, method note [growth.md](growth.md).

| Key | Meaning |
|---|---|
| `source` | Page of the Annual Energy Outlook 2026, the source of every rate |
| `division`, `division_source` | Census division of the area's state, as a key of `table.regions`, and the list of the divisions and their states. Sentence `division_assumption`: the division's rates stand for every circuit of the area |
| `case` | Case whose rates a pass takes (the case of record), a key of `table.cases` |
| `sensitivity_cases` | Cases kept beside it as sensitivities |
| `sensitivity_divisions` | Regions of `table.regions` whose rates `dxsew.runs.strategy` writes for one run, with `--growth-division <region>`, in place of those of `division`, as a sensitivity (decision K117) |
| `table_file` | Path of the table of rates from the project root |
| `table.start_year`, `table.end_year`, `table.decimals` | The two years of a rate and the decimals it is rounded to, those of the coupling's `configs/growth.yaml` |
| `table.written_digits` | Significant digits of the numbers in the table file |
| `table.cases` | Per case: `label` (its name in the outlook), `series_code` (its code in the series ids of the bulk file) and `tables` (the keys of `config/sources.yaml` of its national workbooks, `residential` for Table 4 and `commercial` for Table 5) |
| `table.national_rows` | Per national row: its table (`residential` or `commercial`) and the code of its first column in the workbook |
| `table.series_key`, `table.series_member` | Key of the bulk file in `config/sources.yaml` and the member of the archive that holds the series |
| `table.series` | Per series published by census division: its series id, with `{case}` for the code of the case and `{region}` for the code of the region |
| `table.nation`, `table.regions` | The key of the nation, and the code of the nation and of each census division in the series ids |
| `table.quantities` | Per rate, named as the keys of `rates` in the coupling's file: `add` and `subtract` (national rows summed), `per` (the quantity it is divided by, or none), `share` (the series whose share gives a division its part of the national rows) and `unit` |
| `table.households_assumption`, `table.use_per_household_assumption`, `table.floorspace_assumption`, `table.use_per_ft2_assumption` | The sentence of each rate of a census division |

### `coupling_settings`

The settings of the coupling that every pass takes, the same under every strategy (decisions K105, K110, K111 and K112), command `dxsew.runs.strategy`, method note [strategies.md](strategies.md).

| Key | Meaning |
|---|---|
| `matching_basis` | What phase 3 of the coupling compares when it matches a load shape to buildings; written into `pipeline_config.yaml` of a pass |
| `building_assignment` | `mode`, who chooses the building of each customer, and `file`, the name the building list given with `--building-list` takes in the settings folder; written into `pipeline_config.yaml` of a pass |
| `der_sizing` | `service_transformer_cap`, whether the solar and battery of a customer are capped at its service transformer, and `service_transformer_cap_share`, the share of the transformer's kVA the two inverters may reach together; merged into `der_sizing` of `pipeline_config.yaml` of a pass, beside `storage_view` of the strategy. Sentence `der_sizing_assumption`: the share, its source and the stricter public value |
| `protection_devices` | What the fuses, reclosers and relays of a circuit do in the solves of phase 7; written into `pipeline_config.yaml` of a pass. Sentence `protection_devices_assumption`: the devices stay closed in every solve |
| `baseline_review` | `mode` and `voltage_band` of the coupling's baseline review, the repair of a circuit before any adoption; written into `growth.yaml` of a pass. Sentence `baseline_review_assumption`: the repair answers every customer below the low limit of Range A |

### `passes`

The tables of a pass, command `dxsew.runs.collect`, method note [passes.md](passes.md).

| Key | Meaning |
|---|---|
| `source` | Permalink of the coupling's `docs/outputs.md`, which describes the files below |
| `growth_folder`, `catalog_file`, `customers_summary_file` | Folder of the growth plan in a workspace, its catalog of line codes and transformer ratings, and its table of customers |
| `instantiation_folder`, `built_summary_file`, `heating_file`, `heating_summary_file` | Folder of the circuit folders of phase 7, the summary of what network growth built, and the two heating assignment tables |
| `building_count_prefix` | Start of the columns of the heating summary that count buildings per heating group |
| `circuit_data_folder`, `items_file`, `rounds_file`, `line_table_file`, `hosts_file` | Folder of the final solve inside a circuit folder, the built items, the rounds, the line loading table and the table of PV and storage hosts |
| `cars_file` | The car table of a circuit folder |
| `circuit_files` | The `.dss` files of the final solve: `lines`, `transformers`, `loads` |
| `line_steps`, `transformer_steps` | Steps of network growth whose item is a line, and whose item is a transformer |
| `car_groups` | Charging groups of the car table |
| `load_shape_property`, `home_shape_prefix`, `home_segment` | Property of a Load line that names its load shape, the start of a home's load shape name, and the segment name of a home among the hosts |
| `fuel_backup_group` | Heating group of a heat pump that keeps its fuel backup |
| `weight_rule`, `representatives` | Order rule and number of representatives of record whose weights the summary and the substation check use |

### `substation_check`

The peak of every substation and the transformer units it needs, command `dxsew.assembly.substation_check` (decision K90), method note [substation_check.md](substation_check.md).

| Key | Meaning |
|---|---|
| `source` | Permalink of the coupling's `configs/growth.yaml`, the source of the two percentages |
| `substation_limit_percent` | A substation is over when its peak exceeds its rating times this percent |
| `sizing_percent` | The units in all are the peak over the largest unit's kVA times this percent, rounded up |
| `curves_assumption` | The sentence of the summed curves |
| `ratio_sum_tolerance`, `curve_sum_tolerance` | Relative tolerances of the two gates, with their sentence `sum_tolerance_assumption` |

### `costs`

The costs of what a pass builds (decisions K87 to K92 and K113 to K116), commands `dxsew.costs.prices`, `dxsew.costs.list_prices`, `dxsew.costs.items`, `dxsew.costs.tables` and `dxsew.costs.repair`, method note [costs.md](costs.md).

| Key | Meaning |
|---|---|
| `price_file` | Path of the price file from the project root |
| `prices.source_key`, `prices.permalink` | Key of the workbook's download URL in `config/sources.yaml`, and the permalink written in every row of the price file |
| `prices.line_sheet`, `prices.line_columns`, `prices.line_unit_length` | Sheet of lines, its columns, and the length unit of a line price |
| `prices.transformer_sheet`, `prices.transformer_columns` | Sheet of transformers and its columns |
| `prices.line_kinds` | Kind of a line row as the workbook prints it, for a rebuilt and for a new line |
| `prices.constructions` | Construction of a line row for each construction code of the coupling's catalog keys |
| `prices.low_voltage_below_kv` | Voltage below which a line row is low voltage, with its sentence |
| `transformer_price_source` | Source of the price of a service transformer: `disco` (the price file) or `nlr_list` (the list prices of `nlr_list`). `dxsew.costs.tables --transformer-price-source` sets it for one run |
| `nlr_list.file`, `nlr_list.source_key`, `nlr_list.source` | The list price file, the key of the database's download URL in `config/sources.yaml`, and the DOI written in every row of the file |
| `nlr_list.table`, `nlr_list.columns`, `nlr_list.unit` | Table of the database, its columns by the name they take in the file, and the unit of a list price |
| `nlr_list.mountings`, `nlr_list.price_mountings` | Values of the mounting column a median is taken over, and the mountings whose rows together give the price |
| `nlr_list.primary_classes` | Primary voltage classes: lowest and highest line-to-line voltage in kV. Sentences `match_assumption`, `primary_classes_assumption` and `dollar_year_assumption` of the block |
| `escalation` | Index that brings a price to the report year: `item_ppi` or `cpi_u`. `dxsew.costs.tables --escalation` sets it for one run. Sentence `escalation_assumption` |
| `escalation_series` | Per value of `escalation`, the index series of each kind of price (`line`, `feeder`, `transformer`, `regulator`, `regulator_bank`, `substation_unit`) |
| `price_indexes.<series>` | Title, page and annual averages of an index series, for the price year, the other end and the report year; the code computes their ratio |
| `dollar_year` | `price_year` of the DISCO prices, `report_year` of every cost and `other_end_year`, the other end of the price year that is reported. Sentence `dollar_year_assumption` |
| `envelope` | The two ends every wires cost is reported at, with `envelope_assumption` |
| `steps` | Kind of price of each step of network growth: `line`, `feeder`, `transformer`, `regulator`, `regulator_bank` or `none` |
| `line_assumption`, `transformer_assumption`, `rebalance_assumption`, `seasons_assumption` | Sentences of the line rows, the transformer rows, a moved lateral and the larger season |
| `new_feeder` | Phases and level a new feeder is priced at |
| `regulator` | Price of a voltage regulator replaced by a larger one, its dollar year and source, with `regulator_assumption` |
| `regulator_bank.rows`, `regulator_bank.controller` | Price of a new three-phase voltage regulator by voltage and of a new controller, each with its sheet and row of the DISCO workbook (`regulator_bank.source`) |
| `regulator_bank.units_per_bank`, `regulator_bank.unit`, `regulator_bank.unit_class_key` | Units of a whole bank, the unit of its price, and the key of an item's detail that gives the voltage class of its units. Sentence `regulator_bank_assumption` |
| `regulator_bank.comparison` | Values of three utility unit cost guides, with their sources; not used by the code |
| `repair.items_file`, `repair.built_file` | Files of a baseline review folder that `dxsew.costs.repair` reads: the items and the built items. Sentence `repair_assumption` |
| `substation_unit` | Price of a substation transformer unit of `size_mva`, its dollar year and source, with `substation_unit_assumption` |
| `horizon_years`, `timings` | Years over which the wires are paid, and the timings of the payments (the first is the central one), with `timing_assumption` |
| `discount_rates`, `central_rate`, `discount_rate_source` | Real discount rates a year, the one of the report tables and the document it is compared with, with `discount_rate_assumption` |
| `programmes.<kind>.managed_under` | Strategies under which a device of this kind is managed |
| `programmes.<kind>.count_column` | Column of the circuits table of a pass that counts the managed devices |
| `programmes.<kind>.cost_per_device_year` | Programme cost per managed device per year under each strategy, in dollars of the report year; no entry leaves the cost empty. A kind with `options` has none |
| `programmes.homes.option`, `programmes.homes.options` | The option of the home programme the tables of record take, and the options. `dxsew.costs.tables --home-programme` sets the option for one run |
| `programmes.homes.options.<option>.per_device_year_usd`, `per_device_once_usd` | Parts paid each year for each managed home, and parts paid once when a home joins; the code adds the parts |
| `programmes.homes.options.<option>.per_kw_season_usd`, `reduction_column`, `season` | Payment per kW and year, the column of the circuits table of a pass that holds the reduction in kW, and the season whose run is read; without the column the option is empty |
| `programmes.homes.options.<option>.source`, `dollar_year`, `covers`, `leaves_out` | Source of the option, the dollar year of its values, and what it covers and leaves out, with the sentence of the option |
| `programmes.<kind>.source`, `data_source`, `dollar_year` | Source of the cost, its data file and its dollar year, with the sentences of the kind |
| `programme_timing_assumption`, `scaling_assumption` | Sentences of the count of managed devices over the years and of the feeders that are not representatives |
| `reference_strategy` | Strategy the Flex strategies are compared with |
| `report_without` | Representatives whose term is left out of the scope `without`, with `report_without_assumption`; the customers of the area and the peaks of the scope `without` leave out their feeders too |
| `sum_tolerance` | Relative tolerance of the check of the two sums of the area wires cost, with its sentence |

## `config/areas.yaml`

`areas`: a list of areas, each with `name` (in output file names), `states` (postal codes), `rto` (column of the RTO group of the EIA-861 utility data file), `ba_code` (balancing authority code on the EIA-861 sales rows), `ba_prefix` (start of the area's polygon names on the map) and `veto_ignore_marks`.

## `config/units.yaml`

| Key | Meaning |
|---|---|
| `length_km_per_unit` | Kilometres per OpenDSS length unit |
| `bytes_per_gb` | Bytes per decimal gigabyte |
| `kw_per_mw` | Kilowatts per megawatt |
| `earth_radius_km` | Mean radius of the Earth (GRS 80 R1), with its ASSUMPTION sentence |
| `degrees_per_half_turn` | 180 degrees in pi radians |
| `minutes_per_hour`, `hours_per_day` | Calendar facts |
| `minutes_per_point`, `points_per_hour` | 15-minute points of the building files; checked against `minutes_per_hour` |
| `wye_voltage_ratio_squared` | Square of the line-to-line over line-to-neutral voltage of a wye |
| `fips_state_digits` | Digits of a state FIPS code |
| `percent_per_unit` | Percent in one |
| `kva_per_mva` | Kilovolt-amperes per megavolt-ampere |

## `config/runtime.yaml`

| Key | Meaning |
|---|---|
| `download.*` | Tries, timeouts, pauses and chunk size of single downloads |
| `oedi.*` | Timeout, retries, back-off, chunk size and progress steps of the OEDI client |
| `hash_block_bytes` | Block size when a SHA-256 is computed |
| `workers.*` | Default thread and process counts of the commands |
| `chunksize.*` | Tasks per worker call of the readers |
| `bootstrap_block` | Bootstrap resamples held in memory at a time by `dxsew.frame.error_curve`; it changes no figure |
| `relative_floor` | Floor of a denominator in relative differences |
| `nearest_slack_degrees` | Slack when the nearest polygon is chosen |
| `print_width`, `print_rows`, `detail_items`, `pin_status_lines`, `print_paths` | Console and table cell lengths |
| `json_indent`, `yaml_width` | Format of the JSON and YAML files written |
| `names.note_suffix`, `names.texts_key` | Key names that hold the word the scan bans in code |

## `config/scan.yaml`

`scan.forbidden_terms`: region, state and balancing-area names that may not appear as a whole word in any string of the package. The scan test checks that the list holds every name, state, RTO, code and prefix of `config/areas.yaml`.

## `config/local.yaml`

| Key | Meaning |
|---|---|
| `data_root` | The workspace: downloads and generated files, outside the repository |
| `smart_ds_base` | SMART-DS root of the machine, as in the coupling |
| `eulp_metadata_root` | Root of the EULP building metadata |
| `building_files_root` | Folder of the building files `dxsew.fit.buildings` reads, one folder per sector (`buildings.sector_folders`); needed by that command only |
| `coupling_repo` | Clone of the coupling at its pin |
| `coupling_python` | Interpreter that runs the coupling |
| `weather_repo` | Clone of eulp-weather-events at the commit of `config/weather_pin.yaml` |
| `weather_python` | Interpreter with the package installed from that clone |
| `weather_noaa_dirs` | Folders of NOAA Global Hourly files, each as `<year>/<station>.csv` |
| `weather_county_weather_dir` | Folder of the NREL county weather files of the businesses |
| `weather_res_meta`, `weather_com_meta` | Baseline metadata files of the homes and of the businesses, the ones in the base metadata folders |
| `weather_res_upgrade_meta_dir` | Folder of the homes' metadata files of the upgrades other than 0 |

## `config/sources.yaml` and `config/coupling_pin.yaml`

`sources.yaml` lists each downloaded URL under a key (`url`, `found_on`, `found_via`, `documentation`, `retrieved`). `coupling_pin.yaml` holds `repository` and `commit` of the coupling; see [coupling.md](coupling.md).

## `config/weather_pin.yaml`

`repository` and `commit` of the weather package eulp-weather-events, checked before and after every injection; see [weather.md](weather.md).
