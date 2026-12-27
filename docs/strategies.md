# Strategies, adoption levels and the settings of a pass

dx-sew compares strategies in cost (decisions K89 and K91). A strategy is one way of running the devices of a circuit: the cars, the heat pumps and the batteries. A pass is the set of representatives run under one strategy, each in every season and in every mix. This page says what a strategy changes in a run of DeltaE/dss-eulp-coupling (https://github.com/DeltaE/dss-eulp-coupling) and how `dxsew.runs.strategy` writes the settings of a pass. The code is in `dxsew/runs/strategy.py` and its tests are in `tests/regression/test_strategy.py`.

```
uv run python -m dxsew.runs.strategy --strategy <name> --base-settings <folder> \
    --runs-root <absolute folder> --out <folder> --building-list <csv>
```

## Adoption levels

The setup block `adoption` holds the adoption levels of the mixes. They are the same under every strategy, so that two passes differ only in how the devices run, never in how many devices there are. The mix names are those of the coupling's example mixes file (`baseline`, `mixed`, `stress`), which is the source of every level and seed (`adoption.source`).

| | `baseline` | `mixed` | `stress` |
|---|---|---|---|
| Buildings with a heat pump (`heat_pump_share`) | 0 | 0.50 | 0.80 |
| Homes with a car (`ev_perc`) | 0.10 | 0.20 | 0.30 |
| Cars on a Level 2 charger (`ev_lvl2_perc`) | 0.80 | 0.80 | 0.90 |
| Solar and batteries on homes and on commercial loads (`pv_res_perc`, `pv_com_perc`, `storage_res_perc`, `storage_com_perc`) | 0.05 | 0.10 | 0.15 |
| The four seeds (`seed`) | 555 | 555 | 555 |

The sentence of the levels is `adoption.levels_assumption`. The share of buildings with a heat pump is the sum of the two heat pump groups of the example mix: `dm`, a heat pump that keeps its fuel backup, and `un`, a heat pump with electric backup (coupling README, phase 5d).

## Strategies

The setup block `strategies.cases` holds one entry per strategy, with four settings. Three of them differ between strategies, and nothing else does. The fourth, the heating group, is the same under every strategy (decision K103):

| Setting | `reinforce` | `flex_expected` | `flex_limit` |
|---|---|---|---|
| Heating group of every building with a heat pump (`heat_pump_group`) | `un` | `un` | `un` |
| Share of the cars in the controlled group (`ev_controlled_share`) | 0.20 | 0.20 | 1.00 |
| How the controlled cars charge (`ev_control`) | `uncontrolled` | `valley_fill_feeder` | `valley_fill_feeder` |
| The curve a battery's schedule is computed on (`storage_view`) | `building` | `building` | `feeder` |

- `reinforce`: no device follows a grid plan. The controlled group exists but its cars keep their own sessions, because `ev_control` is `uncontrolled`.
- `flex_expected`: the controlled group, the same cars as under `reinforce`, fills the valleys of the feeder's load. The share is the enrolment of the worked example of the managed charging supply curves named by `ev_controlled_share_source`, whose data file prices every enrolment from 1 % to 61 % of eligible vehicles (`strategy_assumption`).
- `flex_limit`: every car is in the controlled group and every battery follows a schedule computed on the feeder's load. Every building with a heat pump uses electric backup, as under `reinforce`, so the strategies differ only in how cars and batteries run.

Each entry carries its sentence in `strategy_assumption`. The coupling keeps at least one car in each of the two groups of a circuit that has two or more cars, so under a controlled share of 1 one car per circuit stays uncontrolled; a report of a pass counts them. The coupling has no setting that switches a battery's schedule off, so under `reinforce` a battery still follows a schedule, computed on the load of its own building.

Network growth runs in every pass with the steps and limits of the base settings folder. A strategy changes the load the network sees, not the rules by which it grows.

## Coupling settings of a pass

The setup block `coupling_settings` holds five settings of the coupling that every pass takes, the same under every strategy (decisions K105, K110, K111 and K112). `matching_basis: annual_energy` makes phase 3 match a load shape to buildings by yearly energy. `building_assignment` with `mode: given` makes phase 4 take the buildings of each customer from the caller's list in place of its own draw. `der_sizing` with `service_transformer_cap: true` and `service_transformer_cap_share` caps the solar and battery inverters of one customer at that share of the kVA of its service transformer and scales a larger set down to the limit (sentence `der_sizing_assumption`). `protection_devices: hold` disables the fuses, reclosers and relays of a circuit before every solve of phase 7, so every load stays supplied and an overload shows as a line or a transformer over its rating (sentence `protection_devices_assumption`). `baseline_review` with `mode: as_needed` and `voltage_band: range_a` repairs each circuit once before any adoption (sentence `baseline_review_assumption`). The command writes the first four into `pipeline_config.yaml` and the fifth into `growth.yaml`. The two keys of `der_sizing` are merged into the `der_sizing` of the base: `storage_view` of the strategy and any other key of the base stay beside them, and a base whose `der_sizing` holds only other keys is no conflict. It copies the list given with `--building-list` into the settings folder under the name of `building_assignment.file`, after checking that its header is `representative,shape,sector,bldg_id,count`; the coupling makes every other check of the list. A base folder that already sets one of the five to another value stops the command before anything is written, and so do a list with another header and a setup without one of the five keys.

## What the command writes

`--base-settings` names a complete settings folder of the coupling (`local.yaml`, `topology_registry.yaml`, `pipeline_config.yaml`, `given_days.csv`, `growth.yaml`), such as the folder of an earlier pass. The command writes three things under `--out` and never overwrites:

1. `mixes_<name>.yaml`, one mix per adoption level, in the form of the coupling's mixes file. `shares` gives the strategy's heat pump group the level's share, the group without a heat pump (`adoption.no_heat_pump_group`) the rest and every other group 0. `ev_split` is `{controlled: <share>, uncontrolled: 1 - <share>}`. The other keys are the level's own, and each key of `adoption.seed_keys` takes `adoption.seed`. The rest of a share is computed in decimal digits, so 1 - 0.8 is written as 0.2.
2. `settings_<name>/`, a settings folder for `run_case.py --settings` (coupling README, "Settings from a caller"):
   - `topology_registry.yaml` and `given_days.csv`: byte copies of the base folder's files;
   - `growth.yaml`: the base folder's file with `case` set to the case of record and the four keys of `rates` set to the rates of the area's census division ([growth.md](growth.md)); every other key and comment stays, and a base file that already sets a rate stops the command. The keys of `baseline_review` are set by the same edit;
   - `local.yaml`: the base keys, with `runs_root` set to the absolute folder given;
   - `pipeline_config.yaml`: the base keys, with `ev_control` and `der_sizing.storage_view` of the strategy and `matching_basis`, `building_assignment`, `der_sizing.service_transformer_cap`, `der_sizing.service_transformer_cap_share` and `protection_devices` of the pass;
   - `buildings.csv`: a byte copy of the building list given;
   - `defaults.yaml`: `mixes_file`, the absolute path of the mixes file. The mixes file sits beside the folder, not in it, because the coupling stops on a `.yaml` file it does not know in a settings folder.
3. `strategy_<name>.json`: the four settings of the strategy, the two sources, the growth rates written with the row of each in the table of rates, the coupling settings written, the building list with its SHA-256, its rows and its customers, the sentences of the adoption levels, of the strategy, of the growth rates and of the coupling settings word for word, and the paths written.

The folders of two strategies written from the same base differ only in `runs_root`, in `defaults.yaml` and in the two keys of the strategy in `pipeline_config.yaml`, `ev_control` and `der_sizing.storage_view`. Their mixes files are equal in every adoption value, share and seed and differ only in `ev_split`.

## Running a pass

A pass is one batch ([trial.md](trial.md), schedule C), with the settings folder of its strategy:

```
uv run python -m dxsew.runs.batch --stamp <stamp> --name <strategy> --settings <out>/settings_<strategy> \
    --case <case.yaml> [--case ...] --log-dir <folder> --min-free-gb <GB>
```

Before a pass, `run_case.py --case <case> --phase pre --dry-run --settings <folder>` shows the key paths the coupling accepted, among them `defaults.yaml: mixes_file` and `pipeline_config.yaml: der_sizing.storage_view, ev_control`.
