"""
DGNファイルをGeoPackageに統合（ジオメトリ修復版）。

organize_dgn.py が作成した Vector_* ディレクトリ内のDGNファイルを、
種類別に1つのGeoPackageへ統合する。以下の機能を持つ：
1. ogr2ogrの-makevalidオプションによるジオメトリ自動修復
2. -skipfailuresオプション（修復不可能なフィーチャをスキップ）
3. 処理ログの詳細化
4. エラーハンドリングの強化

依存関係：
  - GDAL/ogr2ogr（3.0以降推奨、-makevalidサポート）
"""

import argparse
import logging
import subprocess
from pathlib import Path

from src.common.gdal_tools import find_gdal_toolset
from src.common.log_setup import configure_logging

logger = logging.getLogger(__name__)

# ログを書き出すファイル（作業ディレクトリ基準）
LOG_FILE_PATH = Path("data/output/merge_vector_fixed.log")

SUFFIXES = ["CS", "DC", "DH", "GT", "RG", "TH", "TV"]

# 外部コマンドの実行に失敗しうる例外（実行ファイルが無い・権限が無い、終了コードが 0 以外）。
# GDAL はパス・メッセージを UTF-8 で出力するが、属性値は元のバイト列のまま出ることがあり、
# Windows が返すエラー文（DLL の読み込み失敗など）は cp932 で混ざることもある。
# 文字に変換できない場合は呼び出し元に例外が届かない（Windows では出力が None になる）ため、
# 出力は encoding="utf-8"・errors="replace" で読む
_TOOL_ERRORS = (OSError, subprocess.CalledProcessError)


def get_ogrinfo_path(ogr2ogr_path: str) -> str:
    """Resolve the matching ogrinfo executable for the selected ogr2ogr."""
    ogr2ogr_file = Path(ogr2ogr_path)
    if ogr2ogr_file.name.lower() == "ogr2ogr.exe":
        ogrinfo_file = ogr2ogr_file.with_name("ogrinfo.exe")
        if ogrinfo_file.exists():
            return str(ogrinfo_file)

    if ogr2ogr_file.name.lower() == "ogr2ogr":
        return "ogrinfo"

    return ogr2ogr_path.replace("ogr2ogr", "ogrinfo")


def has_dgnv8_support(ogrinfo_path: str) -> bool:
    """GDAL が DGNv8 対応ドライバを公開しているか確認する。

    Args:
        ogrinfo_path (str): 実行する ogrinfo のパス。

    Returns:
        bool: 対応していれば True。対応していない場合と、ogrinfo を実行できない場合は False。
    """
    try:
        result = subprocess.run(
            [ogrinfo_path, "--formats"],
            capture_output=True,
            text=True,
            errors="replace",
            check=True,
            encoding="utf-8",
        )
    except _TOOL_ERRORS as error:
        logger.warning(
            "ogrinfo を実行できないため DGNv8 非対応とみなします（%s）: %s", ogrinfo_path, error
        )
        return False

    formats_text = f"{result.stdout}\n{result.stderr}".lower()
    return "dgnv8" in formats_text


def get_ogr2ogr_path(require_dgnv8: bool = True) -> str:
    """ogr2ogrの実行ファイルパスを取得

    Args:
        require_dgnv8: DGNv8ドライバ対応を必須とするか。

    Returns:
        ogr2ogrの実行可能パス

    Raises:
        SystemExit: 条件を満たすogr2ogrが見つからない場合

    優先順位：
        1. src.common.gdal_tools が探索するQGIS（3.40以上）/OSGeo4W同梱版
        2. システムパス上のogr2ogr（1がDGNv8非対応、または見つからない場合のフォールバック）
    """
    candidates = []
    try:
        common_ogr2ogr_path, _, _ = find_gdal_toolset()
        candidates.append(str(common_ogr2ogr_path))
    except FileNotFoundError as error:
        logger.warning("共通探索でogr2ogrが見つかりませんでした: %s", error)
    candidates.append("ogr2ogr")

    for path in candidates:
        try:
            result = subprocess.run(
                [path, "--version"],
                capture_output=True,
                text=True,
                errors="replace",
                check=True,
                encoding="utf-8",
            )
            version = result.stdout.strip()
            ogrinfo_path = get_ogrinfo_path(path)
            dgnv8_supported = has_dgnv8_support(ogrinfo_path)

            if require_dgnv8 and not dgnv8_supported:
                logger.warning("DGNv8 に対応していないため ogr2ogr の候補を使いません: %s", path)
                continue
            logger.info("ogr2ogr検出: %s", path)
            logger.info("バージョン: %s", version)
            logger.info("DGNv8 対応: %s", dgnv8_supported)
            return path
        except _TOOL_ERRORS as error:
            logger.warning("ogr2ogr の候補を実行できないため使いません（%s）: %s", path, error)

    if require_dgnv8:
        raise SystemExit(
            "DGNv8 対応の ogr2ogr/ogrinfo が見つかりません。"
            " DGNv8 ドライバ対応の GDAL 環境を用意してから再実行してください。"
        )

    raise SystemExit("ogr2ogrが見つかりません。GDALのインストール確認が必要です。")


def merge_to_geopackage(
    input_dir: Path, suffix: str, output_root: Path, ogr2ogr_path: str, skip_existing: bool = False
) -> dict:
    """DGNファイルをGeoPackageに統合（ジオメトリ修復付き）

    Args:
        input_dir: DGNファイルが格納されたディレクトリ
        suffix: データ種類（CS/DC/DH等）
        output_root: 出力先ディレクトリ
        ogr2ogr_path: ogr2ogrの実行パス
        skip_existing: 既存のGPKGファイルをスキップするか

    Returns:
        処理結果の辞書

    処理内容：
        1. DGNファイルのリストアップ
        2. 出力GPKGファイルの準備
        3. 最初のファイルでGPKG作成（-makevalidオプション付き）
        4. 残りのファイルをappend（-skipfailuresオプション付き）
    """
    logger.info("\n%s", "=" * 80)
    logger.info("処理開始: %s", suffix)
    logger.info("%s", "=" * 80)

    files = sorted(input_dir.glob("*.dgn"))
    if not files:
        logger.warning("DGNファイルがありません（%s）: %s", suffix, input_dir)
        return {"status": "no_files", "file_count": 0}

    logger.info("検出されたDGNファイル数: %s", len(files))

    out_gpkg = output_root / f"merge_{suffix}.gpkg"

    # 既存ファイルのスキップチェック
    if skip_existing and out_gpkg.exists():
        logger.info("既存のファイルをスキップ: %s", out_gpkg)
        return {"status": "skipped", "file_count": len(files)}

    # 既存ファイルを削除
    if out_gpkg.exists():
        logger.info("既存ファイルを削除: %s", out_gpkg)
        out_gpkg.unlink()

    # 統計情報
    stats = {
        "status": "processing",
        "total_files": len(files),
        "processed_files": 0,
        "failed_files": 0,
        "errors": [],
    }

    # 最初のファイルでGPKGを作成
    first = files[0]
    logger.info("\n初期化: %s", first.name)

    # GDAL 3.0以降では-makevalidが使用可能
    cmd_init = [
        ogr2ogr_path,
        "-f",
        "GPKG",
        str(out_gpkg),
        str(first),
        "-makevalid",  # ジオメトリ自動修復
        "-skipfailures",  # エラーフィーチャをスキップ
        "-progress",  # 進捗表示
    ]

    try:
        subprocess.run(
            cmd_init, capture_output=True, text=True, check=True, encoding="utf-8", errors="replace"
        )
        logger.info("  ✅ 初期化成功: %s", first.name)
        stats["processed_files"] += 1
    except subprocess.CalledProcessError as e:
        logger.error("  ❌ 初期化失敗: %s", first.name)
        logger.error("     エラー: %s", e.stderr)
        stats["failed_files"] += 1
        stats["errors"].append({"file": first.name, "error": e.stderr})

        # 初期化失敗の場合は中止
        stats["status"] = "failed"
        return stats

    # 残りのファイルをappend
    for i, f in enumerate(files[1:], 1):
        logger.info("\n追加中 (%s/%s): %s", i, len(files) - 1, f.name)

        cmd_append = [
            ogr2ogr_path,
            "-f",
            "GPKG",
            str(out_gpkg),
            str(f),
            "-update",
            "-append",
            "-makevalid",  # ジオメトリ自動修復
            "-skipfailures",  # エラーフィーチャをスキップ
        ]

        try:
            subprocess.run(
                cmd_append,
                capture_output=True,
                text=True,
                check=True,
                timeout=300,  # 5分タイムアウト
                encoding="utf-8",
                errors="replace",
            )
            logger.info("  ✅ 追加成功")
            stats["processed_files"] += 1
        except subprocess.CalledProcessError as e:
            logger.warning("  ⚠️ 追加失敗（スキップ）: %s", f.name)
            logger.warning("     エラー: %s", e.stderr[:200])
            stats["failed_files"] += 1
            stats["errors"].append({"file": f.name, "error": e.stderr[:200]})
        except subprocess.TimeoutExpired:
            logger.warning("  ⚠️ タイムアウト（スキップ）: %s", f.name)
            stats["failed_files"] += 1
            stats["errors"].append({"file": f.name, "error": "タイムアウト（300秒）"})

    # 最終結果
    if out_gpkg.exists():
        file_size_mb = out_gpkg.stat().st_size / (1024 * 1024)
        stats["status"] = "success" if stats["failed_files"] == 0 else "partial_success"
        stats["output_file"] = out_gpkg.name
        stats["output_size_mb"] = round(file_size_mb, 2)

        logger.info("\n%s", "=" * 80)
        logger.info("✅ 完了: %s", out_gpkg.name)
        logger.info("   処理成功: %s/%s", stats["processed_files"], stats["total_files"])
        logger.info("   処理失敗: %s/%s", stats["failed_files"], stats["total_files"])
        logger.info("   出力サイズ: %s MB", stats["output_size_mb"])
        logger.info("%s\n", "=" * 80)
    else:
        stats["status"] = "failed"
        logger.error("出力ファイルが作成されませんでした: %s", out_gpkg)

    return stats


def main() -> None:
    """メイン処理"""
    configure_logging(log_file=LOG_FILE_PATH)
    parser = argparse.ArgumentParser(
        description="DGNを種類別にGeoPackageへ統合（ジオメトリ修復版）"
    )
    parser.add_argument(
        "--root", type=Path, default=Path(r"整備データ"), help="Vector_* があるルートディレクトリ"
    )
    parser.add_argument("--suffix", choices=SUFFIXES, help="特定種類のみ統合 (例: DC)")
    parser.add_argument("--skip-existing", action="store_true", help="既存のGPKGファイルをスキップ")
    parser.add_argument(
        "--output", type=Path, default=Path(r"整備データ/merge"), help="出力先ディレクトリ"
    )
    args = parser.parse_args()

    logger.info("=" * 80)
    logger.info("DGNファイル統合処理（ジオメトリ修復版）")
    logger.info("=" * 80)
    logger.info("入力ディレクトリ: %s", args.root)
    logger.info("出力ディレクトリ: %s", args.output)

    # 出力ディレクトリ作成
    args.output.mkdir(parents=True, exist_ok=True)

    # ogr2ogrパス取得
    ogr2ogr_path = get_ogr2ogr_path(
        require_dgnv8=("TV" in ([args.suffix] if args.suffix else SUFFIXES))
    )

    # 処理対象決定
    targets = [args.suffix] if args.suffix else SUFFIXES
    logger.info("処理対象: %s\n", ", ".join(targets))

    # 各種類を処理
    all_stats = []
    for s in targets:
        in_dir = args.root / f"Vector_{s}"
        if not in_dir.exists():
            logger.warning("ディレクトリが見つかりません: %s", in_dir)
            continue

        stats = merge_to_geopackage(in_dir, s, args.output, ogr2ogr_path, args.skip_existing)
        all_stats.append({"suffix": s, **stats})

    # 総括レポート
    logger.info("\n" + "=" * 80)
    logger.info("総括レポート")
    logger.info("=" * 80)

    for stat in all_stats:
        suffix = stat["suffix"]
        status = stat["status"]

        if status == "success":
            logger.info("✅ %s: %s/%s 成功", suffix, stat["processed_files"], stat["total_files"])
            logger.info("   出力: %s", stat.get("output_file", "N/A"))
            logger.info("   サイズ: %s MB", stat.get("output_size_mb", 0))
        elif status == "partial_success":
            logger.warning(
                "一部成功 %s: %s/%s を処理、%s 件失敗",
                suffix,
                stat["processed_files"],
                stat["total_files"],
                stat["failed_files"],
            )
            logger.warning("   出力: %s", stat.get("output_file", "N/A"))
            logger.warning("   サイズ: %s MB", stat.get("output_size_mb", 0))
        elif status == "skipped":
            logger.info("⏭️  %s: スキップ済み", suffix)
        elif status == "no_files":
            logger.warning("⚠️ %s: DGNファイルなし", suffix)
        else:
            logger.error("❌ %s: 処理失敗", suffix)

    logger.info("=" * 80)
    logger.info("処理完了")
    logger.info("=" * 80)


if __name__ == "__main__":
    main()
