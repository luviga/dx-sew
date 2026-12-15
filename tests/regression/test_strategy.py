"""The strategy table and the settings folder of a pass, on the setup and a small base folder."""

import copy
import json

import pytest
import yaml

from dxsew import config
from dxsew.runs import strategy

SHARED_OUT = ("shares", "ev_split")
PIPELINE = {"eulp_release": {"residential": "rel_v0_res"}, "horizon_days": 1, "peak_day_rule": "given"}
LOCAL = {"smart_ds_base": "X:/circuits", "runs_root": "X:/old_runs", "eulp_metadata_root": "X:/meta"}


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


def test_flex_at_its_limit_moves_heat_pumps_to_fuel_backup_and_manages_every_car(settings):
    table = strategy.mixes(settings, "flex_limit")
    assert table["stress"]["shares"] == {"baseline": 0.2, "dm": 0.8, "un": 0.0}
    assert all(entry["ev_split"] == {"controlled": 1.0, "uncontrolled": 0.0} for entry in table.values())
    assert strategy.mixes(settings, "flex_expected") == strategy.mixes(settings, "reinforce")


def test_pipeline_settings_add_the_two_keys_of_the_strategy(settings):
    cases = settings["strategies"]["cases"]
    assert strategy.pipeline_settings(PIPELINE, cases["reinforce"]) == {
        **PIPELINE, "ev_control": "uncontrolled", "der_sizing": {"storage_view": "building"}}
    assert strategy.pipeline_settings(PIPELINE, cases["flex_expected"]) == {
        **PIPELINE, "ev_control": "valley_fill_feeder", "der_sizing": {"storage_view": "building"}}
    assert strategy.pipeline_settings(PIPELINE, cases["flex_limit"]) == {
        **PIPELINE, "ev_control": "valley_fill_feeder", "der_sizing": {"storage_view": "feeder"}}
    assert "ev_control" not in PIPELINE


def test_write_strategy_writes_a_complete_folder_that_differs_from_the_base_as_stated(settings, base, tmp_path):
    out = tmp_path / "out"
    runs_root = tmp_path / "runs_flex_limit"
    written = strategy.write_strategy(settings, "flex_limit", base, runs_root, out)
    folder = written["settings"]
    assert sorted(path.name for path in folder.iterdir()) == [
        "defaults.yaml", "given_days.csv", "growth.yaml", "local.yaml", "pipeline_config.yaml",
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
                  strategy.growth_settings(settings)["rates"].items()}}
    assert list(yaml.safe_load(growth)["rates"]) == list(rates["table"]["quantities"])
    local = yaml.safe_load((folder / "local.yaml").read_text(encoding="utf-8"))
    assert local == {**LOCAL, "runs_root": runs_root.as_posix()}
    pipeline = yaml.safe_load((folder / "pipeline_config.yaml").read_text(encoding="utf-8"))
    assert pipeline == {**PIPELINE, "ev_control": "valley_fill_feeder", "der_sizing": {"storage_view": "feeder"}}
    defaults = yaml.safe_load((folder / "defaults.yaml").read_text(encoding="utf-8"))
    assert defaults == {"mixes_file": written["mixes"].resolve().as_posix()}
    assert written["mixes"].parent == out and written["mixes"].suffix == ".yaml"
    assert yaml.safe_load(written["mixes"].read_text(encoding="utf-8")) == strategy.mixes(settings, "flex_limit")
    record = json.loads(written["record"].read_text(encoding="utf-8"))
    assert {key: text for key, text in record["assumptions"].items() if not key.startswith("growth_rates.")} == {
        "adoption.levels_assumption": settings["adoption"]["levels_assumption"],
        "strategies.cases.flex_limit.strategy_assumption":
            settings["strategies"]["cases"]["flex_limit"]["strategy_assumption"],
    }
    assert record["assumptions"] == strategy.sentences(settings, "flex_limit")
    assert record["growth_rates"] == strategy.growth_settings(settings)
    assert record["growth_rates"]["division"] == rates["division"]
    assert record["growth_rates"]["table_file"] == rates["table_file"]
    assert record["storage_view"] == "feeder" and record["heat_pump_group"] == "dm"


def test_write_strategy_overwrites_nothing_and_needs_every_base_file(settings, base, tmp_path):
    out = tmp_path / "out"
    strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", out)
    with pytest.raises(FileExistsError):
        strategy.write_strategy(settings, "reinforce", base, tmp_path / "runs", out)
    (base / "growth.yaml").unlink()
    with pytest.raises(FileNotFoundError):
        strategy.write_strategy(settings, "flex_expected", base, tmp_path / "runs", out)
    assert not (out / "settings_flex_expected").exists()


def test_a_relative_runs_root_and_an_unknown_strategy_stop(settings, base, tmp_path):
    with pytest.raises(ValueError):
        strategy.write_strategy(settings, "reinforce", base, "runs", tmp_path / "out")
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


def test_main_writes_the_three_paths(base, tmp_path, capsys):
    code = strategy.main(["--strategy", "flex_expected", "--base-settings", str(base),
                          "--runs-root", str(tmp_path / "runs_flex_expected"), "--out", str(tmp_path / "out")])
    assert code == 0
    printed = capsys.readouterr().out
    assert "under Flex at expected take-up 20 % of the cars" in printed
    assert (tmp_path / "out" / "settings_flex_expected" / "defaults.yaml").is_file()
