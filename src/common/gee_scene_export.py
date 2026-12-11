"""GEE の観測シーンの画像の組み立てと Drive への書き出し。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import ee

from src.common.gee_landsat import (
    cloud_mask,
    get_matching_toa_image,
)
from src.landsat.landsat_sensor import DEFAULT_SENSOR, get_collection_id
from src.landsat.lst_smw import calculate_lst_smw

# 既定の出力の画素の大きさ（m）
EXPORT_SCALE_METERS = 30


# 本来の格子を取り出すバンド。LST は TOA の熱赤外（B10）と SR の反射バンドから求めるため、
# SR の格子で出力し、TOA の B10 が同じ格子にあることを出力前に確かめる
NATIVE_GRID_SR_BAND = "SR_B4"


NATIVE_GRID_TOA_BAND = "B10"


# 格子の一致判定で、アフィン変換の係数（m）の差として許す大きさ
NATIVE_GRID_TRANSFORM_TOLERANCE = 1e-6


NATIVE_GRID_DRIVE_FOLDER_SUFFIX = "_native_grid"


class GridMismatchError(ValueError):
    """SR と TOA の格子が一致しないことを表す例外。

    シーンごとの失敗として記録して処理を続けると、出力されなかったことに気付きにくい。
    そのため、シーン単位の例外処理では捕まえず、実行全体を止める。
    """


@dataclass(frozen=True)
class NativeGrid:
    """Landsat の本来の格子（座標系とアフィン変換の係数）。

    Attributes:
        crs: 座標系の識別子（例: `EPSG:32648`）。
        transform: `crsTransform` に渡すアフィン変換の係数 6 個
            （x 方向の画素の大きさ, 回転, 原点の x, 回転, y 方向の画素の大きさ, 原点の y）。
    """

    crs: str
    transform: tuple[float, ...]

    def to_record(self) -> dict[str, Any]:
        """JSON に記録する形の辞書を返す。

        Returns:
            dict[str, Any]: `crs` と `transform`（リスト）を持つ辞書。
        """
        return {"crs": self.crs, "transform": list(self.transform)}


def get_raw_landsat_collections(
    start_date: str,
    end_date: str,
    roi: ee.Geometry,
    sensor: str = DEFAULT_SENSOR,
) -> tuple[ee.ImageCollection, ee.ImageCollection]:
    """未マスクの Landsat TOA/SR コレクションを指定センサについて取得する。

    Args:
        start_date (str): 開始日。
        end_date (str): 終了日。
        roi (ee.Geometry): 対象 ROI。
        sensor (str): センサ名（"L8" / "L9"）。

    Returns:
        tuple[ee.ImageCollection, ee.ImageCollection]:
            TOA コレクションと未マスク SR コレクション。

    Raises:
        ValueError: 未定義のセンサ名の場合。
    """
    collection_toa = (
        ee.ImageCollection(get_collection_id(sensor, "toa"))
        .filterDate(start_date, end_date)
        .filterBounds(roi)
    )
    collection_sr_raw = (
        ee.ImageCollection(get_collection_id(sensor, "sr"))
        .filterDate(start_date, end_date)
        .filterBounds(roi)
    )
    return collection_toa, collection_sr_raw


def build_lst_image(
    raw_sr_image: ee.Image,
    collection_toa: ee.ImageCollection,
    roi: ee.Geometry,
    sensor: str = DEFAULT_SENSOR,
    use_ndvi: bool = True,
) -> ee.Image:
    """既存 LST ロジックと同一条件で LST 画像を作成する。

    Args:
        raw_sr_image (ee.Image): 未マスクの SR 画像。
        collection_toa (ee.ImageCollection): TOA コレクション（SR と同じセンサ）。
        roi (ee.Geometry): ROI。
        sensor (str): 画像の取得元センサ名（"L8" / "L9"）。SMW 係数の選択に用いる。
        use_ndvi (bool): 放射率を同じシーンの NDVI から求めるか。既定の True が
            分析に用いる LST の算出条件であり、False は ASTER GEDv3 の静的な放射率
            （EM0）を用いる（放射率の感度分析の対照用）。False の場合も、全バンドを
            雲マスク後の SR から求めた NDVI の有効画素に限る。

    Returns:
        ee.Image: LST バンド付き画像（放射率は `EM` バンド）。
    """
    lst_sr_image = cloud_mask(raw_sr_image)
    toa_image = get_matching_toa_image(lst_sr_image, collection_toa)
    lst_image = calculate_lst_smw(lst_sr_image, toa_image, roi, use_ndvi=use_ndvi, sensor=sensor)
    if use_ndvi:
        return lst_image
    # 雲マスクは SR にしか掛からず、NDVI 由来の放射率はそれを引き継ぐが、EM0 は ASTER から
    # 直接取るため引き継がない。TOA の B10 も未マスクのため、そのままでは雲の画素にも LST が
    # 入る。NDVI 版と同じ有効画素で比べられるよう、SR 由来の NDVI のマスクを掛ける
    return lst_image.updateMask(lst_image.select("NDVI").mask())


def parse_projection_info(projection_info: dict[str, Any]) -> NativeGrid:
    """GEE の `Projection.getInfo()` の結果から格子を取り出す。

    Args:
        projection_info: `projection().getInfo()` の辞書（`crs` と `transform` を持つ）。

    Returns:
        NativeGrid: 座標系とアフィン変換の係数。

    Raises:
        ValueError: `crs` が識別子の文字列で得られない場合（WKT だけで表された投影など）、
            または `transform` が数値 6 個でない場合。
    """
    crs = projection_info.get("crs")
    if not isinstance(crs, str) or not crs:
        raise ValueError(f"投影の座標系を識別子で取り出せません: {projection_info}")
    transform = projection_info.get("transform")
    if (
        not isinstance(transform, list | tuple)
        or len(transform) != 6
        or not all(isinstance(value, int | float) for value in transform)
    ):
        raise ValueError(f"投影のアフィン変換の係数が数値 6 個ではありません: {projection_info}")
    return NativeGrid(crs=crs, transform=tuple(float(value) for value in transform))


def fetch_band_grid(image: ee.Image, band_name: str) -> NativeGrid:
    """画像の指定バンドの格子を GEE から取得する。

    Args:
        image: 画像。
        band_name: 格子を取り出すバンド名。

    Returns:
        NativeGrid: そのバンドの座標系とアフィン変換の係数。
    """
    return parse_projection_info(image.select(band_name).projection().getInfo())


def validate_same_grid(sr_grid: NativeGrid, toa_grid: NativeGrid) -> None:
    """SR と TOA の格子が同じであることを確かめる。

    LST は TOA の熱赤外と SR の反射バンド（NDVI 由来の放射率）から求める。両者の格子が
    ずれていると、SR の格子で出力したときに熱赤外の側だけが再サンプリングされるため、
    出力の前に止める。

    Args:
        sr_grid: SR の反射バンドの格子。
        toa_grid: TOA の熱赤外バンドの格子。

    Raises:
        GridMismatchError: 座標系、またはアフィン変換の係数が一致しない場合。
    """
    same_transform = len(sr_grid.transform) == len(toa_grid.transform) and all(
        math.isclose(sr_value, toa_value, rel_tol=0.0, abs_tol=NATIVE_GRID_TRANSFORM_TOLERANCE)
        for sr_value, toa_value in zip(sr_grid.transform, toa_grid.transform, strict=True)
    )
    if sr_grid.crs != toa_grid.crs or not same_transform:
        raise GridMismatchError(
            "SR と TOA の格子が一致しないため、本来の格子で出力できません: "
            f"SR={sr_grid.to_record()}, TOA={toa_grid.to_record()}"
        )


def resolve_native_grid(raw_sr_image: ee.Image, collection_toa: ee.ImageCollection) -> NativeGrid:
    """シーンの本来の格子を取得し、SR と TOA で一致することを確かめる。

    Args:
        raw_sr_image: 未マスクの SR 画像。
        collection_toa: TOA コレクション（SR と同じセンサ）。

    Returns:
        NativeGrid: SR の反射バンドの格子。

    Raises:
        GridMismatchError: SR と TOA の格子が一致しない場合。
    """
    sr_grid = fetch_band_grid(raw_sr_image, NATIVE_GRID_SR_BAND)
    toa_image = get_matching_toa_image(raw_sr_image, collection_toa)
    toa_grid = fetch_band_grid(toa_image, NATIVE_GRID_TOA_BAND)
    validate_same_grid(sr_grid, toa_grid)
    return sr_grid


def build_native_grid_drive_folder(folder_name: str) -> str:
    """本来の格子で出力するときの Drive のフォルダ名を作る。

    既定の出力と同じファイル名になるため、フォルダ名で区別する。

    Args:
        folder_name: 既定の出力の Drive フォルダ名。

    Returns:
        str: 接尾辞 `_native_grid` を付けたフォルダ名。
    """
    return f"{folder_name}{NATIVE_GRID_DRIVE_FOLDER_SUFFIX}"


def build_export_grid_parameters(
    output_epsg: int, native_grid: NativeGrid | None
) -> dict[str, Any]:
    """`Export.image.toDrive` に渡す格子の引数を作る。

    Args:
        output_epsg: 既定の出力 EPSG。`native_grid` を指定した場合は使わない。
        native_grid: 本来の格子。None の場合は既定（`output_epsg`・30 m）にする。

    Returns:
        dict[str, Any]: 既定では `crs` と `scale`、本来の格子では `crs` と `crsTransform`
            （GEE は `scale` と `crsTransform` の同時指定を受け付けない）。
    """
    if native_grid is None:
        return {"crs": f"EPSG:{output_epsg}", "scale": EXPORT_SCALE_METERS}
    return {"crs": native_grid.crs, "crsTransform": list(native_grid.transform)}


def export_lst_to_drive(
    image: ee.Image,
    roi: ee.Geometry,
    output_epsg: int,
    folder_name: str,
    description: str,
    observation_datetime_utc: str,
    native_grid: NativeGrid | None = None,
) -> None:
    """LST 画像を ROI クリップ済み GeoTIFF として Drive に出力する。

    Args:
        image (ee.Image): LST 画像。
        roi (ee.Geometry): ROI。
        output_epsg (int): 出力 EPSG（`native_grid` を指定した場合は使わない）。
        folder_name (str): Drive フォルダ名。
        description (str): ファイル接頭辞。
        observation_datetime_utc (str): 観測日時。
        native_grid (NativeGrid | None): 本来の格子。指定した場合はこの格子で出力する。
    """
    export_image = (
        image.clip(roi).select("LST").set({"observation_datetime_utc": observation_datetime_utc})
    )

    task = ee.batch.Export.image.toDrive(
        image=export_image,
        description=description,
        folder=folder_name,
        fileNamePrefix=description,
        region=roi,
        maxPixels=1e13,
        fileFormat="GeoTIFF",
        **build_export_grid_parameters(output_epsg, native_grid),
    )
    task.start()


def export_indices_to_drive(
    image: ee.Image,
    roi: ee.Geometry,
    output_epsg: int,
    folder_name: str,
    description: str,
    observation_datetime_utc: str,
    band_names: list[str],
    native_grid: NativeGrid | None = None,
) -> None:
    """指標画像を ROI クリップ済み GeoTIFF として Drive に出力する。

    Args:
        image (ee.Image): 指標画像。
        roi (ee.Geometry): ROI。
        output_epsg (int): 出力 EPSG（`native_grid` を指定した場合は使わない）。
        folder_name (str): Drive フォルダ名。
        description (str): ファイル接頭辞。
        observation_datetime_utc (str): 観測日時。
        band_names (list[str]): 出力バンド名。
        native_grid (NativeGrid | None): 本来の格子。指定した場合はこの格子で出力する。
    """
    export_image = (
        image.clip(roi)
        .select(band_names)
        .set({"observation_datetime_utc": observation_datetime_utc})
    )

    task = ee.batch.Export.image.toDrive(
        image=export_image,
        description=description,
        folder=folder_name,
        fileNamePrefix=description,
        region=roi,
        maxPixels=1e13,
        fileFormat="GeoTIFF",
        **build_export_grid_parameters(output_epsg, native_grid),
    )
    task.start()
