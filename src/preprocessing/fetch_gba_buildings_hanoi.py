"""
GlobalBuildingAtlas (GBA) WFS から Hanoi ROI 内の建物を取得する。

WFS レイヤーのネイティブ CRS は EPSG:3857 のため、BBOX クエリには
EPSG:3857 座標を使う。ROI 全域の単一クエリはサーバー側でタイムアウトする
ため、ROI を格子状タイルに分割してタイルごとに取得する。
取得結果は EPSG:4326 の GeoPackage に保存し、サマリー JSON を出力する。
Microsoft データ欠落域（105.29–105.47°E）でのカバレッジ確認も行う。
"""

from __future__ import annotations

import argparse
import logging
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import pyproj
from shapely.geometry import box, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

from src.common.config import (
    DEFAULT_HANOI_ROI_PATH,
    DEFAULT_OPEN_GIS_OUTPUT_DIR,
    HANOI_UTM_CRS,
    PROJECT_ROOT,
    WGS84_CRS,
)
from src.common.geopackage import replace_geopackage
from src.common.http_fetch import fetch_json_with_retry
from src.common.log_setup import configure_logging
from src.common.paths import to_project_relative_string
from src.common.roi import load_roi_geometry
from src.common.staged_output import replace_file, staging_path
from src.common.summary import save_summary

DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "data" / "gis" / "buildings" / "hanoi_gba_buildings.gpkg"
DEFAULT_SUMMARY_PATH = DEFAULT_OPEN_GIS_OUTPUT_DIR / "hanoi_gba_buildings_summary.json"

WFS_ENDPOINT = "https://tubvsig-so2sat-vm1.srv.mwn.de/geoserver/ows"
WFS_LAYER = "global3D:lod1_global"
# このサーバーの GeoServer には以下の制約がある（動作確認済み 2026-06-03）:
#   - startIndex パラメータは 400 を返すため使用不可（ページング不可）
#   - propertyName + srsName の組み合わせも 400 になるため propertyName は省略する
#   - srsName=EPSG:4326 のみ指定すると全プロパティ + WGS84 座標で返ってくる
#   - 1 タイルあたりの建物数が count 以下になるようタイルサイズを調整する
DEFAULT_TILE_SIZE_DEG = 0.1  # タイル 1 辺のサイズ（度）。0.1° ≈ 11km
DEFAULT_MAX_COUNT = 50000  # タイルあたりの最大取得件数（超過時に警告を出す）
DEFAULT_LAYER_NAME = "buildings"
REQUEST_TIMEOUT_SECONDS = 120

# Microsoft データで建物欠落が確認されている経度範囲
MICROSOFT_MISSING_WEST = 105.29
MICROSOFT_MISSING_EAST = 105.47

# WFS レイヤーのネイティブ CRS（GetCapabilities で確認済み）
WFS_NATIVE_CRS = "EPSG:3857"

# EPSG:4326 → EPSG:3857 変換器（モジュールロード時に初期化）
_TRANSFORMER_4326_TO_3857 = pyproj.Transformer.from_crs(WGS84_CRS, "EPSG:3857", always_xy=True)


logger = logging.getLogger(__name__)


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。

    Returns:
        argparse.Namespace: 解析済み引数。
    """
    parser = argparse.ArgumentParser(
        description="GlobalBuildingAtlas WFS から Hanoi ROI の建物を取得する。"
    )
    parser.add_argument(
        "--roi-path",
        type=Path,
        default=DEFAULT_HANOI_ROI_PATH,
        help="ROI の Shapefile パス。",
    )
    parser.add_argument(
        "--output-path",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="出力 GeoPackage パス。",
    )
    parser.add_argument(
        "--summary-path",
        type=Path,
        default=DEFAULT_SUMMARY_PATH,
        help="取得サマリー JSON パス。",
    )
    parser.add_argument(
        "--layer-name",
        default=DEFAULT_LAYER_NAME,
        help="GeoPackage に保存するレイヤ名。",
    )
    parser.add_argument(
        "--tile-size",
        type=float,
        default=DEFAULT_TILE_SIZE_DEG,
        help="タイル 1 辺のサイズ（度）。デフォルト 0.1°（約 11km）。",
    )
    parser.add_argument(
        "--max-count",
        type=int,
        default=DEFAULT_MAX_COUNT,
        help="タイルあたりの最大取得件数（上限超過時に警告を出す）。",
    )
    parser.add_argument(
        "--limit-tiles",
        type=int,
        default=None,
        help="テスト用にタイル数を制限する。",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help=(
            "既存の出力ファイルを上書きする（取得と集計がすべて成功してから置き換える）。"
            "--start-tile-index で再開する場合も、既存の出力があれば必要。"
        ),
    )
    parser.add_argument(
        "--start-tile-index",
        type=int,
        default=1,
        help=(
            "再開する場合の開始タイル番号（1 始まり）。"
            "1 より大きい値を指定すると、中断した取得の一時ファイル（出力名に .tmp の付いた"
            " GeoPackage）に追記し、それより前のタイルはスキップする（中断からの再開用）。"
            "--roi-path・--tile-size・--limit-tiles は中断した取得とそろえること。"
        ),
    )
    return parser.parse_args(argv)


def generate_tiles(
    roi_bounds: tuple[float, float, float, float],
    tile_size_deg: float,
) -> list[tuple[float, float, float, float]]:
    """ROI の BBOX をタイルに分割し、各タイルの BBOX リストを返す。

    Args:
        roi_bounds (tuple[float, float, float, float]):
            ROI の BBOX (min_lon, min_lat, max_lon, max_lat) in EPSG:4326。
        tile_size_deg (float): タイル 1 辺のサイズ（度）。

    Returns:
        list[tuple[float, float, float, float]]:
            タイルごとの BBOX リスト (min_lon, min_lat, max_lon, max_lat) in EPSG:4326。
    """
    min_lon, min_lat, max_lon, max_lat = roi_bounds
    tiles: list[tuple[float, float, float, float]] = []

    lat = min_lat
    while lat < max_lat:
        lon = min_lon
        while lon < max_lon:
            tile_min_lon = lon
            tile_min_lat = lat
            tile_max_lon = min(lon + tile_size_deg, max_lon)
            tile_max_lat = min(lat + tile_size_deg, max_lat)
            tiles.append((tile_min_lon, tile_min_lat, tile_max_lon, tile_max_lat))
            lon += tile_size_deg
        lat += tile_size_deg

    return tiles


def bbox_4326_to_3857(
    bbox_4326: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """EPSG:4326 の BBOX を EPSG:3857（WFS ネイティブ CRS）に変換する。

    WFS レイヤーのネイティブ CRS が EPSG:3857 のため、BBOX クエリには
    EPSG:3857 座標を渡す必要がある。

    Args:
        bbox_4326 (tuple[float, float, float, float]):
            (min_lon, min_lat, max_lon, max_lat) in EPSG:4326。

    Returns:
        tuple[float, float, float, float]:
            (x_min, y_min, x_max, y_max) in EPSG:3857。
    """
    min_lon, min_lat, max_lon, max_lat = bbox_4326
    x_min, y_min = _TRANSFORMER_4326_TO_3857.transform(min_lon, min_lat)
    x_max, y_max = _TRANSFORMER_4326_TO_3857.transform(max_lon, max_lat)
    return x_min, y_min, x_max, y_max


def build_wfs_url(
    bbox_3857: tuple[float, float, float, float],
    count: int,
) -> str:
    """WFS GetFeature リクエスト URL を組み立てる。

    BBOX は WFS レイヤーのネイティブ CRS（EPSG:3857）で指定し、
    出力は srsName=EPSG:4326 で WGS84 に変換させる。
    startIndex はこのサーバーでは使用不可のため省略する。

    Args:
        bbox_3857 (tuple[float, float, float, float]):
            (x_min, y_min, x_max, y_max) in EPSG:3857。
        count (int): 最大取得件数。

    Returns:
        str: WFS GetFeature リクエスト URL。
    """
    x_min, y_min, x_max, y_max = bbox_3857
    # BBOX は CRS なしで指定するとネイティブ CRS（EPSG:3857）として解釈される。
    # urlencode はコロン・カンマをエンコードして GeoServer が誤解釈するため f-string で組む。
    bbox_str = f"{x_min:.2f},{y_min:.2f},{x_max:.2f},{y_max:.2f}"
    return (
        f"{WFS_ENDPOINT}"
        f"?service=WFS"
        f"&version=2.0.0"
        f"&request=GetFeature"
        f"&typeNames={WFS_LAYER}"
        f"&bbox={bbox_str}"
        f"&count={count}"
        f"&outputFormat=application/json"
        f"&srsName={WGS84_CRS}"
    )


def fetch_wfs_page(url: str, timeout: int) -> tuple[list[dict[str, Any]], int]:
    """WFS から 1 ページ分の地物を取得する。

    リトライは `fetch_json_with_retry` の既定に従う。このサーバーは HTTP 429
    （レート制限）で Retry-After を返さないが、既定の 429 の扱い（指数バックオフで
    長めに待つ）がそれに合っているため、回数・待機秒数は指定しない。

    Args:
        url (str): WFS GetFeature リクエスト URL。
        timeout (int): タイムアウト秒数。

    Returns:
        tuple:
            - features (list[dict[str, Any]]): GeoJSON Feature リスト。
            - number_matched (int): サーバー側の総件数（-1 = 不明）。

    Raises:
        ValueError: url が http/https 以外のスキームの場合。
        RuntimeError: リトライ上限を超えてもエラーが解消しない場合、または
            リトライしても解消しない HTTP エラー（認証・権限・不在など）が返った場合。
        json.JSONDecodeError: 応答が JSON として読めない場合。
    """
    data = fetch_json_with_retry(url, timeout=timeout)
    features = data.get("features") or []
    number_matched = int(data.get("numberMatched", -1))
    return features, number_matched


def _clip_to_roi(geom: Any, roi_union: Any, dropped: Counter[str] | None = None) -> Any | None:
    """ジオメトリを ROI ポリゴンでクリップし、ポリゴンジオメトリを返す。

    ROI と交差しない場合、またはクリップ後にポリゴンが残らない場合は None を返す。
    GeometryCollection が返された場合はポリゴン部分のみを抽出する。

    Args:
        geom (Any): クリップ対象のジオメトリ（Shapely geometry）。
        roi_union (Any): ROI の統合ジオメトリ（EPSG:4326）。
        dropped (Counter[str] | None): クリップの計算に失敗した件数を足し込むカウンタ。
            None の場合は数えない。

    Returns:
        Any | None: クリップ後のポリゴンジオメトリ、または None。
    """
    try:
        if not geom.intersects(roi_union):
            return None
        clipped = geom.intersection(roi_union)
    except Exception:  # noqa: BLE001 - 1件の失敗で取得全体を止めず、件数を数える
        if dropped is not None:
            dropped["クリップ"] += 1
        return None

    if clipped.is_empty:
        return None

    if clipped.geom_type in ("Polygon", "MultiPolygon"):
        return clipped if clipped.is_valid else make_valid(clipped)

    # GeometryCollection の場合はポリゴン部分だけを取り出す
    if clipped.geom_type == "GeometryCollection":
        polygons = [
            p
            for p in clipped.geoms
            if p.geom_type in ("Polygon", "MultiPolygon") and not p.is_empty
        ]
        if not polygons:
            return None
        result = unary_union(polygons)
        return result if result.is_valid else make_valid(result)

    # 線・点になった場合は除外
    return None


def parse_feature(
    feature: dict[str, Any], roi_union: Any, dropped: Counter[str] | None = None
) -> dict[str, Any] | None:
    """GeoJSON Feature を保存用レコードに変換する。

    GeoServer が返すジオメトリを ROI ポリゴンでクリップする。
    ROI 外の建物・クリップ後に空になった建物は None を返す。

    Args:
        feature (dict[str, Any]): GeoJSON Feature オブジェクト。
        roi_union (Any): ROI の統合ジオメトリ（EPSG:4326）。クリップに使用する。
        dropped (Counter[str] | None): 形状の変換・クリップに失敗した件数を理由ごとに
            足し込むカウンタ。None の場合は数えない。ROI 外などの除外は数えない。

    Returns:
        dict[str, Any] | None: 保存用レコード、または None。
    """
    geometry_dict = feature.get("geometry")
    if geometry_dict is None:
        return None

    try:
        geom = shape(geometry_dict)
    except Exception:  # noqa: BLE001 - 1件の失敗で取得全体を止めず、件数を数える
        if dropped is not None:
            dropped["変換"] += 1
        return None

    if not geom.is_valid:
        geom = make_valid(geom)
    if geom.is_empty:
        return None

    # ROI ポリゴンでクリップ（BBOX の矩形外にはみ出た建物を除外）
    geom = _clip_to_roi(geom, roi_union, dropped)
    if geom is None:
        return None

    props = feature.get("properties") or {}
    return {
        "ogc_fid": props.get("ogc_fid"),
        "source": props.get("source"),
        "gba_id": props.get("id"),
        "height": props.get("height"),
        "var": props.get("var"),
        "region": props.get("region"),
        "geometry": geom,
    }


def fetch_tile_records(
    tile_bbox_4326: tuple[float, float, float, float],
    tile_index: int,
    max_count: int,
    roi_union: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """1 タイル分の建物を 1 リクエストで取得する。

    このサーバーの GeoServer は startIndex パラメータを受け付けないため、
    ページングは行わず 1 回の大きな count で全件取得する。
    numberReturned < numberMatched の場合、取得漏れを警告する。
    取得後に roi_union でクリップし、ROI 外の建物は除外する。

    Args:
        tile_bbox_4326 (tuple[float, float, float, float]):
            タイルの BBOX (min_lon, min_lat, max_lon, max_lat) in EPSG:4326。
        tile_index (int): タイル番号（ログ表示用）。
        max_count (int): タイルあたりの最大取得件数。
        roi_union (Any): ROI の統合ジオメトリ（EPSG:4326）。

    Returns:
        tuple:
            - records (list[dict[str, Any]]): ROI クリップ済みの有効なレコードのリスト。
            - tile_summary (dict[str, Any]): タイル別の取得サマリー。
    """
    # タイルが ROI ポリゴンと交差しない場合はリクエストをスキップ（BBOX 隅のタイル対策）
    tile_geom = box(*tile_bbox_4326)
    if not tile_geom.intersects(roi_union):
        return [], {
            "tile_index": tile_index,
            "bbox_4326": list(tile_bbox_4326),
            "server_number_matched": 0,
            "number_returned": 0,
            "record_count": 0,
            "truncated": False,
            "skipped_roi_no_overlap": True,
        }

    tile_bbox_3857 = bbox_4326_to_3857(tile_bbox_4326)
    url = build_wfs_url(tile_bbox_3857, max_count)

    features, number_matched = fetch_wfs_page(url, REQUEST_TIMEOUT_SECONDS)

    if number_matched > 0 and len(features) < number_matched:
        logger.warning(
            "タイル %d: numberMatched=%d に対し numberReturned=%d。"
            "max_count を増やすか tile_size を小さくしてください。",
            tile_index,
            number_matched,
            len(features),
        )

    dropped: Counter[str] = Counter()
    records = [r for f in features if (r := parse_feature(f, roi_union, dropped)) is not None]
    if dropped:
        logger.warning(
            "タイル %d: 形状を処理できない建物を除外しました: 計 %d 件（%s）",
            tile_index,
            sum(dropped.values()),
            "・".join(f"{reason} {count} 件" for reason, count in dropped.items()),
        )

    tile_summary = {
        "tile_index": tile_index,
        "bbox_4326": list(tile_bbox_4326),
        "server_number_matched": number_matched,
        "number_returned": len(features),
        "record_count": len(records),
        "truncated": number_matched > 0 and len(features) < number_matched,
    }
    return records, tile_summary


def write_records_to_gpkg(
    records: list[dict[str, Any]],
    output_path: Path,
    layer_name: str,
    append_mode: bool,
) -> None:
    """建物レコードを GeoPackage に書き込む。

    メモリ効率を保つため、タイルごとに書き込む。
    最初のタイルは新規書き込みモード、以降は追記モードで保存する。

    Args:
        records (list[dict[str, Any]]): 保存対象レコード。
        output_path (Path): 出力 GPKG パス。
        layer_name (str): レイヤ名。
        append_mode (bool): 追記モードなら True、新規書き込みなら False。
    """
    if not records:
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tile_gdf = gpd.GeoDataFrame(records, geometry="geometry", crs=WGS84_CRS)
    mode = "a" if append_mode else "w"
    tile_gdf.to_file(output_path, layer=layer_name, driver="GPKG", mode=mode)


def compute_missing_area_stats(
    gpkg_path: Path,
    layer_name: str,
    west_lon: float,
    east_lon: float,
    roi_bounds: tuple[float, float, float, float],
) -> dict[str, Any]:
    """Microsoft 欠落域内の建物数・面積率を算出する。

    保存済み GeoPackage を読み込み、指定経度範囲に含まれる建物を
    UTM 投影で面積集計する。

    Args:
        gpkg_path (Path): 読み込む GeoPackage パス。
        layer_name (str): レイヤ名。
        west_lon (float): 欠落域の西端経度。
        east_lon (float): 欠落域の東端経度。
        roi_bounds (tuple[float, float, float, float]):
            ROI の BBOX (min_lon, min_lat, max_lon, max_lat)。

    Returns:
        dict[str, Any]: 建物数・面積・ドメイン面積・面積率。
    """
    _, min_lat, _, max_lat = roi_bounds
    missing_box = box(west_lon, min_lat, east_lon, max_lat)

    gdf = gpd.read_file(gpkg_path, layer=layer_name)

    # 欠落域に交差する建物を抽出
    gdf_in_missing = gdf[gdf.geometry.intersects(missing_box)].copy()

    # 面積計算のため UTM 投影に変換
    gdf_utm = gdf_in_missing.to_crs(HANOI_UTM_CRS)
    missing_box_utm = gpd.GeoSeries([missing_box], crs=WGS84_CRS).to_crs(HANOI_UTM_CRS).iloc[0]

    total_building_area_m2 = float(gdf_utm.geometry.area.sum())
    domain_area_m2 = float(missing_box_utm.area)
    area_ratio = total_building_area_m2 / domain_area_m2 if domain_area_m2 > 0 else 0.0

    return {
        "lon_range_description": "Microsoft データ欠落域（西側）",
        "lon_range": [west_lon, east_lon],
        "building_count": int(len(gdf_in_missing)),
        "building_area_m2": total_building_area_m2,
        "domain_area_m2": domain_area_m2,
        "building_area_ratio": area_ratio,
    }


def log_resume_hint(temp_output_path: Path, resume_tile_index: int, failed_stage: str) -> None:
    """失敗したときに、一時ファイルの所在と再開の仕方をログに出す。

    WFS からの取得は長時間かかるため、取得済みのタイルは一時 GeoPackage に残し、
    ``--start-tile-index`` で続きから再開できるようにする。既存の出力は置き換えて
    いないため、失敗しても残っている。

    Args:
        temp_output_path: 一時 GeoPackage のパス。
        resume_tile_index: 再開に使うタイル番号（1 始まり）。全タイルを取得済みなら
            タイル数＋1 を渡す（取得し直さずに集計と置き換えだけをやり直せる）。
        failed_stage: 失敗した工程の名前（例: ``タイルの取得``・``集計``・``置き換え``）。
    """
    if not temp_output_path.exists():
        logger.error(
            "%sに失敗しました。建物を書き込んだ一時ファイルがまだ無いため、"
            "--start-tile-index を付けずに最初から再実行してください。",
            failed_stage,
        )
        return
    logger.error(
        "%sに失敗しました。取得済みのタイルは一時ファイルに残しています: %s。"
        "続きから実行するには --start-tile-index %d を付けて再実行してください"
        "（--roi-path・--tile-size・--limit-tiles は今回とそろえ、既存の出力があれば"
        " --overwrite も付けてください）。",
        failed_stage,
        temp_output_path,
        resume_tile_index,
    )


def commit_staged_outputs(
    temp_output_path: Path,
    output_path: Path,
    temp_summary_path: Path,
    summary_path: Path,
) -> None:
    """書き出し済みの一時 GeoPackage・サマリー JSON で出力を置き換える。

    GeoPackage を先に置き換える。Windows で置き換えが失敗する主な原因は QGIS などが
    GeoPackage を開いていることで、先に置き換えておけば、そこで失敗しても GeoPackage と
    サマリーの両方が古いまま残る。GeoPackage 側で失敗したときは、取得し直さずに回収できるよう
    一時 GeoPackage を残し、一時サマリーは消す（サマリーの置き場は git の追跡対象のため）。
    サマリーの置き換えで失敗したときは、GeoPackage は置き換え済みで、一時サマリーは
    改名して回収できるよう残る。GeoPackage の本体は置き換えたが古い付随ファイルの削除で
    失敗したときは、組をそろえるためサマリーも置き換えてから例外を投げ直す。

    Args:
        temp_output_path: 書き出し済みの一時 GeoPackage のパス。
        output_path: 出力 GeoPackage のパス。
        temp_summary_path: 書き出し済みの一時サマリー JSON のパス。
        summary_path: サマリー JSON のパス。

    Raises:
        OSError: 置き換えに失敗した場合。
    """
    try:
        replace_geopackage(temp_output_path, output_path)
    except OSError:
        if temp_output_path.exists():
            # 本体の置き換えで失敗した（既存の組は古いまま残っている）
            temp_summary_path.unlink(missing_ok=True)
            raise
        # 本体は置き換え済みで、古い付随ファイルの削除だけが失敗した
        replace_file(temp_summary_path, summary_path)
        raise
    replace_file(temp_summary_path, summary_path)


def run(
    roi_path: Path,
    output_path: Path,
    summary_path: Path,
    layer_name: str,
    tile_size_deg: float,
    max_count: int,
    limit_tiles: int | None,
    overwrite: bool,
    start_tile_index: int,
) -> None:
    """取得処理全体を実行する。

    1. ROI を読み込んで検査し、BBOX を求める
    2. ROI をタイルに分割する
    3. タイルごとに WFS で建物を取得し、一時 GeoPackage に逐次書き込む
    4. Microsoft 欠落域のカバレッジ統計を算出する
    5. サマリー JSON を一時ファイルに保存する
    6. 一時 GeoPackage → 一時サマリーの順に、出力を置き換える

    既存の出力は最後に置き換えるまで触れないため、途中で失敗しても残る。

    start_tile_index が 1 より大きい場合は中断からの再開とみなし、
    中断した取得の一時 GeoPackage に追記する（それより前のタイルはスキップする）。
    取得の途中で失敗したときは、再開できるよう一時 GeoPackage を残す。再開でないのに
    一時 GeoPackage が残っているときは、取得済みのタイルを消さないよう例外にする。

    Args:
        roi_path (Path): ROI の Shapefile パス。
        output_path (Path): 出力 GeoPackage パス。
        summary_path (Path): サマリー JSON パス。
        layer_name (str): GeoPackage レイヤ名。
        tile_size_deg (float): タイルサイズ（度）。
        max_count (int): タイルあたりの最大取得件数。
        limit_tiles (int | None): テスト用のタイル数上限。
        overwrite (bool): 既存ファイルを上書きするか。
        start_tile_index (int): 取得を開始するタイル番号（1 始まり）。
    """
    # ROI が壊れているときは、WFS へアクセスする前に止める
    roi_gdf, roi_union = load_roi_geometry(roi_path)

    resuming = start_tile_index > 1
    # 新しい出力は出力先と同じディレクトリの一時ファイルに書き、すべて成功してから置き換える
    temp_output_path = staging_path(output_path)
    temp_summary_path = staging_path(summary_path)

    # 既存の出力は最後に置き換えるため、再開時も --overwrite が要る
    if output_path.exists() and not overwrite:
        raise FileExistsError(
            f"出力ファイルが既に存在します: {output_path}。"
            "上書きする場合は --overwrite を付けてください。"
        )
    if resuming:
        if not temp_output_path.exists():
            raise FileNotFoundError(
                f"再開対象の一時ファイルが見つかりません: {temp_output_path}。"
                "最初から取得する場合は --start-tile-index を外してください。"
            )
        logger.info(
            "タイル %d から再開します（一時ファイルに追記）: %s",
            start_tile_index,
            temp_output_path,
        )
    elif temp_output_path.exists():
        # 前回の中断で残った一時ファイルは、取得済みのタイルを持つ再開用のもの。
        # --start-tile-index の付け忘れで消さないよう、自動では削除せずに止める
        raise FileExistsError(
            f"前回の中断で残った再開用の一時ファイルがあります: {temp_output_path}。"
            "続きから取得する場合は --start-tile-index を付け、"
            "最初から取得し直す場合はこの一時ファイルと、同じ名前に -wal・-shm・-journal の"
            "付いた付随ファイル（あれば）を削除してから再実行してください。"
        )
    temp_summary_path.unlink(missing_ok=True)

    # total_bounds は (minx, miny, maxx, maxy) = (min_lon, min_lat, max_lon, max_lat)
    roi_bounds = tuple(roi_gdf.total_bounds.tolist())
    logger.info("ROI の BBox（min_lon, min_lat, max_lon, max_lat）: %s", roi_bounds)

    tiles = generate_tiles(roi_bounds, tile_size_deg)
    logger.info("タイル数: %d（タイルサイズ: %.2f°）", len(tiles), tile_size_deg)

    if limit_tiles is not None:
        tiles = tiles[:limit_tiles]
        logger.info("テスト用にタイルを %d 件に制限しました。", limit_tiles)

    fetch_start = datetime.now(tz=UTC)
    session_count = 0
    append_mode = resuming
    tile_summaries: list[dict[str, Any]] = []

    current_tile_index = start_tile_index
    try:
        for tile_index, tile_bbox in enumerate(tiles, start=1):
            if tile_index < start_tile_index:
                continue
            current_tile_index = tile_index

            logger.info(
                "タイル %d/%d 取得中: bbox=%s",
                tile_index,
                len(tiles),
                tile_bbox,
            )
            records, tile_summary = fetch_tile_records(tile_bbox, tile_index, max_count, roi_union)

            write_records_to_gpkg(records, temp_output_path, layer_name, append_mode)
            # 書き込みが済んだタイルは再開の対象から外す（ここ以降の中断で
            # 同じタイルを再び追記して建物が重複しないようにするため）
            current_tile_index = tile_index + 1
            if records:
                append_mode = True
            session_count += len(records)
            tile_summaries.append(tile_summary)

            logger.info(
                "  → タイル %d 完了: %d 件（今回セッション累計: %d 件）",
                tile_index,
                len(records),
                session_count,
            )
    except BaseException:
        log_resume_hint(temp_output_path, current_tile_index, "タイルの取得")
        raise

    fetch_end = datetime.now(tz=UTC)

    if not temp_output_path.exists():
        logger.warning("取得できた建物データがありません。既存の出力は変更せずに終了します。")
        return

    logger.info("今回セッションの取得完了: %d 件", session_count)

    try:
        # Microsoft 欠落域のカバレッジ確認
        logger.info(
            "Microsoft 欠落域 (%.2f–%.2f°E) のカバレッジを確認中…",
            MICROSOFT_MISSING_WEST,
            MICROSOFT_MISSING_EAST,
        )
        missing_stats = compute_missing_area_stats(
            gpkg_path=temp_output_path,
            layer_name=layer_name,
            west_lon=MICROSOFT_MISSING_WEST,
            east_lon=MICROSOFT_MISSING_EAST,
            roi_bounds=roi_bounds,
        )

        # 保存した建物全体の BBOX・件数を確認する（再開時も含めた累積の真値）
        gdf_check = gpd.read_file(temp_output_path, layer=layer_name)
        building_bounds = gdf_check.total_bounds.tolist()
        total_count = int(len(gdf_check))

        # パスは一時ファイルではなく、置き換え後の出力先を記録する
        summary = {
            "fetch_start_utc": fetch_start.isoformat(),
            "fetch_end_utc": fetch_end.isoformat(),
            "roi_path": to_project_relative_string(roi_path, project_root=PROJECT_ROOT),
            "output_path": to_project_relative_string(output_path, project_root=PROJECT_ROOT),
            "summary_path": to_project_relative_string(summary_path, project_root=PROJECT_ROOT),
            "roi_bbox": list(roi_bounds),
            "building_bbox": building_bounds,
            "total_building_count": total_count,
            "session_building_count": session_count,
            "start_tile_index": start_tile_index,
            "tile_size_deg": tile_size_deg,
            "tile_count": len(tiles),
            "limit_tiles_applied": limit_tiles,
            "wfs_endpoint": WFS_ENDPOINT,
            "wfs_layer": WFS_LAYER,
            "wfs_native_crs": WFS_NATIVE_CRS,
            "max_count_per_tile": max_count,
            "tile_summaries": tile_summaries,
            "microsoft_missing_area_coverage": missing_stats,
        }
        save_summary(summary, temp_summary_path)
    except BaseException:
        temp_summary_path.unlink(missing_ok=True)
        # 全タイルの取得は済んでいるため、最後のタイルの次から再開すれば集計だけやり直せる
        log_resume_hint(temp_output_path, len(tiles) + 1, "集計")
        raise

    try:
        commit_staged_outputs(
            temp_output_path=temp_output_path,
            output_path=output_path,
            temp_summary_path=temp_summary_path,
            summary_path=summary_path,
        )
    except OSError:
        if temp_output_path.exists():
            # GeoPackage の置き換えで失敗した。一時 GeoPackage を手で改名すると
            # サマリーと食い違うため、集計と置き換えをやり直す再開の仕方を案内する
            # （取得はし直さない）
            log_resume_hint(temp_output_path, len(tiles) + 1, "置き換え")
        elif temp_summary_path.exists():
            # GeoPackage は置き換え済みで、サマリーの置き換えだけが失敗した。
            # 取得し直す必要は無いため、再実行は案内しない
            logger.error(
                "サマリーの置き換えに失敗しました。GeoPackage は新しい内容に置き換え済みです: %s。"
                "新しいサマリーは一時ファイルに残っているため、%s に改名してください: %s",
                output_path,
                summary_path,
                temp_summary_path,
            )
        else:
            # GeoPackage とサマリーは置き換え済みで、古い付随ファイルの削除だけが失敗した
            logger.error(
                "GeoPackage とサマリーは新しい内容に置き換え済みですが、古い付随ファイル"
                "（-wal・-shm・-journal）の削除に失敗しました: %s。"
                "付随ファイルを開いているアプリケーションを閉じてから、付随ファイルを削除してください。",
                output_path,
            )
        raise

    logger.info("GeoPackage の出力先: %s", output_path)
    logger.info("サマリー JSON の出力先: %s", summary_path)
    logger.info("総建物数（累計）: %d 件", total_count)
    logger.info(
        "Microsoft 欠落域: 建物数=%d 件, 面積率=%.4f",
        missing_stats["building_count"],
        missing_stats["building_area_ratio"],
    )


def main(argv: list[str] | None = None) -> None:
    """エントリーポイント。

    Args:
        argv: コマンドライン引数のリスト。None のときはコマンドラインの引数を使う。
    """
    configure_logging()
    args = parse_arguments(argv)
    run(
        roi_path=args.roi_path,
        output_path=args.output_path,
        summary_path=args.summary_path,
        layer_name=args.layer_name,
        tile_size_deg=args.tile_size,
        max_count=args.max_count,
        limit_tiles=args.limit_tiles,
        overwrite=args.overwrite,
        start_tile_index=args.start_tile_index,
    )


if __name__ == "__main__":
    main()
