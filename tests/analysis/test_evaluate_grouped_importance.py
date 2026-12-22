"""src/analysis/evaluate_grouped_importance.py のテスト。

合成データで小さい分析ランの results.json と標本 CSV を作り、再現の検査・集計・出力の
結線を確かめる。実データの再現は、CLI の実行時の検査（`verify_reproduction`）で確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.analysis import evaluate_grouped_importance as target
from src.analysis.grouped_importance import FEATURE_GROUPS, compute_signed_shap
from src.common.analysis_runs import run_random_split_models
from src.common.run_parameters import build_run_parameters

FEATURES = [name for columns in FEATURE_GROUPS.values() for name in columns]
N_ROWS = 200
N_TREES = 5


def write_run(directory: Path, seed: int) -> Path:
    """float32 の合成データで学習した分析ランの results.json と標本 CSV を書く。

    Args:
        directory: 出力先。
        seed: 分析ランの乱数シード。

    Returns:
        Path: results.json のパス。
    """
    rng = np.random.default_rng(0)
    sample = pd.DataFrame(rng.normal(size=(N_ROWS, len(FEATURES))), columns=FEATURES)
    # 市街地系の 2 変数に強い効果を与え、1 位のグループが市街地系になるようにする
    sample["LST"] = 30 + 3 * sample["NDBI"] + 2 * sample["LULC_BUILT_COV"] + sample["ELEV_MEAN"]
    sample = sample.astype("float32")
    split = run_random_split_models(sample, FEATURES, "LST", seed, N_TREES)
    shap_values = compute_signed_shap(
        split.rf_model,
        split.x_test.reset_index(drop=True).sample(n=20, random_state=seed),
        split.x_train.sample(n=30, random_state=seed),
    )
    sample_path = directory / f"seed{seed}_sample.csv"
    sample.assign(cell_id=range(N_ROWS)).to_csv(sample_path, index=False, encoding="utf-8")
    result = {
        "dataset_path": "data/output/datasets/dataset_limited_20220906_032358_hanoi_90m.gpkg",
        "sample_path": str(sample_path),
        "sample_size": N_ROWS,
        "features": FEATURES,
        "analysis_area": "survey",
        "filter_columns": FEATURES,
        "required_mask_columns": ["IN_ANALYSIS_AREA_SURVEY"],
        "require_valid_gis_mask": False,
        "lst_valid_ratio_threshold": 0.5,
        "run_parameters": build_run_parameters(
            random_state=seed,
            rf_trees=N_TREES,
            requested_sample_size=N_ROWS,
            scale_m=90,
            requested_shap_sample_size=20,
            requested_shap_background_size=30,
        ),
        "random_split": {"random_forest": split.rf_result},
        "shap": {
            "sample_size": 20,
            "background_size": 30,
            "mean_abs_shap": shap_values.abs().mean().to_dict(),
        },
    }
    result_path = directory / f"seed{seed}_results.json"
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return result_path


@pytest.fixture(scope="module")
def run_paths(tmp_path_factory):
    """シードだけが違う 2 つの分析ランの results.json のパスを返す。"""
    directory = tmp_path_factory.mktemp("runs")
    return [write_run(directory, seed) for seed in (42, 43)]


def edit_result(source: Path, directory: Path, edit) -> Path:
    """results.json を読み、`edit` で書き換えたものを別の場所に書く。"""
    result = json.loads(source.read_text(encoding="utf-8"))
    edit(result)
    path = directory / "edited_results.json"
    path.write_text(json.dumps(result), encoding="utf-8")
    return path


def test_main_writes_results(run_paths, tmp_path):
    """2 シードのランを 1 条件にまとめ、JSON と CSV を書き出す。"""
    target.main(["--results", *map(str, run_paths), "--output-dir", str(tmp_path)])

    result = json.loads((tmp_path / "grouped_importance_results.json").read_text("utf-8"))
    assert [run["random_state"] for run in result["runs"]] == [42, 43]
    for run in result["runs"]:
        assert max(run["reproduction_max_abs_difference"].values()) < 1e-9
    (condition,) = result["conditions"]
    assert condition["random_states"] == [42, 43]
    assert condition["analysis_area"] == "survey"
    assert condition["scale_m"] == 90
    assert condition["top_group"]["top_by_seed"]["shap"] == {"42": "urban", "43": "urban"}
    assert condition["top_group"]["same_for_all_seeds"] == {"permutation": True, "shap": True}
    assert condition["top_group"]["same_in_both_measures"] is True
    assert "src/analysis/grouped_importance.py" in result["provenance"]["code"]["watch_paths"]
    assert len(result["provenance"]["inputs"]) == 4

    groups = pd.read_csv(tmp_path / "grouped_importance_groups.csv", encoding="utf-8")
    # （4 グループ＋内訳 3）× 2 シード。順位は level ごとに 1 から付く
    assert len(groups) == 14
    ranks = groups.groupby(["random_state", "level"])["shap_rank"].apply(sorted)
    assert ranks.loc[(42, "group")] == [1, 2, 3, 4]
    assert ranks.loc[(42, "urban_breakdown")] == [1, 2, 3]
    assert (groups["shap_mean_abs_of_sum"] <= groups["shap_sum_of_mean_abs"] + 1e-12).all()
    features = pd.read_csv(tmp_path / "grouped_importance_features.csv", encoding="utf-8")
    assert len(features) == 28


def test_single_feature_group_matches_recorded_permutation(run_paths):
    """1 変数のグループ（地形・道路）は、記録された個々の Permutation 重要度と一致する。"""
    evaluation = target.evaluate_result(run_paths[0])
    groups = evaluation["groups"].set_index("group")["permutation_mean"]
    features = evaluation["features"].set_index("feature")["permutation_importance"]
    assert groups["terrain"] == pytest.approx(features["ELEV_MEAN"], abs=1e-9)
    assert groups["urban_roads"] == pytest.approx(features["ROAD_DEN"], abs=1e-9)


def test_parallel_matches_sequential(run_paths):
    """並列に計算しても、順序と値が 1 つずつの計算と同じになる。"""
    sequential = target.evaluate_results(run_paths, jobs=1)
    parallel = target.evaluate_results(run_paths, jobs=2)
    for left, right in zip(sequential, parallel, strict=True):
        assert left["condition"] == right["condition"]
        pd.testing.assert_frame_equal(left["groups"], right["groups"])


def test_rejects_result_that_is_not_reproduced(run_paths, tmp_path):
    """記録された重要度と合わなければ、結果を保存せずに止める。"""

    def shift(result):
        """1 変数の記録値をずらす。"""
        result["random_split"]["random_forest"]["permutation_importance"]["NDBI"] += 0.01

    path = edit_result(run_paths[0], tmp_path, shift)
    with pytest.raises(ValueError, match="permutation_importance が既存の結果と一致しません"):
        target.run_evaluation([path], tmp_path / "out", jobs=1)
    assert not (tmp_path / "out").exists()


def test_rejects_shap_that_is_not_reproduced(run_paths, tmp_path):
    """平均絶対 SHAP が合わない場合も止める。"""

    def shift(result):
        """1 変数の記録値をずらす。"""
        result["shap"]["mean_abs_shap"]["NDBI"] += 0.01

    with pytest.raises(ValueError, match="mean_abs_shap が既存の結果と一致しません"):
        target.evaluate_result(edit_result(run_paths[0], tmp_path, shift))


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda result: result["features"].remove("ELEV_MEAN"), "対象の説明変数に無い"),
        (
            lambda result: result["run_parameters"].update(permutation_n_repeats=3),
            "permutation_n_repeats が分析ランと現在のコードで違います",
        ),
    ],
)
def test_rejects_invalid_result_before_evaluation(run_paths, tmp_path, monkeypatch, edit, message):
    """2 つ目の結果の説明変数・固定値が合わない場合も、計算を始める前に止める。"""
    monkeypatch.setattr(target, "evaluate_results", lambda *_: pytest.fail("計算が始まった"))
    edited = edit_result(run_paths[1], tmp_path, edit)
    with pytest.raises(ValueError, match=message):
        target.run_evaluation([run_paths[0], edited], tmp_path / "out", jobs=1)


def test_rejects_sample_with_different_row_count(run_paths, tmp_path):
    """標本 CSV の行数が記録と違う結果をエラーにする。"""
    edited = edit_result(
        run_paths[0], tmp_path, lambda result: result.update(sample_size=N_ROWS + 1)
    )
    with pytest.raises(ValueError, match="行数が記録と違います"):
        target.evaluate_result(edited)


def test_load_sample_rejects_missing_values(tmp_path):
    """標本 CSV に欠測があればエラーにする。"""
    path = tmp_path / "sample.csv"
    pd.DataFrame({"NDBI": [0.1, None], "LST": [30.0, 31.0]}).to_csv(
        path, index=False, encoding="utf-8"
    )
    with pytest.raises(ValueError, match="欠測があります"):
        target.load_sample({"features": ["NDBI"], "sample_path": str(path), "sample_size": 2})


@pytest.mark.parametrize(
    ("recorded", "reproduced", "name"),
    [
        ({"r2": 0.5}, {"r2": float("nan")}, "r2"),
        # 有限の値の後ろの NaN は、max だけでは読み飛ばされる
        ({"r2": 0.5, "rmse": 1.0}, {"r2": 0.5, "rmse": float("nan")}, "rmse"),
        ({"r2": 0.5, "rmse": float("inf")}, {"r2": 0.5, "rmse": 1.0}, "rmse"),
    ],
)
def test_verify_reproduction_rejects_non_finite(recorded, reproduced, name):
    """記録・学習し直した値のどちらかが有限でなければ、項目の順によらず止める。"""
    with pytest.raises(ValueError, match=f"有限でない値があります: \\['{name}'\\]"):
        target.verify_reproduction({"metrics": recorded}, {"metrics": reproduced})


def test_rejects_duplicated_run_before_evaluation(run_paths, tmp_path, monkeypatch):
    """同じ条件・同じシードの結果を 2 回渡すと、計算を始める前に止める。"""
    monkeypatch.setattr(target, "evaluate_results", lambda *_: pytest.fail("計算が始まった"))
    with pytest.raises(ValueError, match="重複しています"):
        target.run_evaluation([run_paths[0], run_paths[0]], tmp_path / "out", jobs=1)


@pytest.mark.parametrize(
    ("edit", "name"),
    [
        (lambda result: result["run_parameters"].update(rf_trees=N_TREES + 1), "rf_trees"),
        (lambda result: result.update(sample_size=N_ROWS + 1), "sample_size"),
        (lambda result: result.update(evaluation_cells={"digest": "x"}), "uses_evaluation_cells"),
        (lambda result: result["shap"].update(sample_size=10), "shap_sample_size"),
        (
            lambda result: result.update(building_existence_mode="stratify"),
            "building_existence_mode",
        ),
        (lambda result: result["filter_columns"].remove("NDBI"), "filter_columns"),
        (lambda result: result["required_mask_columns"].clear(), "required_mask_columns"),
        (lambda result: result.update(require_valid_gis_mask=True), "require_valid_gis_mask"),
    ],
)
def test_validate_runs_rejects_different_settings(run_paths, edit, name):
    """同じ条件の中で、シード以外の設定が違う結果をエラーにする。"""
    first, second = (json.loads(path.read_text(encoding="utf-8")) for path in run_paths)
    target.validate_runs([first, second])
    edit(second)
    with pytest.raises(ValueError, match=f"設定が違います.*'{name}'"):
        target.validate_runs([first, second])


@pytest.mark.parametrize("seed", [43, 42])
def test_validate_runs_rejects_same_named_dataset_in_other_folder(run_paths, seed):
    """名前が同じで場所の違うデータセットは、シードが違っても同じでも止める。"""
    first, second = (json.loads(path.read_text(encoding="utf-8")) for path in run_paths)
    second["run_parameters"]["random_state"] = seed
    second["dataset_path"] = second["dataset_path"].replace("datasets/", "datasets/other/")
    with pytest.raises(ValueError, match="同じ名前で場所の違うデータセットがあります"):
        target.validate_runs([first, second])


def test_validate_runs_allows_different_settings_between_conditions(run_paths):
    """条件（解像度）が違えば、シードが同じでも設定が違ってもよい。"""
    first = json.loads(run_paths[0].read_text(encoding="utf-8"))
    second = json.loads(run_paths[0].read_text(encoding="utf-8"))
    second["run_parameters"].update(scale_m=30, rf_trees=N_TREES + 1)
    target.validate_runs([first, second])


def test_summarize_conditions_keeps_conditions_apart():
    """シードの間の平均・最小・最大・順位の幅を条件ごとに求め、条件を混ぜない。"""
    base = {"dataset": "d", "analysis_area": "survey", "scale_m": 90}
    other = {"dataset": "d", "analysis_area": "roi", "scale_m": 30}
    rows = [
        # 条件・シード・（a の重要度と順位）・（b の重要度と順位）
        (base, 42, (1.0, 1), (0.5, 2)),
        (base, 43, (2.0, 2), (3.0, 1)),
        (other, 42, (9.0, 1), (8.0, 2)),
    ]
    groups, features = [], []
    for condition, seed, *items in rows:
        for name, (value, rank) in zip(("a", "b"), items, strict=True):
            common = {**condition, "random_state": seed, "permutation_rank": rank}
            groups.append(
                {
                    **common,
                    "level": "group",
                    "group": name,
                    "permutation_mean": value,
                    "shap_mean_abs_of_sum": value * 10,
                    "shap_rank": rank,
                }
            )
            features.append(
                {
                    **common,
                    "group": name,
                    "feature": name.upper(),
                    "permutation_importance": value,
                    "mean_abs_shap": value * 10,
                    "shap_rank": rank,
                }
            )
    first, second = target.summarize_conditions(pd.DataFrame(groups), pd.DataFrame(features))

    assert first["random_states"] == [42, 43]
    assert first["groups"][0] == {
        "level": "group",
        "group": "a",
        "permutation_mean": {"mean": 1.5, "min": 1.0, "max": 2.0, "rank_min": 1, "rank_max": 2},
        "shap_mean_abs_of_sum": {
            "mean": 15.0,
            "min": 10.0,
            "max": 20.0,
            "rank_min": 1,
            "rank_max": 2,
        },
    }
    assert first["features"][1]["feature"] == "B"
    assert first["features"][1]["mean_abs_shap"]["max"] == 30.0
    assert first["top_group"]["same_for_all_seeds"] == {"permutation": False, "shap": False}
    assert (second["analysis_area"], second["scale_m"]) == ("roi", 30)
    assert second["random_states"] == [42]
    assert second["groups"][0]["permutation_mean"]["mean"] == 9.0


def test_summarize_top_detects_seed_change():
    """1 位がシードで入れ替わる場合と、重要度の種類で違う場合を区別する。"""
    table = pd.DataFrame(
        {
            "random_state": [42, 42, 43, 43],
            "group": ["a", "b", "a", "b"],
            "permutation_rank": [1, 2, 1, 2],
            "shap_rank": [1, 2, 2, 1],
        }
    )
    summary = target.summarize_top(table, "group", target.GROUP_MEASURES)
    assert summary["same_for_all_seeds"] == {"permutation": True, "shap": False}
    assert summary["same_in_both_measures"] is False


def test_parse_arguments_rejects_invalid_jobs():
    """並列数が 1 未満ならエラーにする。"""
    with pytest.raises(SystemExit):
        target.parse_arguments(["--results", "a.json", "--output-dir", "out", "--jobs", "0"])
