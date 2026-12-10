"""compare_water_sensitivity.py（水域率の元データが異なるランの比較）のテスト。

合成のデータセット・評価セル・results.json を書き、係数を元の単位へ戻す計算は
標準化しない線形回帰の係数と突き合わせて検算する。合成のランは、分析スクリプトと同じく
建物の無いセルの建物高さを 0 で補完してから学習する（補完は本テスト内で独自に行う）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyogrio
import pytest
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import train_test_split

from src.analysis import compare_water_sensitivity as target
from src.common.analysis_runs import RANDOM_SPLIT_TEST_FRACTION
from src.common.config import PROJECT_ROOT
from src.common.evaluation_cells import (
    EVALUATION_CELLS_COLUMNS,
    METADATA_CELLS_KEY,
    METADATA_SETTING_KEYS,
    compute_evaluation_cells_digest,
    resolve_metadata_path,
)
from src.common.regression_models import fit_linear_regression
from src.common.rq3_limited import (
    add_building_height_pc1,
    add_vegetation_water_pc1,
)
from src.common.summary import compute_file_sha256

N_CELLS = 200
RANDOM_STATE = 42
FEATURES = ["LULC_WATER_COV", "LULC_WETLAND_COV", "BUILD_H_MEAN"]
SPLIT_MISMATCH = "標準化係数がランの記録と一致しません"


def build_cells(tmp_path: Path) -> tuple[Path, pd.DataFrame, str]:
    """評価セル CSV とメタデータを書く（データセットとは異なる行順にする）。"""
    order = np.random.default_rng(1).permutation(N_CELLS) + 1
    cells = pd.DataFrame(
        {column: np.zeros(N_CELLS, np.int64) for column in EVALUATION_CELLS_COLUMNS}
    )
    cells["cell_id"] = order
    cells_path = tmp_path / "evaluation_cells_seed42.csv"
    cells.to_csv(cells_path, index=False)
    digest = compute_evaluation_cells_digest(cells)
    metadata: dict[str, Any] = {key: 1 for key in METADATA_SETTING_KEYS}
    metadata[METADATA_CELLS_KEY] = {"digest": digest}
    resolve_metadata_path(cells_path).write_text(json.dumps(metadata), encoding="utf-8")
    return cells_path, cells, digest


def build_dataset() -> pd.DataFrame:
    """水域率・湿地率・建物高さから LST が決まる合成データセットを作る（評価セル外の行も含む）。

    3 行に 1 行は建物が無いセル（建物被覆率・棟数密度が 0、建物高さが欠測）にする。
    """
    rng = np.random.default_rng(0)
    size = N_CELLS + 5
    water = rng.random(size)
    wetland = rng.normal(size=size)
    no_building = np.arange(size) % 3 == 0
    height = np.where(no_building, np.nan, rng.uniform(3.0, 30.0, size))
    lst = (
        30.0
        + 2.0 * wetland
        - 4.0 * water
        + 0.1 * np.nan_to_num(height)
        + rng.normal(scale=0.1, size=size)
    )
    return pd.DataFrame(
        {
            "cell_id": np.arange(1, size + 1),
            "LULC_WATER_COV": water.astype(np.float32),
            "LULC_WETLAND_COV": wetland.astype(np.float32),
            "BUILD_COV": np.where(no_building, 0.0, rng.uniform(0.1, 0.9, size)).astype(np.float32),
            "BUILD_DEN": np.where(no_building, 0.0, rng.uniform(10.0, 90.0, size)).astype(
                np.float32
            ),
            "BUILD_H_MEAN": height.astype(np.float32),
            "BUILD_H_MAX": (height * 1.5 + rng.uniform(0.0, 5.0, size)).astype(np.float32),
            "NDVI": rng.uniform(0.0, 0.8, size).astype(np.float32),
            "NDWI": rng.uniform(-0.5, 0.3, size).astype(np.float32),
            "LST": lst.astype(np.float32),
        }
    )


def fill_heights(dataset: pd.DataFrame) -> pd.DataFrame:
    """建物の無いセルの建物高さを 0 にする（分析スクリプトの補完と同じ規則をテスト側で書く）。"""
    filled = dataset.copy()
    no_building = (filled["BUILD_COV"] == 0) & (filled["BUILD_DEN"] == 0)
    for column in ("BUILD_H_MEAN", "BUILD_H_MAX"):
        filled.loc[no_building & filled[column].isna(), column] = np.float32(0.0)
    return filled


def build_run(
    tmp_path: Path,
    name: str,
    dataset: pd.DataFrame,
    features: Sequence[str] = tuple(FEATURES),
    **overrides: Any,
) -> tuple[Path, dict[str, Any]]:
    """合成データセットで線形回帰を実行し、results.json・fold CSV を書く。

    主成分の合成列は、分析スクリプトと同じく分析サンプル（＝評価セル）上で作る。
    """
    cells_path, cells, digest = build_cells(tmp_path)
    dataset_path = tmp_path / f"{name}.gpkg"
    pyogrio.write_dataframe(dataset, dataset_path, layer=name, driver="GPKG")
    sampled = fill_heights(dataset).set_index("cell_id").loc[cells["cell_id"]].reset_index()
    if "BUILD_H_PC1" in features:
        sampled, _ = add_building_height_pc1(sampled)
    if "VEG_WATER_PC1" in features:
        sampled, _ = add_vegetation_water_pc1(sampled)
    features = list(features)
    x_train, x_test, y_train, y_test = train_test_split(
        sampled[features],
        sampled["LST"],
        test_size=RANDOM_SPLIT_TEST_FRACTION,
        random_state=RANDOM_STATE,
    )
    linear, _, _ = fit_linear_regression(x_train, x_test, y_train, y_test)
    folds_path = tmp_path / f"{name}_folds.csv"
    pd.DataFrame(
        {
            "fold": [1, 2],
            "train_size": [80, 80],
            "test_size": [20, 20],
            **{
                f"{model}_{metric}": [0.7, 0.8]
                for model in ("linear", "rf")
                for metric in ("r2", "rmse", "mae")
            },
        }
    ).to_csv(folds_path, index=False)
    importance = dict(zip(features, np.linspace(0.1, 1.0, len(features)), strict=True))
    cv = {"r2_mean": 0.7, "rmse_mean": 1.0, "mae_mean": 0.8}
    result: dict[str, Any] = {
        "dataset_path": str(dataset_path),
        "features": features,
        "train_size": len(x_train),
        "test_size": len(x_test),
        "evaluation_cells": {"path": str(cells_path), "digest": digest},
        "run_parameters": {"random_state": RANDOM_STATE, "rf_trees": 300},
        "random_split": {
            "linear_regression": linear,
            "random_forest": {
                "metrics": {"r2": 0.8, "rmse": 1.0, "mae": 0.7},
                "feature_importance": importance,
                "permutation_importance": importance,
            },
        },
        "spatial_cv": {
            "linear_regression": cv,
            "random_forest": cv,
            "outputs": {"fold_metrics_csv": str(folds_path)},
        },
        "shap": {"mean_abs_shap": importance},
        "filter_dropout": {"target_distribution": {"after": {"mean": 32.0}}},
        "provenance": {
            "inputs": [{"path": str(dataset_path), "sha256": compute_file_sha256(dataset_path)}]
        },
    }
    result.update(overrides)
    result_path = tmp_path / f"{name}_results.json"
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return result_path, result


def test_coefficient_is_restored_to_original_units(tmp_path: Path) -> None:
    """元の単位の係数が、標準化しない線形回帰の係数 × 0.1 と一致する。"""
    dataset = build_dataset()
    _, result = build_run(tmp_path, "glc", dataset)
    values, inputs = target.load_evaluation_values(result)

    effect = target.describe_water_effect(result, values)

    cells = values["cell_id"]
    sampled = fill_heights(dataset).set_index("cell_id").loc[cells].astype(np.float64)
    x_train, _, y_train, _ = train_test_split(
        sampled[FEATURES],
        sampled["LST"],
        test_size=RANDOM_SPLIT_TEST_FRACTION,
        random_state=RANDOM_STATE,
    )
    raw = LinearRegression().fit(x_train, y_train).coef_[0]
    assert effect["coefficient"]["lst_change_c_per_increment"] == pytest.approx(raw * 0.1, rel=1e-4)
    assert effect["coefficient"]["sign"] == -1
    assert effect["importance"]["shap_mean_abs"] == {
        "value": 0.1,
        "rank": 3,
        "feature_count": 3,
    }
    assert len(inputs) == 3


def test_split_check_is_recorded(tmp_path: Path) -> None:
    """分割を正しく再現できれば係数の検算が通り、差と許容差を記録する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    values, _ = target.load_evaluation_values(result)

    effect = target.describe_water_effect(result, values)

    check = effect["split_check"]
    assert check["max_abs_coefficient_difference"] <= target.COEFFICIENT_TOLERANCE
    assert check["tolerance"] == target.COEFFICIENT_TOLERANCE
    assert check["feature_count"] == len(FEATURES)


@pytest.mark.parametrize(
    ("features", "synthetic"),
    [
        (["LULC_WATER_COV", "LULC_WETLAND_COV", "BUILD_H_PC1"], "BUILD_H_PC1"),
        (["LULC_WATER_COV", "LULC_WETLAND_COV", "BUILD_H_MEAN", "VEG_WATER_PC1"], "VEG_WATER_PC1"),
    ],
    ids=["building_height_pc1", "vegetation_water_pc1"],
)
def test_principal_component_runs_are_reproduced(
    tmp_path: Path, features: list[str], synthetic: str
) -> None:
    """主成分の合成列を持つランも、評価セル上で主成分を作り直して係数の検算が通る。"""
    _, result = build_run(tmp_path, "glc", build_dataset(), features=features)

    values, _ = target.load_evaluation_values(result)
    effect = target.describe_water_effect(result, values)

    assert synthetic in values.columns
    assert not values[synthetic].isna().any()
    assert effect["split_check"]["max_abs_coefficient_difference"] <= target.COEFFICIENT_TOLERANCE
    assert effect["split_check"]["feature_count"] == len(features)


def test_building_heights_are_filled_like_the_analysis(tmp_path: Path) -> None:
    """建物の無いセルの建物高さは 0 で補完され、ランの全説明変数と LST が読まれる。"""
    dataset = build_dataset()
    _, result = build_run(tmp_path, "glc", dataset)

    values, _ = target.load_evaluation_values(result)

    assert list(values.columns) == ["cell_id", *FEATURES, "LST"]
    no_building = dataset.set_index("cell_id").loc[values["cell_id"], "BUILD_COV"].eq(0)
    assert no_building.any()
    assert (values.loc[no_building.to_numpy(), "BUILD_H_MEAN"] == 0).all()


@pytest.mark.parametrize(
    "corrupt",
    [
        # 行が 1 つずれる（学習行数は変わらない）
        lambda values, result: (
            values.iloc[np.roll(np.arange(len(values)), 1)].reset_index(drop=True),
            result,
        ),
        # 乱数シードが違う（学習行数は変わらない）
        lambda values, result: (
            values,
            {**result, "run_parameters": {**result["run_parameters"], "random_state": 0}},
        ),
        # 建物高さの補完が違う（補完したセルに別の値を入れる）
        lambda values, result: (
            values.assign(
                BUILD_H_MEAN=values["BUILD_H_MEAN"].where(
                    values["BUILD_H_MEAN"] != 0, np.float32(10.0)
                )
            ),
            result,
        ),
    ],
    ids=["shifted_rows", "different_seed", "different_fill"],
)
def test_rejects_wrong_split_reproduction(tmp_path: Path, corrupt: Any) -> None:
    """学習行数が一致しても、学習データの中身が違えば係数の不一致で停止する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    values, _ = target.load_evaluation_values(result)
    values, result = corrupt(values, result)

    with pytest.raises(ValueError, match=SPLIT_MISMATCH):
        target.describe_water_effect(result, values)


@pytest.mark.parametrize(("shift", "accepted"), [(5e-7, True), (2e-6, False)])
def test_split_check_tolerance_boundary(tmp_path: Path, shift: float, accepted: bool) -> None:
    """記録との差が許容差（1e-6）以下なら通り、超えれば停止する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    values, _ = target.load_evaluation_values(result)
    coefficients = result["random_split"]["linear_regression"]["standardized_coefficients"]
    coefficients["BUILD_H_MEAN"] += shift

    if accepted:
        effect = target.describe_water_effect(result, values)
        assert effect["split_check"]["max_abs_coefficient_difference"] == pytest.approx(shift)
    else:
        with pytest.raises(ValueError, match=SPLIT_MISMATCH):
            target.describe_water_effect(result, values)


def test_rejects_non_finite_refitted_coefficient(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """当て直した係数が NaN なら、大小比較をすり抜けずに停止する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    values, _ = target.load_evaluation_values(result)

    def fit_with_nan(*args: Any) -> tuple[dict[str, Any], dict[str, float], np.ndarray]:
        """1 変数だけ係数を NaN にした当て直しの結果を返す。"""
        summary, coefficients, prediction = fit_linear_regression(*args)
        return summary, {**coefficients, "BUILD_H_MEAN": float("nan")}, prediction

    monkeypatch.setattr(target, "fit_linear_regression", fit_with_nan)

    with pytest.raises(ValueError, match=f"{SPLIT_MISMATCH}（最大の差 nan、BUILD_H_MEAN"):
        target.describe_water_effect(result, values)


def test_rejects_different_coefficient_features(tmp_path: Path) -> None:
    """記録の標準化係数の変数が当て直しと違えば停止する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    values, _ = target.load_evaluation_values(result)
    coefficients = result["random_split"]["linear_regression"]["standardized_coefficients"]
    coefficients["NDBI"] = 0.0

    with pytest.raises(ValueError, match="説明変数がランの記録と一致しません"):
        target.describe_water_effect(result, values)


def test_rejects_run_without_water_feature(tmp_path: Path) -> None:
    """水域率が説明変数に無いラン（分散 0 で除外された等）は停止する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    values, _ = target.load_evaluation_values(result)

    with pytest.raises(ValueError, match="ランの説明変数にありません"):
        target.describe_water_effect({**result, "features": FEATURES[1:]}, values)


def test_run_writes_comparison(tmp_path: Path) -> None:
    """水域列だけが違うランを比べ、差・水域率の要約・来歴を書く。"""
    glc_path, _ = build_run(tmp_path, "glc", build_dataset())
    variant_data = build_dataset()
    variant_data["LULC_WATER_COV"] = (variant_data["LULC_WATER_COV"] * 0.5).astype(np.float32)
    jrc_path, _ = build_run(tmp_path, "jrc", variant_data)

    result_path = target.run(glc_path, [("jrc_monthly", jrc_path)], tmp_path / "out")

    result = json.loads(result_path.read_text(encoding="utf-8"))
    effects = result["water_effects"]
    assert list(effects) == ["glc", "jrc_monthly"]
    # 水域率を半分にすると標準化係数は変わらず、元の単位の係数は 2 倍になる
    assert effects["jrc_monthly"]["coefficient"]["standardized"] == pytest.approx(
        effects["glc"]["coefficient"]["standardized"], rel=1e-4
    )
    assert effects["jrc_monthly"]["coefficient"]["lst_change_c_per_increment"] == pytest.approx(
        2 * effects["glc"]["coefficient"]["lst_change_c_per_increment"], rel=1e-3
    )
    assert effects["jrc_monthly"]["coefficient"]["same_sign_as_baseline"] is True
    assert effects["jrc_monthly"]["evaluation_cells"]["pearson_with_glc"] == pytest.approx(1.0)
    assert "spatial_cv_paired" in result["comparisons"]["jrc_monthly"]
    table = pd.read_csv(tmp_path / "out" / "water_sensitivity_comparison_importance.csv")
    assert set(table["variant_name"]) == {"jrc_monthly"}
    # 評価セルの入力が重複して記録されないこと
    paths = [record["path"] for record in result["provenance"]["inputs"]]
    assert len(paths) == len(set(paths)) == 8


def test_run_rejects_different_target(tmp_path: Path) -> None:
    """LST が異なるデータセットのランは、取り違えとして拒否する。"""
    glc_path, _ = build_run(tmp_path, "glc", build_dataset())
    other = build_dataset()
    other["LST"] += 1.0
    jrc_path, _ = build_run(tmp_path, "jrc", other)

    with pytest.raises(ValueError, match="LST が GLC 版と"):
        target.run(glc_path, [("jrc_monthly", jrc_path)], tmp_path / "out")


def test_run_stops_when_water_is_constant(tmp_path: Path) -> None:
    """水域率が一定の版は、相関（pearson_with_glc）を求める前に分散 0 で停止する。

    評価セルで一定なら学習データでも一定のため、相関が NaN のまま出力されることはない。
    """
    glc_path, _ = build_run(tmp_path, "glc", build_dataset())
    constant = build_dataset().assign(LULC_WATER_COV=np.float32(0.3))
    jrc_path, _ = build_run(tmp_path, "jrc", constant)

    with pytest.raises(ValueError, match="分散が 0"):
        target.run(glc_path, [("jrc_monthly", jrc_path)], tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_run_rejects_duplicate_names(tmp_path: Path) -> None:
    """ランの名前の重複と、基準と同じ名前を拒否する。"""
    for names in (["a", "a"], ["glc"]):
        with pytest.raises(ValueError, match="名前が重複"):
            target.run(tmp_path / "x", [(name, tmp_path / "x") for name in names], tmp_path)


@pytest.mark.parametrize(
    ("column", "row"),
    [
        # 水域率の欠測（共通セルの外のセルが混ざっている）
        ("LULC_WATER_COV", 0),
        # 建物があるセルの建物高さの欠測（補完の対象外）
        ("BUILD_H_MEAN", 1),
    ],
)
def test_rejects_missing_values(tmp_path: Path, column: str, row: int) -> None:
    """評価セルに説明変数の欠測があれば停止する。"""
    dataset = build_dataset()
    _, result = build_run(tmp_path, "glc", dataset)
    if column == "BUILD_H_MEAN":
        # 前提: 建物があるセル（補完されずに欠測のまま残る）
        assert dataset.loc[row, "BUILD_COV"] > 0
    dataset.loc[row, column] = np.nan
    dataset_path = tmp_path / "glc.gpkg"
    pyogrio.write_dataframe(dataset, dataset_path, layer="glc", driver="GPKG")
    # 欠測の検査だけを見るため、書き直したファイルのハッシュを記録に合わせる
    result["provenance"]["inputs"][0]["sha256"] = compute_file_sha256(dataset_path)

    with pytest.raises(ValueError, match="1 件で説明変数または LST"):
        target.load_evaluation_values(result)


def test_rejects_dataset_without_required_column(tmp_path: Path) -> None:
    """補完の判定に使う列が無いデータセットは停止する（pyogrio は無い列を黙って読み飛ばす）。"""
    dataset = build_dataset()
    _, result = build_run(tmp_path, "glc", dataset)
    dataset_path = tmp_path / "glc.gpkg"
    pyogrio.write_dataframe(
        dataset.drop(columns=["BUILD_DEN"]), dataset_path, layer="glc", driver="GPKG"
    )
    result["provenance"]["inputs"][0]["sha256"] = compute_file_sha256(dataset_path)

    with pytest.raises(ValueError, match=r"必要な列がありません: \['BUILD_DEN'\]"):
        target.load_evaluation_values(result)


def test_rejects_dataset_changed_after_run(tmp_path: Path) -> None:
    """同じパスへ水域率を変えて作り直したデータセットは拒否する（評価セルの digest は通る）。"""
    dataset = build_dataset()
    _, result = build_run(tmp_path, "glc", dataset)
    dataset["LULC_WATER_COV"] = dataset["LULC_WATER_COV"] * 0.5
    pyogrio.write_dataframe(dataset, tmp_path / "glc.gpkg", layer="glc", driver="GPKG")

    with pytest.raises(ValueError, match="データセットがランの実行時と異なります"):
        target.load_evaluation_values(result)


def test_rejects_run_without_dataset_hash(tmp_path: Path) -> None:
    """ランの来歴にデータセットのハッシュが無ければ停止する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    result["provenance"]["inputs"] = [{"path": "data/output/other.gpkg", "sha256": "x"}]

    with pytest.raises(ValueError, match="ハッシュが記録されていません"):
        target.load_evaluation_values(result)


def test_rejects_different_cells_digest(tmp_path: Path) -> None:
    """ランの記録と異なる評価セル CSV は拒否する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    result["evaluation_cells"]["digest"] = "other"

    with pytest.raises(ValueError, match="ランの記録と異なります"):
        target.load_evaluation_values(result)


def test_rejects_train_size_mismatch_and_constant_water(tmp_path: Path) -> None:
    """学習行数が記録と合わない・水域率の分散が 0 の場合は停止する。"""
    _, result = build_run(tmp_path, "glc", build_dataset())
    values, _ = target.load_evaluation_values(result)

    with pytest.raises(ValueError, match="学習行数"):
        target.describe_water_effect({**result, "train_size": 1}, values)
    with pytest.raises(ValueError, match="分散が 0"):
        target.describe_water_effect(result, values.assign(LULC_WATER_COV=0.0))


def test_argument_parser_collects_variants() -> None:
    """--variant を複数指定でき、省略すると停止する。"""
    parser = target.build_argument_parser()
    args = parser.parse_args(["--baseline", "g", "--variant", "a", "x", "--variant", "b", "y"])

    assert args.variant == [["a", "x"], ["b", "y"]]
    with pytest.raises(SystemExit):
        parser.parse_args(["--baseline", "g"])


def test_watch_paths_exist() -> None:
    """追加監視パスはすべて実在するファイルを指す。"""
    missing = [path for path in target.WATCH_PATHS if not (PROJECT_ROOT / path).is_file()]

    assert missing == []
