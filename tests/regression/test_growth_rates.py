"""The growth rates by census division and the growth file of a pass, on made-up tables (decision K110)."""

import copy
import io
import json
import zipfile

import openpyxl
import pandas as pd
import pytest
import yaml

from dxsew import config
from dxsew.runs import growth_rates, strategy
from dxsew.sources import load_sources

YEARS = (2025, 2050)
SPAN = 25
MEMBER = "SERIES.txt"
QUANTITIES = {
    "households": {"add": ["single", "multi", "mobile"], "subtract": [], "per": None, "share": "population",
                   "unit": "million households"},
    "use_per_household": {"add": ["home_electricity"], "subtract": [], "per": "households",
                          "share": "home_purchases", "unit": "use per household"},
    "floorspace": {"add": ["floorspace"], "subtract": [], "per": None, "share": "jobs", "unit": "billion square feet"},
    "use_per_ft2": {"add": ["business_electricity"], "subtract": ["servers"], "per": "floorspace",
                    "share": "business_purchases", "unit": "use per square foot"},
}
RULE = {
    "start_year": YEARS[0], "end_year": YEARS[1], "decimals": 2, "written_digits": 10,
    "cases": {"middle": {"label": "Middle", "series_code": "MID", "tables": {"homes": "k1", "businesses": "k2"}},
              "flat": {"label": "Flat", "series_code": "FLT", "tables": {"homes": "k3", "businesses": "k4"}}},
    "national_rows": {"single": {"table": "homes", "code": "R:single"}, "multi": {"table": "homes", "code": "R:multi"},
                      "mobile": {"table": "homes", "code": "R:mobile"},
                      "home_electricity": {"table": "homes", "code": "R:electricity"},
                      "floorspace": {"table": "businesses", "code": "C:floorspace"},
                      "business_electricity": {"table": "businesses", "code": "C:electricity"},
                      "servers": {"table": "businesses", "code": "C:servers"}},
    "series_key": "k5", "series_member": MEMBER,
    "series": {"population": "S.{case}.POP_{region}", "home_purchases": "S.{case}.RES_{region}",
               "jobs": "S.{case}.EMP_{region}", "business_purchases": "S.{case}.COM_{region}"},
    "nation": "nation", "regions": {"nation": "ALL", "north": "N", "south": "S"},
    "quantities": QUANTITIES,
}
# Made-up national rows (start, end) and made-up series per region (start, end).
HOMES = {"R:single": (60.0, 70.0), "R:multi": (30.0, 40.0), "R:mobile": (10.0, 15.0), "R:electricity": (5.0, 6.0)}
BUSINESSES = {"C:floorspace": (100.0, 150.0), "C:electricity": (6.0, 9.0), "C:servers": (1.0, 3.0)}
FLAT_BUSINESSES = {**BUSINESSES, "C:floorspace": (100.0, 99.99)}
SERIES = {"POP": {"ALL": (300.0, 360.0), "N": (100.0, 100.0), "S": (200.0, 260.0)},
          "RES": {"ALL": (4.0, 5.0), "N": (1.0, 1.0), "S": (3.0, 4.0)},
          "EMP": {"ALL": (150.0, 180.0), "N": (50.0, 45.0), "S": (100.0, 135.0)},
          "COM": {"ALL": (5.0, 8.0), "N": (2.0, 2.0), "S": (3.0, 6.0)}}


def workbook(title, rows, years=YEARS):
    """A made-up national workbook: two lines of titles, a header with the years, one row per code."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append([None, "A made-up table"])
    sheet.append([None, "Key Indicators", years[0], 2030, years[1]])
    sheet.append([None, "Households (millions)"])
    for code, (start, end) in rows.items():
        sheet.append([code, f"label of {code}", start, "between", end])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def bulk_file(series, member=MEMBER):
    """A made-up bulk file: one JSON line per series, newest year first, and one category line."""
    lines = [json.dumps({"series_id": name, "name": "made up",
                         "data": [[str(year), value] for year, value in sorted(values.items(), reverse=True)]})
             for name, values in series.items()]
    lines.append(json.dumps({"category_id": "1", "name": "a category", "childseries": list(series)}))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(member, "\n".join(lines) + "\n")
    return buffer.getvalue()


def made_up_series(codes=("MID", "FLT")):
    return {f"S.{case}.{name}_{region}": dict(zip(YEARS, values))
            for case in codes for name, regions in SERIES.items() for region, values in regions.items()}


def made_up_books():
    return {"middle": {"homes": {"url": "https://example.org/middle/homes", "content": workbook("mid.run", HOMES)},
                       "businesses": {"url": "https://example.org/middle/businesses",
                                      "content": workbook("mid.run", BUSINESSES)}},
            "flat": {"homes": {"url": "https://example.org/flat/homes", "content": workbook("flat.run", HOMES)},
                     "businesses": {"url": "https://example.org/flat/businesses",
                                    "content": workbook("flat.run", FLAT_BUSINESSES)}}}


def made_up_table():
    series = {"url": "https://example.org/bulk", "content": bulk_file(made_up_series())}
    return growth_rates.build(made_up_books(), series, RULE, 100)


def rate(start, end):
    return ((end / start) ** (1 / SPAN) - 1) * 100


def row_of(table, region, case, quantity):
    rows = table[(table["region"] == region) & (table["case"] == case) & (table["quantity"] == quantity)]
    assert len(rows) == 1
    return rows.iloc[0]


def test_the_rate_is_the_average_yearly_change_in_percent():
    assert growth_rates.annual_rate(100.0, 200.0, 10, 100) == pytest.approx(7.177346253629313, abs=1e-12)
    assert growth_rates.annual_rate(200.0, 100.0, 10, 100) == pytest.approx(-6.696700846319259, abs=1e-12)
    assert growth_rates.annual_rate(5.0, 5.0, 25, 100) == 0.0
    grown = 80.0 * (1 + growth_rates.annual_rate(80.0, 120.0, 25, 100) / 100) ** 25
    assert grown == pytest.approx(120.0, abs=1e-9)
    assert growth_rates.annual_rate(1.0, 1.21, 2, 1) == pytest.approx(0.1, abs=1e-12)
    for start, end, years in ((0.0, 1.0, 25), (1.0, 0.0, 25), (-1.0, 1.0, 25), (1.0, 2.0, 0)):
        with pytest.raises(ValueError):
            growth_rates.annual_rate(start, end, years, 100)


def test_the_table_has_one_row_per_region_case_and_quantity():
    table = made_up_table()
    assert list(table.columns) == list(growth_rates.COLUMNS)
    assert len(table) == 3 * 2 * 4
    assert list(table["region"].unique()) == ["nation", "north", "south"]
    assert list(table["case"].unique()) == ["middle", "flat"]
    assert list(table["quantity"].unique()) == list(QUANTITIES)
    assert set(table.loc[table["region"] == "nation", "method"]) == {"published"}
    assert set(table.loc[table["region"] != "nation", "method"]) == {"share_of_nation"}
    assert (table["start_year"] == 2025).all() and (table["end_year"] == 2050).all()
    assert table.loc[table["region"] == "nation", "rate_percent_series_alone"].isna().all()
    assert table.loc[table["region"] != "nation", "rate_percent_series_alone"].notna().all()


def test_the_national_rows_follow_the_derived_values_of_the_coupling():
    table = made_up_table()
    households = row_of(table, "nation", "middle", "households")
    assert (households["value_start"], households["value_end"]) == (100.0, 125.0)
    assert households["rate_percent"] == pytest.approx(rate(100.0, 125.0), abs=1e-12)
    assert households["rate_percent_rounded"] == "0.90"
    assert households["inputs"] == "single; multi; mobile"
    assert households["file"] == "; ".join(["https://example.org/middle/homes"] * 3)
    assert households["sheet"] == "mid.run; mid.run; mid.run"
    assert households["cell"] == "C4 E4; C5 E5; C6 E6"
    use = row_of(table, "nation", "middle", "use_per_household")
    assert use["rate_percent"] == pytest.approx(rate(5.0 / 100.0, 6.0 / 125.0), abs=1e-12)
    assert use["inputs"] == "home_electricity; single; multi; mobile"
    assert use["cell"] == "C7 E7; C4 E4; C5 E5; C6 E6"
    floorspace = row_of(table, "nation", "middle", "floorspace")
    assert floorspace["rate_percent"] == pytest.approx(rate(100.0, 150.0), abs=1e-12)
    business = row_of(table, "nation", "middle", "use_per_ft2")
    assert business["rate_percent"] == pytest.approx(rate((6.0 - 1.0) / 100.0, (9.0 - 3.0) / 150.0), abs=1e-12)
    assert business["inputs"] == "business_electricity; servers; floorspace"
    assert business["unit"] == "use per square foot"


def test_a_division_takes_its_share_of_the_national_rows_year_by_year():
    table = made_up_table()
    households = row_of(table, "north", "middle", "households")
    start, end = 100.0 * 100.0 / 300.0, 125.0 * 100.0 / 360.0
    assert households["value_start"] == pytest.approx(start, abs=1e-12)
    assert households["value_end"] == pytest.approx(end, abs=1e-12)
    assert households["rate_percent"] == pytest.approx(rate(start, end), abs=1e-12)
    assert households["rate_percent_series_alone"] == 0.0
    assert households["inputs"] == "single; multi; mobile; population (north); population (nation)"
    assert households["sheet"] == "mid.run; mid.run; mid.run; SERIES.txt; SERIES.txt"
    assert households["cell"].endswith("; S.MID.POP_N 2025 2050; S.MID.POP_ALL 2025 2050")
    assert households["file"].endswith("; https://example.org/bulk; https://example.org/bulk")
    use = row_of(table, "north", "middle", "use_per_household")
    electricity = (5.0 * 1.0 / 4.0, 6.0 * 1.0 / 5.0)
    assert use["rate_percent"] == pytest.approx(rate(electricity[0] / start, electricity[1] / end), abs=1e-12)
    assert use["rate_percent_series_alone"] == pytest.approx(rate(1.0 / 100.0, 1.0 / 100.0), abs=1e-12)
    floorspace = row_of(table, "south", "middle", "floorspace")
    area = (100.0 * 100.0 / 150.0, 150.0 * 135.0 / 180.0)
    assert floorspace["rate_percent"] == pytest.approx(rate(*area), abs=1e-12)
    assert floorspace["rate_percent_series_alone"] == pytest.approx(rate(100.0, 135.0), abs=1e-12)
    business = row_of(table, "south", "middle", "use_per_ft2")
    used = ((6.0 - 1.0) * 3.0 / 5.0, (9.0 - 3.0) * 6.0 / 8.0)
    assert business["rate_percent"] == pytest.approx(rate(used[0] / area[0], used[1] / area[1]), abs=1e-12)
    assert business["rate_percent_series_alone"] == pytest.approx(rate(3.0 / 100.0, 6.0 / 135.0), abs=1e-12)


def test_the_divisions_add_up_to_the_nation():
    table = made_up_table()
    for quantity in ("households", "floorspace"):
        nation = row_of(table, "nation", "middle", quantity)
        parts = table[(table["region"] != "nation") & (table["case"] == "middle") & (table["quantity"] == quantity)]
        assert parts["value_start"].sum() == pytest.approx(nation["value_start"], abs=1e-9)
        assert parts["value_end"].sum() == pytest.approx(nation["value_end"], abs=1e-9)


def test_rounding_keeps_two_decimals_and_no_minus_zero():
    table = made_up_table()
    assert table["rate_percent_rounded"].str.fullmatch(r"-?\d+\.\d\d").all()
    for _, row in table.iterrows():
        assert float(row["rate_percent_rounded"]) == pytest.approx(row["rate_percent"], abs=0.005 + 1e-12)
    flat = row_of(table, "nation", "flat", "floorspace")
    assert -0.005 < flat["rate_percent"] < 0
    assert flat["rate_percent_rounded"] == "0.00"
    assert row_of(table, "north", "middle", "households")["rate_percent_rounded"] == "0.16"


def test_a_missing_series_row_or_year_stops():
    books = made_up_books()
    series = made_up_series()
    del series["S.MID.EMP_S"]
    with pytest.raises(KeyError, match="S.MID.EMP_S"):
        growth_rates.build(books, {"url": "u", "content": bulk_file(series)}, RULE, 100)
    series = made_up_series()
    series["S.FLT.POP_N"] = {2025: 100.0, 2049: 100.0}
    with pytest.raises(KeyError, match="S.FLT.POP_N"):
        growth_rates.build(books, {"url": "u", "content": bulk_file(series)}, RULE, 100)
    whole = {"url": "u", "content": bulk_file(made_up_series())}
    short = copy.deepcopy(books)
    short["middle"]["businesses"]["content"] = workbook("mid.run", {"C:floorspace": (100.0, 150.0),
                                                                    "C:electricity": (6.0, 9.0)})
    with pytest.raises(KeyError, match="C:servers"):
        growth_rates.build(short, whole, RULE, 100)
    other = copy.deepcopy(books)
    other["middle"]["homes"]["content"] = workbook("mid.run", HOMES, years=(2025, 2045))
    with pytest.raises(ValueError, match="no row holds the years"):
        growth_rates.build(other, whole, RULE, 100)
    text = copy.deepcopy(books)
    text["flat"]["homes"]["content"] = workbook("flat.run", {**HOMES, "R:mobile": ("- -", 15.0)})
    with pytest.raises(ValueError, match="R:mobile"):
        growth_rates.build(text, whole, RULE, 100)
    with pytest.raises(ValueError):
        growth_rates.check(made_up_table().iloc[0:0])
    with pytest.raises(ValueError):
        growth_rates.check(pd.concat([made_up_table(), made_up_table()]))


def test_the_written_table_is_byte_stable_and_reads_back(tmp_path):
    first, second = tmp_path / "first.csv", tmp_path / "second.csv"
    growth_rates.write_table(made_up_table(), first, RULE["written_digits"])
    growth_rates.write_table(made_up_table(), second, RULE["written_digits"])
    assert first.read_bytes() == second.read_bytes()
    assert b"\r" not in first.read_bytes()
    rows = growth_rates.read_rates(first)
    assert len(rows) == 24 and rows[0]["row"] == 2 and rows[-1]["row"] == 25
    found = growth_rates.rates_of(rows, "north", "middle", QUANTITIES)
    assert list(found) == list(QUANTITIES)
    assert found["households"] == {"rate_percent": "0.16", "row": 6}
    lines = first.read_text(encoding="utf-8").splitlines()
    assert lines[6 - 1].startswith("north,middle,households,share_of_nation,2025,2050,")
    with pytest.raises(KeyError):
        growth_rates.rates_of(rows, "west", "middle", QUANTITIES)
    with pytest.raises(KeyError):
        growth_rates.rates_of(rows + rows, "north", "middle", QUANTITIES)


def setup_copies(folder, rule, sources):
    """Made-up copies of every file the setup's rule names, under the names the command reads."""
    folder.mkdir()
    for number, (case, entry) in enumerate(rule["cases"].items(), start=1):
        for table, key in entry["tables"].items():
            rows = {row["code"]: (100.0 - 10.0 * place + number, 120.0 - 12.0 * place + 2 * number)
                    for place, row in enumerate(rule["national_rows"].values(), start=1) if row["table"] == table}
            (folder / growth_rates.copy_name(key, sources[key]["url"])).write_bytes(workbook(f"{case}.run", rows))
    series = {pattern.format(case=entry["series_code"], region=code): {2025: 3.0 + place + part, 2050: 4.0 + place * part}
              for entry in rule["cases"].values() for part, pattern in enumerate(rule["series"].values(), start=1)
              for place, code in enumerate(rule["regions"].values(), start=1)}
    key = rule["series_key"]
    (folder / growth_rates.copy_name(key, sources[key]["url"])).write_bytes(bulk_file(series, rule["series_member"]))


def test_the_command_writes_the_same_bytes_twice(tmp_path, monkeypatch, capsys):
    settings = config.load_setup()
    rule = settings["growth_rates"]["table"]
    setup_copies(tmp_path / "copies", rule, load_sources())
    written = []
    for name in ("first.csv", "second.csv"):
        monkeypatch.setattr(growth_rates, "table_path", lambda _settings, name=name: tmp_path / name)
        assert growth_rates.main(["--copies", str(tmp_path / "copies")]) == 0
        written.append((tmp_path / name).read_bytes())
    assert written[0] == written[1]
    table = pd.read_csv(tmp_path / "first.csv", dtype={"rate_percent_rounded": str})
    assert len(table) == len(rule["regions"]) * len(rule["cases"]) * len(rule["quantities"])
    assert "written: " in capsys.readouterr().out


def test_the_setup_block_and_the_tracked_table_agree():
    settings = config.load_setup()
    block = settings["growth_rates"]
    rule, sources = block["table"], load_sources()
    assert block["division"] in rule["regions"] and block["division"] != rule["nation"]
    assert block["case"] in rule["cases"] and set(block["sensitivity_cases"]) < set(rule["cases"])
    assert block["case"] not in block["sensitivity_cases"]
    assert block["sensitivity_divisions"] == [rule["nation"]] and rule["nation"] in rule["regions"]
    assert block["division"] not in block["sensitivity_divisions"]
    assert list(rule["quantities"]) == ["households", "use_per_household", "floorspace", "use_per_ft2"]
    for key in [rule["series_key"], *(key for entry in rule["cases"].values() for key in entry["tables"].values())]:
        assert sources[key]["url"].startswith("https://www.eia.gov/")
    for name in (*rule["quantities"], ):
        assert rule[f"{name}_assumption"].startswith("ASSUMPTION: the ")
    assert block["division_assumption"].startswith("ASSUMPTION: the rates of the census division")
    rows = growth_rates.read_rates(growth_rates.table_path(settings))
    keys = [(row["region"], row["case"], row["quantity"]) for row in rows]
    assert keys == [(region, case, quantity) for case in rule["cases"] for region in rule["regions"]
                    for quantity in rule["quantities"]]
    table = pd.read_csv(growth_rates.table_path(settings), dtype={"rate_percent_rounded": str})
    growth_rates.check(table)
    # The national rates are those of rate_cases in the coupling's configs/growth.yaml at the pin:
    # https://github.com/DeltaE/dss-eulp-coupling/blob/f7f117154d4580d506e5f227ad70c64dab723ffc/configs/growth.yaml
    coupling = {"households": {"low": "0.67", "moderate": "0.79", "high": "0.82"},
                "use_per_household": {"low": "-0.30", "moderate": "-0.28", "high": "-0.25"},
                "floorspace": {"low": "0.84", "moderate": "1.02", "high": "1.20"},
                "use_per_ft2": {"low": "-0.61", "moderate": "-0.65", "high": "-0.67"}}
    for quantity, cases in coupling.items():
        for case, value in cases.items():
            assert growth_rates.rates_of(rows, rule["nation"], case, [quantity])[quantity]["rate_percent"] == value


# The growth file of a pass.

RATES = {"households": "1.50", "use_per_household": "-0.30", "floorspace": "2.00", "use_per_ft2": "0.00"}
NOTE = "Rates of a made-up division."
BASE = """# Planning year of the run.
growth_years: 20   # twenty years

# The case of the rates.
case: low  # was low
infill_share: 1.0
"""
BASE_WITH_BLOCK = """case: moderate
# A number here replaces that rate of the case.
rates:  # set by a caller
  households: null
  # a comment inside the block
  use_per_household: null
  floorspace: null
  use_per_ft2: null
named_loads: []
"""


def test_the_growth_file_gains_the_rates_and_keeps_every_other_line():
    text = strategy.growth_text(BASE, "moderate", RATES, NOTE)
    assert text == """# Planning year of the run.
growth_years: 20   # twenty years

# The case of the rates.
case: moderate  # was low
infill_share: 1.0

# Rates of a made-up division.
rates:
  households: 1.50
  use_per_household: -0.30
  floorspace: 2.00
  use_per_ft2: 0.00
"""
    assert yaml.safe_load(text) == {"growth_years": 20, "case": "moderate", "infill_share": 1.0,
                                    "rates": {"households": 1.5, "use_per_household": -0.3, "floorspace": 2.0,
                                              "use_per_ft2": 0.0}}
    assert text.startswith(BASE.replace("case: low", "case: moderate"))


def test_the_growth_file_sets_an_empty_block_where_it_stands():
    text = strategy.growth_text(BASE_WITH_BLOCK, "high", RATES, NOTE)
    assert text == """case: high
# A number here replaces that rate of the case.
# Rates of a made-up division.
rates:  # set by a caller
  households: 1.50
  use_per_household: -0.30
  floorspace: 2.00
  use_per_ft2: 0.00
  # a comment inside the block
named_loads: []
"""
    for inline in ("rates: null\n", "rates: {}\n", "rates: {households: null, floorspace: null}\n"):
        new = yaml.safe_load(strategy.growth_text(f"growth_years: 5\n{inline}", "low", RATES, NOTE))
        assert new == {"growth_years": 5, "case": "low", "rates": {key: float(value) for key, value in RATES.items()}}


def test_the_growth_file_keeps_its_line_endings_and_a_file_without_keys():
    text = strategy.growth_text(BASE.replace("\n", "\r\n"), "moderate", RATES, NOTE)
    assert text.count("\r\n") == text.count("\n") == BASE.count("\n") + 7
    assert yaml.safe_load(strategy.growth_text("", "moderate", RATES, NOTE)) == {
        "case": "moderate", "rates": {key: float(value) for key, value in RATES.items()}}
    assert strategy.growth_text("growth_years: 20", "moderate", RATES, NOTE).startswith("growth_years: 20\n\ncase: ")


def test_a_base_that_already_sets_a_rate_stops():
    for held in ("rates:\n  households: 0.5\n  floorspace: null\n", "rates: {use_per_ft2: -1}\n"):
        with pytest.raises(ValueError, match="already sets rates"):
            strategy.growth_text(f"case: moderate\n{held}", "moderate", RATES, NOTE)
    with pytest.raises(ValueError, match="not a mapping"):
        strategy.growth_text("case: moderate\nrates: 3\n", "moderate", RATES, NOTE)
    with pytest.raises(ValueError, match="not a mapping"):
        strategy.growth_text("- a list\n", "moderate", RATES, NOTE)


@pytest.fixture()
def base(tmp_path):
    folder = tmp_path / "base"
    folder.mkdir()
    (folder / "topology_registry.yaml").write_text("topologies:\n  ZZ_A: {status: ready}\n", encoding="utf-8")
    (folder / "given_days.csv").write_text("Feeder,Season,Month,Day\nf1,summer,7,19\n", encoding="utf-8")
    (folder / "growth.yaml").write_bytes(BASE.encode("utf-8"))
    (folder / "local.yaml").write_text(yaml.safe_dump({"runs_root": "made_up/old_runs"}), encoding="utf-8")
    (folder / "pipeline_config.yaml").write_text(yaml.safe_dump({"horizon_days": 1}), encoding="utf-8")
    (folder / "list.csv").write_text("representative,shape,sector,bldg_id,count\nf1,res_1.parquet,res,11,2\n",
                                     encoding="utf-8")
    return folder


def with_review(text, settings):
    """The growth text with the baseline review of the setup, as the settings writer adds it."""
    return strategy.review_text(text, settings["coupling_settings"]["baseline_review"])


def made_up_rates_file(path, settings, case=None):
    """A table of rates with the made-up rates on the setup's division and case, between other rows."""
    block = settings["growth_rates"]
    rows = [{"region": "elsewhere", "case": block["case"], "quantity": quantity, "rate_percent_rounded": "9.99"}
            for quantity in RATES]
    rows += [{"region": block["division"], "case": case or block["case"], "quantity": quantity,
              "rate_percent_rounded": value} for quantity, value in RATES.items()]
    pd.DataFrame(rows).to_csv(path, index=False, lineterminator="\n")
    return path


def test_the_settings_writer_writes_the_rates_of_the_division_and_records_their_rows(base, tmp_path):
    settings = config.load_setup()
    table = made_up_rates_file(tmp_path / "rates.csv", settings)
    written = strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "out", table=table,
                                      building_list=base / "list.csv")
    block = settings["growth_rates"]
    text = (written["settings"] / "growth.yaml").read_bytes().decode("utf-8")
    note = (f"Rates of the census division {block['division']}, case {block['case']}, percent a year, "
            f"written by dxsew.runs.strategy from {table.as_posix()} (docs/growth.md).")
    assert text == with_review(strategy.growth_text(BASE, block["case"], RATES, note), settings)
    new, old = yaml.safe_load(text), yaml.safe_load(BASE)
    assert new["rates"] == {key: float(value) for key, value in RATES.items()} and new["case"] == block["case"]
    assert {key: value for key, value in new.items() if key not in ("case", "rates", "baseline_review")} == \
        {key: value for key, value in old.items() if key != "case"}
    record = json.loads(written["record"].read_text(encoding="utf-8"))
    assert record["growth_rates"] == {
        "division": block["division"], "case": block["case"], "source": block["source"],
        "table_file": table.as_posix(),
        "rates": {"households": {"rate_percent": "1.50", "row": 6},
                  "use_per_household": {"rate_percent": "-0.30", "row": 7},
                  "floorspace": {"rate_percent": "2.00", "row": 8},
                  "use_per_ft2": {"rate_percent": "0.00", "row": 9}}}
    assert record["assumptions"]["growth_rates.division_assumption"] == block["division_assumption"]
    for quantity in RATES:
        assert record["assumptions"][f"growth_rates.table.{quantity}_assumption"] == \
            block["table"][f"{quantity}_assumption"]


def test_the_settings_writer_writes_nothing_when_the_base_sets_a_rate_or_a_rate_is_missing(base, tmp_path):
    settings = config.load_setup()
    table = made_up_rates_file(tmp_path / "rates.csv", settings)
    (base / "growth.yaml").write_text(BASE + "rates:\n  households: 0.79\n", encoding="utf-8")
    with pytest.raises(ValueError, match="already sets rates: households"):
        strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "out", table=table,
                                building_list=base / "list.csv")
    assert not (tmp_path / "out").exists()
    (base / "growth.yaml").write_bytes(BASE.encode("utf-8"))
    other = made_up_rates_file(tmp_path / "other.csv", settings, case="another_case")
    with pytest.raises(KeyError):
        strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "out", table=other,
                                building_list=base / "list.csv")
    assert not (tmp_path / "out").exists()


def test_the_option_writes_the_rates_of_a_sensitivity_region_and_records_it(base, tmp_path):
    settings = copy.deepcopy(config.load_setup())
    settings["growth_rates"]["sensitivity_divisions"] = ["elsewhere"]
    block = settings["growth_rates"]
    table = made_up_rates_file(tmp_path / "rates.csv", settings)
    written = strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "out", table=table,
                                      division="elsewhere", building_list=base / "list.csv")
    text = (written["settings"] / "growth.yaml").read_bytes().decode("utf-8")
    note = (f"Rates of the region elsewhere, a sensitivity to the census division {block['division']}, "
            f"case {block['case']}, percent a year, written by dxsew.runs.strategy from {table.as_posix()} "
            "(docs/growth.md).")
    assert text == with_review(strategy.growth_text(BASE, block["case"], {quantity: "9.99" for quantity in RATES},
                                                    note), settings)
    assert f"# {note}\nrates:\n" in text
    assert yaml.safe_load(text)["rates"] == {quantity: 9.99 for quantity in RATES}
    record = json.loads(written["record"].read_text(encoding="utf-8"))
    assert record["growth_rates"] == {
        "division": "elsewhere", "case": block["case"], "source": block["source"], "table_file": table.as_posix(),
        "rates": {quantity: {"rate_percent": "9.99", "row": row} for row, quantity in enumerate(RATES, start=2)}}
    assert strategy.growth_settings(settings, table, "elsewhere") == record["growth_rates"]
    assert strategy.growth_region(settings) == strategy.growth_region(settings, block["division"]) == block["division"]


def test_a_region_the_setup_does_not_list_stops_the_command_and_writes_nothing(base, tmp_path, capsys):
    settings = config.load_setup()
    assert "elsewhere" not in settings["growth_rates"]["sensitivity_divisions"]
    table = made_up_rates_file(tmp_path / "rates.csv", settings)
    with pytest.raises(ValueError, match="growth division 'elsewhere' is neither"):
        strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "out", table=table,
                                division="elsewhere", building_list=base / "list.csv")
    assert not (tmp_path / "out").exists()
    with pytest.raises(SystemExit) as stopped:
        strategy.main(["--strategy", "reinforce", "--base-settings", str(base), "--runs-root", str(tmp_path / "runs"),
                       "--out", str(tmp_path / "out"), "--growth-division", "elsewhere",
                       "--building-list", str(base / "list.csv")])
    assert stopped.value.code == 2
    message = capsys.readouterr().err
    assert "growth division 'elsewhere' is neither" in message and "nothing is written" in message
    assert not (tmp_path / "out").exists() and not (tmp_path / "runs").exists()


def test_without_the_option_the_files_hold_the_bytes_written_before(base, tmp_path):
    settings = config.load_setup()
    block = settings["growth_rates"]
    review = settings["coupling_settings"]["baseline_review"]
    table = made_up_rates_file(tmp_path / "rates.csv", settings)
    plain = strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "plain", table=table,
                                    building_list=base / "list.csv")
    named = strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "named", table=table,
                                    division=block["division"], building_list=base / "list.csv")
    before = f"""# Planning year of the run.
growth_years: 20   # twenty years

# The case of the rates.
case: {block['case']}  # was low
infill_share: 1.0

# Rates of the census division {block['division']}, case {block['case']}, percent a year, written by \
dxsew.runs.strategy from {table.as_posix()} (docs/growth.md).
rates:
  households: 1.50
  use_per_household: -0.30
  floorspace: 2.00
  use_per_ft2: 0.00

# {strategy.REVIEW_NOTE}
baseline_review:
  mode: {review['mode']}
  voltage_band: {review['voltage_band']}
""".encode("utf-8")
    assert (plain["settings"] / "growth.yaml").read_bytes() == before
    assert (named["settings"] / "growth.yaml").read_bytes() == before
    records = [json.loads(written["record"].read_text(encoding="utf-8")) for written in (plain, named)]
    assert list(records[0]["growth_rates"]) == ["division", "case", "source", "table_file", "rates"]
    assert records[0]["growth_rates"] == records[1]["growth_rates"] == strategy.growth_settings(settings, table)
    assert records[0]["growth_rates"]["division"] == block["division"]
    assert records[0]["assumptions"] == records[1]["assumptions"]
