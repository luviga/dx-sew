# Costs of the passes

dx-sew prices what each pass builds and compares the strategies in cost (decisions K87 to K92). The comparison is of wires only: lines, service transformers, voltage regulators replaced by a larger one and substation transformer units. A Flex strategy also pays the programme that manages its devices. The code is in `dxsew/costs/`, its settings in the setup block `costs`, its price file in `inputs/disco_prices.csv`, and its tests in `tests/regression/test_costs.py`. The strategies are in [strategies.md](strategies.md), the tables of a pass in [passes.md](passes.md) and the substation units in [substation_check.md](substation_check.md).

```
uv run python -m dxsew.costs.prices                       # rebuild the price file from the workbook
uv run python -m dxsew.costs.items --items <pass_items csv> --out <csv>
uv run python -m dxsew.costs.tables --stamp <stamp> --strategy <strategy>=<pass> [--strategy ...] \
    --weights <representatives_real parquet>
```

## The price file

One base price table is used, the generic cost table of NREL DISCO (decision K88). `dxsew.costs.prices` downloads the workbook at the commit named by `costs.prices.permalink` (the download URL is the entry `disco_cost_database` of `config/sources.yaml`) and writes `inputs/disco_prices.csv`. Anyone can rebuild the file with the same command; `--workbook <file>` reads a local copy.

The file holds one row per row of the workbook that an item can take:

- every row of the sheet `lines`, both kinds (`new_line` and `reconductored_line`) and every number of phases;
- every row of the sheet `transformers` whose secondary voltage is below its primary voltage. Rows with equal voltages are voltage regulators and are left out.

| Column | Meaning |
|---|---|
| `category` | `line` or `transformer` |
| `kind` | For a line, the upgrade type as printed |
| `phases` | Phases as printed |
| `voltage_kv` | Voltage of a line; primary voltage of a transformer |
| `secondary_kv` | Secondary voltage of a transformer |
| `ampacity` | Ampere rating of a line |
| `kva` | Rated kVA of a transformer |
| `construction` | `overhead` or `underground`, for a line |
| `price` | The price as the workbook holds it, not rounded |
| `unit` | `USD/m` for a line (the workbook prints its line prices in the column `cost_per_m`, in `USD`), `USD/unit` for a transformer as printed |
| `source` | The permalink of the workbook |
| `sheet`, `row` | Sheet and row number of the price cell, the header being row 1 |

The tests open no network. They check that every row of the file has a price, a unit, the permalink, a sheet and a row.

A line row is low voltage when its voltage is below `costs.prices.low_voltage_below_kv` and medium voltage otherwise (`low_voltage_below_kv_assumption`).

## The price of an item

`dxsew.costs.items` prices the rows of `pass_items_<pass>_<stamp>.csv`. The level, phases, construction and ampacity of a line item come from its new line code in the catalog of its run, never from element names ([passes.md](passes.md)). The setup key `costs.steps` gives the kind of each step of network growth.

**Lines** (`line_assumption`). A line item has a length L in metres, the number of circuits before, `count_before`, and after, `count`, and an old and a new line code.

- When the line code changed, the line is rebuilt: L times `count_before` metres at the price of the `reconductored_line` row.
- Every added circuit is a second circuit, priced as a new line of its level, phases, construction and length: L times (`count` minus `count_before`) metres at the price of the `new_line` row. A line that changes its code and gains a circuit pays both parts.
- The row is the one of the item's kind, level, phases and construction with the smallest ampacity at or above the ampacity of the new line code, or the row of the largest ampacity when none is above. Among rows of equal ampacity it is the row whose voltage is nearest to the voltage of the line, the first in file order on a tie.

**A new feeder** is priced as a new three-phase medium-voltage line of its length (`costs.new_feeder`), with the construction and ampacity of its line code.

**Service transformers** (`transformer_assumption`). A unit whose kVA changed is bought `count` times; a parallel unit of the same kVA `count` minus `count_before` times. The row is the one of the same phases and kVA whose voltages are nearest, by the sum of the absolute differences of the primary and of the secondary voltage in kV. A kVA with no row takes the next larger kVA. The rows of 150 and 300 kVA stay as the workbook prints them.

**A voltage regulator replaced by a larger one** (step `regulator_rating`) costs `costs.regulator.price_usd` (`regulator_assumption`).

**Moving a lateral to another phase** is priced at zero (`rebalance_assumption`).

An item with no row, or of a step with no kind, is marked `priced` false with a note and has no cost; the tables count such items in `items_without_price`.

### Formulas

Symbols:

- q: the quantity of an item, metres of line or units;
- p: the printed price of its row, in dollars of the price year per metre or per unit;
- f: the dollar-year factor, the index value of `costs.dollar_year.report_year` over that of `price_year` (`dollar_year_assumption`). It applies to the prices of the price file. A price already in dollars of the report year, such as the regulator or the substation unit, takes no factor;
- e: an envelope end, one of `costs.envelope` (`envelope_assumption`);
- C: a wires cost, the sum of item costs;
- T: the horizon in years, `costs.horizon_years`;
- r: the discount rate a year in real terms, one of `costs.discount_rates` (`discount_rate_assumption`);
- t: a year, from 1 to T;
- c: a programme cost per managed device per year;
- N: the managed devices of the year-T run;
- K: the customers of the area in a scope;
- P: a peak of the area in kW, either of the two of the substation check.

Cost of an item at the envelope end e:

    cost = q x p x f x e

Present value of wires C paid in equal parts (`timing_assumption`), and its two bounds:

    even:  sum over t = 1 to T of (C / T) / (1 + r)^t
    early: C / (1 + r)
    late:  C / (1 + r)^T

Present value of a programme whose count of managed devices rises in a straight line (`programme_timing_assumption`), and its upper value with N in every year:

    ramp:  sum over t = 1 to T of c x N x (t / T) / (1 + r)^t
    upper: sum over t = 1 to T of c x N / (1 + r)^t

Break-even payment of a Flex strategy, in dollars per managed device per year:

    payment = (PV_reference - PV_flex) / (sum over t = 1 to T of N x (t / T) / (1 + r)^t)

PV_reference and PV_flex are the present values of the wires and of the substation units, at even timing, under the reference strategy (`costs.reference_strategy`) and under the Flex strategy. N counts the managed cars plus the managed homes. Under a strategy that manages only cars it is a payment per managed car. The payment is what a programme could spend on each managed device each year and still cost no more than the wires it avoids.

Cost per customer, not discounted and as present value, with C_units the cost of the substation units:

    per customer:    (C + C_units) / K
    PV per customer: (PV_wires + PV_units) / K

It holds no programme cost. The cell stays empty when K is missing, zero or below.

Peak relief of a Flex strategy, for each of the two peaks, and the present value avoided per kW of relief:

    relief:     P_reference - P_flex
    per kW:     (PV_reference - PV_flex) / relief

The value per kW stays empty where the relief is zero or below or the present value avoided is zero or below.

## From items to the area

1. **Representative.** The wires cost of a circuit run is the sum of the costs of its items. A representative's cost in a mix is the larger of its summer and its winter cost (`seasons_assumption`). Its managed devices and its customers left outside the voltage band take the larger of the seasons in the same way.
2. **Feeders that are not representatives** (`scaling_assumption`). A feeder's cost is its representative's times the feeder's ratio, the feeder's fitted real load over the representative's real load. The ratios of a representative's feeders add up to its weight ([representatives.md](representatives.md)).
3. **Substation.** The wires cost of a substation is the sum over its feeders. Its transformer units come from the substation check; a unit costs `costs.substation_unit.price_usd` times its MVA over `size_mva` (`substation_unit_assumption`).
4. **Area.** An area sum is the sum over the representatives of value times weight: the wires cost, the managed devices, the customers outside the band. The substation units are summed over the substations. The area wires cost taken over the representatives equals the one taken over the substations within `costs.sum_tolerance`; `costs_checks_<stamp>.csv` records both.

Every area figure is given twice, in the column `scope`: `all` holds every representative, and `without` leaves out the term of the representatives of `costs.report_without` (`report_without_assumption`). No weight changes; in the substation check their feeders add nothing to a substation's curve.

5. **Customers of the area.** K is the sum of the frame's `customers` column (`features_<stamp>.parquet` of `dxsew.frame.features`) over the feeders in grouping, which the substation check writes per substation and representative in the column `customers` of `substation_ratios_<stamp>.csv`. In the scope `without` the feeders whose representative is in `costs.report_without` are left out, by the same rule as their curves. K is the same in every strategy and mix.
6. **Peaks of the area.** Per strategy, mix and scope the substation check gives two peaks in kW: `area_peak_kw`, the largest value over the steps of the sum of every substation's kW curve, and `own_peaks_sum_kw`, the sum over the substations of each one's kW at its own peak ([substation_check.md](substation_check.md)). The first is at most the second when every substation's kW at its peak is its highest kW.

## Programmes

The setup block `costs.programmes` names, per kind of managed device, the strategies under which it is managed, the column of the circuits table that counts it and the programme cost per device per year.

- **Cars.** A managed car is a car of the controlled group. The cost per managed car per year comes from the managed charging supply curves named by `source` and `data_source`, at the participation level of the strategy, in dollars of the report year. It is held at its first-year value over the horizon (`held_assumption`, `limit_assumption`).
- **Homes.** A managed home is a home whose heat pump keeps its fuel backup or a home with a battery, under a strategy that manages them. When the setup holds no cost per managed home, the tables leave the home programme empty, the total names it in `total_leaves_out`, and the break-even payment stands alone.

The envelope applies to the wires and to the substation units, never to a programme.

## Tables

`dxsew.costs.tables` writes, with the stamp:

| File | One row per | Holds |
|---|---|---|
| `costs_items_<stamp>.csv` | strategy and built item | The columns of the pass items table, the kind of price, the metres rebuilt and new, the units, the price rows (`<sheet>:<row>`), the printed price and its unit, `base_cost` in dollars of the report year, `cost_at_<e>` for each envelope end, `priced` and a note |
| `costs_representatives_<stamp>.csv` | strategy, mix and representative | `wires_cost_<season>` and the larger `wires_cost`, `wires_cost_at_<e>`, `weight`, `managed_cars`, `managed_homes`, `customers_under_<season>`, `customers_above_<season>` and the larger of each, `items_without_price` |
| `costs_substations_<stamp>.csv` | strategy, mix and substation | `wires_cost` of its feeders, `units_added`, `unit_kva`, `units_cost`, each also `_without`, and the two costs at each envelope end |
| `costs_area_<stamp>.csv` | strategy, mix, scope, envelope end, timing and discount rate | `wires_cost` and `substation_units_cost` (not discounted), `pv_wires`, `pv_substation_units`, `pv_cars_programme`, `pv_homes_programme` and their upper values, `pv_total`, `pv_total_upper`, `total_leaves_out`, the managed devices, the substation units and the weighted customers under and above the band; then `area_customers` (K), `cost_per_customer` and `pv_cost_per_customer`, and the two peaks `area_peak_kw` and `own_peaks_sum_kw` |
| `breakeven_<stamp>.csv` | Flex strategy, mix, scope, envelope end and discount rate | `pv_wires_avoided`, `pv_substation_units_avoided`, `pv_avoided`, the managed devices, `break_even_payment` and the sourced programme cost per device per year; then the reliefs `area_peak_relief_kw` and `own_peaks_relief_kw` and the present value avoided per kW of each, `pv_avoided_per_kw_area_relief` and `pv_avoided_per_kw_own_peaks_relief` |
| `costs_checks_<stamp>.csv` | strategy, mix and scope | The area wires cost by representatives and by substations and their relative difference, the check that a figure at an envelope end is that end times the figure at 1, and whether the wires cost is below, equal to or above that of the reference strategy |
| `costs_assumptions_<stamp>.csv` | sentence | Every sentence of the setup blocks `adoption`, `strategies`, `passes`, `substation_check` and `costs`, word for word, with its key |

The customers left outside the band are those of the last round of network growth: `voltage_low_over` and `voltage_high_over` of the last row of `network_growth_rounds.csv`. They are reported beside every cost, because the strategies are run on the circuits as staged and no step holds the voltage (decision K92).

When a Flex strategy costs more in wires than the reference, the tables show it as it is: the avoided value and the break-even payment are then negative.

## Known limitations

These are limits of the method. They hold for every setup run this way.

- **Voltage is reported, not fixed.** Reinforce acts on current limits: it rebuilds lines and service transformers over their rating. It builds no voltage regulator, because the folder a run reads as its substation folder holds no substation circuit file and the regulator step then never applies. Customers can stay outside the voltage band after the last round, so the voltage left is reported for every strategy beside its cost.
- **A load the line ratings do not flag.** One representative carries a winter load that its medium-voltage circuit cannot hold within the voltage band, while its line ratings show no line over its limit. A method that acts on current limits builds little there, and customers stay outside the band on that feeder. The area figures are therefore also given without it (`costs.report_without`).
- **Low voltage understates the build.** The loads of the coupling draw less than their demand when their voltage is far under the band. A circuit left at very low voltage therefore carries less current than its demand would, and the build priced for it is understated.
- **No check of the starting state.** No step checks the state a circuit starts network growth from. A first solve far outside any physical state is answered by network growth as if it were real, for instance with a very large number of parallel circuits on one line; the area figures are also given without such a representative (`costs.report_without`).
- **No check of the longest path.** No step checks, before a pass starts, the longest file path a run will write. A run whose path is longer than the operating system accepts fails, and the call is run again ([passes.md](passes.md)).
- **Line ratings above their conductors.** Some line codes of the SMART-DS release carry an ampere rating higher than the rating of the conductor their name gives. A line on such a code is flagged later than its conductor would be, and its rebuilt line is priced at the row of the printed rating.
- **Solar size is not capped by the service rating.** The mixes size solar from the roof and the annual use of a building, with no cap at the rating of the service transformer or of the service line. Midday export can load a service transformer beyond what a utility would connect without a study. Storage is sized the same way, from the building and not from the service it is connected to.
- **Substation regulators are outside the runs.** The substation transformer and its regulator are in no solved circuit. The source of each circuit is held at a fixed voltage, and the substation units are counted by a check on summed curves ([substation_check.md](substation_check.md)).
- **No residual value.** The equipment built by year T has years of life left at the end of the horizon. No residual value is counted, so strategies that build more look more expensive than a life-cycle count would show.
- **Energy and capacity value are left out.** Managed charging, a heat pump that keeps its fuel backup and a battery schedule also change the energy bought and the capacity needed upstream. Only wires and programme costs are counted, and the cost of the devices themselves is left out.
- **One price table.** The prices come from one generic table that states no dollar year and no region; the envelope and the dollar-year factor stand for what it leaves open.
- **Car programme cost above 61 %.** The source of the car programme cost prices no enrolment above 61 % of eligible vehicles. A strategy that manages every car takes the value at 60 %, so its programme cost is a low end (`limit_assumption`).
- **No programme cost for managed homes.** No source sets a programme cost per managed home, so the home programme stays empty in the tables and the total leaves it out (`total_leaves_out`).
