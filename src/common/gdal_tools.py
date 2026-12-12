"""QGIS/OSGeo4W同梱のGDALツール（ogr2ogr/ogrinfo/GDAL_DATA）の探索処理を集約する。

`src/preprocessing/` 配下の複数スクリプトで重複していた
「QGIS同梱のogr2ogrをバージョン非依存に探索する」処理をここに集約する。
QGISのインストールフォルダ名（例: "QGIS 3.40.11"）を数値パースしてバージョン比較し、
指定バージョン以上のスタンドアロンQGIS、次点でOSGeo4Wを優先順位に従って探索する。

`get_ogr2ogr_path`（測量 GIS の DGN 統合で使う）は、上の探索で見つからない場合などに
PATH 上の ogr2ogr も候補にする。
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

# 外部コマンドの実行に失敗しうる例外（実行ファイルが無い・権限が無い、終了コードが 0 以外）。
# GDAL はパス・メッセージを UTF-8 で出力するが、属性値は元のバイト列のまま出ることがあり、
# Windows が返すエラー文（DLL の読み込み失敗など）は cp932 で混ざることもある。
# 文字に変換できない場合は呼び出し元に例外が届かない（Windows では出力が None になる）ため、
# 出力は encoding="utf-8"・errors="replace" で読む
_TOOL_ERRORS = (OSError, subprocess.CalledProcessError)

QGIS_MIN_VERSION: tuple[int, int] = (3, 40)
DEFAULT_PROGRAM_FILES_DIR = Path(r"C:\Program Files")
DEFAULT_OSGEO4W_ROOTS: tuple[Path, ...] = (
    Path(r"C:\OSGeo4W"),
    Path(r"C:\OSGeo4W64"),
)
_QGIS_FOLDER_PATTERN = re.compile(r"QGIS (\d+)\.(\d+)(?:\.(\d+))?")


def parse_qgis_version(folder_name: str) -> tuple[int, ...] | None:
    """QGISインストールフォルダ名からバージョン番号を数値タプルとして抽出する。

    "QGIS 3.40.11" は (3, 40, 11) のように抽出し、文字列比較ではなく数値比較で
    バージョンの大小を判定できるようにする（"3.9" と "3.10" の逆転を防ぐ）。

    Args:
        folder_name: QGISインストールフォルダ名。
    Returns:
        バージョン番号の数値タプル。フォルダ名がQGISのバージョン表記と一致しない場合は None。
    """
    match = _QGIS_FOLDER_PATTERN.fullmatch(folder_name)
    if match is None:
        return None
    return tuple(int(part) for part in match.groups() if part is not None)


def find_qgis_roots(
    min_version: tuple[int, int] = QGIS_MIN_VERSION,
    program_files_dir: Path = DEFAULT_PROGRAM_FILES_DIR,
) -> list[Path]:
    """条件を満たすQGISスタンドアロンインストールのルートをバージョン降順で返す。

    Args:
        min_version: 探索対象とする最小バージョン（メジャー, マイナー）。
        program_files_dir: QGISインストール先の探索基点（テスト時は差し替え可能）。
    Returns:
        min_version 以上のQGISインストールのルートディレクトリのリスト（バージョン降順）。
    """
    if not program_files_dir.exists():
        return []

    versioned_roots: list[tuple[tuple[int, ...], Path]] = []
    for entry in program_files_dir.glob("QGIS *"):
        if not entry.is_dir():
            continue
        version = parse_qgis_version(entry.name)
        if version is None or version[:2] < min_version:
            continue
        versioned_roots.append((version, entry))
    versioned_roots.sort(key=lambda item: item[0], reverse=True)

    return [root for _, root in versioned_roots]


def _qgis_tool_paths(root: Path) -> tuple[Path, Path, Path]:
    """QGISスタンドアロン版のルートから ogr2ogr/ogrinfo/GDAL_DATA のパスを組み立てる。

    Args:
        root: QGISスタンドアロンインストールのルートディレクトリ。
    Returns:
        (ogr2ogr_path, ogrinfo_path, gdal_data_path) のタプル。
    """
    return (
        root / "bin" / "ogr2ogr.exe",
        root / "bin" / "ogrinfo.exe",
        root / "apps" / "gdal" / "share" / "gdal",
    )


def _osgeo4w_tool_paths(root: Path) -> list[tuple[Path, Path, Path]]:
    """OSGeo4Wのルートから ogr2ogr/ogrinfo/GDAL_DATA のパスの候補を組み立てる。

    GDAL_DATA は現行の OSGeo4W では "apps/gdal/share/gdal"（"etc/ini/gdal.bat" の設定値）、
    旧構成では "share/gdal" にあるため、この順で両方を候補にする。

    Args:
        root: OSGeo4Wインストールのルートディレクトリ。
    Returns:
        (ogr2ogr_path, ogrinfo_path, gdal_data_path) のタプルのリスト（優先順）。
    """
    return [
        (root / "bin" / "ogr2ogr.exe", root / "bin" / "ogrinfo.exe", gdal_data_path)
        for gdal_data_path in (root / "apps" / "gdal" / "share" / "gdal", root / "share" / "gdal")
    ]


def find_gdal_toolset(
    min_qgis_version: tuple[int, int] = QGIS_MIN_VERSION,
    program_files_dir: Path = DEFAULT_PROGRAM_FILES_DIR,
    osgeo4w_roots: tuple[Path, ...] = DEFAULT_OSGEO4W_ROOTS,
) -> tuple[Path, Path, Path]:
    """ogr2ogr/ogrinfo/GDAL_DATAが揃うツールセットを優先順位に従って探索する。

    QGIS min_qgis_version以上のスタンドアロンインストール（新しいバージョン優先）
    → OSGeo4W → OSGeo4W64 の順に探索し、3点セットが同一ルートに揃っている最初の
    候補を返す。PATH上の裸の ogr2ogr 等へはフォールバックしない
    （GRASS/GMT付属など非対応ドライバ構成の誤採用を避けるため）。

    Args:
        min_qgis_version: QGISスタンドアロン探索の対象とする最小バージョン（メジャー, マイナー）。
        program_files_dir: QGISインストール先の探索基点（テスト時は差し替え可能）。
        osgeo4w_roots: OSGeo4Wのインストールルート候補（テスト時は差し替え可能）。
    Returns:
        (ogr2ogr_path, ogrinfo_path, gdal_data_path) のタプル。
    Raises:
        FileNotFoundError: 条件を満たすツールセットが見つからない場合。
    """
    candidates: list[tuple[Path, Path, Path]] = [
        _qgis_tool_paths(root) for root in find_qgis_roots(min_qgis_version, program_files_dir)
    ]
    for root in osgeo4w_roots:
        candidates.extend(_osgeo4w_tool_paths(root))

    for ogr2ogr_path, ogrinfo_path, gdal_data_path in candidates:
        if ogr2ogr_path.exists() and ogrinfo_path.exists() and gdal_data_path.exists():
            return ogr2ogr_path, ogrinfo_path, gdal_data_path

    raise FileNotFoundError(
        "ogr2ogr/ogrinfo/GDAL_DATA が見つかりませんでした。"
        f"QGIS {min_qgis_version[0]}.{min_qgis_version[1]} 以上のスタンドアロン版、"
        "または OSGeo4W をインストールしてください。"
        f"探索対象: '{program_files_dir / 'QGIS *'}'"
        f"（バージョン {min_qgis_version[0]}.{min_qgis_version[1]} 以上）, "
        f"{[str(root) for root in osgeo4w_roots]}"
    )


def get_ogrinfo_path(ogr2ogr_path: str) -> str:
    """選んだ ogr2ogr に対応する ogrinfo の実行パスを返す。

    Args:
        ogr2ogr_path: ogr2ogr の実行パス、またはコマンド名。
    Returns:
        同じ場所にある ogrinfo のパス。コマンド名で指定された場合は "ogrinfo"。
    """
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
        ogrinfo_path: 実行する ogrinfo のパス。
    Returns:
        対応していれば True。対応していない場合と、ogrinfo を実行できない場合は False。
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


def get_ogr2ogr_path(*, require_dgnv8: bool) -> str:
    """使える ogr2ogr の実行パスを返す。

    候補は次の順に確かめ、最初に条件を満たしたものを使う。

    1. `find_gdal_toolset` が探索する QGIS（3.40 以上）/OSGeo4W 同梱版
    2. PATH 上の ogr2ogr（1 が見つからない・実行できない・DGNv8 の条件を満たさない場合）

    Args:
        require_dgnv8: DGNv8 ドライバへの対応を必須とするか。
    Returns:
        ogr2ogr の実行パス。
    Raises:
        SystemExit: 条件を満たす ogr2ogr が見つからない場合。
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
