# Costs of the passes

dx-sew prices what each pass builds and compares the strategies in cost (decisions K87 to K92 and K113 to K116). The comparison is of wires only: lines, service transformers, voltage regulators and substation transformer units. A Flex strategy also pays the programmes that manage its devices. The code is in `dxsew/costs/`, its settings in the setup block `costs`, its price files in `inputs/disco_prices.csv` and `inputs/nlr_transformer_prices.csv`, and its tests in `tests/regression/test_costs.py` and `tests/regression/test_cost_settings.py`. The strategies are in [strategies.md](strategies.md), the tables of a pass in [passes.md](passes.md) and the substation units in [substation_check.md](substation_check.md).

```
uv run python -m dxsew.costs.prices                       # rebuild the price file from the workbook
uv run python -m dxsew.costs.list_prices                  # rebuild the list price file from the NLR database
uv run python -m dxsew.costs.items --items <pass_items csv> --out <csv>
uv run python -m dxsew.costs.tables --stamp <stamp> --strategy <strategy>=<pass> [--strategy ...] \
    --weights <representatives_real parquet> [--transformer-price-source <source>] \
    [--escalation <rule>] [--home-programme <option>] [--repair <season>=<review folder> ...]
uv run python -m dxsew.costs.repair --stamp <stamp> --review <season>=<review folder> [--review ...] --out <folder>
```

## The three settings

Three settings of the block `costs` decide how the costs are priced. Each has a default in the setup, and `dxsew.costs.tables` can set each for one run on its command line.

| Setting | Values | What it decides |
|---|---|---|
| `transformer_price_source` | `disco` (default), `nlr_list` | The price of a service transformer: the row of the DISCO price file, or the median list price of the database of the National Laboratory of the Rockies (NLR) |
| `escalation` | `item_ppi` (default), `cpi_u` | The index that brings a price from its dollar year to the report year: the producer price index of the item's kind, or the consumer price index for every kind |
| `programmes.homes.option` | `austin` (default), `brattle`, `oncor_per_kw` | The cost of the programme that manages homes |

Every cost table names the settings its rows were priced under, in the columns `transformer_price_source` and `escalation`; the area and the break-even tables also name the option of the home programme, in `homes_programme_option`. `costs_settings_<stamp>.csv` gives the costs under every combination of the three, so no run has to be repeated to see what a setting moves. A setting changes only its own part: the transformer source moves transformer items, the escalation moves every price of the price file by the ratio of its index, and the home programme moves the programme cost of the strategies that manage homes.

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

**Service transformers** (`transformer_assumption`). A unit whose kVA changed is bought `count` times; a parallel unit of the same kVA `count` minus `count_before` times. Under the source `disco` the row is the one of the same phases and kVA whose voltages are nearest, by the sum of the absolute differences of the primary and of the secondary voltage in kV. A kVA with no row takes the next larger kVA. The rows of 150 and 300 kVA stay as the workbook prints them.

Under the source `nlr_list` (`nlr_list.match_assumption`) the price is the median list price of the pole-mounted and pad-mounted units of the NLR table with the same phases, the same kVA and a primary voltage in the same class. The classes are those of `nlr_list.primary_classes`, by line-to-line voltage (`primary_classes_assumption`); the winding voltage of a single-phase unit is taken times the square root of 3. The medians of the pole-mounted and of the pad-mounted units alone are written beside the price, in `list_price_pole` and `list_price_pad`, as NLR's range. An item with no NLR row of its phases, kVA and class keeps the DISCO row; the items table marks it in `price_fallback` and the tables count it in `transformer_fallback_items`. An NLR price is a list price of the equipment alone, with no installation and no dollar year: it takes no escalation factor (`nlr_list.dollar_year_assumption`) and is never used for another kind of item. NLR's data notice, which asks to appear in every copy of the data, is beside the price file, word for word, in `inputs/nlr_transformer_prices_NOTICE.txt`.

**A voltage regulator replaced by a larger one** (step `regulator_rating`) costs `costs.regulator.price_usd` (`regulator_assumption`).

**A line voltage regulator bank that is built** (step `regulator`; `regulator_bank_assumption`) costs the DISCO price of a new three-phase voltage regulator at the voltage nearest to the feeder's (`costs.regulator_bank.rows`) plus one new regulator controller, times its units over `units_per_bank`. A bank of three single-phase units therefore costs the whole sum and a bank of one unit a third of it. The feeder's voltage is the voltage class of the bank's units, which the coupling writes line to neutral in the detail of the item, times the square root of 3. The unit cost guides of three utilities are kept in `costs.regulator_bank.comparison` beside the DISCO rows; the code does not use them.

**Moving a lateral to another phase** is priced at zero (`rebalance_assumption`).

An item with no row, or of a step with no kind, is marked `priced` false with a note and has no cost; the tables count such items in `items_without_price`.

### Formulas

Symbols:

- q: the quantity of an item, metres of line or units;
- p: the printed price of its row, in dollars of the price year per metre or per unit;
- f: the escalation factor of the item's kind: the annual average of the report year (`costs.dollar_year.report_year`) over that of the price's dollar year, in the series `costs.escalation_series` gives the kind under the setting `costs.escalation` (`escalation_assumption`). The dollar year of a price of the DISCO table is `costs.dollar_year.price_year` (`dollar_year_assumption`). A price already in dollars of the report year, such as the replaced regulator or the substation unit, has the factor 1, and an NLR list price takes none;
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

Present value of a payment b made once for each managed device in the year it joins, N / T devices joining each year, and its upper value with every device joining in year 1:

    ramp:  sum over t = 1 to T of b x (N / T) / (1 + r)^t
    upper: b x N / (1 + r)

Difference in cost of the reference strategy against a strategy, with PV_total the present value of the wires, the substation units and the programmes that have a cost, at even timing:

    delta C = PV_total_reference - PV_total_strategy

It is positive when the strategy costs less in all, and `pv_avoided` is its wires and substation part. It equals the present value a Flex strategy avoids less its programme cost.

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
- **Homes.** A managed home is a home whose heat pump keeps its fuel backup or a home with a battery, under a strategy that manages them. Its programme cost is one of the options of `costs.programmes.homes.options`, each with its source, its dollar year, and what it covers and leaves out:
  - `austin`: a payment once when a home joins and a payment for each year it is managed, the customer payments of a utility's thermostat programme (`payment_assumption`). It holds no cost of running the programme.
  - `brattle`: an incentive and a software cost per participant and year, from a study of virtual power plants. Its source keeps the marketing, the start-up cost and the staff of the programme out of these values.
  - `oncor_per_kw`: an incentive per kW of the managed homes' average load reduction over the event hours of the summer day, paid to the company that aggregates the homes (`value_assumption`). It needs the reduction of the managed homes alone, in the column of the circuits table of a pass that the option names in `reduction_column`. The pass tables give the feeder-head curve of a whole circuit, which holds the cars and the homes together, so they hold no such column: the option is then written empty, with its reason in `homes_programme_note`, and the total names the homes in `total_leaves_out`.

  The tables of record take the option `programmes.homes.option`. The area and the break-even tables also give the home programme, the total and the difference in cost under each option. The values of an option are taken as its source prints them, in the dollar year the option states.

The envelope applies to the wires and to the substation units, never to a programme. The escalation applies to prices of equipment, never to a programme.

## The dollar year of the DISCO table

The DISCO workbook states no dollar year and no source for its prices. Its file was added to its repository in January 2022 and last changed in July 2022, so 2022 is the latest year its prices can be in. To find an earlier year, every row of its four sheets (lines, transformers, voltage regulators, control changes) was compared, value by value, with the rows of the same equipment in the two older cost tables of the same laboratory that the NLR record links: the 2019 and the 2017 Distribution System Upgrade Unit Cost Database (their DOIs are in the setup, above `costs.dollar_year`). Their guide says that every cost is in the dollar year of the date listed in its row.

No sheet of the DISCO workbook equals either database. Of its 128 line prices, which are round dollars per foot, 12 are equal to a value of a same kind of line in each database, all in rows dated 2016. One of its two regulator prices is equal to rows dated 2014 and 2016, five of its eight control prices are equal to rows dated 2005 to 2016, and none of its 105 transformer prices is equal to a row of the same kVA. A few equal round numbers do not set a year, so the dollar year stays 2022 as an assumption (`dollar_year_assumption`), and 2018, the year the 2019 database was put together, is reported as the other end: with 2018 every price of the price file is higher by the ratio of the index of 2022 to that of 2018. `costs.price_indexes` holds the annual averages of 2018, 2022 and the report year for each series.

## The repair

The coupling can repair a circuit before any adoption (its baseline review): it runs the steps of network growth on the circuit as staged, for the day of each season, until no limit is over. What it builds is a cost of the network as it is today, whatever the adoption, so it is priced apart from the passes (decision K116, `repair_assumption`).

`dxsew.costs.repair` reads, for each season, the review folder the coupling writes for the feeder: `costs.repair.items_file` (the items, in the columns of the items of network growth), `costs.repair.built_file` (the built items with their feeder) and the circuit files of the repaired circuit. Each item gets the columns a price needs by the rules of the pass items and is priced by the rules above, under the settings of the run. The repair is the sum over both seasons. The larger-season rule is not applied to it: each season's review starts from the same circuit and repairs its own day, and the sum is the decision's rule. The larger-season rule stays for each mix's own growth.

The repair is its own line. `costs_repair_<stamp>.csv` gives it per season and kind of price, then over the seasons, then as one line; `costs_repair_items_<stamp>.csv` gives every item. `dxsew.costs.tables` writes the two tables when it is given `--repair`, and nothing of them enters a mix's cost, a present value, the break-even payment or the difference in cost.

## Tables

`dxsew.costs.tables` writes, with the stamp:

| File | One row per | Holds |
|---|---|---|
| `costs_items_<stamp>.csv` | strategy and built item | The columns of the pass items table, the kind of price, the metres rebuilt and new, the units, the price rows (`<sheet>:<row>`, or the NLR table and its number of rows), the printed price and its unit, `base_cost` in dollars of the report year, `cost_at_<e>` for each envelope end, `priced` and a note; then the two settings, `escalation_series` and `escalation_factor` of the row, `price_fallback`, and under `nlr_list` the `list_rows`, `list_price_pole` and `list_price_pad` |
| `costs_representatives_<stamp>.csv` | strategy, mix and representative | `wires_cost_<season>` and the larger `wires_cost`, `wires_cost_at_<e>`, `weight`, `managed_cars`, `managed_homes`, `customers_under_<season>`, `customers_above_<season>` and the larger of each, `items_without_price`, `transformer_fallback_items` and the two settings |
| `costs_substations_<stamp>.csv` | strategy, mix and substation | `wires_cost` of its feeders, `units_added`, `unit_kva`, `units_cost`, each also `_without`, the two costs at each envelope end and the two settings |
| `costs_area_<stamp>.csv` | strategy, mix, scope, envelope end, timing and discount rate | `wires_cost` and `substation_units_cost` (not discounted), `pv_wires`, `pv_substation_units`, `pv_cars_programme`, `pv_homes_programme` and their upper values, `pv_total`, `pv_total_upper`, `total_leaves_out`, the managed devices, the substation units and the weighted customers under and above the band; then `area_customers` (K), `cost_per_customer` and `pv_cost_per_customer`, and the two peaks `area_peak_kw` and `own_peaks_sum_kw`; then the two settings, `homes_programme_option`, `homes_programme_note`, and for each option of the home programme `pv_homes_programme_<option>` and `pv_total_homes_<option>` |
| `breakeven_<stamp>.csv` | Flex strategy, mix, scope, envelope end and discount rate | `pv_wires_avoided`, `pv_substation_units_avoided`, `pv_avoided`, the managed devices, `break_even_payment` and the sourced programme cost per device per year; then the reliefs `area_peak_relief_kw` and `own_peaks_relief_kw` and the present value avoided per kW of each, `pv_avoided_per_kw_area_relief` and `pv_avoided_per_kw_own_peaks_relief`; then the two settings, `pv_total_reference`, `pv_total`, `total_leaves_out`, `delta_c`, the option of the home programme with its note and its payment made once, and for each option `pv_homes_programme_<option>`, `pv_total_homes_<option>` and `delta_c_homes_<option>` |
| `costs_checks_<stamp>.csv` | strategy, mix and scope | The area wires cost by representatives and by substations and their relative difference, the check that a figure at an envelope end is that end times the figure at 1, whether the wires cost is below, equal to or above that of the reference strategy, the two settings and `transformer_fallback_items` |
| `costs_settings_<stamp>.csv` | strategy, mix, scope, envelope end and combination of the three settings | `wires_cost` and `substation_units_cost` (not discounted), `pv_wires`, `pv_substation_units`, `pv_programmes` (the programmes that have a cost), `pv_total`, `total_leaves_out`, `delta_c` and the note of the home programme, at the first timing and the central discount rate |
| `costs_assumptions_<stamp>.csv` | sentence | Every sentence of the setup blocks `adoption`, `strategies`, `passes`, `substation_check` and `costs`, word for word, with its key |
| `costs_repair_items_<stamp>.csv` (with `--repair`, or `dxsew.costs.repair`) | season and item of the baseline review | The columns of `costs_items`, with `season`, `feeder` and `built_entries` in place of the columns of a pass |
| `costs_repair_<stamp>.csv` (with `--repair`, or `dxsew.costs.repair`) | season and kind of price; then kind over the seasons (season `all`); then one line (season `all`, kind `all`) | `items`, `priced`, `without_price`, the units, the metres rebuilt and new, `base_cost`, `cost_at_<e>` and the two settings |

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
- **One table of installed prices.** The installed prices come from one generic table that states no dollar year and no region; the envelope, the escalation and the other end of the dollar year stand for what it leaves open. The NLR list prices are a second source for service transformers only.
- **List prices are not installed prices.** An NLR list price is a retail price of the equipment alone, drawn from vendor pages by a language model, with no installation, no dollar year and no date. Some classes hold one or two rows, and a class with no row keeps the DISCO row. The costs under `nlr_list` therefore mix a retail equipment price for most transformers with an installed price for the rest and for every line.
- **The price indexes follow equipment.** The producer price indexes of `item_ppi` follow the price of transformers and of wire and cable, while a DISCO price also holds the labour that installs them.
- **Regulator banks at a generic price.** A built regulator bank takes the DISCO price of one new three-phase regulator and one controller whatever the size of its units, and a bank of fewer than three units a share of it. The unit cost guides kept beside it print higher values.
- **The repair is a sum of two seasons.** Each season's review repairs its own day from the same starting circuit, so the repair holds the summer items beside the winter items even where the winter repair would already serve the summer day.
- **Car programme cost above 61 %.** The source of the car programme cost prices no enrolment above 61 % of eligible vehicles. A strategy that manages every car takes the value at 60 %, so its programme cost is a low end (`limit_assumption`).
- **The home programme is a thermostat programme.** A managed home is a home whose heat pump keeps its fuel backup or a home with a battery, and it is costed as one thermostat of a utility programme. The options `austin` and `brattle` hold no cost of running the programme, and `oncor_per_kw` stays empty until a pass table gives the reduction of the managed homes alone. The values are in the dollar year of each source, not in dollars of the report year.
