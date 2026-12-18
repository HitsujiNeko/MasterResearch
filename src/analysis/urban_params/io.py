"""入力レイヤ・ラスタの解決と読み込みを扱うモジュール。

複数スケールを1回の実行で出力する場合、同じ入力レイヤをスケール数だけ読み直すと
所要時間の支配項になる。これを避けるため、``layer_cache()`` のスコープ内では
読み込み結果を再利用する。

キャッシュの費用対効果（ハノイROI・実測）:

===========  ==========  ================  ==================
入力レイヤ   件数        保持コスト        1スケールあたりの節約
===========  ==========  ================  ==================
建物（GBA）  3,071,511   約 1.3 GB         約 21 秒
道路（OSM）  194,485     約 0.5 GB         約 4 秒
===========  ==========  ================  ==================

3スケール実行で合計約51秒（読み込み分のみ）を節約し、ピーク常駐メモリは約2.0GBに
なる。**解析範囲を広げる場合はこの比率が変わるため、特に道路（節約は建物の約1/5
に対しメモリは約1/3）については採否を見直す。**
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fiona
import geopandas as gpd
from pyproj import CRS, Transformer

from src.analysis.urban_params.config import PROJECT_ROOT, RASTER_KEYS
from src.common.geo_metadata import BBox, transform_bbox


@dataclass(frozen=True)
class LayerResource:
    """入力レイヤと解析用CRSへの変換情報を保持する。

    Attributes:
        path: GPKGファイルの絶対パス。
        layer_name: 実在を確認済みのレイヤ名。
        source_crs: レイヤ本来のCRS。
        analysis_crs: 解析用に統一するCRS（例: EPSG:5897）。
        to_analysis: ``source_crs`` から ``analysis_crs`` への変換器。
        from_analysis: ``analysis_crs`` から ``source_crs`` への変換器。
    """

    path: Path
    layer_name: str
    source_crs: CRS
    analysis_crs: CRS
    to_analysis: Transformer
    from_analysis: Transformer


@dataclass(frozen=True)
class RasterResource:
    """入力ラスタの所在を保持する。

    ``LayerResource`` と分けているのは、ラスタにはレイヤ名が無く、CRS変換も
    再投影（``rasterio.warp.reproject``）が担うため、ベクタ固有のフィールドが
    常に無意味になるためである。

    Attributes:
        path: ラスタファイルの絶対パス。
        band_index: 読み込むバンド番号（1始まり）。
        class_scheme: カテゴリラスタの分類体系を識別する名前
            （``src.common.lulc_classes.CLASS_SCHEMES`` のキー）。連続量ラスタ
            では使わないため既定値は空文字列。``params/lulc.py`` が、画素値から
            は判別できないデータセットの分類体系（GLC/Esri）を識別するために
            使う。
    """

    path: Path
    band_index: int
    class_scheme: str = ""


@dataclass
class LayerCache:
    """1回の実行で読み込んだ入力レイヤを保持するキャッシュ。

    保持するのは**読み込み結果そのもの**であり、呼び出し側へ同じオブジェクトを
    返す。したがって**返り値を破壊的に変更してはならない**（変更すると、以降の
    スケールが変更後のデータを受け取る）。現在の呼び出し側（``params/*.py``）は
    いずれも読み取りと新規オブジェクトの生成しか行わない。

    ``load_counts`` はファイルを読みに行った回数で、「複数スケール出力時に入力
    レイヤの読み込みが1回で済む」ことを実行時に確認するために持つ。**キャッシュへ
    載せない読み込み（検索BBoxがレイヤ全体を覆わない場合）も計上する。** 計上から
    漏らすと、スケールごとに読み直しているレイヤが集計表に1行も現れず、性能退行を
    検知する唯一の手段が沈黙するためである。

    Attributes:
        dataframes: ``read_layer_dataframe()`` の結果。
        feature_records: ``iter_feature_records()`` の結果（フィーチャのリスト）。
        load_counts: ``{パス名}::{レイヤ名}`` から読み込み回数への辞書。
        hits: キャッシュから返した回数。
    """

    dataframes: dict[tuple[Any, ...], gpd.GeoDataFrame] = field(default_factory=dict)
    feature_records: dict[tuple[Any, ...], list[Any]] = field(default_factory=dict)
    load_counts: dict[str, int] = field(default_factory=dict)
    hits: int = 0

    def record_load(self, resource: LayerResource) -> None:
        """ファイルを読みに行ったことを記録する。

        ラベルにはファイル名ではなくパス全体を使う。都市別ディレクトリに同名の
        ファイルを置く構成では、ファイル名だけだと別レイヤの読み込みが同じラベルへ
        集約され、実際は複数回読んでいるのに「1回」に見えてしまうためである。

        Args:
            resource: 読み込んだ対象レイヤ。
        """
        label = f"{resource.path}::{resource.layer_name}"
        self.load_counts[label] = self.load_counts.get(label, 0) + 1

    def clear(self) -> None:
        """保持しているデータを解放する。

        ``load_counts`` と ``hits`` は残す。スコープを抜けた後に読み込み回数を
        確認できるようにするためで、これらはデータ本体を伴わない集計値である。
        """
        self.dataframes.clear()
        self.feature_records.clear()


# 有効なキャッシュ。``layer_cache()`` のスコープ内でのみ ``None`` 以外になる。
# プロセス全体に残る暗黙のグローバル状態にしないため、スコープを抜けた時点で
# 必ず ``None`` へ戻し、保持データも解放する。単一スレッドでの利用を前提とする。
_active_cache: LayerCache | None = None


@contextmanager
def layer_cache() -> Iterator[LayerCache]:
    """入力レイヤの読み込み結果を再利用するスコープを開く。

    スコープ内では ``read_layer_dataframe()`` と ``iter_feature_records()`` が
    読み込み結果を再利用する。スコープを抜けると保持データを解放する。

    入れ子にした場合は**外側のキャッシュを共有**し、解放も外側に委ねる。内側で
    解放してしまうと、外側がまだ使う予定のデータを失うためである。

    Yields:
        有効化されたキャッシュ。読み込み回数の確認に使える。
    """
    global _active_cache

    if _active_cache is not None:
        yield _active_cache
        return

    cache = LayerCache()
    _active_cache = cache
    try:
        yield cache
    finally:
        _active_cache = None
        cache.clear()


def resolve_layer_name(gpkg_path: Path, preferred_layer: str) -> str:
    """指定レイヤが無い場合は、実在する最初の通常レイヤへフォールバックする。

    Args:
        gpkg_path: GPKGファイルの絶対パス。
        preferred_layer: 設定上で指定されたレイヤ名。

    Returns:
        ``preferred_layer`` が存在すればそのまま返し、存在しない場合は
        ``rtree_`` から始まる索引レイヤを除いた最初のレイヤ名を返す。

    Raises:
        FileNotFoundError: ``gpkg_path`` が存在しない場合。
        ValueError: 利用可能なレイヤが1つも無い場合。
    """
    if not gpkg_path.exists():
        raise FileNotFoundError(f"GPKGファイルが見つかりません: {gpkg_path}")

    layers = list(fiona.listlayers(gpkg_path))
    if preferred_layer in layers:
        return preferred_layer

    filtered_layers = [name for name in layers if not name.startswith("rtree_")]
    if not filtered_layers:
        raise ValueError(f"利用可能なレイヤがありません: {gpkg_path}")

    return filtered_layers[0]


def get_layer_resource(
    city_cfg: dict[str, Any],
    layer_key: str,
    analysis_crs: CRS,
) -> LayerResource:
    """都市設定から対象レイヤのファイルパスとレイヤ名を解決する。

    Args:
        city_cfg: ``CITY_CONFIG`` の対象都市エントリ（``layers`` を含む）。
        layer_key: ``city_cfg["layers"]`` のキー（例: "roi", "open_buildings"）。
        analysis_crs: 解析用CRS。変換器の構築に使用する。

    Returns:
        解決済みのファイルパス・レイヤ名・CRS変換器を保持する ``LayerResource``。

    Raises:
        ValueError: ``layer_key`` が ``city_cfg["layers"]`` に存在しない場合。
    """
    layer_cfg = city_cfg["layers"].get(layer_key)
    if layer_cfg is None:
        raise ValueError(f"都市設定にレイヤがありません: {layer_key}")

    gpkg_path = PROJECT_ROOT / layer_cfg["path"]
    layer_name = resolve_layer_name(gpkg_path, str(layer_cfg["layer"]))
    source_crs = CRS.from_epsg(int(layer_cfg["crs_epsg"]))
    to_analysis = Transformer.from_crs(source_crs, analysis_crs, always_xy=True)
    from_analysis = Transformer.from_crs(analysis_crs, source_crs, always_xy=True)
    return LayerResource(
        gpkg_path, layer_name, source_crs, analysis_crs, to_analysis, from_analysis
    )


def get_optional_raster_resource(
    city_cfg: dict[str, Any],
    raster_key: str | None,
) -> RasterResource | None:
    """シナリオで未指定のラスタはNoneとして扱う。

    ファイルが存在しない場合に ``None`` を返さず例外を送出するのは、出力列が
    黙って消えると欠損に気づかないまま分析に進む事故を招くためである。ベクタ側の
    ``resolve_layer_name()`` も同じ挙動であり、一貫させている。

    Args:
        city_cfg: ``CITY_CONFIG`` の対象都市エントリ（``rasters`` を含む）。
        raster_key: ``city_cfg["rasters"]`` のキー。シナリオで未使用の場合は ``None``。

    Returns:
        ``raster_key`` が ``None`` の場合は ``None``。
        それ以外は解決済みのパスとバンド番号を保持する ``RasterResource``。
        ``class_scheme`` は設定に無ければ空文字列になる（連続量ラスタでは
        未設定のままでよい）。

    Raises:
        ValueError: ``raster_key`` が ``city_cfg["rasters"]`` に存在しない場合、
            または設定に ``path`` / ``band`` が欠けている場合。
        FileNotFoundError: 設定されたラスタファイルが存在しない場合。
    """
    if raster_key is None:
        return None

    raster_cfg = city_cfg.get("rasters", {}).get(raster_key)
    if raster_cfg is None:
        raise ValueError(f"都市設定にラスタがありません: {raster_key}")

    for required_key in ("path", "band"):
        if required_key not in raster_cfg:
            raise ValueError(f"ラスタ設定に {required_key} がありません: {raster_key}")

    raster_path = PROJECT_ROOT / raster_cfg["path"]
    if not raster_path.exists():
        raise FileNotFoundError(f"ラスタファイルが見つかりません: {raster_path}")

    return RasterResource(
        raster_path, int(raster_cfg["band"]), str(raster_cfg.get("class_scheme", ""))
    )


def bbox_from_layer(resource: LayerResource, analysis_crs: CRS) -> BBox:
    """レイヤ全体のBBoxを解析用CRSで取得する。

    Args:
        resource: BBoxを取得する対象レイヤ。
        analysis_crs: 解析用CRS。``resource.source_crs`` と異なる場合は変換する。

    Returns:
        ``analysis_crs`` 上でのレイヤ全体のBBox。
    """
    with fiona.open(resource.path, layer=resource.layer_name) as src:
        minx, miny, maxx, maxy = src.bounds
    bbox = BBox(float(minx), float(miny), float(maxx), float(maxy))
    if resource.source_crs == analysis_crs:
        return bbox
    return transform_bbox(bbox, resource.to_analysis)


def _covers_layer_extent(src: fiona.Collection, query_bbox: BBox) -> bool:
    """検索BBoxがレイヤ全体の範囲を覆いきるかを判定する。

    覆いきる場合は空間フィルタを適用しても結果が変わらないため、
    フィルタを省略して読み込みを高速化できる。

    判定はレイヤが記録している範囲（``src.bounds``）に基づく。この値が実データ
    の範囲より狭い破損データではフィルタを省略しても該当しない地物が返るが、
    呼び出し側はいずれもグリッド範囲でクリップするため結果は変わらず、処理量
    だけが増える。なお ``bbox_from_layer()`` も同じ値を信頼しているものの、
    そちらは解析範囲を決める基準レイヤ1つに限られる点で適用範囲が異なる。

    Args:
        src: オープン済みのFionaコレクション。
        query_bbox: レイヤ本来のCRS上の検索範囲。

    Returns:
        検索BBoxがレイヤ全体を覆う場合は ``True``。範囲を取得できない
        （空レイヤ等）場合や有限値でない場合は、安全側に倒して ``False``
        を返す（＝従来どおり空間フィルタを適用する）。
    """
    try:
        minx, miny, maxx, maxy = src.bounds
    except Exception:  # noqa: BLE001 - 範囲を取得できなければ、空間フィルタを適用する側に倒す
        # 空レイヤなどで範囲を計算できない場合はフィルタ省略の判断ができない。
        return False

    if not all(math.isfinite(value) for value in (minx, miny, maxx, maxy)):
        return False

    return (
        query_bbox.minx <= minx
        and query_bbox.miny <= miny
        and query_bbox.maxx >= maxx
        and query_bbox.maxy >= maxy
    )


def _query_bbox_for(resource: LayerResource, bbox_analysis: BBox) -> BBox:
    """解析用CRS上の検索範囲を、レイヤ本来のCRSへ変換して返す。

    Args:
        resource: 対象レイヤ。
        bbox_analysis: 解析用CRS上の検索範囲。

    Returns:
        レイヤ本来のCRS上の検索範囲。CRSが同じ場合はそのまま返す。
    """
    if resource.source_crs == resource.analysis_crs:
        return bbox_analysis
    return transform_bbox(bbox_analysis, resource.from_analysis)


def _read_full_layer_features(src: fiona.Collection) -> list[dict[str, Any]]:
    """開いたレイヤから全フィーチャを読み込む（ジオメトリNoneは除外）。

    呼び出し元が検索BBoxでレイヤ全体を覆うと判定済みの場合に使う、空間フィルタを
    適用しない全件読み込みのみを担う純粋な読み込み関数である。ファイルを開く処理
    自体は呼び出し元（``iter_feature_records()``）が担い、判定用に開いたファイルを
    そのまま読み込みに使い回すことで、1回の実読み込みにつき ``fiona.open()`` が
    2回発生するのを避ける。

    Args:
        src: オープン済みのFionaコレクション。

    Returns:
        ジオメトリを持つフィーチャのリスト。
    """
    return [feature for feature in src if feature.get("geometry") is not None]


def _iter_feature_records_uncached(
    resource: LayerResource, bbox_analysis: BBox
) -> Iterable[dict[str, Any]]:
    """キャッシュを介さずに、指定BBox内のフィーチャを逐次返す。

    Args:
        resource: フィーチャを読み込む対象レイヤ。
        bbox_analysis: 解析用CRS上の検索範囲。

    Yields:
        ジオメトリを持つフィーチャ（``geometry`` が ``None`` のものは除外）。
    """
    query_bbox = _query_bbox_for(resource, bbox_analysis)

    with fiona.open(resource.path, layer=resource.layer_name) as src:
        if _covers_layer_extent(src, query_bbox):
            features: Iterable[dict[str, Any]] = src
        else:
            features = src.filter(bbox=query_bbox.to_tuple())

        for feature in features:
            if feature.get("geometry") is None:
                continue
            yield feature


def iter_feature_records(resource: LayerResource, bbox_analysis: BBox) -> Iterable[dict[str, Any]]:
    """指定BBox内のフィーチャを返す。

    検索BBoxがレイヤ全体の範囲を覆う場合は、空間フィルタを適用しても
    全フィーチャが該当するため、フィルタを省略して読み込む。空間索引の
    参照コストを避けるための最適化であり、レイヤの記録範囲が正しい限り
    返すフィーチャ集合は変わらない。

    ``layer_cache()`` のスコープ内では、**検索BBoxがレイヤ全体を覆う場合に限り**
    読み込み結果を再利用する。整合BBoxはスケールごとに異なるため、BBoxを
    キャッシュキーに含めるとスケールごとにミスして「読み込み1回」を達成できない。
    かといってBBoxを無視したキーにすると、レイヤの一部だけを求める呼び出しへ
    全件を返してしまう。そこで「空間フィルタが結果に影響しない」ことを確認できた
    ときだけキャッシュを参照・保存し、そうでなければ従来どおり逐次読み込む。

    現在の入力レイヤはいずれもROIへクリップ済みのため全スケールでこの条件を
    満たすが、**それはデータ側の性質に依存した成立であって設計上の保証ではない**。
    前提が崩れた場合は再読み込みが発生して**性能が落ちるだけで、結果は変わらない**。

    Args:
        resource: フィーチャを読み込む対象レイヤ。
        bbox_analysis: 解析用CRS上の検索範囲。レイヤのCRSが異なる場合は
            レイヤのCRSへ変換してから検索する。

    Returns:
        ジオメトリを持つフィーチャの反復子（``geometry`` が ``None`` のものは
        除外）。キャッシュへ載せる場合のみ全件を先に読み込むため、途中で反復を
        打ち切っても読み込み量は減らず、**ファイルを開けない場合の例外も反復開始
        時ではなく本関数の呼び出し時点で送出される**（キャッシュスコープ外では
        従来どおり反復開始時に送出される）。例外の種類とメッセージは変わらない。
    """
    cache = _active_cache
    if cache is None:
        return _iter_feature_records_uncached(resource, bbox_analysis)

    # キャッシュの参照可否は、キーではなく「検索BBoxがレイヤ全体を覆うか」で決める。
    # 覆わない検索へ全件を返さないための判定であり、保存側と参照側の双方に必要である。
    # 判定とキャッシュミス時の全件読み込みを同一の fiona.open() スコープ内で行い、
    # 1回の実読み込みにつきオープンが2回発生するのを避ける（判定用に開いたファイルを
    # 一度閉じてから読み込み用にもう一度開くと二重オープンになる）。
    query_bbox = _query_bbox_for(resource, bbox_analysis)
    with fiona.open(resource.path, layer=resource.layer_name) as src:
        if not _covers_layer_extent(src, query_bbox):
            # キャッシュへ載せない読み込みも回数へ計上する。計上を省くと、この経路を
            # 通るレイヤはスケールごとに読み直していても集計表に現れない。この経路は
            # 元々キャッシュされないため二重オープンの解消対象とせず、従来どおり
            # _iter_feature_records_uncached() へ委ねる（そちらが独自に再度開く）。
            cache.record_load(resource)
            return _iter_feature_records_uncached(resource, bbox_analysis)

        key = (resource.path, resource.layer_name)
        cached_records = cache.feature_records.get(key)
        if cached_records is not None:
            cache.hits += 1
            return iter(cached_records)

        records = _read_full_layer_features(src)

    cache.record_load(resource)
    cache.feature_records[key] = records
    return iter(records)


def list_layer_fields(resource: LayerResource) -> list[str]:
    """レイヤが持つ属性列名の一覧を返す。

    読み込む列を絞り込む前に、対象レイヤに実在する列を確認するために使う。
    シナリオによってレイヤのスキーマが異なる（オープンGISと測量GISで属性が
    揃っていない）ため、存在しない列を指定して読み込みが失敗するのを避ける。

    Args:
        resource: 対象レイヤ。

    Returns:
        属性列名のリスト。ジオメトリ列は含まない。
    """
    with fiona.open(resource.path, layer=resource.layer_name) as src:
        return list(src.schema["properties"])


def _read_layer_dataframe_uncached(
    resource: LayerResource,
    columns: list[str] | None,
) -> gpd.GeoDataFrame:
    """キャッシュを介さずにレイヤ全体を読み込み、解析用CRSへ投影する。

    Args:
        resource: 読み込む対象レイヤ。
        columns: 読み込む属性列の一覧。``None`` の場合は全列を読み込む。

    Returns:
        解析用CRSへ投影済みのGeoDataFrame。
    """
    read_kwargs: dict[str, Any] = {"layer": resource.layer_name}
    if columns is not None:
        read_kwargs["columns"] = columns

    gdf = gpd.read_file(resource.path, **read_kwargs)
    gdf = gdf.set_crs(resource.source_crs, allow_override=True)
    if resource.source_crs != resource.analysis_crs:
        gdf = gdf.to_crs(resource.analysis_crs)
    return gdf


def read_layer_dataframe(
    resource: LayerResource,
    columns: list[str] | None = None,
) -> gpd.GeoDataFrame:
    """レイヤ全体をGeoDataFrameとして一括読み込みし、解析用CRSへ投影する。

    フィーチャ数が多いレイヤでは、1件ずつの読み込み・投影がオーバーヘッドの
    支配項になる。一括読み込みと ``to_crs()`` による一括投影で、同じ結果を
    大幅に短い時間で得るための関数である。

    CRSは、ファイルに記載された値ではなく ``resource.source_crs``
    （都市設定の ``crs_epsg``）を優先して明示する。逐次読み込み経路
    （``iter_feature_records()`` + ``project_geometry_safe()``）と
    同じCRSの意味論を保つためである。

    空間フィルタは適用せず全件を読み込む。呼び出し側はラスタ化・セル添字
    判定の時点でグリッド範囲外を除外するため、ここで絞り込む必要はない。
    ただしcoarseグリッドは解析BBoxを最大1セル分だけ外側（+X側・-Y側）まで
    含むため、その帯に入る地物の扱いのみ、空間フィルタを適用する逐次経路
    （``iter_feature_records()``）と異なる。

    全件読み込みが妥当なのは、現行の入力レイヤがいずれもROIへクリップ済みで
    解析範囲を大きく超えないためである。ROIより広いレイヤへ差し替える場合は
    メモリ使用量がレイヤ全体に比例するため、``gpd.read_file()`` の ``bbox``
    引数で絞り込む形へ変更する（逐次経路と範囲の意味論も揃う）。

    ``layer_cache()`` のスコープ内では読み込み結果を再利用する。本関数はBBoxを
    受け取らないため結果がスケールに依存せず、キーは ``(パス, レイヤ名, 読み込む
    列, CRS)`` で足りる。**返り値は共有されるため破壊的に変更してはならない**
    （``LayerCache`` の説明を参照）。

    Args:
        resource: 読み込む対象レイヤ。
        columns: 読み込む属性列の一覧。``None`` の場合は全列を読み込む。
            ジオメトリ列は指定に関わらず常に読み込まれる。

    Returns:
        解析用CRSへ投影済みのGeoDataFrame。
    """
    cache = _active_cache
    if cache is None:
        return _read_layer_dataframe_uncached(resource, columns)

    # 読み込む列とCRSが違えば結果も違うため、いずれもキーに含める。
    # columns=None（全列）と columns=[]（属性なし）は別物なので区別する。
    key = (
        resource.path,
        resource.layer_name,
        None if columns is None else tuple(columns),
        resource.source_crs,
        resource.analysis_crs,
    )
    cached_frame = cache.dataframes.get(key)
    if cached_frame is not None:
        cache.hits += 1
        return cached_frame

    gdf = _read_layer_dataframe_uncached(resource, columns)
    cache.record_load(resource)
    cache.dataframes[key] = gdf
    return gdf


def match_raster_keys_in_filename(upper_name: str, keys: tuple[str, ...]) -> set[str]:
    """ファイル名（大文字化済み）に含まれる指標キーを判定する。

    単純な部分一致では ``"NDWI" in "..._MNDWI.TIF"`` が真となり、MNDWI の
    ファイルを NDWI と誤判定する。これを防ぐため、長いキーから順に照合し、
    一致した部分を区切り文字に置き換えてから短いキーを照合する。

    Args:
        upper_name: 大文字化したファイル名。
        keys: 照合する指標キーの一覧（大文字）。

    Returns:
        ファイル名に含まれると判定した指標キーの集合。
    """
    remaining = upper_name
    matched: set[str] = set()
    for key in sorted(keys, key=len, reverse=True):
        if key in remaining:
            matched.add(key)
            # 置換後の前後の文字が連結して別のキーを作らないよう、区切り文字で置き換える。
            remaining = remaining.replace(key, "/")
    return matched


def find_satellite_rasters(satellite_path: Path) -> dict[str, tuple[Path, int]]:
    """衛星指標ラスタとバンド番号を自動検出する。

    バンドの説明（description）が ``RASTER_KEYS`` のいずれかと一致すれば
    そのバンドを採用する。説明から特定できない指標は、ファイル名に指標名が
    含まれていればバンド1を採用する（判定は ``match_raster_keys_in_filename``）。

    Args:
        satellite_path: 衛星指標ラスタの単一ファイル、またはラスタを
            格納するディレクトリの絶対パス。存在しない場合は空辞書を返す。

    Returns:
        指標名（例: "NDVI"）から (ラスタパス, バンド番号) への辞書。

    Raises:
        ValueError: 同じ指標を含むファイルが複数検出された場合
            （単一の観測ファイルに絞り込む必要があることを示す）。
    """
    import rasterio

    detected: dict[str, tuple[Path, int]] = {}
    if not satellite_path.exists():
        return detected

    if satellite_path.is_file():
        tif_files = [satellite_path]
    else:
        tif_files = sorted(
            p
            for p in satellite_path.iterdir()
            if p.is_file() and p.suffix.lower() in {".tif", ".tiff"}
        )

    for tif_path in tif_files:
        upper_name = tif_path.name.upper()
        with rasterio.open(tif_path) as src:
            descriptions = src.descriptions
            for band_index, description in enumerate(descriptions, start=1):
                if description is None:
                    continue
                key = str(description).upper()
                if key in RASTER_KEYS and key in detected and detected[key][0] != tif_path:
                    raise ValueError(
                        f"{key} を含む衛星指標ファイルが複数あります。"
                        f" 単一の観測ファイルを指定してください: {detected[key][0]}, {tif_path}"
                    )
                if key in RASTER_KEYS and key not in detected:
                    detected[key] = (tif_path, band_index)

        filename_keys = match_raster_keys_in_filename(upper_name, RASTER_KEYS)
        for key in RASTER_KEYS:
            if key in detected:
                continue
            if key in filename_keys:
                detected[key] = (tif_path, 1)

    return detected
