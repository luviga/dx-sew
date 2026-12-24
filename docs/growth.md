# Growth rates by census division

A pass runs every circuit at a planning year, a number of years after the data year of its building curves. DeltaE/dss-eulp-coupling (https://github.com/DeltaE/dss-eulp-coupling) grows the customers of a circuit and their electricity use over those years by four yearly rates, set in its `configs/growth.yaml`. The rates of that file are national. dx-sew sets the rates of the census division of each area in their place (decision K110, item 7): West South Central for Texas, Pacific for California and Middle Atlantic for New York. All rates come from the Annual Energy Outlook 2026 (AEO2026) of the U.S. Energy Information Administration (EIA), https://www.eia.gov/outlooks/aeo/.

This page says what the four rates are, what AEO2026 publishes by census division and what it does not, how a division rate is computed, and how the rates reach the settings of a pass. The code is in `dxsew/runs/growth_rates.py` and `dxsew/runs/strategy.py`, the settings in the setup block `growth_rates`, the rates in `inputs/aeo2026_growth_rates.csv`, and the tests, on made-up tables, in `tests/regression/test_growth_rates.py`.

```
uv run python -m dxsew.runs.growth_rates [--copies <folder>]
```

## The four rates

The quantities and their names are those of the keys `rate_cases` and `rates` of the coupling's file.

| Rate | What grows by it | National rows of AEO2026 |
|---|---|---|
| `households` | The number of home customers | Table 4, Households: Single-Family + Multifamily + Mobile Homes |
| `use_per_household` | The electricity use of a home | Table 4, Electricity, Gross End-use Electricity Consumption, over the households |
| `floorspace` | The number of business customers | Table 5, Total Floorspace, Total |
| `use_per_ft2` | The electricity use of a business | Table 5, Electricity, Gross End-use Electricity Consumption less Data Center Servers, over the floorspace |

A rate is the average yearly change of its quantity between two years:

```
rate = ((value of end_year / value of start_year) ^ (1 / (end_year - start_year)) - 1) x 100
```

in percent a year, rounded to `decimals` decimals. The years, the rounding and the rows are those of the coupling's file, so the national rates of the table equal its `rate_cases`; a test holds them to it. Electricity for electric vehicle charging is a row of its own in both tables and is in neither use rate, because the coupling adds the cars itself. Data center servers are left out of `use_per_ft2` for the reason the coupling's file gives: no building type of its commercial buildings is a data center.

## Cases

AEO2026 has a Counterfactual Baseline case and side cases. As in the coupling's file, `low` is the Low Economic Growth case, `moderate` the Counterfactual Baseline case and `high` the High Economic Growth case. A pass takes the rates of `growth_rates.case`, the case of record; `growth_rates.sensitivity_cases` names the cases kept beside it as sensitivities. The table holds the three cases for every region.

## What AEO2026 publishes by census division

| Quantity | For the nation | By census division |
|---|---|---|
| Households, in all and by type | Table 4, every case | not published |
| Residential gross end-use electricity | Table 4, every case | not published |
| Commercial floorspace | Table 5, every case | not published |
| Commercial gross end-use electricity | Table 5, every case | not published |
| Electricity of data center servers | Table 5, every case | not published |
| On-site generation for own use, residential and commercial | Tables 4 and 5, every case | not published |
| Purchased electricity for residential use and for commercial use, without electric vehicle charging | Table 2, every case | Tables 2.1 to 2.9 |
| Population | Table 2, every case | Tables 2.1 to 2.9 |
| Nonfarm employment | Table 20, every case | Tables 23.1 to 23.9 |

Tables 4 and 5 have no version by census division, and no series of the outlook names households, floorspace, gross end-use electricity, on-site generation or data center servers for a division. EIA publishes the tables by division as workbooks for the Counterfactual Baseline only (the supplemental tables listed on https://www.eia.gov/outlooks/aeo/tables_ref.php). For the side cases it publishes workbooks of the national tables (https://www.eia.gov/outlooks/aeo/tables_side_xls.php); their series by division are in the bulk file of EIA's open data, https://www.eia.gov/opendata/bulkfiles.php, which holds every series of every case. dx-sew therefore reads the national rows from the workbooks of Tables 4 and 5 of each case, and the series by division from the bulk file.

## The rate of a census division

Since no row of the four rates exists by division, a division takes its share of each national row, year by year. The share is the division's part of the nation in the nearest series that AEO2026 does publish by division:

```
quantity of the division in a year = national quantity in that year x (series of the division / series of the nation) in that year
```

| Rate | National quantity | Series of the share | Sentence |
|---|---|---|---|
| `households` | Households | Population | `growth_rates.table.households_assumption` |
| `use_per_household` | Residential gross end-use electricity, over the division's households | Purchased electricity for residential use | `growth_rates.table.use_per_household_assumption` |
| `floorspace` | Total commercial floorspace | Nonfarm employment | `growth_rates.table.floorspace_assumption` |
| `use_per_ft2` | Commercial gross end-use electricity less data center servers, over the division's floorspace | Purchased electricity for commercial use | `growth_rates.table.use_per_ft2_assumption` |

The rate of the division then follows from its two values by the formula above. Three things hold by construction: the quantities of the nine divisions add up to the nation's in every year, the nation's own rows are untouched, and a division whose share does not change has the nation's rate.

Each of the four rules is an ASSUMPTION, written with its consequence in the setup:

- **Households.** The persons per household of every division change at the nation's pace.
- **Use per household.** Purchased electricity leaves out on-site generation for own use, which AEO2026 gives for the nation only. A division that adds rooftop solar faster than the nation gets a use per household that is too low. This matters most for the Pacific division.
- **Floorspace.** The floorspace per job of every division changes at the nation's pace. Population is the other series published by division; employment is taken because commercial buildings house jobs.
- **Use per square foot.** The purchased electricity of a division holds that of its own data centers, while the national quantity leaves data center servers out. A division that gains data centers faster than the nation gets a use per square foot that is too high.

To show what the rules do, each division row of the table also carries `rate_percent_series_alone`: the rate of the division's own series with no national row, that is of population, of purchased residential electricity per person, of nonfarm employment, and of purchased commercial electricity per job.

The rates of one census division stand for every circuit of an area (`growth_rates.division_assumption`). AEO2026 gives no value below census division, and a division holds more than the area: West South Central is Arkansas, Louisiana, Oklahoma and Texas.

## The division of each area

| Area of `config/areas.yaml` | State | Census division | Key in the table | Setup |
|---|---|---|---|---|
| ERCOT | Texas | West South Central | `west_south_central` | `ercot_2018` |
| CAISO | California | Pacific | `pacific` | none yet |
| NYISO | New York | Middle Atlantic | `middle_atlantic` | none yet |

The divisions and their states are those of the U.S. Census Bureau, https://www2.census.gov/geo/docs/maps-data/maps/reg_div.txt. A setup names its division in `growth_rates.division`. The table already holds the nine divisions, so a new setup needs no new download.

## The table of rates

`dxsew.runs.growth_rates` downloads the seven files named in `growth_rates.table` by their keys of `config/sources.yaml` (the workbooks of Tables 4 and 5 of the three cases and the bulk file), or reads local copies from the folder given with `--copies`, each named by its key and the extension of its address. It writes `inputs/aeo2026_growth_rates.csv`, one row per region (the nation and the nine divisions), case and quantity:

| Column | Meaning |
|---|---|
| `region`, `case`, `quantity` | The nation (`united_states`) or a census division, the case, and one of the four rates |
| `method` | `published` for the nation, `share_of_nation` for a division |
| `start_year`, `end_year`, `value_start`, `value_end`, `unit` | The two years and the value of the quantity in each |
| `rate_percent` | The rate before rounding |
| `rate_percent_rounded` | The rate a pass takes |
| `rate_percent_series_alone` | A division only: the rate of its own series, with no national row |
| `inputs`, `file`, `sheet`, `cell` | Every value read, in the same order in the four columns, parts joined by a semicolon: its name, the address of its file, the sheet of the workbook or the member of the bulk file, and the two cells of the workbook or the series id followed by the two years |

A national row is found in its workbook by the code of its first column, and the two years by the header row, so `cell` is read from the workbook and not typed. The sheet of a workbook carries the name of EIA's model run. Numbers are written with `written_digits` significant digits, so two runs on the same files write the same bytes. The bulk file prints its values with six decimals, so a division rate before rounding can differ in its last digits from one computed on the workbooks by division.

## The growth file of a pass

`dxsew.runs.strategy` writes the settings folder of a pass from a base folder ([strategies.md](strategies.md)). Its `growth.yaml` is the base folder's file with two changes:

- `case` is set to `growth_rates.case`;
- the four keys of `rates` are set to the rounded rates of `growth_rates.division` in that case, read from the table file.

The line of `case` and the entries of `rates` are replaced where they stand, or added at the end when the base file has none, with one comment line that names the division, the case and the table file. Every other key and every comment of the base file stays; the command checks this on the written text. A base file that already sets a rate stops the command, and nothing is written. The coupling takes a number set under `rates` in place of that rate of the case (the comment above `rates` in its `configs/growth.yaml`), so with the four keys set a pass grows by the division's rates.

`strategy_<name>.json` records the division, the case, the table file, each rate written with its row in the table file (the header is row 1), and the sentences of the block `growth_rates` word for word.

With `--growth-division <region>` the command writes the rates of another region of the table for that run only, as a sensitivity (decision K117). The passes of record take `growth_rates.division`; `growth_rates.sensitivity_divisions` lists the regions the option accepts, `united_states` (the nation, whose rates are those of the coupling's file) in the setup of record. The comment line above `rates` and `strategy_<name>.json` then name the region written. A region the setup does not list stops the command before anything is written, and without the option nothing changes.

## Limits

- The four rules above. Each is the nearest published series, not a published value of the quantity.
- The rates are averages over the 25 years from 2025 to 2050 and are applied to every growth year, as in the coupling's file.
- Other projections, such as the household projections of a state demographer or the load forecast of a system operator, are not in the table.
