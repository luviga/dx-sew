# Choice of each customer's building

`dxsew.fit.buildings` gives every customer of the representative feeders one building of the matched set of its load shape, so that the weighted sum of the representatives' hourly curves follows the area's hourly load (decision K111). It sees all cases of a pass at once and writes one building list per case. The coupling runs phases 1 to 3 of each case, this step writes the lists, and the coupling continues from phase 4 with them.

```
uv run python -m dxsew.fit.buildings --cases-root <folder of the cases> --target <hourly target> --weights <weights csv> \
    [--season <name>] [--seed <n>] [--holdout] [--out <folder>] [--inputs <folder>] [--building-files <folder>] \
    [--workers <n>] [--setup <id>]
```

The draws, the caps, the search and the checks are in `dxsew/fit/building_search.py`, which reads no file. The inputs, the outputs and the command are in `dxsew/fit/buildings.py`. Every value of the method is in the block `buildings` of the setup, with its source or its ASSUMPTION sentence; the run copies the sentences into `run.json`.

## 1. Inputs

| Input | Where | What is read |
|---|---|---|
| Cases | `<cases-root>/<case>/<season>/workspace` | A case is a folder that holds a workspace for the season (`buildings.season`, or `--season`). Its representative is the one `Feeder` of its recipe; a recipe with several feeders stops the run. |
| Matched sets | `buildings.workspace_files.matches` | Per load shape (`Source_File`) the buildings phase 3 matched (`Matched_Buildings`), one file per sector. |
| Shape table | `buildings.workspace_files.shape_table` | Per load shape (`Parquet_Name`) of the representative its customers, the sum of `REAL_LOAD_COUNT`, and the one building phase 5b gave it. |
| Recipe | `buildings.workspace_files.recipe` | The representative and its customers, for the check of the totals. |
| Shape averages | `buildings.workspace_files.shape_averages` | `Monthly_Average` of each load shape, for the yearly energy written beside each chosen building. |
| Target | `--target` | Hourly target in MW: the parquet of `dxsew.fit.target` (`cst_hour_ending`, `target_mw`) or a CSV with `hour_ending_cst` or `cst_hour_ending` and `target_mw`. |
| Weights | `--weights` | CSV with `representative` and `weight`. A table with several rows per representative is accepted when the weights of each representative agree. |
| Building files | `<building_files_root>/<sector folder>/<building file>` | The baseline file of every building of the samples: `timestamp` and `out.electricity.total.energy_consumption`. Root: `building_files_root` of `config/local.yaml` or `--building-files`. |
| Metadata | `<eulp_metadata_root>/<buildings.metadata.<sector>.file>` | Yearly electricity of each building and, for homes, heating fuel and heating type. |

A shape without a row in the match files, a shape with more than one building in the shape table, or a shape whose building is outside its matched set stops the run with the case and the shape named.

## 2. Samples and building curves

The search chooses among a sample of each matched set (`buildings.subset`). For a shape with n customers and a matched set of S buildings the sample has min(S, max(minimum, n)) buildings: the building of the shape table and a draw without replacement from the others, in rising order of id. The draw uses the sample seed, so the samples are the same for every run and every seed.

The hourly curve of a building is its 15-minute energy column times `points_per_hour` (kW), summed in file order over the points of each Central Standard Time hour ending by the rule of [fit.md](fit.md) section 1, divided by `points_per_hour` and by `kw_per_mw`. The result is the MW of one customer. The timestamps of every file must equal those of the first file read, and the first file must hold every point of the setup's year. An hour of the target that the files do not cover with all its points is left out of the run. A file that is missing or unreadable, that has other timestamps or that has missing points is listed in `buildings_not_read.csv`, and its building leaves every sample.

The matrix of hourly curves is kept in the inputs folder (`--inputs`, default `<out>/inputs`) with a record of the buildings, the hours and the files' root it was built from. A later run that asks for the same matrix reads it; any other request builds it again. The same folder receives the step's shape table (`shapes.parquet`) and building table (`buildings.csv`) for review.

## 3. Heating classes and reference mix

A home takes the first class of `buildings.heating.classes` whose stated fuel and type both equal the home's `in.heating_fuel` and `in.hvac_heating_type`; the last class states neither and takes every home left. The reference share of a class comes from the Texas row of two state tables of the EIA Residential Energy Consumption Survey 2020 (`buildings.heating.reference`): its homes are the first quantity of its `class_homes` entry less the quantities after it, and its share is its homes over the total. The run computes the shares from the four published numbers every time.

The weighted share of a class is the sum over the homes' shapes of weight times customers on buildings of the class, over the same sum for all classes.

## 4. Start

For seed s, each shape has one random order of its sample.

- Businesses: the customers of a shape are spread over the first min(K, customers, sample size) buildings of its order as evenly as whole numbers allow, the first buildings taking the remainder. K is `buildings.start_buildings`.
- Homes: the shapes are visited in a seeded order. Each customer goes to the heating class that is furthest below its reference share of the weighted customers placed so far, among the classes the shape's sample holds; a tie goes to the class listed first. The customers of a class are spread over its first buildings of the order, at most max(1, round(K x class customers / shape customers)) of them.

## 5. Search

On the fit hours, m(h) is the sum over shapes and buildings of weight x count x building curve, and T(h) the target. The error of an allocation is

```
E = sum T^2 - (sum m T)^2 / sum m^2
```

the squared error that remains after m is multiplied by its least-squares scale. The search visits the shapes in a seeded order, pass after pass. In a shape it evaluates every move of one customer from a building with a count to another building of the sample, makes the move with the lowest E when it lowers E by more than `buildings.minimum_gain` times sum T^2, and repeats until no move of the shape qualifies. It stops when a whole pass makes no move, or after `buildings.time_limit_s` at the end of the shape it is in. The search reads the building curves and the target on the fit hours only.

Two limits hold after every move:

- Heating: the weighted share of every class stays within `buildings.heating.tolerance` of its reference share. A move of weight w from class a to class b is allowed when (W_a - w) / W >= ref_a - tolerance and (W_b + w) / W <= ref_b + tolerance, with W_a the weighted customers of class a and W their total. A move inside one class leaves the mix as it is. A start outside the tolerance stops the run.
- Diversity: no building carries more than cap = ceil(share x n) of a shape's n customers, with `buildings.diversity_share` as the share. A shape whose sample of L buildings cannot meet that cap (L x ceil(share x n) < n) takes cap = ceil(n / L), which uses every building of its sample as evenly as whole numbers allow. Such shapes are counted as below the limit for lack of candidates.

Repair before the first pass: where the start puts more customers on a building than the cap allows, customers move one at a time from the building with the largest count to a building below the cap, among the moves the heating limit allows. For homes the receiving building is of the same class when one is free, otherwise of the free class furthest below its reference, and within the class the one with the lowest E. When the heating limit blocks every such move, one compensating move is made first in another shape of homes, into the class that is short, and the repair retries. Repair moves and compensating moves are counted apart in `run.json`.

## 6. Random draws and seeds

| Draw | Generator | Seed |
|---|---|---|
| Sample of a matched set | `numpy.random.default_rng([seed, crc32("<representative>\|<shape>")])` | `buildings.subset.seed` |
| Order of a shape's sample | the same generator form, one per shape | the run's seed |
| Order in which the start visits the homes' shapes | `numpy.random.default_rng(seed).permutation` | the run's seed |
| Order in which each pass visits the shapes | `numpy.random.default_rng(seed).permutation`, one generator for all passes | the run's seed |

A shape's generator depends on the seed, the representative and the shape name, so a shape's draw is the same whatever the other shapes are. The run's seed is `buildings.seed` unless `--seed` gives another; `buildings.spread_seeds` are the seeds of the runs that show the spread. Two runs with the same seed, inputs and settings write the same bytes, apart from the times in `run.json`, as long as the search stops because no move helps. The sums are floating-point, so equal bytes also need the same numpy and the same order of operations.

## 7. Checks

A run writes nothing when one of these fails; it stops and names the check.

- Every chosen building is in the matched set of its shape.
- The counts of every shape are positive and add up to the shape's customers, and every shape has a building.
- The customers of every representative equal those of its case's recipe.
- The weighted heating shares are within the tolerance of the reference.
- No building is over the cap of its shape.
- Each case's list has the five columns of section 8, names only its representative and passes the three rules of the coupling's reader: every shape of the case listed, every `bldg_id` in its shape's matched set, per shape the counts adding up to the shape's customers.

## 8. Outputs

In `<out>/<series>/`, with `<out>` defaulting to `<data_root>/<output_folder>/buildings` and the series named by `buildings.series_name` (plus `buildings.holdout_suffix` for a hold-out run). A run never writes into a series folder that exists.

| File | Content |
|---|---|
| `allocation.csv` | One row per representative, shape and chosen building, in the order of the search: `representative`, `shape`, `sector`, `bldg_id`, `count`, `building_annual_meta_kwh`, `shape_annual_kwh`, `heat_class` |
| `recipe.csv` | The coupling's recipe of the allocation: `Feeder`, `Parquet_Folder`, `Parquet_File`, `REAL_LOAD_COUNT`, one row per representative, sector and building |
| `lists/<case>.csv` | The list the coupling reads for the case: `representative`, `shape`, `sector`, `bldg_id`, `count`, rows in allocation order. `shape` is the load parquet name of phase 5b's `Parquet_Name`; `sector` is `res` or `com` |
| `area_series.csv` | Per hour: `cst_hour_ending`, `target_mw`, the area series `area_mw`, the scaled series `area_scaled_mw` and `fit_hour` (1 on the hours the search and the scale read) |
| `run.json` | Seed, settings and their ASSUMPTION sentences, hours and fit hours, passes, moves, repair moves, stop reason, the error at the start, after the repair and at the end, the scale, the checks, the scores, the error after each pass, the input files with their SHA-256, and the times |

The area series is the sum over representatives of weight times the representative's hourly curve, each curve being its recipe rows summed row after row. The scale is `fit_common_scale` of `dxsew.fit.weights` on the run's fit hours.

Scores in `run.json`, all on the scaled series against the target, the month of an hour being that of its start:

- `check_peak_error_monthly_mean_abs`: on the check hours (the hours after `fit.last_fit_day` of each month), the mean over the months of |highest model hour - highest target hour| / highest target hour.
- `check_cv_rmse`: on the check hours, the root mean square error over the mean target.
- `peak_error_all_hours_of_month`: for each month of `buildings.holdout_months`, (highest model hour - highest target hour) / highest target hour over every hour of the month.

The SHA-256 of a building file is not taken at each run; `run.json` records the files' root, the buildings read per sector and the SHA-256 of the matrix of hourly curves.

## 9. Hold-out check

`--holdout` removes from the fit hours every hour whose start falls in a month of `buildings.holdout_months`. The search and the scale then read the remaining fit hours only, and the scores of those months show how the choice does where it has seen no hour. The check hours of the two check scores stay the same as in a normal run. A hold-out run is a check; the lists of record come from the run without it.

## 10. Settings

Block `buildings` of the setup, each key described in [configuration.md](configuration.md): the seeds, the season, the workspace files, the sample rule, the start, the sector folders and the building file name, the metadata files and columns, the heating classes with their reference and tolerance, the diversity share, the minimum gain, the time limit, the hold-out months and the series name. `fit.last_fit_day` sets the fit hours. `workers.curves_processes` and `chunksize.buildings` of `config/runtime.yaml` set the reader processes and the files per task. `building_files_root` of `config/local.yaml` names the folder of the building files.

## 11. Known limits

- The sample of a shape and the shape's customers are read from the shape table of phase 5b, so the workspaces this step reads have run through that phase.
- The hours are Central Standard Time hour endings through `dxsew.fit.weights.cst_hour_ending`, as in the fit.
- A run stopped by the time limit depends on the speed of the machine and may differ between two runs.
