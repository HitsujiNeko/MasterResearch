"""共通評価セル集合から複数のシードで標本を抽出し直し、Spatial CV だけを反復して比べる。

共通集合（`build_common_evaluation_set` と同じ関数で求め直す）から、シードごとに
標本を抽出して fold を割り当て、Satellite Only と Limited の採用構成の Spatial CV
だけを回す（SHAP・ランダム分割・置換重要度は省く）。次の3つを出力する。

1. シナリオごとの R² のシード間の変動（fold 平均の sd・範囲）
2. シードごとの対応のある差（fold 平均どうしの差）の分布（平均・sd・2.5/97.5 パーセンタイル）
3. 反復 k-fold の補正 t 区間（Bouckaert & Frank 2004。J = k × シード数）

**区間の解釈の注意**: 反復ではシードごとに標本自体が入れ替わる（約340万セルから
10万件を抽出し直す）ため、区間には分割の違いだけでなく標本の違いも含まれる。
Bouckaert & Frank の想定（同じデータの分割し直し）とは異なる。

**シードは標本抽出と RF の `random_state` の両方に使う**（分析スクリプトの
`--random-state` が両方を変えるのと揃える）。特徴量の処理（投入列・主成分化・
分散0の列の除外）は Limited のスクリプトの関数をそのまま呼び、書き直さない。
Limited の構成（変数セット・建物高さ・人口ソース）と RF の本数は、Limited の
スクリプトの既定値（採用構成）を使う。**水指数の構成だけは `--water-index` で
切り替えられる**（分光指数を Satellite Only と揃えた感度分析のため。既定は採用構成）。
採用構成以外の水指数で回した結果は、出力名に `_wi_{構成}` を付けて採用構成の結果と
分ける（`resolve_output_suffix` 参照）。

保存済みの評価セル（主シードの1本）と同じシードの標本は、内容ダイジェストが一致する
ことを確かめる（共通集合の求め直しと抽出が保存時と同じであることの検査）。
シードごとの途中結果を保存し、中断しても続きから再開できる（完了印のある
シードは、標本のダイジェストと実行条件（`build_run_conditions`）がどちらも一致すれば
計算し直さない）。実行条件には木の本数・分割数・Limited の構成と投入列・Satellite Only
の投入列・来歴と同じ範囲（`src/common/` 全体を含む）のコードのダイジェスト・両データセットの
SHA-256・Python と主要ライブラリのバージョンを含め、条件の記録が無い途中結果は再利用しない。
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from src.common import rq3_limited as limited
from src.common import rq3_satellite_only as satellite_only
from src.common.analysis_runs import run_spatial_cv_models, validate_fold_test_sizes
from src.common.common_evaluation_repeat import (
    REPEAT_WATCH_PATHS,
    SCENARIOS,
    SEED_COLUMN,
    UNSUFFIXED_WATER_INDEX_MODE,
    build_limited_configuration,
    build_populations,
    compute_dataset_hashes,
    prepare_limited_sample,
    resolve_dataset_paths,
    resolve_limited_feature_columns,
    resolve_output_suffix,
    summarize_seed_differences,
)
from src.common.common_evaluation_set import (
    draw_evaluation_cells,
    resolve_default_cells_path,
)
from src.common.cv_paired_comparison import (
    FOLD_METRIC_COLUMNS,
    compute_fold_differences,
    summarize_metric_differences,
)
from src.common.evaluation_cells import (
    BLOCK_ID_COLUMN,
    FOLD_COLUMN,
    compute_evaluation_cells_digest,
    folds_from_labels,
    load_evaluation_set,
    select_evaluation_rows,
)
from src.common.log_setup import configure_logging
from src.common.paths import to_project_relative_string
from src.common.rq3_defaults import DEFAULT_RF_TREES
from src.common.run_parameters import resolve_seeds
from src.common.summary import (
    build_provenance,
    compute_code_digest,
    get_package_versions,
    get_python_version,
    save_summary,
)

logger = logging.getLogger(__name__)

SCRIPT_MODULE = "src.analysis.repeat_common_evaluation"
DEFAULT_FIRST_SEED = 42
DEFAULT_N_SEEDS = 20
# シードごとの完了印に記録する実行条件のキー。再開時にすべて一致したときだけ途中結果を使う。
RUN_CONDITIONS_KEY = "run_conditions"


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 引数リスト（`None` なら `sys.argv` を使う）。
    Returns:
        解析結果。`output_dir` は未指定なら評価セルと同じディレクトリの
        `repeat_{CSV の stem}{水指数の接尾辞}` にする。
    """
    parser = argparse.ArgumentParser(
        description="共通評価セル集合から複数シードで標本を抽出し直し、Spatial CV を反復する"
    )
    parser.add_argument(
        "--evaluation-cells",
        type=Path,
        default=resolve_default_cells_path(),
        help="主シードの評価セル CSV（共通集合の定義・設定はこのメタデータから読む）",
    )
    parser.add_argument("--first-seed", type=int, default=DEFAULT_FIRST_SEED)
    parser.add_argument("--n-seeds", type=int, default=DEFAULT_N_SEEDS)
    parser.add_argument(
        "--rf-trees",
        type=int,
        default=DEFAULT_RF_TREES,
        help="RF の決定木本数（既定は分析スクリプトの既定値）",
    )
    parser.add_argument(
        "--water-index",
        choices=limited.WATER_INDEX_MODES,
        default=limited.DEFAULT_WATER_INDEX_MODE,
        help=(
            "Limited の分光指数ブロックの水指数の構成（分析スクリプトの --water-index と同じ）。"
            f"既定は分析スクリプトの既定値（採用構成 {limited.DEFAULT_WATER_INDEX_MODE}）。"
            f"{UNSUFFIXED_WATER_INDEX_MODE} 以外では出力名に _wi_{{構成}} を付ける。"
        ),
    )
    parser.add_argument("--output-dir", type=Path, default=None, help="途中結果の保存先")
    args = parser.parse_args(argv)
    if args.n_seeds < 2:
        parser.error(
            f"--n-seeds は2以上にしてください（シード間の変動を求めるため）: {args.n_seeds}"
        )
    if args.output_dir is None:
        args.output_dir = args.evaluation_cells.with_name(
            f"repeat_{args.evaluation_cells.stem}{resolve_output_suffix(args.water_index)}"
        )
    return args


def seed_paths(output_dir: Path, seed: int) -> dict[str, Path]:
    """シードごとの途中結果のパスを求める。

    完了印（`summary`）は `_results.json` で終わらせない（陳腐化チェックの走査対象は
    最終結果だけにするため）。

    Args:
        output_dir: 途中結果の保存先。
        seed: シード。
    Returns:
        `summary`・`satellite_only`・`limited` をキーとするパスの辞書。
    """
    return {
        "summary": output_dir / f"seed{seed}_summary.json",
        "satellite_only": output_dir / f"seed{seed}_satellite_only_folds.csv",
        "limited": output_dir / f"seed{seed}_limited_folds.csv",
    }


def build_run_conditions(
    rf_trees: int,
    cv_splits: int,
    limited_feature_columns: Sequence[str],
    code_digest: str | None,
    dataset_hashes: Mapping[str, str],
    water_index_mode: str = limited.DEFAULT_WATER_INDEX_MODE,
) -> dict[str, Any]:
    """シードの途中結果を再利用してよいかを判定するための実行条件を組み立てる。

    標本の中身（セル・ブロック・fold）は標本のダイジェストで照合するため、ここには
    標本に表れない学習の条件と入力の中身を入れる。Python と主要ライブラリのバージョンは
    来歴（`provenance.python_version`・`provenance.packages`）と同じ範囲で記録する。環境を
    更新した後に再開すると、最終結果の来歴には現在のバージョンしか残らず、旧バージョンで
    計算したシードの混在を見分けられないためである。

    Args:
        rf_trees: RF の決定木本数。
        cv_splits: 分割数。
        limited_feature_columns: Limited の投入候補の列。
        code_digest: `compute_code_digest` の戻り値。
        dataset_hashes: `compute_dataset_hashes` の戻り値。
        water_index_mode: Limited の水指数の構成。
    Returns:
        実行条件の辞書（JSON に保存できる値のみ）。
    """
    return {
        "rf_trees": int(rf_trees),
        "cv_splits": int(cv_splits),
        "limited_configuration": build_limited_configuration(water_index_mode),
        "limited_feature_columns": list(limited_feature_columns),
        "satellite_only_features": list(satellite_only.FEATURE_COLUMNS),
        "code_digest": code_digest,
        "dataset_sha256": dict(dataset_hashes),
        "python_version": get_python_version(),
        "packages": get_package_versions(),
    }


def load_completed_seed(
    output_dir: Path, seed: int, digest: str, run_conditions: Mapping[str, Any]
) -> dict[str, Any] | None:
    """完了済みのシードの途中結果を読む（標本のダイジェストと実行条件が一致する場合のみ）。

    実行条件の記録が無い途中結果（条件を記録する前の形式）と、コードのダイジェストを
    求められなかった場合は、一致を確かめられないため再利用しない。

    Args:
        output_dir: 途中結果の保存先。
        seed: シード。
        digest: 今回作り直した標本の内容ダイジェスト。
        run_conditions: 今回の実行条件（`build_run_conditions`）。
    Returns:
        完了済みなら途中結果（summary と2つの fold 別指標）、未完了・不一致なら `None`。
    """
    paths = seed_paths(output_dir, seed)
    if not all(path.is_file() for path in paths.values()):
        return None
    summary = json.loads(paths["summary"].read_text(encoding="utf-8"))
    if summary.get("digest") != digest:
        logger.warning(
            "  seed %s: 途中結果の標本が作り直した標本と一致しないため、計算し直します。", seed
        )
        return None
    recorded = summary.get(RUN_CONDITIONS_KEY)
    if not isinstance(recorded, dict):
        logger.warning("  seed %s: 途中結果に実行条件の記録が無いため、計算し直します。", seed)
        return None
    if run_conditions.get("code_digest") is None:
        logger.warning("  seed %s: コードのダイジェストを求められないため、計算し直します。", seed)
        return None
    mismatched = sorted(
        key
        for key in recorded.keys() | run_conditions.keys()
        if recorded.get(key) != run_conditions.get(key)
    )
    if mismatched:
        logger.warning(
            "  seed %s: 途中結果の実行条件が今回と違うため、計算し直します（違うキー: %s）。",
            seed,
            ", ".join(mismatched),
        )
        return None
    # 既定の浮動小数パーサは最下位ビットを復元しないことがある。中断の有無で集計値が
    # 変わらないよう、書き出した値と完全に一致する往復精度で読む。
    return {
        "summary": summary,
        "satellite_only": pd.read_csv(
            paths["satellite_only"], float_precision="round_trip", encoding="utf-8"
        ),
        "limited": pd.read_csv(paths["limited"], float_precision="round_trip", encoding="utf-8"),
    }


def run_seed(
    seed: int,
    cells: pd.DataFrame,
    populations: Mapping[str, pd.DataFrame],
    limited_feature_columns: Sequence[str],
    cv_splits: int,
    rf_trees: int,
    water_index_mode: str = limited.DEFAULT_WATER_INDEX_MODE,
) -> dict[str, Any]:
    """1つのシードについて、両シナリオの Spatial CV を同じ標本・同じ fold で回す。

    Args:
        seed: 標本抽出と RF の乱数シード。
        cells: このシードの評価セル（`draw_evaluation_cells` の戻り値）。
        populations: `satellite_only`・`limited` をキーとする有効母集団（全列）。
        limited_feature_columns: Limited の投入候補の列。
        cv_splits: 分割数。
        rf_trees: RF の決定木本数。
        water_index_mode: Limited の水指数の構成（`limited_feature_columns` と同じ値）。
    Returns:
        `satellite_only`・`limited` の fold 別指標と、投入列・除外列の辞書。
    """
    folds = folds_from_labels(cells[FOLD_COLUMN].to_numpy(), cv_splits)
    validate_fold_test_sizes(folds)
    block_ids = cells[BLOCK_ID_COLUMN].to_numpy()

    satellite_sample = select_evaluation_rows(populations["satellite_only"], cells)
    _, satellite_folds = run_spatial_cv_models(
        satellite_sample,
        satellite_only.FEATURE_COLUMNS,
        satellite_only.TARGET_COLUMN,
        block_ids,
        cv_splits,
        seed,
        rf_trees,
        folds=folds,
    )
    limited_sample, kept, dropped = prepare_limited_sample(
        select_evaluation_rows(populations["limited"], cells),
        limited_feature_columns,
        water_index_mode,
    )
    _, limited_folds = run_spatial_cv_models(
        limited_sample,
        kept,
        limited.TARGET_COLUMN,
        block_ids,
        cv_splits,
        seed,
        rf_trees,
        folds=folds,
    )
    return {
        "satellite_only": satellite_folds,
        "limited": limited_folds,
        "limited_features": kept,
        "limited_dropped_constant_features": dropped,
    }


def summarize_seed_variation(fold_table: pd.DataFrame) -> dict[str, Any]:
    """シナリオごとに、fold 平均の評価指標のシード間の変動を求める。

    Args:
        fold_table: 全シード・両シナリオの fold 別指標（`seed`・`scenario` 列を持つ）。
    Returns:
        シナリオ名 → 指標名 → 平均・sd・最小・最大の辞書。
    """
    per_seed = fold_table.groupby(["scenario", SEED_COLUMN])[list(FOLD_METRIC_COLUMNS)].mean()
    variation: dict[str, Any] = {}
    for scenario in SCENARIOS:
        values = per_seed.loc[scenario]
        variation[scenario] = {
            column: {
                "mean": float(values[column].mean()),
                "sd": float(values[column].std(ddof=1)),
                "min": float(values[column].min()),
                "max": float(values[column].max()),
            }
            for column in FOLD_METRIC_COLUMNS
        }
    return variation


def main(argv: list[str] | None = None) -> None:
    """シードごとに Spatial CV を反復し、シード間の変動と補正 t 区間を保存する。

    Args:
        argv: 引数リスト（`None` なら `sys.argv` を使う）。
    Returns:
        None
    """
    configure_logging()
    args = parse_arguments(argv)
    cells_path = args.evaluation_cells.resolve()
    evaluation_set = load_evaluation_set(cells_path)
    metadata = evaluation_set.metadata
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    seeds = resolve_seeds(args.first_seed, args.n_seeds)
    limited_feature_columns = resolve_limited_feature_columns(args.water_index)
    logger.info(
        "Limited の水指数の構成: %s（投入候補: %s）", args.water_index, limited_feature_columns
    )
    logger.info("途中結果の再利用判定のため、コードと両データセットのハッシュを求めます。")
    dataset_paths = resolve_dataset_paths(metadata)
    dataset_hashes = compute_dataset_hashes(metadata)
    run_conditions = build_run_conditions(
        args.rf_trees,
        metadata["cv_splits"],
        limited_feature_columns,
        compute_code_digest(SCRIPT_MODULE, REPEAT_WATCH_PATHS),
        dataset_hashes,
        args.water_index,
    )

    common_cell_ids, populations = build_populations(evaluation_set)
    logger.info(
        "共通集合: %s セル。シード: %s〜%s",
        format(len(common_cell_ids), ","),
        seeds[0],
        seeds[-1],
    )

    fold_frames: list[pd.DataFrame] = []
    difference_frames: list[pd.DataFrame] = []
    seed_records: list[dict[str, Any]] = []
    for seed in seeds:
        started = time.perf_counter()
        cells, sample_summary = draw_evaluation_cells(
            common_cell_ids,
            sample_size=metadata["sample_size"],
            random_state=seed,
            block_size_m=metadata["block_size_m"],
            scale=metadata["scale_m"],
            cv_splits=metadata["cv_splits"],
        )
        digest = compute_evaluation_cells_digest(cells)
        if seed == metadata["random_state"] and digest != evaluation_set.digest:
            raise ValueError(
                f"seed {seed} で作り直した標本が保存済みの評価セルと一致しません"
                f"（{cells_path}）。共通集合の定義か抽出の手順が保存時と変わっています。"
            )

        completed = load_completed_seed(output_dir, seed, digest, run_conditions)
        if completed is None:
            outcome = run_seed(
                seed,
                cells,
                populations,
                limited_feature_columns,
                metadata["cv_splits"],
                args.rf_trees,
                args.water_index,
            )
            paths = seed_paths(output_dir, seed)
            outcome["satellite_only"].to_csv(paths["satellite_only"], index=False, encoding="utf-8")
            outcome["limited"].to_csv(paths["limited"], index=False, encoding="utf-8")
            summary = {
                SEED_COLUMN: seed,
                "digest": digest,
                RUN_CONDITIONS_KEY: run_conditions,
                "sample": sample_summary,
                "limited_features": outcome["limited_features"],
                "limited_dropped_constant_features": outcome["limited_dropped_constant_features"],
                "elapsed_seconds": time.perf_counter() - started,
            }
            # 完了印は fold 別指標を保存した後に書く（途中で止まったシードを完了扱いしない）。
            save_summary(summary, paths["summary"])
            completed = {
                "summary": summary,
                "satellite_only": outcome["satellite_only"],
                "limited": outcome["limited"],
            }
            logger.info("  seed %s: 完了（%.0f 秒）", seed, summary["elapsed_seconds"])
        else:
            logger.info("  seed %s: 途中結果を再利用します。", seed)

        for scenario in SCENARIOS:
            fold_frames.append(completed[scenario].assign(scenario=scenario, seed=seed))
        difference_frames.append(
            compute_fold_differences(completed["satellite_only"], completed["limited"]).assign(
                seed=seed
            )
        )
        seed_records.append(completed["summary"])

    fold_table = pd.concat(fold_frames, ignore_index=True)
    differences = pd.concat(difference_frames, ignore_index=True)
    stem = f"{cells_path.stem}{resolve_output_suffix(args.water_index)}"
    folds_csv = cells_path.with_name(f"repeated_comparison_{stem}_folds.csv")
    differences_csv = cells_path.with_name(f"repeated_comparison_{stem}_differences.csv")
    fold_table.to_csv(folds_csv, index=False, encoding="utf-8")
    differences.to_csv(differences_csv, index=False, encoding="utf-8")

    result = {
        "description": (
            "共通集合から複数シードで標本を抽出し直し、Satellite Only と Limited の"
            "Spatial CV を同じ標本・同じ fold で反復した結果。"
        ),
        "difference_direction": "Limited − Satellite Only",
        "evaluation_cells": to_project_relative_string(cells_path),
        "analysis_area": metadata["analysis_area"],
        "common_size": int(len(common_cell_ids)),
        "seeds": seeds,
        "cv_splits": metadata["cv_splits"],
        "sample_size": metadata["sample_size"],
        "rf_trees": args.rf_trees,
        "limited_configuration": build_limited_configuration(args.water_index),
        "satellite_only_features": list(satellite_only.FEATURE_COLUMNS),
        "seed_records": seed_records,
        "seed_variation": summarize_seed_variation(fold_table),
        "seed_differences": summarize_seed_differences(differences),
        "repeated_kfold": {
            **summarize_metric_differences(differences),
            "note": (
                "J = 分割数 × シード数 の fold ごとの差から求めた補正 t 区間（Bouckaert & Frank "
                "2004 の反復 k-fold の補正）。シードごとに標本自体を抽出し直しているため、区間には"
                "分割の違いだけでなく標本の違いも含まれ、同じデータの分割し直しを想定する原典とは"
                "異なる。"
            ),
        },
        "outputs": {
            "folds_csv": to_project_relative_string(folds_csv),
            "differences_csv": to_project_relative_string(differences_csv),
            "seed_intermediate_dir": to_project_relative_string(output_dir),
        },
        "notes": [
            "シードは標本抽出と RF の random_state の両方に使う。",
            "反復では Spatial CV だけを回し、SHAP・ランダム分割・置換重要度は省く。",
        ],
    }
    logger.info("来歴メタデータ（入力ファイルのハッシュ等）を記録します。")
    result["provenance"] = build_provenance(
        SCRIPT_MODULE,
        input_paths=[
            dataset_paths["satellite_only"],
            dataset_paths["limited"],
            cells_path,
            evaluation_set.metadata_path,
        ],
        extra_watch_paths=REPEAT_WATCH_PATHS,
        # 開始時に求めた両データセットのハッシュを使い、計算し直さない
        known_sha256={dataset_paths[scenario]: dataset_hashes[scenario] for scenario in SCENARIOS},
    )
    result_path = cells_path.with_name(f"repeated_comparison_{stem}_results.json")
    save_summary(result, result_path)
    printable = {
        key: value for key, value in result.items() if key not in ("provenance", "seed_records")
    }
    print(json.dumps(printable, ensure_ascii=False, indent=2))
    print(f"反復結果を保存しました: {result_path}")


if __name__ == "__main__":
    main()
