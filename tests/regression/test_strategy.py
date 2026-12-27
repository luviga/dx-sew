"""The strategy table and the settings folder of a pass, on the setup and a small base folder."""

import copy
import hashlib
import json

import pytest
import yaml

from dxsew import config
from dxsew.runs import strategy

SHARED_OUT = ("shares", "ev_split")
PIPELINE = {"eulp_release": {"residential": "rel_v0_res"}, "horizon_days": 1, "peak_day_rule": "given"}
LOCAL = {"smart_ds_base": "X:/circuits", "runs_root": "X:/old_runs", "eulp_metadata_root": "X:/meta"}
# The coupling settings of a pass, as the setup block coupling_settings holds them.
MATCHING = "annual_energy"
ASSIGNMENT = {"mode": "given", "file": "buildings.csv"}
REVIEW = {"mode": "as_needed", "voltage_band": "range_a"}
DER = {"service_transformer_cap": True, "service_transformer_cap_share": 0.65}
PROTECTION = "hold"
PASS_PIPELINE = {"matching_basis": MATCHING, "building_assignment": ASSIGNMENT, "protection_devices": PROTECTION}
PASS_SETTINGS = {"matching_basis": MATCHING, "building_assignment": ASSIGNMENT, "der_sizing": DER,
                 "protection_devices": PROTECTION, "baseline_review": REVIEW}
STORAGE_VIEWS = {"reinforce": "building", "flex_expected": "building", "flex_limit": "feeder"}
# A made-up building list: three rows, seven customers.
LIST = """representative,shape,sector,bldg_id,count
f1,res_1.parquet,res,11,2
f1,res_1.parquet,res,12,1
f1,com_2.parquet,com,7,4
"""
GROWTH = """# Planning year of the run.
growth_years: 20   # twenty years
case: moderate
# The review of the base keeps its own rounds.
baseline_review:  # set by a caller
  max_rounds: 7
  # a comment inside the block
named_loads: []
"""


@pytest.fixture()
def settings():
    return config.load_setup()


@pytest.fixture()
def base(tmp_path):
    folder = tmp_path / "base"
    folder.mkdir()
    (folder / "topology_registry.yaml").write_text("topologies:\n  ZZ_A: {status: ready}\n", encoding="utf-8")
    (folder / "given_days.csv").write_text("Feeder,Season,Month,Day\nf1,summer,7,19\n", encoding="utf-8")
    (folder / "growth.yaml").write_text("# a comment that is kept\ngrowth_years: 20\ncase: moderate\n",
                                        encoding="utf-8")
    (folder / "local.yaml").write_text(yaml.safe_dump(LOCAL), encoding="utf-8")
    (folder / "pipeline_config.yaml").write_text(yaml.safe_dump(PIPELINE), encoding="utf-8")
    return folder


@pytest.fixture()
def building_list(tmp_path):
    path = tmp_path / "made_up_list.csv"
    path.write_bytes(LIST.encode("utf-8"))
    return path


def test_the_setup_holds_the_three_strategies_and_three_levels(settings):
    assert list(settings["strategies"]["cases"]) == ["reinforce", "flex_expected", "flex_limit"]
    assert list(settings["adoption"]["levels"]) == ["baseline", "mixed", "stress"]
    for case in settings["strategies"]["cases"].values():
        assert case["strategy_assumption"].startswith("ASSUMPTION: under ")
    assert settings["adoption"]["levels_assumption"].startswith("ASSUMPTION: the three adoption levels")


def test_mixes_differ_between_strategies_only_in_the_heat_pump_group_and_the_car_split(settings):
    tables = {name: strategy.mixes(settings, name) for name in settings["strategies"]["cases"]}
    reference = tables["reinforce"]
    for table in tables.values():
        assert list(table) == list(reference)
        for mix, entry in table.items():
            assert {k: v for k, v in entry.items() if k not in SHARED_OUT} == \
                {k: v for k, v in reference[mix].items() if k not in SHARED_OUT}
            assert entry["shares"]["baseline"] == reference[mix]["shares"]["baseline"]
            assert entry["shares"]["dm"] + entry["shares"]["un"] == \
                reference[mix]["shares"]["dm"] + reference[mix]["shares"]["un"]
            assert sum(entry["shares"].values()) == pytest.approx(1.0, abs=1e-12)
            assert sum(entry["ev_split"].values()) == pytest.approx(1.0, abs=1e-12)


def test_mixes_hold_the_levels_of_the_example_mixes(settings):
    table = strategy.mixes(settings, "reinforce")
    assert table["stress"] == {
        "shares": {"baseline": 0.2, "dm": 0.0, "un": 0.8},
        "ev_perc": 0.30, "ev_lvl2_perc": 0.90, "pv_res_perc": 0.15, "pv_com_perc": 0.15,
        "storage_res_perc": 0.15, "storage_com_perc": 0.15,
        "heating_seed": 555, "ev_seed": 555, "pv_seed": 555, "storage_seed": 555,
        "ev_split": {"controlled": 0.2, "uncontrolled": 0.8},
    }
    assert table["baseline"]["shares"] == {"baseline": 1.0, "dm": 0.0, "un": 0.0}
    assert table["mixed"]["shares"] == {"baseline": 0.5, "dm": 0.0, "un": 0.5}
    assert [table[mix]["ev_perc"] for mix in table] == [0.10, 0.20, 0.30]


def test_flex_at_its_limit_keeps_heat_pumps_on_electric_backup_and_manages_every_car(settings):
    table, reference = strategy.mixes(settings, "flex_limit"), strategy.mixes(settings, "reinforce")
    assert table["stress"]["shares"] == {"baseline": 0.2, "dm": 0.0, "un": 0.8}
    assert all(table[mix]["shares"] == reference[mix]["shares"] for mix in table)
    assert all(entry["shares"]["dm"] == 0.0 for entry in table.values())
    assert {case["heat_pump_group"] for case in settings["strategies"]["cases"].values()} == {"un"}
    assert all(entry["ev_split"] == {"controlled": 1.0, "uncontrolled": 0.0} for entry in table.values())
    assert strategy.mixes(settings, "flex_expected") == reference
    sentence = settings["strategies"]["cases"]["flex_limit"]["strategy_assumption"]
    assert "Every building with a heat pump uses electric backup, as under Reinforce" in sentence


def test_pipeline_settings_add_the_two_keys_of_the_strategy(settings):
    cases = settings["strategies"]["cases"]
    assert strategy.pipeline_settings(PIPELINE, cases["reinforce"]) == {
        **PIPELINE, "ev_control": "uncontrolled", "der_sizing": {"storage_view": "building"}}
    assert strategy.pipeline_settings(PIPELINE, cases["flex_expected"]) == {
        **PIPELINE, "ev_control": "valley_fill_feeder", "der_sizing": {"storage_view": "building"}}
    assert strategy.pipeline_settings(PIPELINE, cases["flex_limit"]) == {
        **PIPELINE, "ev_control": "valley_fill_feeder", "der_sizing": {"storage_view": "feeder"}}
    assert "ev_control" not in PIPELINE


def test_write_strategy_writes_a_complete_folder_that_differs_from_the_base_as_stated(settings, base, building_list,
                                                                                    tmp_path):
    out = tmp_path / "out"
    runs_root = tmp_path / "runs_flex_limit"
    written = strategy.write_strategy(settings, "flex_limit", base, runs_root, out, building_list=building_list)
    folder = written["settings"]
    assert sorted(path.name for path in folder.iterdir()) == [
        "buildings.csv", "defaults.yaml", "given_days.csv", "growth.yaml", "local.yaml", "pipeline_config.yaml",
        "topology_registry.yaml"]
    assert strategy.COPIED_FILES == ("topology_registry.yaml", "given_days.csv")
    for name in strategy.COPIED_FILES:
        assert (folder / name).read_bytes() == (base / name).read_bytes()
    growth_base = (base / "growth.yaml").read_text(encoding="utf-8")
    growth = (folder / "growth.yaml").read_text(encoding="utf-8")
    assert growth.startswith(growth_base) and "# a comment that is kept" in growth
    rates = settings["growth_rates"]
    assert yaml.safe_load(growth) == {
        **yaml.safe_load(growth_base), "case": rates["case"],
        "rates": {quantity: float(rate["rate_percent"]) for quantity, rate in
                  strategy.growth_settings(settings)["rates"].items()},
        "baseline_review": REVIEW}
    assert list(yaml.safe_load(growth)["rates"]) == list(rates["table"]["quantities"])
    local = yaml.safe_load((folder / "local.yaml").read_text(encoding="utf-8"))
    assert local == {**LOCAL, "runs_root": runs_root.as_posix()}
    pipeline = yaml.safe_load((folder / "pipeline_config.yaml").read_text(encoding="utf-8"))
    assert pipeline == {**PIPELINE, "ev_control": "valley_fill_feeder",
                        "der_sizing": {"storage_view": "feeder", **DER}, **PASS_PIPELINE}
    defaults = yaml.safe_load((folder / "defaults.yaml").read_text(encoding="utf-8"))
    assert defaults == {"mixes_file": written["mixes"].resolve().as_posix()}
    assert written["mixes"].parent == out and written["mixes"].suffix == ".yaml"
    assert yaml.safe_load(written["mixes"].read_text(encoding="utf-8")) == strategy.mixes(settings, "flex_limit")
    record = json.loads(written["record"].read_text(encoding="utf-8"))
    assert {key: text for key, text in record["assumptions"].items() if not key.startswith("growth_rates.")} == {
        "adoption.levels_assumption": settings["adoption"]["levels_assumption"],
        "strategies.cases.flex_limit.strategy_assumption":
            settings["strategies"]["cases"]["flex_limit"]["strategy_assumption"],
        "coupling_settings.der_sizing_assumption": settings["coupling_settings"]["der_sizing_assumption"],
        "coupling_settings.protection_devices_assumption":
            settings["coupling_settings"]["protection_devices_assumption"],
        "coupling_settings.baseline_review_assumption": settings["coupling_settings"]["baseline_review_assumption"],
    }
    assert record["assumptions"] == strategy.sentences(settings, "flex_limit")
    assert record["growth_rates"] == strategy.growth_settings(settings)
    assert record["growth_rates"]["division"] == rates["division"]
    assert record["growth_rates"]["table_file"] == rates["table_file"]
    assert record["storage_view"] == "feeder" and record["heat_pump_group"] == "un"
    assert record["ev_controlled_share"] == 1.0 and record["ev_control"] == "valley_fill_feeder"


def test_write_strategy_overwrites_nothing_and_needs_every_base_file(settings, base, building_list, tmp_path):
    out = tmp_path / "out"
    strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", out, building_list=building_list)
    with pytest.raises(FileExistsError):
        strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", out, building_list=building_list)
    (base / "growth.yaml").unlink()
    with pytest.raises(FileNotFoundError):
        strategy.write_strategy(settings, "flex_expected", base, tmp_path / "runs", out, building_list=building_list)
    assert not (out / "settings_flex_expected").exists()


def test_a_relative_runs_root_and_an_unknown_strategy_stop(settings, base, building_list, tmp_path):
    with pytest.raises(ValueError, match="absolute"):
        strategy.write_strategy(settings, "reinforce", base, "runs", tmp_path / "out", building_list=building_list)
    assert not (tmp_path / "out").exists()
    with pytest.raises(KeyError):
        strategy.strategy_of(settings, "no_such_strategy")
    wrong = copy.deepcopy(settings)
    wrong["strategies"]["cases"]["reinforce"]["heat_pump_group"] = "baseline"
    with pytest.raises(ValueError):
        strategy.mixes(wrong, "reinforce")
    wrong = copy.deepcopy(settings)
    wrong["strategies"]["cases"]["reinforce"]["ev_controlled_share"] = 1.2
    with pytest.raises(ValueError):
        strategy.mixes(wrong, "reinforce")


def test_main_writes_the_three_paths(base, building_list, tmp_path, capsys):
    code = strategy.main(["--strategy", "flex_expected", "--base-settings", str(base),
                          "--runs-root", str(tmp_path / "runs_flex_expected"), "--out", str(tmp_path / "out"),
                          "--building-list", str(building_list)])
    assert code == 0
    printed = capsys.readouterr().out
    assert "under Flex at expected take-up 20 % of the cars" in printed
    assert "the repair of a circuit before any adoption" in printed
    assert (tmp_path / "out" / "settings_flex_expected" / "defaults.yaml").is_file()
    assert (tmp_path / "out" / "settings_flex_expected" / "buildings.csv").read_bytes() == LIST.encode("utf-8")


# The coupling settings of a pass and its building list.

def test_the_setup_holds_the_five_coupling_settings_of_a_pass(settings):
    block = settings["coupling_settings"]
    assert {key: value for key, value in block.items() if not key.endswith("_assumption")} == PASS_SETTINGS
    assert block["baseline_review_assumption"].startswith("ASSUMPTION: the repair of a circuit before any adoption")
    assert block["der_sizing_assumption"].startswith(
        "ASSUMPTION: the solar and battery inverters of one customer add up to at most 0.65 of the kVA")
    assert block["protection_devices_assumption"].startswith(
        "ASSUMPTION: fuses, reclosers and relays stay closed in every solve")
    assert strategy.coupling_settings(settings) == PASS_SETTINGS
    assert strategy.list_name(strategy.coupling_settings(settings)) == "buildings.csv"
    assert list(config.SETUP_KEYS).index("coupling_settings") == list(config.SETUP_KEYS).index("growth_rates") + 1
    assert config.SETUP_KEYS["coupling_settings"] == set(PASS_SETTINGS)


def test_the_coupling_settings_are_written_and_every_other_key_and_comment_stays(settings, base, building_list,
                                                                              tmp_path):
    (base / "growth.yaml").write_bytes(GROWTH.encode("utf-8"))
    written = strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", tmp_path / "out",
                                      building_list=building_list)
    folder = written["settings"]
    pipeline = yaml.safe_load((folder / "pipeline_config.yaml").read_text(encoding="utf-8"))
    assert pipeline == {**PIPELINE, "ev_control": "uncontrolled", "der_sizing": {"storage_view": "building", **DER},
                        **PASS_PIPELINE}
    assert list(pipeline) == [*PIPELINE, "ev_control", "der_sizing", "matching_basis", "building_assignment",
                              "protection_devices"]
    assert list(pipeline["der_sizing"]) == ["storage_view", *DER]
    growth = (folder / "growth.yaml").read_bytes().decode("utf-8")
    new, old = yaml.safe_load(growth), yaml.safe_load(GROWTH)
    assert new["baseline_review"] == {"max_rounds": 7, **REVIEW}
    assert {key: value for key, value in new.items() if key not in ("baseline_review", "rates")} == \
        {key: value for key, value in old.items() if key != "baseline_review"}
    assert set(GROWTH.splitlines()) <= set(growth.splitlines())
    assert f"""# The review of the base keeps its own rounds.
# {strategy.REVIEW_NOTE}
baseline_review:  # set by a caller
  mode: as_needed
  voltage_band: range_a
  max_rounds: 7
  # a comment inside the block
named_loads: []
""" in growth
    assert "coupling_settings" in strategy.REVIEW_NOTE
    record = json.loads(written["record"].read_text(encoding="utf-8"))
    assert record["coupling_settings"] == PASS_SETTINGS


@pytest.mark.parametrize("name", list(STORAGE_VIEWS))
def test_the_cap_and_the_held_devices_are_written_beside_the_storage_view_of_each_strategy(settings, base,
                                                                                         building_list, tmp_path,
                                                                                         name):
    # A base whose der_sizing holds other keys is no conflict: they stay beside the keys of the pass.
    other = {"storage_view": "transformer", "pv_min_kw": 10.0}
    (base / "pipeline_config.yaml").write_text(yaml.safe_dump({**PIPELINE, "der_sizing": other}), encoding="utf-8")
    written = strategy.write_strategy(settings, name, base, tmp_path / "runs", tmp_path / "out",
                                      building_list=building_list)
    pipeline = yaml.safe_load((written["settings"] / "pipeline_config.yaml").read_text(encoding="utf-8"))
    assert pipeline["der_sizing"] == {"storage_view": STORAGE_VIEWS[name], "pv_min_kw": 10.0, **DER}
    assert pipeline["protection_devices"] == PROTECTION
    assert {key: value for key, value in pipeline.items() if key not in ("der_sizing", "ev_control")} == {
        **PIPELINE, **PASS_PIPELINE}
    record = json.loads(written["record"].read_text(encoding="utf-8"))
    assert record["storage_view"] == STORAGE_VIEWS[name]
    assert record["coupling_settings"]["der_sizing"] == DER
    assert record["coupling_settings"]["protection_devices"] == PROTECTION
    for key in ("der_sizing_assumption", "protection_devices_assumption"):
        assert record["assumptions"][f"coupling_settings.{key}"] == settings["coupling_settings"][key]
    block = settings["coupling_settings"]
    assert strategy.pipeline_settings(PIPELINE, settings["strategies"]["cases"][name], block)["der_sizing"] == {
        "storage_view": STORAGE_VIEWS[name], **DER}
    assert "der_sizing" not in PIPELINE and block["der_sizing"] == DER


def test_the_review_is_set_in_the_text_where_it_stands_or_at_the_end():
    assert strategy.review_text("growth_years: 20\n", REVIEW, "A note.") == (
        "growth_years: 20\n\n# A note.\nbaseline_review:\n  mode: as_needed\n  voltage_band: range_a\n")
    assert strategy.review_text("growth_years: 20\r\n", REVIEW, "A note.").count("\r\n") == 6
    for held in ("baseline_review:\n  mode: as_needed\n", "baseline_review: {voltage_band: range_a}  # kept\n",
                 "baseline_review: null\n", "baseline_review:\n  # only a comment\n  mode: null\n"):
        text = strategy.review_text(f"case: low\n{held}", REVIEW, "A note.")
        assert yaml.safe_load(text) == {"case": "low", "baseline_review": REVIEW}
        assert text.count("mode: as_needed") == 1 and ("# kept" in text) == ("# kept" in held)
    with pytest.raises(ValueError, match="already sets baseline_review.voltage_band to another value"):
        strategy.review_text("baseline_review:\n  mode: as_needed\n  voltage_band: range_b\n", REVIEW)
    with pytest.raises(ValueError, match="already sets baseline_review.mode to another value"):
        strategy.review_text('baseline_review:\n  mode: "off"\n', REVIEW)
    with pytest.raises(ValueError, match="does not keep the base keys"):
        strategy.review_text("baseline_review: {max_rounds: 7}\n", REVIEW)
    with pytest.raises(ValueError, match="not a mapping"):
        strategy.review_text("baseline_review: 3\n", REVIEW)


def test_a_base_that_sets_a_coupling_setting_otherwise_stops_and_nothing_is_written(settings, base, building_list,
                                                                                  tmp_path):
    out = tmp_path / "out"
    pipeline, growth = (base / "pipeline_config.yaml").read_bytes(), (base / "growth.yaml").read_bytes()
    others = [("pipeline_config.yaml", yaml.safe_dump({**PIPELINE, "matching_basis": "monthly_peak"}),
               "pipeline_config.yaml already sets matching_basis to another value"),
              ("pipeline_config.yaml", yaml.safe_dump({**PIPELINE, "building_assignment": {"mode": "draw", "file": None}}),
               "pipeline_config.yaml already sets building_assignment.mode to another value"),
              ("pipeline_config.yaml", yaml.safe_dump({**PIPELINE, "building_assignment": {"file": "other.csv"}}),
               "pipeline_config.yaml already sets building_assignment.file to another value"),
              ("pipeline_config.yaml",
               yaml.safe_dump({**PIPELINE, "der_sizing": {"storage_view": "building", "service_transformer_cap": False}}),
               "pipeline_config.yaml already sets der_sizing.service_transformer_cap to another value"),
              ("pipeline_config.yaml", yaml.safe_dump({**PIPELINE, "der_sizing": {"service_transformer_cap_share": 0.5}}),
               "pipeline_config.yaml already sets der_sizing.service_transformer_cap_share to another value"),
              ("pipeline_config.yaml", yaml.safe_dump({**PIPELINE, "protection_devices": "operate"}),
               "pipeline_config.yaml already sets protection_devices to another value"),
              ("growth.yaml", "growth_years: 20\nbaseline_review:\n  voltage_band: range_b\n",
               "growth.yaml already sets baseline_review.voltage_band to another value")]
    for name, text, message in others:
        (base / name).write_bytes(text.encode("utf-8"))
        with pytest.raises(ValueError, match=message) as stopped:
            strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", out, building_list=building_list)
        assert "nothing is overwritten" in str(stopped.value)
        with pytest.raises(ValueError, match=message):
            strategy.main(["--strategy", "reinforce", "--base-settings", str(base), "--runs-root",
                           str(tmp_path / "runs"), "--out", str(out), "--building-list", str(building_list)])
        assert not out.exists() and not (tmp_path / "runs").exists()
        (base / "pipeline_config.yaml").write_bytes(pipeline)
        (base / "growth.yaml").write_bytes(growth)
    # A base that already holds the values of the setup is written as it is.
    (base / "pipeline_config.yaml").write_text(yaml.safe_dump({**PIPELINE, **PASS_PIPELINE, "der_sizing": DER}),
                                               encoding="utf-8")
    (base / "growth.yaml").write_bytes(b"growth_years: 20\nbaseline_review:\n  mode: as_needed\n")
    written = strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", out, building_list=building_list)
    assert yaml.safe_load((written["settings"] / "growth.yaml").read_text(encoding="utf-8"))["baseline_review"] == REVIEW
    assert yaml.safe_load((written["settings"] / "pipeline_config.yaml").read_text(encoding="utf-8")) == {
        **PIPELINE, **PASS_PIPELINE, "ev_control": "uncontrolled", "der_sizing": {"storage_view": "building", **DER}}


def test_the_building_list_is_copied_and_recorded(settings, base, building_list, tmp_path):
    written = strategy.write_strategy(settings, "flex_expected", base, tmp_path / "runs", tmp_path / "out",
                                      building_list=building_list)
    copy_path = written["settings"] / "buildings.csv"
    assert copy_path.read_bytes() == building_list.read_bytes() == LIST.encode("utf-8")
    record = json.loads(written["record"].read_text(encoding="utf-8"))
    assert record["building_list"] == {
        "file": "buildings.csv", "source": building_list.resolve().as_posix(),
        "sha256": hashlib.sha256(LIST.encode("utf-8")).hexdigest(), "rows": 3, "customers": 7}
    assert strategy.read_building_list(copy_path)["sha256"] == record["building_list"]["sha256"]
    marked = tmp_path / "marked.csv"
    marked.write_bytes(b"\xef\xbb\xbf" + LIST.encode("utf-8"))
    assert strategy.read_building_list(marked)["rows"] == 3


def test_a_wrong_header_or_a_missing_list_stops_the_command_and_nothing_is_written(settings, base, building_list,
                                                                                 tmp_path, capsys):
    out = tmp_path / "out"
    wrong = tmp_path / "wrong.csv"
    wrong.write_bytes(LIST.replace("representative,", "feeder,").encode("utf-8"))
    uncounted = tmp_path / "uncounted.csv"
    uncounted.write_bytes(LIST.replace(",2\n", ",two\n").encode("utf-8"))
    for path, message in ((wrong, "has the header 'feeder,shape,sector,bldg_id,count'"),
                          (uncounted, "without a whole number in count"), (tmp_path / "absent.csv", "is not a file"),
                          (None, "no building list given")):
        with pytest.raises(ValueError, match=message):
            strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", out, building_list=path)
        assert not out.exists()
    command = ["--strategy", "reinforce", "--base-settings", str(base), "--runs-root", str(tmp_path / "runs"),
               "--out", str(out)]
    for extra, message in ((["--building-list", str(wrong)], "expected representative,shape,sector,bldg_id,count"),
                           ([], "--building-list")):
        with pytest.raises(SystemExit) as stopped:
            strategy.main(command + extra)
        assert stopped.value.code == 2 and message in capsys.readouterr().err
    assert not out.exists() and not (tmp_path / "runs").exists()


def test_a_setup_without_the_coupling_settings_stops_with_a_clear_message(settings, base, building_list, tmp_path,
                                                                        monkeypatch, capsys):
    out = tmp_path / "out"
    without_one, without_all, without_file = (copy.deepcopy(settings) for _ in range(3))
    del without_one["coupling_settings"]["matching_basis"]
    del without_all["coupling_settings"]
    del without_file["coupling_settings"]["building_assignment"]["file"]
    with pytest.raises(KeyError, match="the setup lacks coupling_settings: matching_basis;"):
        strategy.write_strategy(without_one, "reinforce", base, tmp_path / "runs", out, building_list=building_list)
    with pytest.raises(KeyError, match="coupling_settings: matching_basis, building_assignment, der_sizing, "
                                       "protection_devices, baseline_review;"):
        strategy.write_strategy(without_all, "reinforce", base, tmp_path / "runs", out, building_list=building_list)
    for key in ("der_sizing", "protection_devices"):
        without_key, empty_key = copy.deepcopy(settings), copy.deepcopy(settings)
        del without_key["coupling_settings"][key]
        empty_key["coupling_settings"][key] = None
        for lacking in (without_key, empty_key):
            with pytest.raises(KeyError, match=f"the setup lacks coupling_settings: {key};"):
                strategy.write_strategy(lacking, "reinforce", base, tmp_path / "runs", out,
                                        building_list=building_list)
            assert not out.exists()
        monkeypatch.setattr(strategy, "load_sample_settings", lambda lacking=without_key: lacking)
        with pytest.raises(SystemExit) as stopped:
            strategy.main(["--strategy", "flex_limit", "--base-settings", str(base), "--runs-root",
                           str(tmp_path / "runs"), "--out", str(out), "--building-list", str(building_list)])
        message = capsys.readouterr().err
        assert stopped.value.code == 2 and f"the setup lacks coupling_settings: {key};" in message
        assert "nothing is written" in message and not out.exists()
    not_a_mapping = copy.deepcopy(settings)
    not_a_mapping["coupling_settings"]["der_sizing"] = True
    with pytest.raises(KeyError, match="the setup lacks coupling_settings: der_sizing;"):
        strategy.coupling_settings(not_a_mapping)
    with pytest.raises(ValueError, match="building_assignment.file must be a file name"):
        strategy.write_strategy(without_file, "reinforce", base, tmp_path / "runs", out, building_list=building_list)
    monkeypatch.setattr(strategy, "load_sample_settings", lambda: without_one)
    with pytest.raises(SystemExit) as stopped:
        strategy.main(["--strategy", "reinforce", "--base-settings", str(base), "--runs-root", str(tmp_path / "runs"),
                       "--out", str(out), "--building-list", str(building_list)])
    message = capsys.readouterr().err
    assert stopped.value.code == 2 and "the setup lacks coupling_settings: matching_basis" in message
    assert "nothing is written" in message and not out.exists()
