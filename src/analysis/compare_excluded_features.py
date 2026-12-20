"""NDBI と市街地の面積率を除いた構成で、建物と道路の変数の寄与がどう変わるかの比較。

建物の変数（`BUILD_COV`・`BUILD_DEN`・`BUILD_H_MEAN`）と道路密度（`ROAD_DEN`）の寄与が
主結果で小さかった理由を「同じ情報を NDBI と市街地の面積率（`LULC_BUILT_COV`）が代わりに
担っている」と解釈できるかを確かめる。分析ラン（`src.analysis.analysis_rq3_limited` の
`--exclude-features`）の 4 構成の results.json を並べる。

| 構成 | 除く変数 |
|---|---|
| A（基準） | なし |
| B | `NDBI` |
| C | `LULC_BUILT_COV` |
| D | `NDBI`・`LULC_BUILT_COV` |

4 構成は同じ評価セル・同じ fold で回すため、説明力は A との fold ごとの対応のある差と
補正 t 区間（`src.common.cv_paired_comparison`）で比べる。寄与は、建物の変数の合計と
道路密度を分けて、D と A の比で判断する（`judge_support`。基準は B〜D の結果を見る前に
固定した）。変数を減らすと割合と順位は自動的に上がりうるため、判断には使わず併記する。

使い方（プロジェクトルートで実行）:

    python -m src.analysis.compare_excluded_features \
        --result-a {A の results.json} --result-b {B の results.json} \
        --result-c {C の results.json} --result-d {D の results.json} --output-dir {出力先}
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.analysis.building_sensitivity_helpers import (
    BUILDING_FEATURE_PREFIX,
    build_importance_table,
    collect_metrics,
    lookup_required,
    summarize_feature_group_share,
    summarize_vif,
    to_absolute,
    validate_run_conditions,
    validated_requested_features,
)
from src.common.cv_paired_comparison import compute_fold_differences, summarize_metric_differences
from src.common.evaluation_results import resolve_recorded_path, validate_same_evaluation
from src.common.log_setup import configure_logging
from src.common.paths import resolve_existing_path, to_project_relative_string
from src.common.run_comparison import IMPORTANCE_FAMILIES, get_nested
from src.common.summary import build_provenance, save_summary

SCRIPT_NAME = "src.analysis.compare_excluded_features"

BASELINE = "A"
# 構成 -> 除いた説明変数（results.json の excluded_features と一致する必要がある）
CONFIGURATION_EXCLUSIONS: dict[str, tuple[str, ...]] = {
    BASELINE: (),
    "B": ("NDBI",),
    "C": ("LULC_BUILT_COV",),
    "D": ("NDBI", "LULC_BUILT_COV"),
}
# 解釈が支持されるかを判断する構成
JUDGED_CONFIGURATION = "D"
# 寄与の変化を見る変数群 -> 変数名の接頭辞。変数の数が違うため、群どうしは比べない
TARGET_GROUPS: dict[str, str] = {"building": BUILDING_FEATURE_PREFIX, "road": "ROAD_DEN"}

# 判断に使う寄与（`IMPORTANCE_FAMILIES` のキー）
JUDGED_FAMILIES: tuple[str, ...] = ("shap_mean_abs", "rf_permutation_importance")
# 「寄与が増えた」とみなす倍率。研究上の目安として置いた値で、文献の根拠は無い
SUPPORT_RATIO = 2.0
# 平均絶対 SHAP の標本変動の目安（°C）。旧採用の観測の、寄与が上位の変数で測った値
SHAP_VARIATION_REFERENCE_C = 0.1

SUPPORTED = "supported"
PARTLY_SUPPORTED = "partly_supported"
NOT_SUPPORTED = "not_supported"
UNDETERMINED = "undetermined"

DIFFERENCE_DIRECTION = "構成 − A"

# 来歴の監視対象に加えるコード（実行条件の検査・指標や寄与の表は共有モジュールにある）
EXTRA_WATCH_PATHS: tuple[str, ...] = ("src/analysis/building_sensitivity_helpers.py",)


def load_configuration_results(paths: dict[str, Path]) -> dict[str, dict[str, Any]]:
    """4 構成の results.json を読み、除いた変数だけが違う組であることを確かめる。

    Args:
        paths: 構成（`CONFIGURATION_EXCLUSIONS` のキー）-> results.json のパス。

    Returns:
        dict[str, dict[str, Any]]: 構成 -> results.json の辞書（A・B・C・D の順）。

    Raises:
        ValueError: 構成が揃っていない、共通の評価セルを使っていない、実行条件・評価セルが
            揃っていない、建物の有無の構成が揃っていない、除いた変数の記録が構成と違う、
            または説明変数が A から除いた変数を引いたものと一致しない場合。
    """
    if set(paths) != set(CONFIGURATION_EXCLUSIONS):
        raise ValueError(f"4 構成の結果が揃っていません: {sorted(paths)}")
    results = {
        role: json.loads(resolve_existing_path(paths[role]).read_text(encoding="utf-8"))
        for role in CONFIGURATION_EXCLUSIONS
    }
    for role, result in results.items():
        if result.get("evaluation_cells") is None:
            raise ValueError(f"{role} の結果は共通の評価セルを使っていません。")
    validate_run_conditions(results)
    modes = {
        role: lookup_required(result, ("building_existence_mode",), role)
        for role, result in results.items()
    }
    if len(set(modes.values())) != 1:
        raise ValueError(f"構成の間で building_existence_mode が揃っていません: {modes}")

    baseline = results[BASELINE]
    baseline_requested = validated_requested_features(baseline, BASELINE)
    for role, excluded in CONFIGURATION_EXCLUSIONS.items():
        result = results[role]
        recorded = lookup_required(result, ("excluded_features",), role)
        if set(recorded) != set(excluded):
            raise ValueError(f"{role} の除いた変数が {list(excluded)} ではありません: {recorded}")
        missing = [name for name in excluded if name not in baseline["features"]]
        if missing:
            raise ValueError(f"{role} で除く変数が A の説明変数にありません: {missing}")
        # 要求した列と、分散0の列を除いた後の列の両方で対応を確かめる
        for key, actual, base_columns in (
            (
                "requested_features",
                validated_requested_features(result, role),
                baseline_requested,
            ),
            ("features", result["features"], baseline["features"]),
        ):
            expected = [name for name in base_columns if name not in excluded]
            if list(actual) != expected:
                raise ValueError(
                    f"{role} の {key} が、A から {list(excluded)} を除いたものと"
                    f"一致しません: {actual} / {expected}"
                )
        validate_same_evaluation(baseline, result)
    return results


def compare_with_baseline(
    results: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], pd.DataFrame, list[Path]]:
    """B〜D の Spatial CV を、A との fold ごとの対応のある差で比べる。

    Args:
        results: `load_configuration_results` の戻り値。

    Returns:
        tuple[dict[str, Any], pd.DataFrame, list[Path]]: 構成ごとの差の要約（補正 t 区間）、
            fold ごとの差の表（`configuration` 列つき）、読んだ fold 別指標 CSV のパス。
    """
    fold_paths = {
        role: resolve_recorded_path(
            get_nested(result, ("spatial_cv", "outputs", "fold_metrics_csv"))
        )
        for role, result in results.items()
    }
    folds = {role: pd.read_csv(path, encoding="utf-8") for role, path in fold_paths.items()}
    summary: dict[str, Any] = {}
    tables = []
    for role in results:
        if role == BASELINE:
            continue
        differences = compute_fold_differences(folds[BASELINE], folds[role])
        summary[role] = summarize_metric_differences(differences)
        tables.append(differences.assign(configuration=role))
    return summary, pd.concat(tables, ignore_index=True), list(fold_paths.values())


def summarize_targets(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """建物の変数・道路密度の寄与を、変数群ごと・構成ごとにまとめる。

    群の合計は変数ごとの値の和である。平均絶対 SHAP の和は群の寄与の上限にあたり、
    Permutation 重要度の和は変数を同時に並べ替えた値ではない。どちらも目安として扱う。

    Args:
        results: 構成 -> results.json。

    Returns:
        dict[str, Any]: 変数群 -> 構成 -> 寄与の種類ごとの変数別の値と合計・平均絶対 SHAP の
            順位と割合。線形回帰の標準偏回帰係数は符号を持つため合計しない。
    """
    summary: dict[str, Any] = {}
    for group, prefix in TARGET_GROUPS.items():
        summary[group] = {}
        for role, result in results.items():
            item: dict[str, Any] = {}
            for family, (keys, by_abs) in IMPORTANCE_FAMILIES.items():
                values = {
                    name: float(value)
                    for name, value in get_nested(result, keys).items()
                    if name.startswith(prefix)
                }
                item[family] = {"features": values}
                if not by_abs:
                    item[family]["sum"] = sum(values.values())
            item["shap_share"] = summarize_feature_group_share(
                get_nested(result, IMPORTANCE_FAMILIES["shap_mean_abs"][0]), prefix
            )
            summary[group][role] = item
    return summary


def judge_support(
    baseline_item: dict[str, Any], judged_item: dict[str, Any], support_ratio: float = SUPPORT_RATIO
) -> dict[str, Any]:
    """1 つの変数群について、寄与が増えたかを固定した基準で判断する。

    平均絶対 SHAP と Permutation 重要度の合計が、どちらも `support_ratio` 倍以上なら
    支持、片方だけなら一部支持、どちらも未満なら不支持とする。基準側の値が正でなければ
    倍率を求められないため、判断しない。

    Args:
        baseline_item: A の `summarize_targets` の 1 要素。
        judged_item: 比べる構成の `summarize_targets` の 1 要素。
        support_ratio: 「増えた」とみなす倍率。

    Returns:
        dict[str, Any]: 寄与の種類ごとの値・差・倍率・基準を満たすかと、判断・
            平均絶対 SHAP の増えた量が標本変動の目安を超えるか。
    """
    families: dict[str, Any] = {}
    for family in JUDGED_FAMILIES:
        before = baseline_item[family]["sum"]
        after = judged_item[family]["sum"]
        ratio = after / before if before > 0 else None
        families[family] = {
            "baseline": before,
            "value": after,
            "difference": after - before,
            "ratio": ratio,
            "meets_ratio": None if ratio is None else ratio >= support_ratio,
        }
    met = [item["meets_ratio"] for item in families.values()]
    if None in met:
        verdict = UNDETERMINED
    elif all(met):
        verdict = SUPPORTED
    elif any(met):
        verdict = PARTLY_SUPPORTED
    else:
        verdict = NOT_SUPPORTED
    return {
        "families": families,
        "verdict": verdict,
        "shap_increase_exceeds_reference": (
            families["shap_mean_abs"]["difference"] > SHAP_VARIATION_REFERENCE_C
        ),
    }


def build_shap_shift(
    results: dict[str, dict[str, Any]],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """平均絶対 SHAP の A との差を全変数で求め、寄与がどの変数に移ったかを並べる。

    Args:
        results: 構成 -> results.json。

    Returns:
        tuple[pd.DataFrame, dict[str, Any]]: `configuration`・`feature`・`excluded`・
            `baseline`・`value`・`difference` の表（除いた変数の `value`・`difference` は
            欠測）と、構成ごとの要約（除いた変数の A での寄与の合計・残った変数の差の合計・
            差の大きい順の残った変数）。
    """
    keys = IMPORTANCE_FAMILIES["shap_mean_abs"][0]
    baseline = get_nested(results[BASELINE], keys)
    rows = []
    summary: dict[str, Any] = {}
    for role, result in results.items():
        if role == BASELINE:
            continue
        values = get_nested(result, keys)
        differences = {name: float(values[name] - baseline[name]) for name in values}
        for name, before in baseline.items():
            rows.append(
                {
                    "configuration": role,
                    "feature": name,
                    "excluded": name not in values,
                    "baseline": float(before),
                    "value": float(values[name]) if name in values else None,
                    "difference": differences.get(name),
                }
            )
        ordered = sorted(differences, key=lambda name: (-differences[name], name))
        summary[role] = {
            "removed_total": float(
                sum(value for name, value in baseline.items() if name not in values)
            ),
            "remaining_difference_total": float(sum(differences.values())),
            "remaining_differences": {name: differences[name] for name in ordered},
        }
    return pd.DataFrame(rows), summary


def build_target_table(targets: dict[str, Any]) -> pd.DataFrame:
    """`summarize_targets` の寄与（`IMPORTANCE_FAMILIES` の全種類）を、変数ごとの表にする。

    Args:
        targets: `summarize_targets` の戻り値。

    Returns:
        pd.DataFrame: `group`・`configuration`・`feature`・寄与の種類ごとの値・
            平均絶対 SHAP の順位と割合。
    """
    rows = []
    for group, by_role in targets.items():
        for role, item in by_role.items():
            for name, share in item["shap_share"]["features"].items():
                rows.append(
                    {
                        "group": group,
                        "configuration": role,
                        "feature": name,
                        **{
                            family: item[family]["features"][name] for family in IMPORTANCE_FAMILIES
                        },
                        "shap_rank": share["rank"],
                        "shap_share": share["share"],
                    }
                )
    return pd.DataFrame(rows)


def run_comparison(paths: dict[str, Path], output_dir: Path) -> Path:
    """4 構成の分析ランを比べ、結果を保存する。

    Args:
        paths: 構成 -> results.json のパス。
        output_dir: 出力先ディレクトリ。

    Returns:
        Path: 結果 JSON のパス。
    """
    results = load_configuration_results(paths)
    resolved = {role: resolve_existing_path(paths[role]) for role in results}
    paired, folds, fold_paths = compare_with_baseline(results)
    metrics = collect_metrics(results)
    vif_summary, vif_table = summarize_vif(results)
    targets = summarize_targets(results)
    shift_table, shift_summary = build_shap_shift(results)

    output_root = to_absolute(output_dir)
    output_root.mkdir(parents=True, exist_ok=True)
    tables = {
        "metrics": metrics,
        "importance": build_importance_table(results),
        "vif": vif_table,
        "folds": folds,
        "targets": build_target_table(targets),
        "shap_shift": shift_table,
    }
    outputs: dict[str, str] = {}
    for key, table in tables.items():
        table_path = output_root / f"excluded_features_{key}.csv"
        table.to_csv(table_path, index=False, encoding="utf-8")
        outputs[f"{key}_csv"] = to_project_relative_string(table_path)

    result = {
        "description": (
            "NDBI と市街地の面積率を除いた 4 構成の分析ランの比較。同じ評価セル・同じ fold で"
            "回し、説明力は A との fold ごとの対応のある差、寄与は建物の変数の合計と"
            "道路密度を分けて比べる。"
        ),
        "results": {role: to_project_relative_string(path) for role, path in resolved.items()},
        "dataset_path": results[BASELINE]["dataset_path"],
        "evaluation_cells_digest": results[BASELINE]["evaluation_cells"]["digest"],
        "excluded_features": {
            role: list(names) for role, names in CONFIGURATION_EXCLUSIONS.items()
        },
        "features": {role: item["features"] for role, item in results.items()},
        "metrics": metrics.to_dict(orient="records"),
        "spatial_cv_paired": {"difference_direction": DIFFERENCE_DIRECTION, **paired},
        "targets": targets,
        "criteria": {
            "judged_configuration": JUDGED_CONFIGURATION,
            "judged_families": list(JUDGED_FAMILIES),
            "support_ratio": SUPPORT_RATIO,
            "shap_variation_reference_c": SHAP_VARIATION_REFERENCE_C,
            "note": (
                "倍率は研究上の目安で、文献の根拠は無い。標本変動の目安は旧採用の観測の"
                "寄与が上位の変数で測った値で、寄与の小さい変数では測っていない。"
            ),
        },
        "judgement": {
            group: judge_support(by_role[BASELINE], by_role[JUDGED_CONFIGURATION])
            for group, by_role in targets.items()
        },
        # B〜D の倍率。D は judgement と同じ値、B・C は判断に使わない参考値
        "ratios": {
            group: {
                role: judge_support(by_role[BASELINE], item)["families"]
                for role, item in by_role.items()
                if role != BASELINE
            }
            for group, by_role in targets.items()
        },
        "shap_shift": shift_summary,
        "vif": vif_summary,
        "note": (
            "群の合計は変数ごとの値の和であり、平均絶対 SHAP では群の寄与の上限、"
            "Permutation 重要度では変数を同時に並べ替えた値ではない目安にあたる。"
            "割合と順位は変数を減らすと自動的に上がりうるため、判断に使わない。"
        ),
        "outputs": outputs,
        "provenance": build_provenance(
            SCRIPT_NAME, [*resolved.values(), *fold_paths], extra_watch_paths=EXTRA_WATCH_PATHS
        ),
    }
    result_path = output_root / "excluded_features_results.json"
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
        description="NDBI と市街地の面積率を除いた 4 構成の分析ランを比べる。"
    )
    for role, excluded in CONFIGURATION_EXCLUSIONS.items():
        parser.add_argument(
            f"--result-{role.lower()}",
            type=Path,
            required=True,
            help=f"構成 {role}（除く変数: {'・'.join(excluded) or 'なし'}）の results.json。",
        )
    parser.add_argument("--output-dir", type=Path, required=True, help="出力先ディレクトリ。")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """エントリーポイント。

    Args:
        argv: コマンドライン引数（None の場合は `sys.argv` を使う）。
    """
    configure_logging()
    args = parse_arguments(argv)
    paths = {role: getattr(args, f"result_{role.lower()}") for role in CONFIGURATION_EXCLUSIONS}
    result_path = run_comparison(paths, args.output_dir)
    result = json.loads(result_path.read_text(encoding="utf-8"))
    printable = {key: value for key, value in result.items() if key != "provenance"}
    print(json.dumps(printable, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
