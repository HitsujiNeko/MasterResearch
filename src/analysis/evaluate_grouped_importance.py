"""既存の分析ランの RF を再現し、グループ単位の重要度を個々の変数の順位と並べる。

`src.analysis.analysis_rq3_limited` の results.json と標本 CSV から、同じ条件で RF を
学習し直す。評価指標・個々の Permutation 重要度・平均絶対 SHAP が results.json の値と
一致することを確かめてから、相関の強い変数をまとめたグループの Permutation 重要度と SHAP
（`src.analysis.grouped_importance`）を求める。主結果の SHAP を置き換えるものではなく、
順位を読むための補足である。

results.json は複数渡せる。観測・分析対象範囲・解像度が同じ結果は 1 つの条件としてまとめ、
順位がシードによって変わるかを調べる。同じ条件の中でシード以外の設定（母集団を決める設定・
標本数・木の本数など。`build_shared_settings`）が違う結果は、計算を始める前にエラーにする。

使い方（プロジェクトルートで実行）:

    python -m src.analysis.evaluate_grouped_importance \
        --results {results.json} [{results.json} ...] --output-dir {出力先} --jobs 6
"""

from __future__ import annotations

import argparse
import json
import logging
import math
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pandas as pd

from src.analysis.grouped_importance import (
    FEATURE_GROUPS,
    URBAN_BREAKDOWN,
    compute_grouped_permutation_importance,
    compute_signed_shap,
    summarize_grouped_shap,
    validate_feature_groups,
)
from src.common.analysis_runs import (
    RANDOM_SPLIT_TEST_FRACTION,
    RandomSplitResult,
    run_random_split_models,
)
from src.common.evaluation_results import resolve_recorded_path
from src.common.log_setup import configure_logging
from src.common.paths import resolve_existing_path, to_project_relative_string
from src.common.regression_models import PERMUTATION_N_REPEATS, RF_MIN_SAMPLES_LEAF
from src.common.rq3_limited import TARGET_COLUMN
from src.common.run_comparison import get_nested, rank_features
from src.common.summary import build_provenance, save_summary

logger = logging.getLogger(__name__)

SCRIPT_NAME = "src.analysis.evaluate_grouped_importance"
# 来歴の監視対象に加えるコード（グループ分けと重要度の計算）
EXTRA_WATCH_PATHS: tuple[str, ...] = ("src/analysis/grouped_importance.py",)

# 重要度を求めるグループの組。内訳は市街地系の中だけで順位を付ける
GROUP_LEVELS: dict[str, dict[str, tuple[str, ...]]] = {
    "group": FEATURE_GROUPS,
    "urban_breakdown": URBAN_BREAKDOWN,
}
# 学習し直した値と results.json の値の差の許容範囲（どの値にも絶対差で使う）
REPRODUCTION_TOLERANCE = 1e-6
# 同じ条件（シードだけが違う）とみなす項目
CONDITION_KEYS: tuple[str, ...] = ("dataset", "analysis_area", "scale_m")
# グループの重要度の種類 -> 表の列名
GROUP_MEASURES: dict[str, str] = {"permutation": "permutation_mean", "shap": "shap_mean_abs_of_sum"}
# 個々の変数の重要度の種類 -> 表の列名
FEATURE_MEASURES: dict[str, str] = {
    "permutation": "permutation_importance",
    "shap": "mean_abs_shap",
}


def load_sample(result: dict[str, Any]) -> pd.DataFrame:
    """results.json に記録された標本 CSV から、説明変数と目的変数を読む。

    分析ランは float32 の値で学習している。CSV から float64 で読むと末尾の桁が変わり、
    木の分割がわずかに変わるため、float32 に戻す。

    Args:
        result: results.json の辞書。

    Returns:
        pd.DataFrame: 説明変数と目的変数（float32。行の並びは CSV のまま）。

    Raises:
        ValueError: 行数が記録と違う、または欠測がある場合。
    """
    columns = [*result["features"], TARGET_COLUMN]
    sample_path = resolve_existing_path(resolve_recorded_path(result["sample_path"]))
    sample = pd.read_csv(sample_path, encoding="utf-8", usecols=columns)[columns]
    if len(sample) != result["sample_size"]:
        raise ValueError(
            f"標本 CSV の行数が記録と違います: {len(sample)} / {result['sample_size']}"
        )
    if sample.isna().to_numpy().any():
        raise ValueError(f"標本 CSV に欠測があります: {sample_path.name}")
    return sample.astype("float32")


def validate_fixed_parameters(result: dict[str, Any]) -> None:
    """CLI で変えられない固定値が、分析ランの実行時と現在のコードで同じことを確かめる。

    Args:
        result: results.json の辞書。

    Raises:
        ValueError: 固定値が違う場合（同じ条件で学習し直せないため）。
    """
    current = {
        "random_split_test_fraction": RANDOM_SPLIT_TEST_FRACTION,
        "rf_min_samples_leaf": RF_MIN_SAMPLES_LEAF,
        "permutation_n_repeats": PERMUTATION_N_REPEATS,
    }
    for key, value in current.items():
        recorded = get_nested(result, ("run_parameters", key))
        if recorded != value:
            raise ValueError(f"{key} が分析ランと現在のコードで違います: {recorded} / {value}")


def verify_reproduction(
    recorded: dict[str, dict[str, float]], reproduced: dict[str, dict[str, float]]
) -> dict[str, float]:
    """学習し直した値が results.json の値と一致することを確かめる。

    Args:
        recorded: 値の種類 -> 項目 -> results.json の値。
        reproduced: 値の種類 -> 項目 -> 学習し直した値。

    Returns:
        dict[str, float]: 値の種類 -> 絶対差の最大。

    Raises:
        ValueError: 項目が揃っていない、または差が許容範囲を超えるか数値でない場合。
    """
    differences: dict[str, float] = {}
    for family, values in recorded.items():
        if set(values) != set(reproduced[family]):
            raise ValueError(
                f"{family} の項目が一致しません: {sorted(set(values) ^ set(reproduced[family]))}"
            )
        pairs = [(float(reproduced[family][name]), float(value)) for name, value in values.items()]
        # max は NaN を含む比較を偽として扱い、有限の値の後ろにある NaN を読み飛ばす。
        # 差を集計する前に、項目ごとに両方の値が有限であることを確かめる
        not_finite = sorted(
            name
            for name, (new, old) in zip(values, pairs, strict=True)
            if not (math.isfinite(new) and math.isfinite(old))
        )
        if not_finite:
            raise ValueError(f"{family} に有限でない値があります: {not_finite}")
        differences[family] = max(abs(new - old) for new, old in pairs)
        if differences[family] > REPRODUCTION_TOLERANCE:
            raise ValueError(
                f"{family} が既存の結果と一致しません（絶対差の最大 {differences[family]:.3g}、"
                f"許容 {REPRODUCTION_TOLERANCE}）。標本 CSV とパッケージの版を確認してください。"
            )
    return differences


def compute_shap_table(random_split: RandomSplitResult, result: dict[str, Any]) -> pd.DataFrame:
    """分析ランと同じ抽出で選んだセルの、符号つきの SHAP を求める。

    抽出の手順は `src.analysis.analysis_rq3_limited.run_shap_analysis` に合わせる。
    同じセルが選ばれたことは、平均絶対 SHAP の一致（`verify_reproduction`）で確かめる。

    Args:
        random_split: ランダム分割の学習結果。
        result: results.json の辞書。

    Returns:
        pd.DataFrame: 符号つきの SHAP（°C。行はセル、列は変数）。
    """
    random_state = result["run_parameters"]["random_state"]
    shap_features = random_split.x_test.reset_index(drop=True).sample(
        n=result["shap"]["sample_size"], random_state=random_state
    )
    background = random_split.x_train.sample(
        n=result["shap"]["background_size"], random_state=random_state
    )
    return compute_signed_shap(random_split.rf_model, shap_features, background)


def build_group_table(
    random_split: RandomSplitResult,
    y_test: pd.Series,
    shap_values: pd.DataFrame,
    random_state: int,
) -> pd.DataFrame:
    """グループと市街地系の内訳について、2 種類の重要度と順位の表を作る。

    Args:
        random_split: ランダム分割の学習結果。
        y_test: 評価用の目的変数。
        shap_values: 符号つきの SHAP。
        random_state: 乱数シード（個々の Permutation 重要度と同じ値）。

    Returns:
        pd.DataFrame: `level`・`group`・変数の数・重要度・順位（順位は `level` ごと）。
    """
    tables = []
    for level, groups in GROUP_LEVELS.items():
        permutation = compute_grouped_permutation_importance(
            random_split.rf_model,
            random_split.x_test,
            y_test,
            groups,
            PERMUTATION_N_REPEATS,
            random_state,
        )
        shap_summary = summarize_grouped_shap(shap_values, groups)
        table = pd.DataFrame(
            [
                {
                    "level": level,
                    "group": name,
                    "n_features": len(columns),
                    "permutation_mean": permutation[name]["mean"],
                    "permutation_std": permutation[name]["std"],
                    "shap_mean_abs_of_sum": shap_summary[name]["mean_abs_of_sum"],
                    "shap_sum_of_mean_abs": shap_summary[name]["sum_of_mean_abs"],
                }
                for name, columns in groups.items()
            ]
        )
        tables.append(add_ranks(table, "group", GROUP_MEASURES))
    return pd.concat(tables, ignore_index=True)


def add_ranks(table: pd.DataFrame, name_column: str, measures: dict[str, str]) -> pd.DataFrame:
    """重要度の種類ごとに、大きい順の順位の列（`{種類}_rank`）を加える。

    Args:
        table: 重要度の表。
        name_column: 変数名・グループ名の列。
        measures: 重要度の種類 -> 値の列。

    Returns:
        pd.DataFrame: 順位の列を加えた表。
    """
    ranked = table.copy()
    for measure, column in measures.items():
        values = dict(zip(table[name_column], table[column], strict=True))
        ranked[f"{measure}_rank"] = table[name_column].map(rank_features(values, by_abs=False))
    return ranked


def build_feature_table(result: dict[str, Any]) -> pd.DataFrame:
    """results.json にある個々の変数の重要度と順位の表を作る。

    Args:
        result: results.json の辞書。

    Returns:
        pd.DataFrame: 変数・属するグループ・Permutation 重要度・平均絶対 SHAP・順位。
    """
    group_of = {name: group for group, columns in FEATURE_GROUPS.items() for name in columns}
    permutation = get_nested(result, ("random_split", "random_forest", "permutation_importance"))
    mean_abs_shap = get_nested(result, ("shap", "mean_abs_shap"))
    table = pd.DataFrame(
        [
            {
                "feature": name,
                "group": group_of[name],
                "permutation_importance": float(permutation[name]),
                "mean_abs_shap": float(mean_abs_shap[name]),
            }
            for name in result["features"]
        ]
    )
    return add_ranks(table, "feature", FEATURE_MEASURES)


def build_condition(result: dict[str, Any]) -> dict[str, Any]:
    """ランを区別する条件（`CONDITION_KEYS`）とシードを取り出す。

    Args:
        result: results.json の辞書。

    Returns:
        dict[str, Any]: データセット名・分析対象範囲・解像度（m）・乱数シード。
    """
    return {
        "dataset": Path(result["dataset_path"]).stem,
        "analysis_area": result["analysis_area"],
        "scale_m": get_nested(result, ("run_parameters", "scale_m")),
        "random_state": get_nested(result, ("run_parameters", "random_state")),
    }


def build_shared_settings(result: dict[str, Any]) -> dict[str, Any]:
    """同じ条件のランで揃っている必要がある、シード以外の設定を取り出す。

    評価セルの CSV はシードごとに違うため、使ったかどうかだけを比べる。

    Args:
        result: results.json の辞書。

    Returns:
        dict[str, Any]: 説明変数・母集団を決める設定・標本の作り方と数・SHAP の標本数・
            シード以外の実行パラメータ。
    """
    parameters = {
        key: value for key, value in result["run_parameters"].items() if key != "random_state"
    }
    return {
        "features": result["features"],
        # 標本を取り出す母集団を決める設定。母集団が違っても標本数は同じになりうるため、
        # 標本数とは別に比べる。建物の有無の構成は、記録が無い結果では使われていない
        "building_existence_mode": result.get("building_existence_mode", "none"),
        "filter_columns": result["filter_columns"],
        "required_mask_columns": result["required_mask_columns"],
        "require_valid_gis_mask": result["require_valid_gis_mask"],
        "lst_valid_ratio_threshold": result["lst_valid_ratio_threshold"],
        "sample_size": result["sample_size"],
        "uses_evaluation_cells": result.get("evaluation_cells") is not None,
        "shap_sample_size": get_nested(result, ("shap", "sample_size")),
        "shap_background_size": get_nested(result, ("shap", "background_size")),
        **parameters,
    }


def validate_runs(results: Sequence[dict[str, Any]]) -> None:
    """各ランを再現できる設定か、同じ条件のランが重複せず設定が揃っているかを確かめる。

    時間のかかる学習の前に、results.json の記録だけで検査する。

    Args:
        results: results.json の辞書のリスト。

    Raises:
        ValueError: 説明変数がグループ分けと合わない、固定値が現在のコードと違う、
            同じ名前で場所の違うデータセットがある、同じ条件・同じシードのランが重複している、
            または同じ条件の中でシード以外の設定が違う場合（シードの間の幅に、設定の違いが
            混ざるため）。
    """
    dataset_paths: dict[str, str] = {}
    seen_runs: set[tuple[Any, ...]] = set()
    settings_by_condition: dict[tuple[Any, ...], dict[str, Any]] = {}
    for result in results:
        validate_feature_groups(FEATURE_GROUPS, result["features"])
        validate_fixed_parameters(result)
        condition = build_condition(result)
        # 条件はデータセットを名前で区別するため、別の場所にある同名のデータセットが
        # 同じ条件にまとまらないよう、名前ごとに場所が 1 つであることを確かめる
        dataset_path = Path(result["dataset_path"]).as_posix()
        known_path = dataset_paths.setdefault(condition["dataset"], dataset_path)
        if known_path != dataset_path:
            raise ValueError(
                f"同じ名前で場所の違うデータセットがあります: {known_path} / {dataset_path}"
            )
        key = tuple(condition[name] for name in CONDITION_KEYS)
        run = (*key, condition["random_state"])
        if run in seen_runs:
            raise ValueError(f"同じ条件・同じシードの結果が重複しています: {run}")
        seen_runs.add(run)
        settings = build_shared_settings(result)
        reference = settings_by_condition.setdefault(key, settings)
        different = sorted(
            name
            for name in reference.keys() | settings.keys()
            if reference.get(name) != settings.get(name)
        )
        if different:
            raise ValueError(f"同じ条件の結果の間で、シード以外の設定が違います: {run} {different}")


def evaluate_result(result_path: Path) -> dict[str, Any]:
    """1 つの分析ランの RF を再現し、グループ単位の重要度を求める。

    設定の検査は、全ランの計算の前に `validate_runs` で済ませておく。

    Args:
        result_path: results.json のパス。

    Returns:
        dict[str, Any]: 条件（`condition`）・再現の差（`reproduction`）・グループの表
            （`groups`）・個々の変数の表（`features`）・読んだファイル（`inputs`）。

    Raises:
        ValueError: 標本 CSV が記録と合わない、または既存の結果を再現できない場合。
    """
    result = json.loads(result_path.read_text(encoding="utf-8"))
    parameters = result["run_parameters"]
    random_state = parameters["random_state"]
    sample = load_sample(result)
    random_split = run_random_split_models(
        sample, result["features"], TARGET_COLUMN, random_state, parameters["rf_trees"]
    )
    # 時間のかかる SHAP の前に、RF そのものが再現できているかを確かめる
    recorded_forest = get_nested(result, ("random_split", "random_forest"))
    families = ("metrics", "permutation_importance")
    reproduction = verify_reproduction(
        {family: recorded_forest[family] for family in families},
        {family: random_split.rf_result[family] for family in families},
    )
    shap_values = compute_shap_table(random_split, result)
    reproduction |= verify_reproduction(
        {"mean_abs_shap": get_nested(result, ("shap", "mean_abs_shap"))},
        {"mean_abs_shap": shap_values.abs().mean().to_dict()},
    )
    # x_test の添字は標本の行を指すため、目的変数は添字でたどれる
    y_test = sample.loc[random_split.x_test.index, TARGET_COLUMN]
    return {
        "condition": {
            **build_condition(result),
            "result_path": to_project_relative_string(result_path),
            "test_size": len(random_split.x_test),
            "shap_sample_size": len(shap_values),
            "rf_r2": float(random_split.rf_result["metrics"]["r2"]),
        },
        "reproduction": reproduction,
        "groups": build_group_table(random_split, y_test, shap_values, random_state),
        "features": build_feature_table(result),
        "inputs": [result_path, resolve_recorded_path(result["sample_path"])],
    }


def evaluate_results(result_paths: Sequence[Path], jobs: int) -> list[dict[str, Any]]:
    """複数の分析ランを評価する。2 以上の `jobs` では別々のプロセスで並列に計算する。

    Args:
        result_paths: results.json のパス。
        jobs: 同時に計算するランの数。

    Returns:
        list[dict[str, Any]]: `evaluate_result` の戻り値（`result_paths` の順）。
    """
    if jobs == 1:
        evaluations = []
        for index, path in enumerate(result_paths, start=1):
            evaluations.append(evaluate_result(path))
            logger.info("完了 %d/%d: %s", index, len(result_paths), path.name)
        return evaluations
    with ProcessPoolExecutor(max_workers=jobs) as executor:
        futures = {executor.submit(evaluate_result, path): path for path in result_paths}
        try:
            for index, future in enumerate(as_completed(futures), start=1):
                future.result()
                logger.info("完了 %d/%d: %s", index, len(futures), futures[future].name)
        except Exception:
            # 1 つでも再現できなければ結果を保存しないため、まだ始めていない計算を取り消す
            # （実行中の計算は終わるまで待つ）
            executor.shutdown(wait=False, cancel_futures=True)
            raise
        return [future.result() for future in futures]


def combine_tables(evaluations: list[dict[str, Any]], key: str) -> pd.DataFrame:
    """ランごとの表に条件とシードの列を付けて縦に並べる。

    Args:
        evaluations: `evaluate_result` の戻り値のリスト。
        key: 表のキー（`groups` または `features`）。

    Returns:
        pd.DataFrame: 条件の列（`CONDITION_KEYS`・`random_state`）を先頭に付けた表。
    """
    labels = [*CONDITION_KEYS, "random_state"]
    tables = []
    for evaluation in evaluations:
        table = evaluation[key].copy()
        for position, label in enumerate(labels):
            table.insert(position, label, evaluation["condition"][label])
        tables.append(table)
    return pd.concat(tables, ignore_index=True)


def summarize_top(
    table: pd.DataFrame, name_column: str, measures: dict[str, str]
) -> dict[str, Any]:
    """1 つの条件について、1 位が重要度の種類・シードによって変わるかをまとめる。

    Args:
        table: 1 つの条件の重要度の表（シードの列つき）。
        name_column: 変数名・グループ名の列。
        measures: 重要度の種類 -> 値の列。

    Returns:
        dict[str, Any]: 重要度の種類 -> シード -> 1 位の名前（`top_by_seed`）、
            重要度の種類 -> 1 位が全シードで同じか（`same_for_all_seeds`）、
            全シードで 2 種類の 1 位が一致するか（`same_in_both_measures`）。
    """
    top_by_seed = {}
    for measure in measures:
        top = table[table[f"{measure}_rank"] == 1]
        top_by_seed[measure] = {
            str(seed): name
            for seed, name in zip(top["random_state"], top[name_column], strict=True)
        }
    return {
        "top_by_seed": top_by_seed,
        "same_for_all_seeds": {
            measure: len(set(by_seed.values())) == 1 for measure, by_seed in top_by_seed.items()
        },
        "same_in_both_measures": top_by_seed["permutation"] == top_by_seed["shap"],
    }


def summarize_seeds(
    table: pd.DataFrame, name_columns: list[str], measures: dict[str, str]
) -> list[dict[str, Any]]:
    """1 つの条件について、重要度と順位のシードの間の平均・最小・最大を求める。

    Args:
        table: 1 つの条件の重要度の表（シードの列つき）。
        name_columns: 変数・グループを区別する列。
        measures: 重要度の種類 -> 値の列。

    Returns:
        list[dict[str, Any]]: 変数・グループごとの要約（表に現れる順）。
    """
    rows = []
    for names, part in table.groupby(name_columns, sort=False):
        row: dict[str, Any] = dict(zip(name_columns, names, strict=True))
        for measure, column in measures.items():
            ranks = part[f"{measure}_rank"]
            row[column] = {
                "mean": float(part[column].mean()),
                "min": float(part[column].min()),
                "max": float(part[column].max()),
                "rank_min": int(ranks.min()),
                "rank_max": int(ranks.max()),
            }
        rows.append(row)
    return rows


def summarize_conditions(groups: pd.DataFrame, features: pd.DataFrame) -> list[dict[str, Any]]:
    """条件ごとに、グループと個々の変数の 1 位・シードの間の幅をまとめる。

    Args:
        groups: `combine_tables` で作ったグループの表。
        features: `combine_tables` で作った個々の変数の表。

    Returns:
        list[dict[str, Any]]: 条件ごとの要約。
    """
    summary = []
    keys = list(CONDITION_KEYS)
    for values, group_part in groups.groupby(keys, sort=False):
        condition = dict(zip(keys, values, strict=True))
        # 表から取り出した整数は numpy の型になり、JSON に書けないため直す
        condition["scale_m"] = int(condition["scale_m"])
        feature_part = features[(features[keys] == list(values)).all(axis=1)]
        main_groups = group_part[group_part["level"] == "group"]
        summary.append(
            {
                **condition,
                "random_states": sorted(int(seed) for seed in group_part["random_state"].unique()),
                "top_group": summarize_top(main_groups, "group", GROUP_MEASURES),
                "top_feature": summarize_top(feature_part, "feature", FEATURE_MEASURES),
                "groups": summarize_seeds(
                    group_part,
                    ["level", "group"],
                    GROUP_MEASURES,
                ),
                "features": summarize_seeds(feature_part, ["group", "feature"], FEATURE_MEASURES),
            }
        )
    return summary


def run_evaluation(result_paths: Sequence[Path], output_dir: Path, jobs: int) -> Path:
    """分析ランごとにグループ単位の重要度を求め、結果を保存する。

    Args:
        result_paths: results.json のパス。
        output_dir: 出力先ディレクトリ（プロジェクトルート基準の相対、または絶対）。
        jobs: 同時に計算するランの数。

    Returns:
        Path: 結果 JSON のパス。
    """
    validate_feature_groups(URBAN_BREAKDOWN, FEATURE_GROUPS["urban"])
    resolved_paths = [resolve_existing_path(path) for path in result_paths]
    validate_runs([json.loads(path.read_text(encoding="utf-8")) for path in resolved_paths])
    evaluations = evaluate_results(resolved_paths, jobs)

    output_root = resolve_recorded_path(str(output_dir))
    output_root.mkdir(parents=True, exist_ok=True)
    tables = {key: combine_tables(evaluations, key) for key in ("groups", "features")}
    outputs = {}
    for key, table in tables.items():
        table_path = output_root / f"grouped_importance_{key}.csv"
        table.to_csv(table_path, index=False, encoding="utf-8")
        outputs[f"{key}_csv"] = to_project_relative_string(table_path)

    result = {
        "description": (
            "既存の分析ランの RF を同じ条件で学習し直し、相関の強い変数をまとめたグループの"
            "Permutation 重要度と SHAP を、個々の変数の重要度と並べたもの。主結果の SHAP の補足。"
        ),
        "feature_groups": {name: list(columns) for name, columns in FEATURE_GROUPS.items()},
        "urban_breakdown": {name: list(columns) for name, columns in URBAN_BREAKDOWN.items()},
        "permutation_n_repeats": PERMUTATION_N_REPEATS,
        "runs": [
            {**item["condition"], "reproduction_max_abs_difference": item["reproduction"]}
            for item in evaluations
        ],
        "reproduction_tolerance": REPRODUCTION_TOLERANCE,
        "conditions": summarize_conditions(tables["groups"], tables["features"]),
        "note": (
            "並べ替えで実際には現れない値の組み合わせができる問題は、グループの "
            "Permutation 重要度ではグループ内で避けられるが、グループの間では残る。"
            "SHAP は変数ごとに計算してから足すため、グループ内でも残る。"
            "グループの変数の数は揃っていない。"
            "shap_sum_of_mean_abs は変数ごとの平均絶対 SHAP の単純合計で、"
            "shap_mean_abs_of_sum の上限に当たる。permutation_std は並べ替えの反復の間の"
            "標準偏差で、標本やシードによるばらつきではない。"
        ),
        "outputs": outputs,
        "provenance": build_provenance(
            SCRIPT_NAME,
            [path for item in evaluations for path in item["inputs"]],
            extra_watch_paths=EXTRA_WATCH_PATHS,
        ),
    }
    result_path = output_root / "grouped_importance_results.json"
    save_summary(result, result_path)
    return result_path


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。

    Returns:
        argparse.Namespace: 解釈した引数。
    """
    parser = argparse.ArgumentParser(
        description="既存の分析ランの RF を再現し、グループ単位の重要度を求める。"
    )
    parser.add_argument(
        "--results",
        type=Path,
        nargs="+",
        required=True,
        help="analysis_rq3_limited の results.json（標本 CSV が手元にあるもの。複数指定可）。",
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="出力先ディレクトリ。")
    parser.add_argument(
        "--jobs", type=int, default=1, help="同時に計算するランの数（1 ランにつき 1 スレッド）。"
    )
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs は 1 以上を指定してください。")
    return args


def main(argv: list[str] | None = None) -> None:
    """エントリーポイント。

    Args:
        argv: コマンドライン引数（None の場合は `sys.argv` を使う）。
    """
    configure_logging()
    args = parse_arguments(argv)
    result_path = run_evaluation(args.results, args.output_dir, args.jobs)
    print(f"書き出しました: {to_project_relative_string(result_path)}")


if __name__ == "__main__":
    main()
