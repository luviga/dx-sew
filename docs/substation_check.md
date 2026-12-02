# The substation check

The substation transformer of a feeder is in no solved circuit of a pass: each run holds one feeder, and the folder it reads as its substation folder holds no substation file. `dxsew.assembly.substation_check` therefore checks the loading of every substation of the frame outside the power flow, per pass and mix, and counts the transformer units it needs (decision K90). The code is in `dxsew/assembly/substation_check.py`, its settings in the setup block `substation_check`, and its tests in `tests/regression/test_substation_check.py`.

```
uv run python -m dxsew.assembly.substation_check --stamp <stamp> --name <pass> --curves <pass_curves csv> \
    --ratings <substation_ratings csv> --real-load <real_load parquet> \
    --representatives <representatives_real parquet> --groups <representatives_groups parquet> \
    [--features <features parquet>]
```

## Inputs

- `substation_ratings_<stamp>.csv` of `dxsew.assembly.substations ratings` ([assembly.md](assembly.md)): per substation its units, its rating and the kVA of its largest unit;
- `real_load_<stamp>.parquet` and `representatives_real_<stamp>.parquet` of `dxsew.frame.real_load` ([representatives.md](representatives.md)): the fitted real load of every feeder, and per representative its real load and its weight;
- `representatives_groups_<stamp>.parquet` of `dxsew.frame.representatives`: the group of every feeder in grouping. The groups and representatives are those of `passes.weight_rule` at `passes.representatives`, the table the weights were built on;
- `pass_curves_<pass>_<stamp>.csv` of `dxsew.runs.collect` ([passes.md](passes.md)): the feeder-head curve of every representative on each season's day, kW and kvar per step;
- with `--features`, `features_<stamp>.parquet` of `dxsew.frame.features` ([groups.md](groups.md)): the frame's `customers` of every feeder in grouping. A feeder in grouping without a row stops the command.

## Rule

1. **Feeder curves.** Every feeder in grouping takes its representative's kW and kvar curve of each season's day, times its ratio: the feeder's fitted real load over the representative's real load (`costs.scaling_assumption`). The ratios of the feeders of a representative add up to its weight.
2. **Substation curves.** A substation's curve is the sum over its feeders, kW and kvar apart. The substation of a feeder is the part of its folder name before `--`. Its peak is the highest apparent power, the root of kW squared plus kvar squared, over the steps of the days of all seasons (`curves_assumption`: feeders of one group on one substation peak together, so the peak is on the high side).
3. **Units.** The units follow `network_growth.substation_units` of the coupling, with the two percentages of its `configs/growth.yaml` copied into the setup (`substation_check.source`):
   - a substation is over when its peak exceeds its rating times `substation_limit_percent`;
   - the units in all are then the peak over (the largest unit's kVA times `sizing_percent`), rounded up, and at least the existing units; a substation that is not over keeps its units;
   - the units added are the difference, each of the largest unit's kVA.
4. A substation with no unit in its files gets no check: `checked` is false and its unit columns are empty.
5. **Peaks of the area.** Per mix, `area_peak_kw` is the largest value over the steps of the sum of every substation's kW curve, the peak of the area; `own_peaks_sum_kw` is the sum over the substations of `peak_kw`, each substation's kW at its own peak. Both are in kW.

Every figure is computed twice. The columns without a suffix hold every representative; the columns ending in `_without` leave out the representatives of `costs.report_without`, whose feeders then add nothing to any curve.

## Outputs

| File | Holds |
|---|---|
| `substation_check_<pass>_<stamp>.csv` | One row per mix and substation of the ratings table: `feeders`, `rating_kva`, `units_existing`, `unit_kva`, the two percentages, `checked`, `peak_kva`, `peak_kw` and `peak_kvar` at the peak, `peak_season`, `peak_step`, `over`, `units_in_all`, `units_added`, and the same with `_without` |
| `substation_ratios_<stamp>.csv` | Per substation and representative: the feeders and the sum of their ratios, and with `--features` the sum of their customers, `customers`. `dxsew.costs.tables` reads it to spread a representative's wires cost over the substations and to count the customers of the area |
| `substation_ratio_gate_<stamp>.csv` | Per representative: its weight, the sum of its feeders' ratios and whether they agree within `ratio_sum_tolerance` |
| `substation_check_gates_<pass>_<stamp>.csv` | Per mix: the largest relative difference, over the steps, between the sum of all substation kW curves and the sum over the representatives of weight times head kW, against `curve_sum_tolerance`; the sum of all ratios and of all weights; the substations and those without a unit; the two peaks of the area `area_peak_kw` and `own_peaks_sum_kw`, each also `_without` (`area_peak_kw` equals `sum_of_substation_kw_at_peak`) |

The command ends with a failure when a gate does not hold.

The cost of the units is in [costs.md](costs.md).
