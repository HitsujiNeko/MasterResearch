"""水域率の元データだけが異なる分析ランを、同じ評価セルで比べる。

`build_water_sensitivity_datasets` が作った派生データセット（JRC 版）と、主採用の
データセット（GLC 版）を、同じ評価セル・同じ fold で実行した `analysis_rq3_limited` の
results.json を読み、GLC 版を基準に JRC 版との差を求める（差の向きは JRC 版 − GLC 版）。

出力するもの:
- 評価指標（ランダム分割・Spatial CV）と差、Spatial CV の fold ごとの対応のある差と
  補正 t 区間、変数の寄与と順位（SHAP・Permutation 重要度・不純度重要度・標準化係数）。
  いずれも `run_comparison.compare_run_pair` を使う。
- 水域率 `LULC_WATER_COV` に絞った要約。各ランでの寄与の値・順位と、線形回帰の係数の
  符号・大きさ（二重計上の相手になりやすい湿地 `LULC_WETLAND_COV` の標準化係数も並べる）。
  係数は標準化係数に加えて、水域率が 0.1（10 ポイント）増えたときの LST の変化（°C）に
  戻した値を示す。標準化係数は説明変数の標準偏差に比例するため、水域の広さ
  （標準偏差）が違う元データどうしでは、標準化係数の差だけでは効果の大きさの差を読めない。

係数を元の単位へ戻すには学習データの標準偏差が要る。results.json には記録されていないため、
データセットと評価セルから、分析スクリプトと同じ分割（`train_test_split`・同じ乱数シード）を
再現して求める。再現が正しいかは、学習行数に加えて、再現した学習データで全説明変数の線形回帰を
当て直し、標準化係数が results.json の記録と一致することで確かめる（学習行数は評価セル数だけで
決まり、行の中身のずれを検出できないため）。当て直しには、分析スクリプトと同じ建物高さの
欠測補完（`rq3_limited.fill_missing_building_heights`）と同じ回帰の関数を使う。

精度の優劣ではなく、結論（寄与の順位・係数の符号）が水域データの選択で変わるかを見る。

実行例::

    python -m src.analysis.compare_water_sensitivity \
        --baseline {GLC 版の results.json} \
        --variant jrc_monthly {月次の results.json} \
        --variant jrc_occ50 {Occurrence 50% の results.json} \
        --variant jrc_occ25 {Occurrence 25% の results.json}
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyogrio
from sklearn.model_selection import train_test_split

from src.common.analysis_runs import RANDOM_SPLIT_TEST_FRACTION
from src.common.config import PRIMARY_OBSERVATION_ID, PROJECT_ROOT
from src.common.evaluation_cells import CELL_ID_COLUMN, load_evaluation_set
from src.common.evaluation_results import (
    load_result,
    resolve_recorded_path,
)
from src.common.log_setup import configure_logging
from src.common.paths import (
    resolve_existing_path,
    resolve_relative_to_project_root,
    to_project_relative_string,
)
from src.common.regression_models import fit_linear_regression
from src.common.rq3_limited import (
    BUILD_COVERAGE_COLUMN,
    BUILD_DENSITY_COLUMN,
    BUILDING_HEIGHT_COLUMNS,
    BUILDING_HEIGHT_PC1_COLUMN,
    NDWI_COLUMN,
    VEGETATION_INDEX_COLUMN,
    VEGETATION_WATER_PC1_COLUMN,
    add_building_height_pc1,
    add_vegetation_water_pc1,
    fill_missing_building_heights,
)
from src.common.run_comparison import (
    IMPORTANCE_FAMILIES,
    compare_run_pair,
    get_nested,
    rank_features,
)
from src.common.summary import build_provenance, compute_file_sha256, save_summary
from src.common.water_comparison import (
    WATER_FRACTION_THRESHOLD,
)

SCRIPT_NAME = "src.analysis.compare_water_sensitivity"
# 比較と建物高さ補完の定義は `src/common/` にあり、既定の監視に含まれる。次のスクリプトは
# import していないが、比較する結果を作る側や同じ手順を持つ側であるため、陳腐化の見逃しを
# 避ける側で監視する
WATCH_PATHS: tuple[str, ...] = (
    "src/analysis/lst_emissivity_sensitivity.py",
    "src/analysis/compare_common_evaluation.py",
    "src/analysis/compare_water_sources.py",
    "src/analysis/analysis_rq3_limited.py",
)
DEFAULT_OUTPUT_DIR = (
    PROJECT_ROOT / "data" / "output" / "limited" / f"{PRIMARY_OBSERVATION_ID}_water_sensitivity"
)
OUTPUT_PREFIX = "water_sensitivity_comparison"

BASELINE_NAME = "glc"
DIFFERENCE_DIRECTION = "JRC 版 − GLC 版"
WATER_COLUMN = "LULC_WATER_COV"
WETLAND_COLUMN = "LULC_WETLAND_COV"
TARGET_COLUMN = "LST"
COEFFICIENT_FAMILY = "lr_standardized_coefficient"
# 係数を元の単位で示すときの水域率の増分（10 ポイント）
WATER_INCREMENT = 0.1
# 分割の再現の検算で、当て直した標準化係数と記録との差の絶対値の許容差
COEFFICIENT_TOLERANCE = 1e-6
# 分析スクリプトが分析サンプル上で作る合成列（データセットには無い）→ (元の列, 作る関数)。
# 評価セルを使うランでは分析サンプル＝評価セルのため、評価セルに同じ関数を当てれば同じ
# 主成分を再現できる
SYNTHETIC_FEATURES: dict[str, tuple[tuple[str, ...], Callable[..., Any]]] = {
    BUILDING_HEIGHT_PC1_COLUMN: (tuple(BUILDING_HEIGHT_COLUMNS), add_building_height_pc1),
    VEGETATION_WATER_PC1_COLUMN: (
        (VEGETATION_INDEX_COLUMN, NDWI_COLUMN),
        add_vegetation_water_pc1,
    ),
}

logger = logging.getLogger(__name__)


def build_argument_parser() -> argparse.ArgumentParser:
    """コマンドライン引数のパーサを作る。

    Returns:
        パーサ。
    """
    parser = argparse.ArgumentParser(
        description="水域率の元データだけが異なる分析ランを、同じ評価セルで比べる。"
    )
    parser.add_argument("--baseline", type=Path, required=True, help="GLC 版の results.json")
    parser.add_argument(
        "--variant",
        nargs=2,
        action="append",
        required=True,
        metavar=("NAME", "RESULTS_JSON"),
        help="JRC 版の名前と results.json（複数指定可）",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="出力先")
    return parser


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。
    Returns:
        解析済み引数。
    """
    return build_argument_parser().parse_args(argv)


def validate_dataset_hash(result: dict[str, Any], dataset_path: Path) -> None:
    """読み直すデータセットが、ランの実行時（学習時）と同じファイルであることを確かめる。

    評価セル CSV の digest はセルの並びだけを表し、水域率の値を含まない。同じパスへ
    別の水域率でデータセットを作り直すと、水域率の標準偏差だけが変わり、元の単位の
    係数が黙って誤る。そのため、ランの来歴（`provenance.inputs`）に記録された
    SHA-256 と、現在のファイルの SHA-256 を照合する。

    Args:
        result: 評価セルを使ったランの results.json。
        dataset_path: 読み直すデータセットの絶対パス。

    Raises:
        ValueError: ランの来歴にデータセットのハッシュが無い場合、または一致しない場合。
    """
    target_path = dataset_path.resolve()
    recorded = [
        record.get("sha256")
        for record in result.get("provenance", {}).get("inputs", [])
        if resolve_recorded_path(str(record.get("path", ""))).resolve() == target_path
    ]
    if not recorded or recorded[0] is None:
        raise ValueError(
            f"ランの来歴にデータセットのハッシュが記録されていません: {dataset_path.name}"
        )
    current = compute_file_sha256(dataset_path)
    if current != recorded[0]:
        raise ValueError(
            f"データセットがランの実行時と異なります: {dataset_path.name}"
            f"（現在: {current[:12]}、ラン: {str(recorded[0])[:12]}）"
        )


def resolve_value_columns(result: dict[str, Any]) -> list[str]:
    """評価セルについてデータセットから読む値の列（`cell_id` を除く）を、ランの記録から決める。

    Args:
        result: ランの results.json。

    Returns:
        ランの説明変数（記録の順。合成列はその元の列に置き換える）・水域率・湿地率・LST を
        重複なく並べた列名。
    """
    columns: list[str] = []
    for feature in (str(column) for column in result["features"]):
        if feature in SYNTHETIC_FEATURES:
            columns.extend(SYNTHETIC_FEATURES[feature][0])
        else:
            columns.append(feature)
    return list(dict.fromkeys([*columns, WATER_COLUMN, WETLAND_COLUMN, TARGET_COLUMN]))


def add_synthetic_features(result: dict[str, Any], values: pd.DataFrame) -> pd.DataFrame:
    """ランの説明変数にある合成列（主成分）を、分析スクリプトと同じ関数で評価セルに作る。

    分析スクリプトは主成分を分析サンプル全体で 1 回 fit する。評価セルを使うランでは
    分析サンプルが評価セル（建物高さの補完後・同じ行順）と一致するため、同じ母集団で fit できる。

    Args:
        result: ランの results.json。
        values: 評価セルの行順にそろえ、欠測が無いことを確かめた値の表。

    Returns:
        合成列を加えた表（合成列が無いランでは `values` のまま）。
    """
    for feature in (str(column) for column in result["features"]):
        if feature in SYNTHETIC_FEATURES:
            values, _ = SYNTHETIC_FEATURES[feature][1](values)
    return values


def load_evaluation_values(result: dict[str, Any]) -> tuple[pd.DataFrame, list[Path]]:
    """評価セルの説明変数と LST を、評価セルの行順で読む。

    分割の再現を係数で検算できるよう、ランの説明変数を全列読み、分析スクリプトと同じ
    建物高さの欠測補完を当てる。主成分の合成列は、元の列を読んで評価セル上で作る。

    Args:
        result: 評価セルを使ったランの results.json。

    Returns:
        (`cell_id`・説明変数（合成列とその元の列を含む）・水域率・湿地率・LST の表,
        読み込んだ入力ファイルのパス)。

    Raises:
        ValueError: データセットまたは評価セル CSV がランの記録と異なる場合、データセットに
            説明変数・LST・建物高さの補完の判定に使う列が無い場合、評価セルがデータセットに
            無い場合、または説明変数・LST に欠測がある場合。
    """
    dataset_path = resolve_existing_path(resolve_recorded_path(str(result["dataset_path"])))
    validate_dataset_hash(result, dataset_path)
    cells_path = resolve_existing_path(
        resolve_recorded_path(get_nested(result, ("evaluation_cells", "path")))
    )
    evaluation_set = load_evaluation_set(cells_path)
    recorded_digest = get_nested(result, ("evaluation_cells", "digest"))
    if evaluation_set.digest != recorded_digest:
        raise ValueError(
            f"評価セル CSV がランの記録と異なります: {cells_path}"
            f"（CSV: {evaluation_set.digest}、ラン: {recorded_digest}）"
        )
    value_columns = resolve_value_columns(result)
    # 建物高さの補完の判定に使う列も読む（補完後は値の列だけを残す）
    read_columns = list(
        dict.fromkeys(
            [
                CELL_ID_COLUMN,
                *value_columns,
                *BUILDING_HEIGHT_COLUMNS,
                BUILD_COVERAGE_COLUMN,
                BUILD_DENSITY_COLUMN,
            ]
        )
    )
    frame = pyogrio.read_dataframe(dataset_path, columns=read_columns, read_geometry=False)
    missing_columns = [column for column in read_columns if column not in frame.columns]
    if missing_columns:
        raise ValueError(
            f"データセットに必要な列がありません: {missing_columns}（{dataset_path.name}）"
        )
    filled, _ = fill_missing_building_heights(frame)
    # 行順は標本の抽出・分割の再現に必要なため、評価セルの順にそろえる
    values = (
        filled[[CELL_ID_COLUMN, *value_columns]]
        .set_index(CELL_ID_COLUMN)
        .reindex(evaluation_set.cells[CELL_ID_COLUMN])
    )
    missing = values.isna().any(axis=1)
    if bool(missing.any()):
        raise ValueError(
            f"評価セルのうち {int(missing.sum())} 件で説明変数または LST が得られません: "
            f"{dataset_path.name}"
        )
    values = add_synthetic_features(result, values.reset_index())
    return values, [dataset_path, cells_path, evaluation_set.metadata_path]


def validate_same_target(baseline: pd.DataFrame, variant: pd.DataFrame, name: str) -> None:
    """2 つのランの評価セルで LST が完全に一致することを確かめる。

    派生データセットは LST を変えない（据え置き版は水域列だけ、正規化版は土地被覆 7 列を
    変える）ため、一致しなければデータセットの取り違えである。

    Args:
        baseline: GLC 版の評価セルの値。
        variant: JRC 版の評価セルの値。
        name: JRC 版の名前（エラーの表示用）。

    Raises:
        ValueError: セルの並びまたは LST が一致しない場合。
    """
    for column in (CELL_ID_COLUMN, TARGET_COLUMN):
        if not np.array_equal(baseline[column].to_numpy(), variant[column].to_numpy()):
            raise ValueError(f"評価セルの {column} が GLC 版と {name} で一致しません。")


def reproduce_random_split(
    result: dict[str, Any], values: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series, pd.Series]:
    """分析スクリプトのランダム分割（`run_random_split_models`）を再現する。

    Args:
        result: ランの results.json。
        values: `load_evaluation_values` の表（評価セルの行順）。

    Returns:
        (学習の説明変数, 評価の説明変数, 学習の LST, 評価の LST)。説明変数はランの記録の順。

    Raises:
        ValueError: 再現した学習行数がランの記録と一致しない場合。
    """
    features = [str(column) for column in result["features"]]
    x_train, x_test, y_train, y_test = train_test_split(
        values[features],
        values[TARGET_COLUMN],
        test_size=RANDOM_SPLIT_TEST_FRACTION,
        random_state=int(get_nested(result, ("run_parameters", "random_state"))),
    )
    if len(x_train) != int(result["train_size"]):
        raise ValueError(
            f"再現した学習行数（{len(x_train)}）がランの記録（{result['train_size']}）と"
            "一致しません。"
        )
    return x_train, x_test, y_train, y_test


def validate_split_reproduction(
    result: dict[str, Any],
    split: tuple[pd.DataFrame, pd.DataFrame, pd.Series, pd.Series],
) -> dict[str, Any]:
    """再現した分割で線形回帰を当て直し、標準化係数がランの記録と一致することを確かめる。

    学習行数は評価セル数とテスト割合だけで決まるため、行の並びや値がずれても一致する。
    全説明変数の標準化係数は学習データの中身に依存するため、一致すれば分割の再現が正しい。

    Args:
        result: ランの results.json。
        split: `reproduce_random_split` の戻り値。

    Returns:
        記録との差の絶対値の最大・許容差・説明変数の数を持つ辞書。

    Raises:
        ValueError: 説明変数の集合が記録と異なる場合、または差が許容差を超える（有限でない
            場合を含む）場合。
    """
    recorded = get_nested(result, IMPORTANCE_FAMILIES[COEFFICIENT_FAMILY][0])
    _, refitted, _ = fit_linear_regression(*split)
    if set(refitted) != set(recorded):
        raise ValueError(
            "当て直した線形回帰の説明変数がランの記録と一致しません: "
            f"{sorted(refitted)} と {sorted(recorded)}"
        )
    differences = {
        feature: abs(refitted[feature] - float(recorded[feature])) for feature in refitted
    }
    # NaN は大小比較が常に False になり、許容差の検査をすり抜けるため先に拾う
    non_finite = [feature for feature, value in differences.items() if not np.isfinite(value)]
    worst = non_finite[0] if non_finite else max(differences, key=differences.__getitem__)
    if non_finite or differences[worst] > COEFFICIENT_TOLERANCE:
        raise ValueError(
            "再現した学習データで当て直した標準化係数がランの記録と一致しません"
            f"（最大の差 {differences[worst]:.3g}、{worst}。許容差 {COEFFICIENT_TOLERANCE}）。"
            "学習データの分割を正しく再現できていません。"
        )
    return {
        "max_abs_coefficient_difference": differences[worst],
        "tolerance": COEFFICIENT_TOLERANCE,
        "feature_count": len(refitted),
    }


def describe_water_effect(result: dict[str, Any], values: pd.DataFrame) -> dict[str, Any]:
    """1 つのランでの水域率の寄与・順位と、線形回帰の係数を整理する。

    Args:
        result: ランの results.json。
        values: `load_evaluation_values` の表。

    Returns:
        評価セルでの水域率の分布、分割の再現の検算、学習データの標準偏差、寄与の種類ごとの
        値と順位、係数（標準化・元の単位）の辞書。

    Raises:
        ValueError: 水域率がランの説明変数に無い場合（分析スクリプトは分散 0 の列を除く）、
            学習データの水域率の分散が 0 の場合、または分割を再現できない場合（学習行数または
            標準化係数がランの記録と一致しない）。
    """
    if WATER_COLUMN not in result["features"]:
        raise ValueError(
            f"{WATER_COLUMN} がランの説明変数にありません（分散 0 で除外された列: "
            f"{result.get('dropped_constant_features')}）。"
        )
    split = reproduce_random_split(result, values)
    x_train, _, y_train, _ = split
    # 分析スクリプトの StandardScaler と同じ母標準偏差（ddof=0）を使う
    water_std = float(x_train[WATER_COLUMN].astype(np.float64).std(ddof=0))
    target_std = float(y_train.astype(np.float64).std(ddof=0))
    if water_std == 0:
        raise ValueError("学習データの水域率の分散が 0 のため、係数を元の単位へ戻せません。")
    split_check = validate_split_reproduction(result, split)

    importance: dict[str, Any] = {}
    for family, (keys, by_abs) in IMPORTANCE_FAMILIES.items():
        contributions = get_nested(result, keys)
        importance[family] = {
            "value": float(contributions[WATER_COLUMN]),
            "rank": rank_features(contributions, by_abs)[WATER_COLUMN],
            "feature_count": len(contributions),
        }
    standardized = importance[COEFFICIENT_FAMILY]["value"]
    water = values[WATER_COLUMN].to_numpy(dtype=np.float64)
    return {
        "evaluation_cells": {
            "mean": float(water.mean()),
            "zero_cell_ratio": float((water == 0).mean()),
            "water_cell_ratio": float((water >= WATER_FRACTION_THRESHOLD).mean()),
        },
        "split_check": split_check,
        "train_std": {"water": water_std, "lst": target_std},
        "importance": importance,
        "coefficient": {
            "standardized": standardized,
            "sign": int(np.sign(standardized)),
            "lst_change_c_per_increment": (standardized * target_std / water_std * WATER_INCREMENT),
            "increment": WATER_INCREMENT,
            "wetland_standardized": float(
                get_nested(result, IMPORTANCE_FAMILIES[COEFFICIENT_FAMILY][0])[WETLAND_COLUMN]
            ),
        },
    }


def run(baseline_path: Path, variants: Sequence[tuple[str, Path]], output_dir: Path) -> Path:
    """GLC 版と JRC 版のランを比べ、結果を保存する。

    Args:
        baseline_path: GLC 版の results.json。
        variants: (名前, JRC 版の results.json) の並び。
        output_dir: 出力先ディレクトリ。

    Returns:
        結果 JSON のパス。

    Raises:
        ValueError: 名前が重複する・基準の名前と同じ場合、または比較の前提が崩れている場合。
    """
    names = [name for name, _ in variants]
    if len(set(names)) != len(names) or BASELINE_NAME in names:
        raise ValueError(f"ランの名前が重複しています（{BASELINE_NAME} は基準の名前）: {names}")
    baseline_path = resolve_existing_path(baseline_path)
    output_root = resolve_relative_to_project_root(output_dir, project_root=PROJECT_ROOT)

    baseline = load_result(baseline_path)
    baseline_values, inputs = load_evaluation_values(baseline)
    water_effects = {BASELINE_NAME: describe_water_effect(baseline, baseline_values)}

    comparisons: dict[str, Any] = {}
    tables: dict[str, list[pd.DataFrame]] = {"metrics": [], "importance": [], "folds": []}
    for name, path in variants:
        logger.info("%s を GLC 版と比べます。", name)
        variant_path = resolve_existing_path(path)
        summary, pair_tables, pair_inputs = compare_run_pair(name, baseline_path, variant_path)
        comparisons[name] = summary
        for key, table in pair_tables.items():
            tables[key].append(table)
        variant = load_result(variant_path)
        variant_values, value_inputs = load_evaluation_values(variant)
        validate_same_target(baseline_values, variant_values, name)
        effect = describe_water_effect(variant, variant_values)
        effect["coefficient"]["same_sign_as_baseline"] = (
            effect["coefficient"]["sign"] == water_effects[BASELINE_NAME]["coefficient"]["sign"]
        )
        effect["evaluation_cells"]["pearson_with_glc"] = float(
            np.corrcoef(
                baseline_values[WATER_COLUMN].to_numpy(dtype=np.float64),
                variant_values[WATER_COLUMN].to_numpy(dtype=np.float64),
            )[0, 1]
        )
        water_effects[name] = effect
        inputs.extend([*pair_inputs, *value_inputs])

    output_root.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, str] = {}
    for key, frames in tables.items():
        table_path = output_root / f"{OUTPUT_PREFIX}_{key}.csv"
        pd.concat(frames, ignore_index=True).rename(columns={"scenario": "variant_name"}).to_csv(
            table_path, index=False, encoding="utf-8", lineterminator="\n"
        )
        outputs[f"{key}_csv"] = to_project_relative_string(table_path)
    result = {
        "description": "水域率の元データだけが異なる分析ランの比較（同じ評価セル・同じ fold）。",
        "difference_direction": DIFFERENCE_DIRECTION,
        "water_effects": water_effects,
        "comparisons": comparisons,
        "notes": [
            "どの水域データも真値ではないため、性能の優劣ではなく結論（順位・符号）の頑健性を見る。",
            "他の土地被覆 6 列の扱い（据え置き・正規化）は派生データセットによる。据え置きでは"
            "水域と他クラス（主に湿地）の二重計上が生じるため、水域と湿地の係数を合わせて読む。",
            "元の単位の係数は、標準化係数 × LST の標準偏差 ÷ 水域率の標準偏差"
            "（学習データ・母標準偏差）で求めた。",
            "学習データは分析スクリプトと同じ分割を再現して作り、全説明変数の線形回帰を"
            "当て直した標準化係数がランの記録と一致することで検算した（split_check）。",
            "target_distribution は評価セルではなく各データセットの有効母集団の分布で、"
            "GLC 版と JRC 版で母数が異なる。",
        ],
        "outputs": outputs,
        "provenance": build_provenance(
            SCRIPT_NAME, dict.fromkeys(inputs), extra_watch_paths=WATCH_PATHS
        ),
    }
    result_path = output_root / f"{OUTPUT_PREFIX}_results.json"
    save_summary(result, result_path)
    return result_path


def main(argv: Sequence[str] | None = None) -> None:
    """比較を実行する。

    Args:
        argv: 引数列。None の場合は `sys.argv` を使う。
    """
    configure_logging()
    args = parse_arguments(argv)
    result_path = run(
        args.baseline, [(name, Path(path)) for name, path in args.variant], args.output_dir
    )
    logger.info("比較結果を保存しました: %s", result_path)


if __name__ == "__main__":
    main()
