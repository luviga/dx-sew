# The tables of a pass

A pass is one batch of `dxsew.runs.batch` under one strategy ([strategies.md](strategies.md)): every case of the batch, in every season of the coupling, in every mix. `dxsew.runs.collect` reads the case-season workspaces of a pass and writes its tables (decision K91). The code is in `dxsew/runs/collect.py`, its settings in the setup block `passes`, and its tests, on a small hand-made workspace, in `tests/regression/test_collect.py`.

```
uv run python -m dxsew.runs.collect --stamp <stamp> --name <pass> --runs-root <folder> --batch <batch csv> \
    [--repeat <csv>] [--weights <representatives_real parquet>] [--out <folder>]
```

`--batch` is the batch table of the pass; its cases are taken in its order. `--repeat` is an optional table of case-seasons that were run again after a failed download, with the columns `case`, `season` and `repeat_last_phase_ok`. The tables go to `<data_root>/<output_folder>` unless `--out` names another folder.

## What is read

For each case and season the command reads the workspace `<runs_root>/<case>/<season>/workspace` of DeltaE/dss-eulp-coupling. The file names are those of the coupling's `docs/outputs.md` and sit in the setup block `passes` (`passes.source`):

- the results of phase 8 that `dxsew.runs.results` already reads: the circuit summary, the monitor m2 totals and the load voltage summary (setup block `curves`);
- `growth/network_catalog.json`, the line codes and transformer ratings network growth may use, and `growth/growth_summary.csv`, the customers of the growth plan;
- in `7_circuit_instantiation`: `network_growth_summary.csv` and the two heating assignment tables;
- in each circuit folder, under `ModifiedCircuitData`, the files of the final solve: `network_growth.csv` (one row per built item), `network_growth_rounds.csv` (one row per round), `loading_lines.csv`, `der_hosts.csv`, `Lines.dss`, `Transformers.dss` and `Loads.dss`; and `EVControl/ev_cars.csv`.

A case-season whose batch recorded a failed call gets one row with its failing phase in the circuits and quantities tables, unless the repeat table took it to the last phase. A workspace that cannot be read gets one row with a note.

A call that fails because of the machine, and not because of the feeder or the model, for instance a file path longer than the operating system accepts, is run again with the same code, settings and seeds (decision K94). Both batch tables are kept, that of the pass and that of the run again, and the circuits table marks the cases taken from the run again in its column `repeated`.

## Tables

All file names end in `_<pass>_<stamp>.csv`.

### `pass_circuits`

One row per representative, season and mix: a circuit run.

| Columns | Meaning |
|---|---|
| `pass`, `case`, `season`, `representative`, `mix`, `circuit_folder` | The circuit run. The representative is the feeder folder the workspace's registry gives the circuit |
| `month`, `day`, `building_peak_kw`, `steps`, `max_p_kw`, `max_s_kva`, `p_over_s_at_max_s`, `max_s_step`, `feeder_head_kva`, `max_s_over_head_kva` | The day and the head power, as in `dxsew.runs.results` ([trial.md](trial.md)) |
| `v_pu_min`, `v_pu_max`, `n_loads_below`, `n_loads_above`, `n_load_steps_outside` | Load voltages of the final solve and the loads outside the band |
| `n_loads`, `n_evs`, `n_pv`, `n_storage`, `n_loads_new`, `n_evs_new`, `n_pv_new`, `n_storage_new` | Elements of the circuit, and those of the new customers of the growth plan |
| `heads`, `network_growth_rounds` | Heads of the circuit and the as-needed rounds used |
| `buildings_<group>` | Buildings per heating group (`n_daily_<group>` of the heating summary) |
| `cars_controlled`, `cars_uncontrolled`, `cars` | Rows of the car table per charging group |
| `homes`, `homes_<group>` | Homes, and homes per heating group. A home is a customer whose load shape starts with `passes.home_shape_prefix`; a customer is a load name without its leg number |
| `homes_storage` | Homes that host a battery (`der_hosts.csv`, segment `passes.home_segment`) |
| `homes_fuel_backup_or_storage` | Homes in the heating group `passes.fuel_backup_group` or with a battery, each counted once |
| `head_curve_file` | The file that holds the head curve of the run |
| `failed_phase`, `repeated`, `note` | State of the case-season |

### `pass_curves`

The feeder-head curve of every circuit run after its last round: `pass`, `representative`, `season`, `mix`, `step`, `kw`, `kvar`. One row per step of 15 minutes, from the data rows of the monitor m2 totals (`P_3ph (kW)` and `Q_3ph (kVAr)`); active power is never read from monitor m1 (problem log P6).

### `pass_quantities`

One row per circuit run: the columns of `network_growth_summary.csv` (what network growth built, by kind), and the limits over before and after. `round0_<limit>_over` is the count of the first row of `network_growth_rounds.csv`, the circuit as built before any step; `last_<limit>_over` that of its last row. `last_voltage_low_over` and `last_voltage_high_over` are the customers left under and above the voltage band.

### `pass_items`

One row per built item: the columns of `network_growth.csv` (`round`, `step`, `element`, `was`, `now`, `count_before`, `count`, `length_m`, `kva`, `peak`, `detail`) and what a price needs.

- A line item (`passes.line_steps`): `phases`, `level`, `construction` and `ampacity` of its new line code, read from the run's catalog. The catalog lists each line code under a key `<phases>|<level>|<construction>` with its `normamps`. A code that sits under more than one key takes the key at the level of the line itself in `loading_lines.csv`; `catalog_keys` counts the keys. Nothing is read from an element name.
- `voltage_kv` of a line item: the kV of its first bus. A bus takes the kV of a transformer winding on it; the value then spreads along the lines to every bus not yet set.
- A transformer item (`passes.transformer_steps`): `phases`, and `primary_kv` and `secondary_kv`, the highest and the lowest winding kV of the unit in the circuit's final `Transformers.dss`.

### `pass_customers`

Per representative and season, from `growth_summary.csv`: `homes`, `businesses`, the two growth factors, `new_homes`, `companions`, `new_customers` and `blocks_built`.

### `pass_summary`

Per mix: the circuit runs, the items, the line items and their kilometres, and the transformer units of all circuit runs. With `--weights` it adds the weighted items: for each representative the items of the larger of its seasons, times its weight by real load at `passes.weight_rule` and `passes.representatives`, summed over the representatives.

## Checks across passes

Two passes under different strategies hold the same devices: per representative, season and mix the circuits tables agree in `n_loads`, `n_evs`, `n_pv`, `n_storage`, `n_loads_new` and in the buildings with a heat pump (the sum of `buildings_<group>` over `adoption.heat_pump_groups`). Those buildings are in the same heating group under every strategy, the group with electric backup (decision K103). The passes differ in the cars per charging group and in what network growth built.
