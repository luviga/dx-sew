"""The weather adapter: names of the event releases, its stops, the event settings folder and its pin."""

import json
import re
import subprocess
from pathlib import Path

import pandas as pd
import pytest
import yaml

from dxsew import config
from dxsew.runs import coupling, weather, weather_job

ROOT = Path(__file__).resolve().parents[2]
EVENT = "february_2021"
STATE, DATE = "TX", "20250330"
HOMES_BASE = (2024, "resstock_amy2018_release_2")
BUSINESSES_BASE = (2024, "comstock_amy2018_release_1")


@pytest.fixture
def block():
    return weather.block_of(config.load_setup("ercot_2018"))


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "package"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.org")
    git(path, "config", "core.autocrlf", "false")
    (path / "module.py").write_text("x = 1\n", encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "first")
    return path


def dump(data, path):
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


# ------------------------------------------------------------------ the setup block
def test_setup_block_loads_and_passes_the_key_check(block):
    setup = config.load_setup("ercot_2018")
    config.check_setup(setup)
    assert config.SETUP_KEYS[weather.BLOCK] == set(weather.BLOCK_KEYS)
    assert list(config.SETUP_KEYS).index(weather.BLOCK) == list(config.SETUP_KEYS).index("runs") + 1
    assert block["settings"] == {"window": None, "placement": "same_dates", "temperature_source": "noaa_stations",
                                 "gap_fill": "interpolate_then_nearest"}
    assert block["release_name"] == "{release}_{event}"
    assert block["release_year"] == 2024
    texts = weather.texts_of(block)
    assert set(texts) == {"pool", "upgrades"}
    assert all(text.startswith("ASSUMPTION: ") for text in texts.values())


def test_an_unknown_key_of_the_block_stops():
    setup = config.load_setup("ercot_2018")
    setup[weather.BLOCK]["other"] = 1
    with pytest.raises(config.SetupError, match="weather_injection.other"):
        config.check_setup(setup)


def test_a_setup_without_a_block_key_stops():
    setup = config.load_setup("ercot_2018")
    del setup[weather.BLOCK]["suffix"]
    with pytest.raises(KeyError, match="suffix"):
        weather.block_of(setup)


def test_local_example_holds_every_key_of_the_adapter():
    example = yaml.safe_load((ROOT / "config" / "local.yaml.example").read_text(encoding="utf-8"))
    assert set(weather.LOCAL_KEYS) <= set(example)
    assert weather.weather_local(example) == example
    with pytest.raises(KeyError, match="weather_python"):
        weather.weather_local({key: value for key, value in example.items() if key != "weather_python"})


def test_pin_file_names_the_package():
    pin = coupling.read_pin(ROOT / "config" / weather.PIN_FILE)
    assert pin["repository"] == "https://github.com/luviga/eulp-weather-events"
    assert len(pin["commit"]) == 40 and set(pin["commit"]) <= set("0123456789abcdef")


def test_pin_file_names_version_0_3_0_and_every_package_link_follows_it():
    pin = coupling.read_pin(ROOT / "config" / weather.PIN_FILE)
    assert pin["commit"] == "c22ff06d3133ae911d2c634890577945c3386b57"
    link = re.compile(r"https://github\.com/luviga/eulp-weather-events/blob/([0-9a-f]+)/")
    for name in ("config/setups/ercot_2018.yaml", "docs/weather.md", "docs/configuration.md"):
        commits = link.findall((ROOT / name).read_text(encoding="utf-8"))
        assert set(commits) <= {pin["commit"]}, name


# ------------------------------------------------------------------ names, against the coupling's
def test_names_of_the_base_releases(block):
    homes = weather.folder_names(block, "residential", STATE, DATE, *HOMES_BASE)
    assert homes == {"release": "resstock_amy2018_release_2", "year": 2024,
                     "metadata": "Metadata_TX_Residential_2024_resstock_amy2018_release_2",
                     "download": "parquet_residential_short_20250330_TX_2024_resstock_amy2018_release_2"}
    businesses = weather.folder_names(block, "commercial", STATE, DATE, *BUSINESSES_BASE)
    assert businesses == {"release": "comstock_amy2018_release_1", "year": 2024,
                          "metadata": "Metadata_TX_Commercial", "download": "parquet_commercial_20250330_comm_TX"}


def test_names_of_the_current_homes_release_carry_no_release(block):
    current = weather.folder_names(block, "residential", "NC", DATE, 2024, "resstock_tmy3_release_2")
    assert current["metadata"] == "Metadata_NC_Residential"
    assert current["download"] == "parquet_residential_short_20250330_NC"
    other_year = weather.folder_names(block, "residential", "NC", DATE, 2025, "resstock_tmy3_release_2")
    assert other_year["metadata"] == "Metadata_NC_Residential_2025_resstock_tmy3_release_2"


def test_names_of_the_event_releases(block):
    plan = weather.release_plan(block, {"residential": HOMES_BASE, "commercial": BUSINESSES_BASE}, STATE, DATE, EVENT)
    assert plan["residential"]["event"] == {
        "release": "resstock_amy2018_release_2_february_2021", "year": 2024,
        "metadata": "Metadata_TX_Residential_2024_resstock_amy2018_release_2_february_2021",
        "download": "parquet_residential_short_20250330_TX_2024_resstock_amy2018_release_2_february_2021"}
    assert plan["commercial"]["event"] == {
        "release": "comstock_amy2018_release_1_february_2021", "year": 2024,
        "metadata": "Metadata_TX_Commercial_2024_comstock_amy2018_release_1_february_2021",
        "download": "parquet_commercial_20250330_comm_TX_2024_comstock_amy2018_release_1_february_2021"}
    assert plan["residential"]["base"]["metadata"] == "Metadata_TX_Residential_2024_resstock_amy2018_release_2"
    assert plan["commercial"]["base"]["download"] == "parquet_commercial_20250330_comm_TX"


def test_base_releases_merge_the_settings_folder_over_the_clone(block):
    clone = {"eulp_release": {"residential": "resstock_tmy3_release_2", "commercial": "comstock_amy2018_release_1",
                              "residential_year": 2024, "commercial_year": 2024}}
    override = {"eulp_release": {"residential": "resstock_amy2018_release_2"}, "horizon_days": 1}
    assert weather.base_releases(block, clone, override) == {"residential": HOMES_BASE,
                                                             "commercial": BUSINESSES_BASE}
    no_years = {"eulp_release": {"residential": "a", "commercial": "b"}}
    assert weather.base_releases(block, no_years, {}) == {"residential": (2024, "a"), "commercial": (2024, "b")}
    with pytest.raises(weather.WeatherError, match="commercial"):
        weather.base_releases(block, {"eulp_release": {"residential": "a"}}, {})


# ------------------------------------------------------------------ values of the case
def test_run_values_come_from_the_dry_run_or_from_the_files(tmp_path):
    printed = {"PIPELINE_STATE": "TX", "PIPELINE_EULP_DOWNLOAD_DATE": "20250330",
               "PIPELINE_PARQUET_ROOT": "/srv/base/runs/parquet_data", "PIPELINE_EULP_METADATA_ROOT": "/srv/meta"}
    want = {"state": "TX", "date": "20250330", "download_root": "/srv/base/runs/parquet_data",
            "metadata_root": "/srv/meta"}
    assert weather.run_values(printed, {}, tmp_path, tmp_path) == want

    clone, folder = tmp_path / "clone", tmp_path / "settings"
    (clone / "configs").mkdir(parents=True)
    folder.mkdir()
    dump({"donors": {"TX": {"donor_state": "TX", "eulp_download_date": "20250330"}}},
         clone / "configs" / "donor_registry.yaml")
    dump({"smart_ds_base": "/srv/base", "eulp_metadata_root": "/srv/meta", "runs_root": "/srv/runs"}, folder / "local.yaml")
    dump({"topologies": {"T1": {"parquet_relpath": "runs/parquet_data"}}}, folder / "topology_registry.yaml")
    case = {"topology_id": "T1", "donor_id": "TX"}
    assert weather.run_values({"PIPELINE_PARQUET_ROOT": "/srv/base/runs/parquet_data"}, case, folder, clone) == want
    assert weather.run_values({}, case, folder, clone) == want
    with pytest.raises(weather.WeatherError, match="state, date"):
        weather.run_values({}, {"topology_id": "T1", "donor_id": "other"}, folder, clone)


# ------------------------------------------------------------------ building files and calls
def make_download(folder, names):
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).write_bytes(b"x")


def test_building_files_by_upgrade(tmp_path):
    folder = tmp_path / "download"
    make_download(folder, ["12-0.parquet", "12-1.parquet", "7-0.parquet", "7-19.parquet"])
    assert weather.building_files(folder) == {0: ["12-0.parquet", "7-0.parquet"], 1: ["12-1.parquet"],
                                              19: ["7-19.parquet"]}
    assert weather.building_files(tmp_path / "missing") == {}
    assert weather_job.building_ids(str(folder), 0) == [7, 12]
    assert weather_job.building_ids(str(folder), 1) == [12]
    assert weather_job.building_ids(str(folder), 9) == []
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    with pytest.raises(weather.WeatherError, match="not a building file"):
        weather.building_files(folder)


def test_job_calls_take_every_upgrade_of_each_sector(block, tmp_path):
    plan = weather.release_plan(block, {"residential": HOMES_BASE, "commercial": BUSINESSES_BASE}, STATE, DATE, EVENT)
    root = tmp_path / "parquet_data"
    make_download(root / plan["residential"]["base"]["download"], ["1-0.parquet", "2-0.parquet", "1-4.parquet"])
    make_download(root / plan["commercial"]["base"]["download"], ["5-0.parquet", "5-20.parquet"])
    local = {"weather_res_upgrade_meta_dir": "/srv/upgrades", "weather_res_meta": "/srv/homes.csv",
             "weather_com_meta": "/srv/businesses.csv"}
    calls = weather.job_calls(block, plan, local, STATE, root)
    assert [(c["sector"], c["upgrade"], c["files"]) for c in calls] == [("res", 0, 2), ("res", 4, 1), ("com", 0, 1),
                                                                         ("com", 20, 1)]
    assert [c["upgrade_meta"] for c in calls] == [
        None, "/srv/upgrades/TX_upgrade04_metadata_and_annual_results.parquet", None, None]
    assert calls[0]["base_meta"] == "/srv/homes.csv" and calls[2]["base_meta"] == "/srv/businesses.csv"
    assert calls[1]["out_dir"].endswith("_TX_2024_resstock_amy2018_release_2_february_2021")
    assert calls[3]["out_dir"].endswith("parquet_commercial_20250330_comm_TX_2024_comstock_amy2018_release_1_february_2021")
    job = weather.job_file(block, EVENT, 2018, {**local, "weather_noaa_dirs": ["/srv/noaa"],
                                                "weather_county_weather_dir": "/srv/county"}, calls, tmp_path / "rows.csv")
    assert job["settings"] == {"event": EVENT, "window": None, "placement": "same_dates",
                               "temperature_source": "noaa_stations", "gap_fill": "interpolate_then_nearest"}
    assert job["base_year"] == 2018 and job["noaa_dirs"] == ["/srv/noaa"] and job["calls"] == calls
    json.dumps(job)


def test_county_weather_files_are_counted_by_the_name_of_the_block(block, tmp_path):
    for name in ("G4800010_2018.csv", "G4800030_2018.csv", "G4800010_2012.csv", "notes.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert weather.county_weather_files(block, tmp_path, 2018) == 2
    assert weather.county_weather_files(block, tmp_path, 2021) == 0


def test_the_job_runs_isolated_and_writes_no_byte_code(tmp_path):
    command = weather.job_command(Path("python"), tmp_path / "job.json")
    assert command[:4] == ["python", "-I", "-B", "-u"]
    assert Path(command[4]).name == "weather_job.py" and Path(command[4]).is_file()


# ------------------------------------------------------------------ stops
def test_an_existing_event_folder_stops(tmp_path):
    empty, missing, full = tmp_path / "empty", tmp_path / "missing", tmp_path / "full"
    empty.mkdir()
    make_download(full, ["1-0.parquet"])
    assert weather.taken([empty, missing]) == []
    weather.stop_if_taken([empty, missing])
    with pytest.raises(weather.WeatherError, match="exist and are not empty"):
        weather.stop_if_taken([empty, missing, full])
    with pytest.raises(weather.WeatherError, match="full/1-0.parquet"):
        weather.stop_if_taken([full / "1-0.parquet"])


def test_event_download_folders_must_hold_the_base_file_names(block, tmp_path):
    plan = weather.release_plan(block, {"residential": HOMES_BASE, "commercial": BUSINESSES_BASE}, STATE, DATE, EVENT)
    root = tmp_path / "parquet_data"
    make_download(root / plan["residential"]["base"]["download"], ["1-0.parquet", "2-0.parquet"])
    make_download(root / plan["residential"]["event"]["download"], ["1-0.parquet", "2-0.parquet"])
    assert weather.check_event_folders(plan, root) == {"residential": 2, "commercial": 0}
    (root / plan["residential"]["event"]["download"] / "2-0.parquet").unlink()
    with pytest.raises(weather.WeatherError, match="1 missing, 0 unexpected"):
        weather.check_event_folders(plan, root)


def test_a_wrong_commit_of_the_package_stops(repo):
    pin = {"repository": "https://example.org/package", "commit": git(repo, "rev-parse", "HEAD")}
    assert weather.check_weather_pin(repo, pin) == pin["commit"]
    (repo / "extra.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "extra.py")
    git(repo, "commit", "-q", "-m", "second")
    with pytest.raises(coupling.PinError, match="not at the pinned commit"):
        weather.check_weather_pin(repo, pin)
    with pytest.raises(coupling.PinError, match="Weather package clone"):
        weather.check_weather_pin(repo, pin)


def test_a_local_change_of_the_package_stops(repo):
    pin = {"repository": "https://example.org/package", "commit": git(repo, "rev-parse", "HEAD")}
    (repo / "notes.txt").write_text("local\n", encoding="utf-8")
    with pytest.raises(coupling.PinError, match="local changes"):
        weather.check_weather_pin(repo, pin)


# ------------------------------------------------------------------ the event settings folder
def base_settings(folder, runs_root):
    """A base settings folder whose ``runs_root`` is the absolute folder given."""
    folder.mkdir(parents=True)
    dump({"smart_ds_base": "/srv/base", "eulp_metadata_root": "/srv/meta", "evwatts_extract_dir": "/srv/ev",
          "runs_root": Path(runs_root).as_posix()}, folder / "local.yaml")
    dump({"topologies": {"T1": {"parquet_relpath": "runs/parquet_data", "status": "ready"}}},
         folder / "topology_registry.yaml")
    dump({"eulp_release": {"residential": "resstock_amy2018_release_2"}, "horizon_days": 1},
         folder / "pipeline_config.yaml")
    (folder / "given_days.csv").write_text("Feeder,Season,Month,Day\nf1,winter,1,17\n", encoding="utf-8")
    return folder


def test_event_settings_folder_differs_only_in_the_releases_and_runs_root(block, tmp_path):
    plan = weather.release_plan(block, {"residential": HOMES_BASE, "commercial": BUSINESSES_BASE}, STATE, DATE, EVENT)
    base = base_settings(tmp_path / "coupling_settings_runs_x", tmp_path / "work" / "runs_base")
    before = {path.name: path.read_bytes() for path in base.iterdir()}
    target = tmp_path / "coupling_settings_runs_x_february_2021"
    written = weather.write_event_settings(base, target, plan, tmp_path / "work" / "runs_next")
    assert {path.name: path.read_bytes() for path in base.iterdir()} == before
    assert sorted(path.name for path in written) == sorted(before) == sorted(path.name for path in target.iterdir())
    for name in ("topology_registry.yaml", "given_days.csv"):
        assert (target / name).read_bytes() == before[name]
    local = yaml.safe_load((target / "local.yaml").read_text(encoding="utf-8"))
    assert local == {**yaml.safe_load(before["local.yaml"]), "runs_root": (tmp_path / "work" / "runs_next").as_posix()}
    pipeline = yaml.safe_load((target / "pipeline_config.yaml").read_text(encoding="utf-8"))
    assert pipeline == {"eulp_release": {"residential": "resstock_amy2018_release_2_february_2021",
                                         "commercial": "comstock_amy2018_release_1_february_2021"},
                        "horizon_days": 1}
    with pytest.raises(weather.WeatherError, match="exist and are not empty"):
        weather.write_event_settings(base, target, plan, tmp_path / "work" / "runs_next")


def test_the_event_runs_root_is_the_folder_given_made_absolute(tmp_path, monkeypatch):
    base = base_settings(tmp_path / "coupling_settings_runs_x", tmp_path / "work" / "runs_base")
    assert weather.event_runs_root(base, tmp_path / "work" / "runs_next") == (tmp_path / "work" / "runs_next").as_posix()
    assert weather.event_runs_root(base, tmp_path / "work" / "ev") == (tmp_path / "work" / "ev").as_posix()
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    assert weather.event_runs_root(base, Path("runs_next")) == (tmp_path / "work" / "runs_next").as_posix()


def test_a_longer_or_the_same_event_runs_root_stops_before_anything_is_written(block, tmp_path):
    plan = weather.release_plan(block, {"residential": HOMES_BASE, "commercial": BUSINESSES_BASE}, STATE, DATE, EVENT)
    base_root = (tmp_path / "work" / "runs_base").as_posix()
    base = base_settings(tmp_path / "coupling_settings_runs_x", base_root)
    target = tmp_path / "coupling_settings_runs_x_february_2021"
    for given in (tmp_path / "work" / "runs_event", tmp_path / "work" / "runs_base", tmp_path / "work" / "runs_base_x"):
        given_root = Path(given).as_posix()
        message = (f"has {len(given_root)} characters and the base runs_root {base_root} "
                   f"has {len(base_root)}")
        with pytest.raises(weather.WeatherError, match=re.escape(message)):
            weather.event_runs_root(base, given)
        with pytest.raises(weather.WeatherError, match=re.escape(message)):
            weather.write_event_settings(base, target, plan, given)
        assert not target.exists()


def test_the_old_rule_of_the_event_runs_root_is_gone(block, tmp_path):
    plan = weather.release_plan(block, {"residential": HOMES_BASE, "commercial": BUSINESSES_BASE}, STATE, DATE, EVENT)
    base = base_settings(tmp_path / "coupling_settings_runs_x", tmp_path / "work" / "runs_base")
    target = tmp_path / "coupling_settings_runs_x_february_2021"
    old_rule = f"{(tmp_path / 'work' / 'runs_base').as_posix()}_{EVENT}"
    with pytest.raises(weather.WeatherError, match="characters"):
        weather.write_event_settings(base, target, plan, old_rule)
    weather.write_event_settings(base, target, plan, tmp_path / "work" / "runs_next")
    local = yaml.safe_load((target / "local.yaml").read_text(encoding="utf-8"))
    assert local["runs_root"] != old_rule and not local["runs_root"].endswith(EVENT)
    source = Path(weather.__file__).read_text(encoding="utf-8")
    assert "<runs_root>_<event>" not in source and "_{event}\"" not in source
    with pytest.raises(SystemExit):
        weather.main(["--settings", str(base), "--case", "c", "--event", EVENT, "--stamp", "s1"])


# ------------------------------------------------------------------ the whole command, with the package replaced
def test_main_writes_the_event_release_and_stops_on_a_second_run(block, tmp_path, monkeypatch, capsys):
    plan = weather.release_plan(block, {"residential": HOMES_BASE, "commercial": BUSINESSES_BASE}, STATE, DATE, EVENT)
    data_root, meta_root, parquet_root = tmp_path / "data", tmp_path / "meta", tmp_path / "base" / "parquet_data"
    clone = tmp_path / "clone"
    clone.mkdir()
    dump({"eulp_release": {"residential": "resstock_tmy3_release_2", "commercial": "comstock_amy2018_release_1",
                           "residential_year": 2024, "commercial_year": 2024}}, clone / "pipeline_config.yaml")
    settings_folder = base_settings(data_root / "texas" / "coupling_settings_runs_x", tmp_path / "work" / "runs_base")
    case = data_root / "texas" / "case.yaml"
    dump({"case_id": "c1", "topology_id": "T1", "donor_id": "TX"}, case)
    for dataset in ("residential", "commercial"):
        folder = meta_root / plan[dataset]["base"]["metadata"]
        folder.mkdir(parents=True)
        (folder / "metadata.csv").write_text("bldg_id\n1\n", encoding="utf-8")
    make_download(parquet_root / plan["residential"]["base"]["download"], ["1-0.parquet", "2-0.parquet", "1-1.parquet"])
    make_download(parquet_root / plan["commercial"]["base"]["download"], ["5-0.parquet"])
    upgrades, county = tmp_path / "upgrades", tmp_path / "county"
    upgrades.mkdir()
    county.mkdir()
    (upgrades / "TX_upgrade01_metadata_and_annual_results.parquet").write_bytes(b"x")
    (county / "G4800010_2018.csv").write_text("x", encoding="utf-8")
    local = {"data_root": data_root.as_posix(), "smart_ds_base": (tmp_path / "base").as_posix(),
             "eulp_metadata_root": meta_root.as_posix(), "coupling_repo": clone.as_posix(), "coupling_python": "python",
             "weather_repo": (tmp_path / "package").as_posix(), "weather_python": "python",
             "weather_noaa_dirs": [(tmp_path / "noaa").as_posix()], "weather_county_weather_dir": county.as_posix(),
             "weather_res_meta": "homes.csv", "weather_com_meta": "businesses.csv",
             "weather_res_upgrade_meta_dir": upgrades.as_posix()}
    checked = []

    def fake_check(repo, pin=None):
        checked.append(Path(repo).name)
        return "0" * 40

    def fake_dry_run(case_path, folder, repo, python, log):
        Path(log).write_text("dry run\n", encoding="utf-8")
        return 0, {"PIPELINE_STATE": STATE, "PIPELINE_EULP_DOWNLOAD_DATE": DATE,
                   "PIPELINE_PARQUET_ROOT": parquet_root.as_posix(), "PIPELINE_EULP_METADATA_ROOT": meta_root.as_posix()}

    def fake_job(python, job_path, log):
        job = json.loads(Path(job_path).read_text(encoding="utf-8"))
        rows = []
        for call in job["calls"]:
            ids = weather_job.building_ids(call["in_dir"], call["upgrade"])
            Path(call["out_dir"]).mkdir(parents=True, exist_ok=True)
            for building in ids:
                (Path(call["out_dir"]) / f"{building}-{call['upgrade']}.parquet").write_bytes(b"y")
            rows.append({"sector": call["sector"], "upgrade": call["upgrade"], "files": len(ids), "buildings": len(ids),
                         **{name: 0 for name in weather_job.GAP_COLUMNS}, "stand_in_stations": "", "seconds": 0})
        weather_job.write_rows(rows, job["rows_file"])
        Path(log).write_text("job\n", encoding="utf-8")
        return 0

    monkeypatch.setattr(weather, "load_local", lambda: local)
    monkeypatch.setattr(coupling, "read_local", lambda: local)
    monkeypatch.setattr(coupling, "check_pin", fake_check)
    monkeypatch.setattr(weather.cases_module, "dry_run", fake_dry_run)
    monkeypatch.setattr(weather, "run_job", fake_job)
    argv = ["--settings", str(settings_folder), "--case", str(case), "--event", EVENT, "--stamp", "s1",
            "--setup", "ercot_2018"]
    files_before = sorted(path for path in tmp_path.rglob("*"))
    for longer in ("runs_event", "runs_base"):
        with pytest.raises(weather.WeatherError, match="characters"):
            weather.main([*argv, "--runs-root", str(tmp_path / "work" / longer)])
        assert sorted(path for path in tmp_path.rglob("*")) == files_before
        assert checked == []
    argv = [*argv, "--runs-root", str(tmp_path / "work" / "runs_next")]
    assert weather.main(argv) == 0
    capsys.readouterr()

    assert checked == ["package", "clone", "clone", "package", "clone"]
    for dataset in ("residential", "commercial"):
        assert (meta_root / plan[dataset]["event"]["metadata"] / "metadata.csv").read_text(encoding="utf-8") == "bldg_id\n1\n"
    assert weather.check_event_folders(plan, parquet_root) == {"residential": 3, "commercial": 1}
    out = data_root / "texas"
    table = pd.read_csv(out / "weather_february_2021_s1.csv")
    assert list(table.columns) == list(weather_job.ROW_COLUMNS)
    assert list(zip(table["sector"], table["upgrade"], table["files"])) == [("com", 0, 1), ("res", 0, 2), ("res", 1, 1)]
    summary = json.loads((out / "weather_february_2021_s1.json").read_text(encoding="utf-8"))
    assert summary["releases"] == plan and summary["state"] == STATE and summary["download_date"] == DATE
    assert summary["pins"]["weather"] == coupling.read_pin(ROOT / "config" / weather.PIN_FILE)
    assert summary["pins"]["coupling"] == coupling.read_pin()
    assert summary["package_settings"]["event"] == EVENT and summary["package_settings"]["gap_fill"] == "interpolate_then_nearest"
    assert set(summary["assumptions"]) == {"pool", "upgrades"}
    assert summary["event_runs_root"] == (tmp_path / "work" / "runs_next").as_posix()
    event_settings = out / "coupling_settings_runs_x_february_2021"
    assert Path(summary["event_settings_folder"]) == event_settings
    assert yaml.safe_load((event_settings / "pipeline_config.yaml").read_text(encoding="utf-8"))["eulp_release"] == {
        "residential": "resstock_amy2018_release_2_february_2021",
        "commercial": "comstock_amy2018_release_1_february_2021"}

    with pytest.raises(weather.WeatherError, match="exist and are not empty"):
        weather.main(argv)


def test_main_refuses_an_event_name_that_is_no_name(capsys):
    for event in ("none", "February 2021", "../x"):
        with pytest.raises(SystemExit):
            weather.main(["--settings", "s", "--case", "c", "--event", event, "--runs-root", "r", "--stamp", "s1"])
    capsys.readouterr()
