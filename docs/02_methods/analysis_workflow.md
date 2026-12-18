# 分析ワークフロー仕様書

**最終更新**: 2026-12-18  
**関連ドキュメント**: [research_guide.md](../01_planning/research_guide.md), [urban_structure_parameters.md](../01_planning/urban_structure_parameters.md), [calc_urban_params_guide.md](calc_urban_params_guide.md), [available_gis_data.md](../01_planning/available_gis_data.md), [survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md), [spatial_cv_design_results.md](../03_results/spatial_cv_design_results.md), [CodingRule.md](CodingRule.md)  
**前提知識**: RQ1–RQ3の理解（research_guide.md § 3–5 参照）

---

## 概要

本ドキュメントは、「ベトナム・ハノイを対象とした地表面温度と都市構造の関係性評価」における  
**データ前処理 → 都市構造パラメータ算出 → モデル構築 → 評価・可視化** の全工程を定義する。

実装を始める前に各工程の入出力・手法選定の根拠を明確にし、  
再現性のある研究プロセスを確立することを目的とする。

### 現在の優先実行範囲（2026-11-11）

研究の分析シナリオは、RQ3 の主軸の2つと付録の1つで整理している（呼び名とコード上の識別子の対応は [CLAUDE.md](../../CLAUDE.md) 最小用語集を正本とする）。

1. 衛星データのみ（`satellite_only`）: 衛星指標のみ。主軸
2. 衛星＋オープンGISデータ（`limited`）: 衛星指標 + オープン GIS。主軸
3. 測量建物置き換え（`full`）: 衛星＋オープンGISデータの建物の変数を測量由来 GIS から算出したものに置き換える。付録（余裕があれば実施）

このうち、**主軸の2シナリオは、主採用の観測 `2022-09-06T03:23:58`・30m で完了している**（衛星＋オープンGISデータは採用構成のみ）。結果は [satellite_only_analysis_results_cellbased.md](../03_results/satellite_only_analysis_results_cellbased.md) 7章、[limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8章、全域と測量GIS範囲の比較は [survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 7章にある。採用観測の根拠は [observation_selection.md](observation_selection.md) 5章・8章を正本とする。  
RQ2 のグリッド解像度（30 / 90 / 300m）と分析対象範囲の比較も、同じ観測で主軸の2シナリオについて実施済みである（[rq2_scale_area_results.md](../03_results/rq2_scale_area_results.md)）。  
**付録の測量建物置き換えは未実施**である。

残る主な作業（優先順位と進捗は GitHub Issues / Project を正本とする）:

1. 比較用の観測 `2024-11-30T03:23:36` で分析する（在庫の指標に MNDWI が無いため、先に再エクスポートする）。
2. 余裕があれば、付録の測量建物置き換えを実行する（測量由来 GIS の Level 別の確認は完了。[survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md) 2.7節）。

現在の主要実装:

- `src/preprocessing/extract_geofabrik_roads_hanoi.py`
- `src/preprocessing/fetch_gba_buildings_hanoi.py`
- `src/analysis/urban_params/`
- `src/analysis/build_dataset.py`
- `src/analysis/analysis_rq3_satellite_only.py`
- `src/analysis/analysis_rq3_limited.py`

---

## フロー全体像

```text
[RawData]
  │
  ├─ LSTラスタ (GeoTIFF)  ────────────────────────────────────┐
  │   Landsat 8/9 / SMW法 / GEE算出                           │
  │   ※GEEでROI（行政区画）クリップ済み                       │
  │                                                           │
  ├─ GISベクタ (GPKG/WGS84)                                  │
  │   オープンGIS（OSM / GlobalBuildingAtlas等）または          │
  │   測量DGN → マージ済みGPKG（正本: EPSG:5897）            │
  │   ※データソースごとに空間範囲と完全性が異なる            │
  │                                                           │
  └─ 衛星指標 (GEE算出)                                      │
      NDVI / NDBI / NDWI                                    │
                                                             ▼
                                                       [Step 2]
                                                   空間範囲の整理
                                             ┌─────────────────────┐
                                             │ LST: ROI全体       │
                                             │ GIS: ROI全体または │
                                             │      中心部矩形範囲 │
                                             │ → シナリオ別に対象 │
                                             │   範囲を定義する   │
                                             └─────────────────────┘
                                                           │
                                                           ▼
                                                     [Step 3]
                                                 都市構造パラメータ算出
                                                 (ラスタ化・ゾーン統計)
                                                           │
                                                           ▼
                                                     [Step 4]
                                                   分析用データセット
                                                (LSTグリッド × 説明変数)
                                                           │
                                 ┌─────────────────────────┼─────────────────────────┐
                                 ▼                         ▼                         ▼
                               [RQ1]                   [RQ2]                     [RQ3]
                            支配的変数               集計単位・範囲              データ制約下
                           MLR + RF/GBDT              解像度・範囲比較           OSM vs 測量
                           + SHAP値                                               比較評価
```

---

## Step 1: データ前処理（GISデータ）

### 1.1 処理済み状況

GIS データ前処理は、**測量由来 GIS** と **オープン GIS** を分けて整理する。

#### 1.1.1 測量由来 GIS（survey GIS）

| 処理 | 入力 | 出力 | スクリプト | 状態 |
|------|------|------|-----------|------|
| DGN統合 | `整備データ/Vector_*/` | `整備データ/merge/merge_*.gpkg` | `src/preprocessing/merge_vector_fixed.py` | ✅ 完了 |
| 残ファイル追加 | `整備データ/Vector_DC/` | `整備データ/merge/merge_DC.gpkg` | `src/preprocessing/append_remaining_dgn.py` | ✅ 完了 |

**整備済みデータの現況**（詳細: [survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md)）

| 種類 | レイヤ内容 | 地物数 | 完全性 |
|------|-----------|--------|--------|
| CS（図郭・注記） | 図郭の枠（Level 5 が内枠）と欄外の注記 | 20,110 | 100% |
| DC（建物） | 建物の外形（Level 5 の面）と施設の敷地・記号 | 464,234 | 251-c は取り込み済み。全 80 図葉がそろうかは未確認 |
| DH（地形） | 標高点（等高線らしい線はない） | 104,317 | 100% |
| GT（道路） | 道路の縁の線と、路面・街区などの面 | 209,077 | 100% |
| RG（境界） | 区・坊の行政界 | 721 | 100%（受け取った 79 ファイル。218-c は受け取っていない） |
| TH（水系） | 水面・水域の縁・堤防など（不採用） | 55,269 | 100% |
| TV（植生・土地利用） | 区画の面と、種類を表す記号 | 127,791 | 98.75%（79/80。11-c は DGN v8 で取り込めない） |

### 1.2 欠落データ（既知の制約）

| ファイル | 原因 | 影響 |
|---------|------|------|
| F-48-68-(251-c)_2018_DC.dgn | 処理ハング | 処理時点では欠落したが、現在の `merge_DC.gpkg` には含まれることを確認済み（[survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md) 2.6節） |
| F-48-80-(11-c)_2018_TV.dgn | DGNv8形式（GDAL非対応） | TVデータの1区画欠落 |

#### 1.2.1 オープン GIS（衛星＋オープンGISデータのシナリオ）

衛星＋オープンGISデータのシナリオでは次のオープンデータを使う（比較・補助の候補を含む）。

| データ | 主用途 | 現状 | 備考 |
|------|------|------|------|
| OpenStreetMap / Geofabrik | 道路、補助的な建物 | 道路の主ソース・使用済み | 道路の主ソース。建物利用時は QA が必要 |
| Microsoft GlobalMLBuildingFootprints | 建物フットプリント | 保留 | Hanoi ROI 西側欠落（105.47°E境界）を確認済み。単独主ソースとして採用しない |
| GlobalBuildingAtlas | 建物フットプリント＋高さ（ML推定） | **採用確定・取得済み** | WFS（`lod1_global`）でHanoi ROI全域を取得済み。Microsoft欠落域でも実データを確認しカバレッジ欠落を解消。CC BY-NC 4.0（学術可）。衛星＋オープンGISデータのシナリオの建物主ソース |
| Google Open Buildings V3 | 建物フットプリント | 第2候補 | Vietnam明記。CC BY 4.0。建物高さなし（V3）。GBA代替として利用 |
| GHSL / WSF | 粗い built-up 補助指標 | 補助候補 | 精密な建物輪郭の代替ではない |

> 根拠は [available_gis_data.md](../01_planning/available_gis_data.md) に整理している。  
> Microsoft 建物データは、Hanoi ROI 西側で `105.46875E` 付近を境に欠落が確認された（現在の主ソースは GBA）。  
> `BUILD_COV = 0` かつ `BUILD_DEN = 0` を建物不存在として解釈する前に、建物データの有効カバレッジ内かを必ず確認する。  
> **`BUILD_COV = 0` はカバレッジが十分な領域でも建物の不存在を意味しない**。ラスタ化の解像度より小さい建物は被覆率に寄与しないためである。ただし `BUILD_DEN = 0` も同様に建物の不存在を意味しない（重心が隣セルにあり輪郭だけが張り出した大きい建物を取りこぼす）。したがって「`BUILD_COV > 0` **または** `BUILD_DEN > 0`」で建物の存在（十分条件）、「`BUILD_COV = 0` **かつ** `BUILD_DEN = 0`」で建物の不存在とみなす（実用上の近似。詳細は [gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) セクション 3.5）。  
> **上記の近似は、建物データがROI全域をカバーしていることを前提とする。** `fill_missing_building_heights`（`src/common/rq3_limited.py`）は `BUILD_COV = 0` かつ `BUILD_DEN = 0` のセルを「建物が無い」として高さ0mへ補完するが、建物データ固有のカバレッジ確認（データが届いていない領域かどうか）は行っていない。現在の主ソース（GBA）はROI全域取得済みでこの前提が成立しているため実害はないが（[available_gis_data.md](../01_planning/available_gis_data.md) 参照）、`VALID_GIS_MASK` / `MISSING_REASON`（`src/analysis/build_dataset.py`）は建物・道路の合成判定であり建物単独のカバレッジ保証にはならない。将来カバレッジが不完全な建物データソースへ切り替える場合は、建物専用のカバレッジ確認を補完条件に追加する必要がある。

---

## Step 2: データ空間範囲の整理

### 2.1 LSTデータ現況

- **算出手法**: SMW法（Ermida et al., 2020）
- **衛星**: Landsat 8（30m解像度）
- **算出ツール**: Google Earth Engine（`src/gee/gee_calc_LST.py`）
- **出力**: `data/satellite/lst/<city_id>/*.tif`（°C単位）
- **空間範囲**: **GEE算出時にROI（行政区画ポリゴン）でクリップ済み** → 追加のクリップ処理は不要
- **詳細**: [gee_calc_LST.md](gee_calc_LST.md)

### 2.2 空間範囲の構造（重要）

LST と GIS データでは空間範囲が異なる。この非対称性を理解したうえで、シナリオ別に分析範囲を決定する。

| データ | 空間範囲 | 備考 |
|--------|---------|------|
| **LST** | ROI（行政区画全体） | GEEで算出時にクリップ済み |
| **GISデータ（測量）** | ハノイ中心部の矩形範囲 | 測量図幅の格子範囲。ROIより狭い |
| **GISデータ（オープン）** | ROI全体または取得範囲全体 | OSM / GlobalBuildingAtlas など。データごとに有効範囲が異なる |
| **衛星指標**（NDVI等） | LSTと同一（ROI全体） | GEEで同時算出 |

#### 2.2.1 実測BBox（2026-11-20）

`src/analysis/analyze_spatial_extents.py` により、ROI（行政区画）とGIS（測量）データの空間範囲を確認した（出力: `data/output/spatial_extent_report.json`）。測量GISの範囲は 2026-11-20 に測り直した。座標系を EPSG:5897 として各地物を geopandas で EPSG:4326 に変換し、その全体の範囲をとった値である。

| 対象 | BBox（minLon, minLat, maxLon, maxLat） | 解釈 |
|------|----------------------------------------|------|
| ROI（Hà Nội） | [105.2881, 20.5645, 106.0201, 21.3852] | 行政区画としてのハノイ全域 |
| GIS（RG: merge_RG.gpkg を EPSG:5897 として WGS84 に換算） | [105.7831, 20.9886, 105.8665, 21.0928] | 測量図幅（中心部）の代表的範囲（分析の主要対象域） |
| GIS（CS: merge_CS.gpkg を EPSG:5897 として WGS84 に換算） | [105.7828, 20.9876, 105.8668, 21.0937] | 上と整合（中心部範囲）。図郭内枠より外側の地物も含むため、RG よりわずかに広い |
| 測量GIS有効域（`data/gis/survey/hanoi_survey_extent.gpkg`、EPSG:5897 を WGS84 に換算） | [105.7831, 20.9886, 105.8665, 21.0928] | CS の図郭内枠（80図葉）の和集合。約 99.9 km²。RG の範囲と一致する |

> **旧値について**: 2026-03-03 に記録した RG・CS の範囲（RG [105.7834, 20.9949, 105.8668, 21.0991]、CS [105.7831, 20.9939, 105.8671, 21.1000]）は、測量GISの座標系を EPSG:3405 とみなして換算した値である。同じ変換を再現すると小数4桁まで一致した。正しい座標系 EPSG:5897 が確定する前の測定であり、緯度が約 0.006 度（約 0.7 km）北にずれていた。なお `spatial_extent_report.json`（2026-12-11 生成）の値は EPSG:5897 によるが、投影座標の範囲の四隅を換算する方式のため、上表より小数4桁目でわずかに広い。

**注意（重要）**:

- 旧 `merge_DC_wgs84.gpkg` や `merge_GT_wgs84.gpkg` 等の一部レイヤでは、BBoxが不自然に広くなる（外れ値ジオメトリを含む可能性）。
- そのため、**DC/GT/TV等の「ファイル全体BBox」を分析範囲の定義に使わず**、RG/CSなど整合が取れているデータの範囲、またはROI内でのフィルタ後の範囲を用いる。
- 旧変換成果物での外れ値実例: `merge_DC_wgs84.gpkg`（elements）に **緯度9度台**の地物が混入（`feature_index: 59545`, bbox: (105.00177, 9.04560, 105.00179, 9.04561)）。

```text
行政区画ROI（全体）
┌────────────────────────────────┐
│  ～外縁部（農地・山岳）～        │
│                                │
│  ┌──────────────────────┐      │
│  │  測量図幅範囲（矩形）  │      │
│  │  = GISデータの有効域  │      │
│  │  = 分析の主要対象域   │      │
│  └──────────────────────┘      │
│                                │
└────────────────────────────────┘
```

### 2.3 分析時の空間範囲マスク方針

**分析用データセット（Step 4）構築時に、シナリオごとに空間マスク方針を切り替える。**

具体的には：

- 衛星データのみ（`satellite_only`）: ROI 全体を対象にする
- 衛星＋オープンGISデータ（`limited`）: オープン GIS の有効カバレッジと ROI の共通部分を対象にする。建物データが ROI 全域を覆わない場合は、カバレッジマスクまたは対象範囲制限を明示する
- 測量建物置き換え（`full`。付録）: 測量 GIS 有効域（CS の図郭内枠80図葉の和集合）を対象にする。正準グリッドは他シナリオと共通で、`mask_survey` テーブルの `IN_ANALYSIS_AREA_SURVEY = 1` で絞る（定義方式は [calc_urban_params_processing_design.md](calc_urban_params/calc_urban_params_processing_design.md) 7.5.6節）
- 測量 GIS では、DC/GT/TV 等の外れ値ジオメトリが全体BBoxを歪める可能性があるため、「分析対象域内に限定して集計」する

**ピクセル値の区別**（GEE算出時に既に設定済み）:

| 値 | 意味 |
|----|------|
| NaN | 雲マスク（GEEのcloud_mask関数による） |
| 実数値 | 有効LST（°C）|

NoData（-9999等）は設定されていない。分析時にNaNを欠損として扱う。

---

## Step 3: 都市構造パラメータ算出

### 3.1 パラメータ一覧

都市構造パラメータは**衛星由来**と**GIS由来**に分かれる。個別のパラメータの一覧は次の2つを正本とし、**本節では再掲しない**（衛星由来／GIS由来の区分も新ドキュメントの節構成に対応する）。

| 内容 | 正本 |
|---|---|
| どの説明変数を採用するか（採否ステータス・概念定義・単位・根拠文献・対応RQ） | [urban_structure_parameters.md](../01_planning/urban_structure_parameters.md) |
| 採用済みパラメータの出力仕様（列名・算出方法・実装状況） | [calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6章 |

データソースの候補比較・空間解像度・ライセンスは [available_gis_data.md](../01_planning/available_gis_data.md) を参照する。

> どのデータソースを採用するかはシナリオに依存する。  
> 衛星＋オープンGISデータのシナリオではオープン GIS のみを扱う。付録の測量建物置き換えでは、建物の変数だけを測量 GIS から算出し、それ以外はオープン GIS を使う方針とする（算出手順は未確定。5.3.1節）。  
> 測量GISの DH / TV は付録の測量建物置き換えでも使わない（意味と利用方法は整理途中で、採否は今後の課題）。水系レイヤ（TH）は、オープンな水域データとの比較を踏まえて不採用と判定した（[survey_gis_th_inventory.md](../03_results/survey_gis_th_inventory.md) 5章）。

### 3.2 グリッド設計

LSTの空間解像度（30m）を基準としつつ、**30m / 90m / 300m の3スケール**でグリッドを作成し、都市構造パラメータをスケールごとに集計する。

| 項目 | 設定 |
|------|------|
| **グリッド解像度** | 30m / 90m / 300m の3スケール（既定）。スケール間の比較が RQ2 の評価軸となる |
| **CRS** | 入力/出力はWGS84（EPSG:4326）。ただし面積・長さ計算は投影座標系（m単位）で実施し、正準グリッドは EPSG:5897 で作る（`urban_params` の設定 `analysis_epsg`）。**例外**: 主採用の観測の LST・分光指数の GeoTIFF は、GEE での再サンプリングによる画素の複製を避けるため Landsat の本来の格子（EPSG:32648・30 m）で出力し、`urban_params` が他のラスタと同じ `Resampling.average` で正準グリッドへ集計する（[gee_calc_LST.md](gee_calc_LST.md) 8.4） |
| **集計方法** | 各グリッドセル内の面積・長さ・個数を空間集計。被覆率は補助グリッド（既定10m）を経由する |
| **出力形式** | パラメータセットごと・スケールごとの GeoPackage（`cell_id` キーの属性テーブル）。列構成は [calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6章 |

> **スケールは列名のサフィックスではなくディレクトリ階層で表現する**（旧実装の `NDVI_30` のような `_<scale>` サフィックスは廃止した）。  
> 3スケールの比較は RQ2 の第1軸（空間集計単位）であり、Step 3.3 の近傍リング設計（今後の課題）とは別のものである（5.2節）。

### 3.3 近傍変数の設計（今後の課題）

Osborne & Alvares 2019（[S5](../04_archive/02_structured_summaries/S5_Osborne_2019.md)）の近傍リング設計を参考に、  
各パラメータを当該セルの周囲のリング範囲でも算出する設計案である。

> **本節は今後の課題として残す未実装の設計案であり、本研究の RQ2 では扱わない**（RQ2 の比較軸はグリッド解像度と
> 分析対象範囲。5.2節・[research_positioning.md](../01_planning/research_positioning.md) §4.2 第三）。以下の `_0` / `_30_60` 等のリング型
> サフィックスは現行の出力仕様ではない。実装済みの出力はスケール別ディレクトリに分けた
> パラメータテーブル（列名にスケールを含まない）であり、正本は
> [calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6章である。
> 5.2節の「今後の課題」に現れるリング型の列名も同様に設計案として読むこと。

| スケール名 | 範囲 | 変数名サフィックス | 例（建物被覆率） |
|----------|------|-----------------|---------------|
| 即時効果 | 当該ピクセル（30m） | `_0` | `BUILD_COV_0` |
| 近傍効果1 | 30–60m リング | `_30_60` | `BUILD_COV_30_60` |
| 近傍効果2 | 60–90m リング | `_60_90` | `BUILD_COV_60_90` |
| 近傍効果3 | 90–120m リング | `_90_120` | `BUILD_COV_90_120` |

> **根拠**: S5では30m解像度において、建物・硬質面で周辺リングの構成が当該ピクセルより重要であることが示されており（最上位は当該ピクセルの自然被覆）、  
> 近傍変数は空間スケールの影響を評価する有力な設計である。本研究では RQ2 の比較軸を絞ったため、今後の課題とした。

**実装方針**:

- `scipy.ndimage` または `astropy.convolution` を使用したリング形状カーネルによる畳み込み
- または `rasterio` + `shapely` による距離リング内の空間集計

### 3.4 パラメータ算出スクリプト設計

| スクリプト | 処理内容 | 入力 | 出力 |
|----------|---------|------|------|
| `src/gee/gee_calc_satellite_indices.py` | 衛星由来指標（NDVI/NDBI/NDWI/MNDWI）の算出 | Landsat 8 / 9 バンド（GEE） | `data/satellite/indices/*.tif` |
| `src/analysis/urban_params/canonical_grid.py` | 全シナリオ共通の正準グリッド生成（`cell_id` 採番） | 解析範囲レイヤ（ROI） | `data/output/grid/grid_<city_id>.gpkg`（`grid_30m` / `grid_90m` / `grid_300m`） |
| `src/analysis/urban_params/`（`python -m`） | GIS由来・衛星由来・LST由来パラメータのグリッド集計。**パラメータセット単位**に出力する | オープン GIS または `整備データ/merge/merge_*.gpkg` + 衛星指標ラスタ + LSTラスタ + 正準グリッド | `data/output/params/<city_id>/<scale>m/<テーブル名>.gpkg`（`cell_id` キーの属性テーブル） |
| `src/analysis/build_dataset.py` | 指定テーブル群（LST の `lst_*` を含む）の `cell_id` 結合と品質管理列の導出 | パラメータテーブル + 正準グリッド | `data/output/datasets/dataset_<name>_<city_id>_<scale>m.gpkg` |
| `src/analysis/calc_neighborhood_vars.py` | 近傍変数（30/60/90/120m）の算出。**未実装・今後の課題**（3.3 の設計案に対応） | パラメータテーブルまたは結合済みデータセット（`cell_id` キー） | 未定（`cell_id` キーのテーブルとする） |

---

## Step 4: 分析用データセット構築

### 4.1 データセット構造

分析用データセットは、LST と Step 3 で算出した都市構造パラメータをセル単位で結合したものである。**都市構造パラメータ側の列構成は [calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6章を正本とする**。

以下は結合後のデータセットが取り得る列の一覧である。LST は `urban_params` が出力する `lst_*` テーブル（観測ファイル単位）として算出し、`build_dataset.py` が他のテーブルと同様に `--tables` で結合する（3.4）。LST専用の結合スクリプトは持たない。

| 列名 | 型 | 内容 | 出どころ |
|------|-----|------|------|
| `cell_id` | int | 正準グリッドのセルID（`row * 1000000 + col`）。**同一スケール内でのみ一意** | 正準グリッド |
| `lon` | float | グリッドセル中心経度（WGS84） | 正準グリッド |
| `lat` | float | グリッドセル中心緯度（WGS84） | 正準グリッド |
| `LST` / `LST_VALID_RATIO` | float | 地表面温度（°C）/ セル内のLST有効画素率（0-1） | `lst_*` テーブル |
| `NDVI` / `NDBI` / `NDWI` | float | 衛星由来指標 | `idx_*` テーブル |
| `BUILD_COV` / `BUILD_DEN` / `BUILD_H_MEAN` / `BUILD_H_MAX` | float | 建物パラメータ | `build_gba` または `build_dc` テーブル |
| `ROAD_DEN` | float | 道路密度 | `road_osm` または `road_gt` テーブル |
| `ELEV_MEAN` / `ELEV_VALID_RATIO` | float | 標高パラメータ | `elev_fabdem` テーブル |
| `IN_ANALYSIS_AREA` | int | 解析範囲レイヤ内のセルか | `mask_roi` テーブル |
| `VALID_GIS_MASK` | int | 少なくとも1つのGIS指標が有効なセルか | 結合時に導出（**条件付き**） |
| `VALID_SATELLITE_MASK` | int | 少なくとも1つの衛星指標が有効なセルか | 結合時に導出（**条件付き**） |
| `MISSING_REASON` | str | GIS指標の主要欠損理由（`none` / `no_gis_feature` / `missing_gis_data`） | 結合時に導出（**条件付き**） |

**列名にスケールのサフィックスは付かない。** スケールはディレクトリ階層とファイル名で表現する。

**出力される列は結合したテーブルによって変わる。** 品質管理列は**判定材料となる列がある場合のみ付与される**（全セル0の列を出すと「確認したうえで無効と判定した」と読めてしまうため）。建物・道路を結合しなければ `VALID_GIS_MASK` / `MISSING_REASON` は付かず、衛星指標を結合しなければ `VALID_SATELLITE_MASK` は付かない。旧 wide CSV は常に全列を持っていたため、**列の存在を前提にしたコードは修正が必要である**。詳細は [calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6.3節を正本とする。

**`MISSING_REASON` は NULL（値が得られていない = `missing_gis_data`）と0（地物が無い = `no_gis_feature`）を区別する。** 結合したテーブルの世代違いが「地物が無い地域」として分析へ流れ込むことを防ぐためである。判定基準は [calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6.3節を正本とする。

**`DATA_SOURCE` / `SCENARIO` は廃止した。** テーブル名（`build_gba` 等）と結合対象の選択が同じ情報を持つためである。

**出力ファイル**

| 段階 | ファイル | 状況 |
|---|---|---|
| 正準グリッド | `data/output/grid/grid_<city_id>.gpkg`（`grid_30m` / `grid_90m` / `grid_300m`） | 実装済み |
| Step 3 の出力（算出） | `data/output/params/<city_id>/<scale>m/<テーブル名>.gpkg`（**パラメータセットごと・スケールごとに分かれる**） | 実装済み |
| Step 3 の出力（結合） | `data/output/datasets/dataset_<name>_<city_id>_<scale>m.gpkg`（`--tables` に `lst_*` を含めれば `LST` 列も持つ） | 実装済み |

> **旧出力**: `data/output/urban_params/urban_params_<scenario>_<city_id>_<scale>m.csv`（wide CSV）は残置しているが、再生成の手段は持たない。再設計前後で算出値が変わっていないことは照合済みである（[calc_urban_params_cli_verification.md](calc_urban_params/calc_urban_params_cli_verification.md) 11.2節）。

### 4.1.1 衛星データのみのシナリオの現行出力（2026-04-21）

衛星データのみのシナリオは暫定段階を超え、複数観測日で結果を保持している。  
現時点では、GIS 由来列を含む統合版 `analysis_dataset.csv` ではなく、衛星指標のみを対象としたデータセット群を先に構築している。

| 出力 | 内容 |
|------|------|
| `data/output/satellite_only/<obs_key>/satellite_only_<date>_<obs_key>_dataset.csv` | 各観測日のピクセル単位データセット |
| `data/output/satellite_only/<obs_key>/satellite_only_<date>_<obs_key>_summary.json` | 行数、採用観測、品質フィルタ条件の記録 |
| `data/output/satellite_only/multidate/satellite_only_multidate_summary.csv` | 3観測日の要約比較 |

列構成は `lon`, `lat`, `LST`, `NDVI`, `NDBI`, `NDWI` を基本とし、  
GIS 列は衛星＋オープンGISデータ・測量建物置き換えの実装時に追加する。

> 本節は**4.1 とは別のパイプライン**の出力である。観測日ごとのピクセル単位データセット（30m 固定）であり、
> 4.1 のマルチスケール出力（`cell_id` キーのテーブル）とは生成経路が異なる。
>
> **2026-08-14時点の補足**: 本節が参照する生成経路（`build_satellite_only_dataset.py`）は cell_id 化に伴い削除済みであり、上表の出力を再現する手段はツリー内に存在しない。新経路（`urban_params` の `lst_*` テーブル + `build_dataset.py`）との仕様上の差異は [calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6.7節を参照。本節自体は2026-04-21時点の記録として据え置く。

### 4.2 品質管理

| チェック項目 | 方法 | 閾値 |
|------------|------|------|
| 雲マスク | LSTのNaN除去 | NaN を欠損として扱う |
| LST異常値 | 外れ値除去 | 現行のセル単位の経路では値の範囲による除外は行わない（15–65°C・指標 ±1.1 の範囲外の除外は削除済みの旧経路のみ。[calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6.7節）。異常値は観測の選定時に画素単位で確認する（[observation_selection.md](observation_selection.md)） |
| 説明変数の欠損 | 欠損率確認 | 欠損 > 20%の変数は除外検討 |
| 多重共線性 | VIF計算 | VIF > 10の変数は除外検討（出典: S12 Dormann et al. 2013 の表1、S13 Zuur et al. 2010。S13 はより厳しい閾値 3 も挙げる） |

**多重共線性の扱い**: VIF の閾値は機械的な除外基準ではなく、「除外を検討する」合図として使う。S13 は、外す変数を VIF の大きさよりも知識で選ぶほうがよいかもしれないとし、残した変数を論じる際は除外した変数が真の要因である可能性に触れるよう勧めている。S12 は、閾値による事前除外を、除外した変数を最終的な解釈で考慮することを条件に妥当な扱いの一つとし、ランダムフォレストなどの樹木モデルが回帰より共線性に寛容というわけではないと結論している。衛星＋オープンGISデータのシナリオで実際に採用した構成（分光指数ブロックの扱い）と、その判断の根拠・先行研究との位置づけは [limited_analysis_multicollinearity.md](../03_results/limited_analysis/limited_analysis_multicollinearity.md) 6.5節（採用構成は 6.5.6節、先行研究は 6.5.7節）を、シナリオ間で分光指数の扱いが異なる点は [research_guide.md](../01_planning/research_guide.md) §7 を正本とする。本節の閾値は、これらの判断を変えない。

---

## Step 5: モデル構築・分析

### 5.1 RQ1: 支配的説明変数の特定

**目的**: どの都市構造パラメータがLSTに対して最も支配的か定量評価する。

#### 手法1: 重回帰分析（MLR）

| 項目 | 内容 |
|------|------|
| 目的変数 | LST（°C） |
| 説明変数 | 全都市構造パラメータ（标準化済み） |
| 評価指標 | 標準化回帰係数・寄与率（%）, R², VIF |
| 実装ライブラリ | `sklearn.linear_model.LinearRegression` or `statsmodels.OLS` |

> **参考**: S6[Garzón 2021]でMLR寄与率: NDWI 51.46%, NDBI 21.38%, PUC 14.32%, NDVI 12.84%（R²=0.82。PCA成分を用いた回帰の適合度で、NDBI・NDWIのVIFは45超）

#### 手法2: Random Forest（RF）

| 項目 | 内容 |
|------|------|
| 目的変数 | LST（°C） |
| 説明変数 | 全都市構造パラメータ |
| 評価指標 | Feature Importance, R², RMSE |
| ハイパーパラメータ探索 | `GridSearchCV` or `RandomizedSearchCV` |
| 実装ライブラリ | `sklearn.ensemble.RandomForestRegressor` |
| 乱数シード | `random_state=42`（固定） |

> **参考**: S4[Sun et al. 2019]でRF変数重要度: NDVI（都市生態インフラ）・建物密度が支配的（RF R²>0.9は全データでの適合度。ランダムな10分割CVの最良値は0.66で、空間的な分離はしていない）

#### 手法3: SHAP値分析

| 項目 | 内容 |
|------|------|
| 対象モデル | RF（またはGBDT） |
| 算出内容 | SHAP summary plot, SHAP dependence plot |
| 評価ポイント | 各変数の正/負の寄与方向と大きさ |
| 実装ライブラリ | `shap` |

**相関した説明変数の解釈上の注意**: 説明変数どうしが強く相関していると、RF の変数重要度は個別の変数ごとに読めない。S17 Strobl et al. 2008 は、RF の通常の Permutation 重要度が相関した説明変数を過大評価することを、S16 Toloşi & Lengauer 2011 は、相関した特徴量のグループが大きいほど各特徴量の重要度が薄まることを示している。いずれも SHAP 値そのものは扱っていないが、本研究でも、強く相関した2変数を同時に入れた構成で RF の重要度が分け合われることを確かめている（SHAP への影響は個別に確かめていない）。このため、VIF（4.2節）で相関の強い変数群は、個別の順位ではなくグループの合計でまとめて解釈し、「RF は共線性の影響を受けない」だけを根拠にしない（S12）。線形モデルの標準化係数も、共線性のもとでは見かけの値になりうる。実際の確認と採用構成は [limited_analysis_multicollinearity.md](../03_results/limited_analysis/limited_analysis_multicollinearity.md) 6.5節（重要度の分け合いは 6.5.2節、係数は 6.5.3節、先行研究は 6.5.7節）を参照する。

**RQ1の考察観点**:

- MLR標準化係数とRF/SHAP重要度の一致・不一致
- 非線形効果の存在有無（MLRとRFの性能差で推定）
- 相関の強い変数群の寄与は、個別でなくグループの合計で読む（上記の注意）

### 5.2 RQ2: 集計単位・分析対象範囲の影響評価

**目的**: 都市構造パラメータとLSTの関係性（説明力と変数の寄与順位）が、空間集計単位（グリッド解像度）と分析対象範囲によってどう変化するか評価する。

**分析設計**（2軸）:

| 軸 | 比較する水準 | 備考 |
|----|------------|------|
| 空間集計単位 | 30m / 90m / 300m のグリッド解像度（3.2節） | 説明変数・LST ともセル単位で集計する（LST はセル平均） |
| 分析対象範囲 | 全域（ROI の解析対象域）／都心部（測量GIS範囲） | 指定方法は実装スケジュール表下の注記「分析対象範囲の指定」。全域も ROI そのものではなく、`IN_ANALYSIS_AREA == 1` とシナリオごとの有効域品質列で絞った範囲である。都心部は付録の測量建物置き換えが成立する範囲とも一致する（5.3節） |

**評価指標**: 各条件の RMSE・R²（Spatial CV）と、変数の寄与順位（SHAP）の変化。範囲間の比較では RMSE を主、R² を従とする（[survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 5.1節）。解像度をまたぐ比較では、セル内の平均で LST の分散が変わるため、Spatial CV の RF の RMSE をフィルタ後の母数の LST 標準偏差で割った値と SHAP の順位を主とする（[rq2_scale_area_results.md](../03_results/rq2_scale_area_results.md) 2章）。

**実施状況**: 主採用の観測で主軸の2シナリオ（衛星＋オープンGISデータは採用構成）を 30 / 90 / 300m × 全域・都心部で実施済み（2026-11-11）。区画長 13,500m の併記（全域のみ。都心部はブロック判定を満たさないため対象外）・標本数の感度・都心部でシードを変えた順位の安定性もあわせて測った。結果は [rq2_scale_area_results.md](../03_results/rq2_scale_area_results.md) を正本とする。付録の測量建物置き換えの都心部での評価は未実施である。

**2軸を掛け合わせる際の留意点**:

- **対象シナリオ**: 分析対象範囲の軸で比べるのは主軸の2シナリオ（衛星データのみ・衛星＋オープンGISデータ）である。説明変数は各シナリオの変数セットをそのまま用いる。付録の測量建物置き換えは全域では成立しないため、都心部でのみ評価する
- **都心部 × 90m・300m**: 境界にかかる部分被覆セルの面積超過が 90m で約1.8%、300m で約8% に広がり、30m と同じ扱い（境界セルをそのまま使う）でよいかの再検討が要る（[survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 3.2節）。あわせてセル数が大きく減り（300m で約1,200 セル。[calc_urban_params_cli_verification.md](calc_urban_params/calc_urban_params_cli_verification.md) 11.8節）、Spatial CV のブロック数は 30m の時点ですでに 24 個にとどまる（[survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 3.5節）。このため都心部の 90m・300m は、ブロック判定を満たすかを確認してから評価する。主軸の2シナリオでは、境界セルをそのまま使うことと、都心部 300m を参考値として扱うことを実行前に決め、全条件がブロック判定を満たした（[rq2_scale_area_results.md](../03_results/rq2_scale_area_results.md) 2章・5章）。付録の測量建物置き換えでは境界セルの扱いを改めて検討する

#### 今後の課題: 近傍リング型変数による比較（未実装の設計案）

> **以下は本研究の RQ2 では扱わない今後の課題である。** `_0` / `_30_60` 等のリング型サフィックスは
> Step 3.3 の近傍リング設計に対応するものであり、**4.1 の実装済み列とは別**である。リング型変数は算出していない。

| 比較ケース | 説明変数 | 期待する検証 |
|----------|---------|------------|
| ケース1（即時効果のみ） | `*_0` 変数群 | ベースライン |
| ケース2（+30-60mリング） | `*_0` + `*_30_60` | 近傍1の効果 |
| ケース3（+60-90mリング） | 上記 + `*_60_90` | 近傍2の効果 |
| ケース4（全スケール） | 全 `*` 変数 | 最大スケールの効果 |

評価指標は各ケースのR², RMSE, 変数重要度の変化とする。

> **根拠**: S5[Osborne 2019]では、建物・硬質面で近傍リング(annuli)変数の重要度が当該ピクセルを上回った（最上位は当該ピクセルの自然被覆）。

### 5.3 RQ3: データ制約下での有効性評価

**目的**: 詳細な測量データが限られる条件下で、衛星データのみの構成にオープンGISデータを加えることで、  
LST分布の説明力と変数の寄与順位がどの程度変わるかを評価する（RQ3 の正本は [research_guide.md](../01_planning/research_guide.md) 3.2節）。測量GISは、建物の変数を置き換えた場合の結果として付録で扱う。

**比較設計**:

| シナリオ（識別子） | 使用データ | 想定状況 | 扱い |
|---------|---------|---------|---------|
| 衛星データのみ（`satellite_only`） | 衛星指標のみ | 衛星データしか使えない状況 | 主軸 |
| 衛星＋オープンGISデータ（`limited`） | 衛星指標 + オープンGIS（OSM道路、GlobalBuildingAtlas建物、FABDEM標高 ほか） | 測量データ入手困難な都市 | 主軸 |
| 測量建物置き換え（`full`） | 衛星＋オープンGISデータのうち、建物の変数（建物被覆率・棟数密度）を測量GISから算出したものに置き換える | 建物データの出どころを替えた場合の確認 | 付録（余裕があれば実施） |

> 主軸の2シナリオは、全域（ROI の解析対象域）と都心部（測量GISの有効域）の両方で比較する（5.2節の分析対象範囲の軸。[research_guide.md](../01_planning/research_guide.md) 6.1節）。測量建物置き換えは測量GISの有効域でしか成立しないため、都心部で衛星＋オープンGISデータと比べる。
> 測量GISは比較の基準（正解）には据えない。測量GISから算出できるのは建物の2変数に限られ、測量の時点も主採用の観測と 5〜7 年ずれるためである（[survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md) 2.7節）。
> 主軸の2シナリオでは分光指数の扱いが異なる（衛星データのみは `NDWI` を含む3変数、衛星＋オープンGISデータの採用構成は `NDWI` を除外）。**主結果は採用構成どうしの比較とし**、水域を表す変数として `LULC_WATER_COV` を用い、`NDWI` を除外したこと（`NDWI` 除外による性能低下を許容した判断。[limited_analysis_multicollinearity.md](../03_results/limited_analysis/limited_analysis_multicollinearity.md) 6.5節）もオープンGISを加えた効果の一部として読む。両変数の情報の代替関係は検証していない。分光指数を揃えた比較（衛星＋オープンGISデータを `NDWI` を含む構成で実行）は感度分析として併記した（全域は [limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8.6.6節、都心部は [survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 7.6.5節）。衛星データのみを2変数に揃える比較は行わない（同 8.6.6節）。
> ただし測量GIS有効域はレイヤ共通の範囲であり、レイヤ別の欠け（DC の図葉1枚の欠落など）は反映しない。この欠けを付録の比較でどう扱うかは未決である（[survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md)）。

**オープンGISデータ取得**:

- 道路: Geofabrik / OSM の `highway=*`
- 建物: GlobalBuildingAtlas を主ソースとして採用確定。Google Open Buildings / OSM `building=*` は比較候補。Microsoft GlobalMLBuildingFootprints は保留
- 標高・土地利用・人口密度・夜間光: いずれも取得済み（採用済み）
- 採否の一覧は [urban_structure_parameters.md](../01_planning/urban_structure_parameters.md)、データソースの候補比較は [available_gis_data.md](../01_planning/available_gis_data.md) を参照する

**評価指標**: 各シナリオのR², RMSE, 変数重要度の変化・類似度

### 5.3.1 現時点の実行順序

RQ3 は、次の順で進めている。

1. 衛星データのみの基準線を、主採用の観測で固定する。**完了**
2. 衛星＋オープンGISデータのために OSM 道路と GlobalBuildingAtlas を前処理し、利用可能範囲と QA 条件を整理する。**完了**（GBA の有効カバレッジそのものの検証は未実施。[limited_analysis_legacy_20230707.md](../03_results/limited_analysis/limited_analysis_legacy_20230707.md) 7章）
3. `urban_params` パッケージをオープン GIS / 測量 GIS の両方に対応できる設計へ揃える。オープン GIS での算出は**完了**し、測量 GIS での算出の確認が残る。
4. 衛星＋オープンGISデータを実行する。**完了**（主採用の観測・30m・採用構成）
5. 付録の測量建物置き換えを実行する。**未実施**（余裕があれば実施）

衛星＋オープンGISデータの建物データソースは **GlobalBuildingAtlas に確定済み**である（Microsoft 単独では ROI 全域を代表できないため）。Google Open Buildings / OSM `building=*` は比較・妥当性確認の候補として残す。  
衛星＋オープンGISデータの採用構成は、変数セット `both`・建物高さ `mean`・水指数 `none`・土地被覆 GLC・人口 WorldPop2020 である（[limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8章）。採用構成以外の比較軸を主採用の観測で測り直す作業は残っている（[limited_analysis_legacy_20230707.md](../03_results/limited_analysis/limited_analysis_legacy_20230707.md) 7章）。  
測量建物置き換えの算出手順と変数セットは未確定である。建物の変数だけを測量GISから算出し、道路は OSM を使う方針だが、現行の `config.py` の `full` は測量GISの道路（`road_gt`）を含み、オープンGISのテーブルを含まない。また `build_gba` と `build_dc` は列名が同じため同時には結合できず、建物高さ（GBA）と建物被覆率・棟数密度（測量GIS）を1つのデータセットに入れるには結合方法の変更が要る（[calc_urban_params_io_spec.md](calc_urban_params/calc_urban_params_io_spec.md) 6.6節）。

### 5.3.2 衛星データのみのシナリオの最小評価仕様

| 項目 | 内容 |
|------|------|
| 説明変数 | `NDVI`, `NDBI`, `NDWI` |
| 目的変数 | `LST` |
| 品質管理 | `IN_ANALYSIS_AREA == 1`・`LST`/`NDVI`/`NDBI`/`NDWI` が非NULL・`LST_VALID_RATIO >= 0.5`（[satellite_only_analysis_results_cellbased.md](../03_results/satellite_only_analysis_results_cellbased.md) 3.2節）。LST 15–65°C・指標 ±1.1 の範囲による除外は削除済みの旧経路のみで、現行の経路では行わない |
| ベースラインモデル | MLR, Random Forest |
| 出力 | モデル指標 JSON、特徴量重要度 CSV、比較図 |

この最小仕様は既に実施済みであり、主採用の観測での結果を [satellite_only_analysis_results_cellbased.md](../03_results/satellite_only_analysis_results_cellbased.md) 7章に記録している。  
衛星＋オープンGISデータとの差は共通評価セルで測定済みである（全域は [limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8.6節、測量GIS範囲は [survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 7.6節）。分光指数の扱いはシナリオ間で異なるが、主結果はこのまま採用構成どうしの比較とし、分光指数を揃えた比較は感度分析として併記した（[limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8.6.6節）。  
付録の測量建物置き換えは測量GISの有効域でしか成立しないため、測量GIS範囲での衛星＋オープンGISデータの結果と比べて差を評価する。

### 5.3.3 共通評価セル集合（シナリオ間比較の標本統制）

シナリオごとに有効条件（フィルタ）が違うため、各スクリプトを既定のまま実行すると母数が数万セル食い違い、10万件の標本は事実上別物になる（[limited_analysis_legacy_20230707.md](../03_results/limited_analysis/limited_analysis_legacy_20230707.md) 2.1節）。そのままでは、シナリオ間の差に「変数の違いの効果」と「母集団の違いの効果」が混ざる。そこで、**全シナリオに共通する評価セルと fold 割り当てを1つに固定し、同じセル・同じ分割で評価する**。

**定義**: 次の4構成の有効母集団の積（共通部分）を評価用の母集団とする。有効条件は各分析スクリプトの関数（`build_valid_population`）をそのまま呼んで求め、条件を書き直さない。

| 構成 | 有効条件 |
|---|---|
| 衛星データのみ（`satellite_only`） | `IN_ANALYSIS_AREA == 1`・`NDVI`/`NDBI`/`NDWI`/`LST` が非NULL・`LST_VALID_RATIO >= 0.5` |
| 衛星＋オープンGISデータ（`limited`）× 人口ソース（WorldPop2020・LandScan2020・LandScan2023 の3構成） | 建物高さ列の0補完の後に、フィルタ列（分光指数4列・土地被覆・建物・道路・標高）と `LST` が非NULL、`IN_ANALYSIS_AREA`・`VALID_POP_{人口版}_MASK`・`VALID_NTL_MASK` が 1、`LST_VALID_RATIO >= 0.5`。人口・夜間光の列には非NULLを要求せず、品質列で有効域を判定する |

**生成手順**（`src/analysis/build_common_evaluation_set.py`）:

1. 2つのデータセット（衛星データのみと衛星＋オープンGISデータは別ファイル）を読み、4構成の有効母集団を `cell_id` で突き合わせて積を取る
2. 共通集合の全セルで、2ファイル間の `LST`・`NDVI`・`NDBI` の値の一致を検査する（`numpy.isclose` の既定の許容誤差。1件でも不一致なら停止する）
3. 共通集合を `cell_id` 順に並べてから標本を抽出し（既定 10万件・乱数シード42）、各スクリプトと同じブロック（既定 2,700m）・GroupKFold（既定5分割）で fold を割り当てる
4. 評価セル CSV（`cell_id`・`block_id`・`fold`。行順が標本の順序）と、メタデータ JSON（`{CSV 名}_results.json`）を保存する。メタデータには各構成の母数・共通集合の母数・値の一致検査・**脱落セルの性格**（その構成にはあるが共通集合から外れたセルの件数・LST・`NDVI`・`BUILD_COV`・`LULC_WATER_COV`・ブロック単位の集中度）・来歴を記録する

```bash
python -m src.analysis.build_common_evaluation_set
python -m src.analysis.analysis_rq3_satellite_only --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
python -m src.analysis.analysis_rq3_limited --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
python -m src.analysis.compare_common_evaluation --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
python -m src.analysis.repeat_common_evaluation --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
```

**分析対象範囲（`--analysis-area`）**: 生成スクリプトは分析スクリプトと同じ `--analysis-area`（`roi` / `survey`、既定 `roi`）を受け取り、4構成すべての有効条件に同じ範囲の品質列を加える（`survey` なら `IN_ANALYSIS_AREA_SURVEY == 1`）。範囲はメタデータの `analysis_area` と各構成の `required_mask_columns` に記録され、反復スクリプトはその値で読込・有効母集団を作り直す。`survey` には `mask_survey` テーブルを結合した両データセットが必要で、`roi` 以外の範囲では既定の出力先の末尾に `_area_{範囲}` が付く（ROI 全域の評価セルを上書きしない）。分析スクリプトにも同じ `--analysis-area` を渡す（メタデータと違えば停止する）。比較スクリプトの既定の結果パスは既定の引数（ROI 全域・既定のデータセット・既定の出力先）で実行したランを前提に推定するため、`survey` では両シナリオの結果 JSON を明示して渡す。

```bash
python -m src.analysis.build_common_evaluation_set --satellite-only-dataset data/output/datasets/dataset_satellite_only_masksurvey_20220906_032358_hanoi_30m.gpkg --limited-dataset data/output/datasets/dataset_limited_masksurvey_20220906_032358_hanoi_30m.gpkg --analysis-area survey
# 出力: data/output/common_evaluation/20220906_032358_area_survey/evaluation_cells_seed42.csv
python -m src.analysis.compare_common_evaluation --evaluation-cells {上記 CSV} --satellite-only-results {衛星データのみの結果 JSON} --limited-results {衛星＋オープンGISデータの結果 JSON}
```

**分析スクリプトでの使い方（`--evaluation-cells`）**:

- 標本抽出の代わりに CSV の `cell_id` を CSV の行順で選び、Spatial CV は CSV の `fold` 列で分割する。ランダム分割も同じ行・同じ順序・同じシードになるため、シナリオ間で train/test が一致する
- CSV のセルが自シナリオの有効母集団に1件でも無ければ停止する。メタデータの設定7項目（ブロックサイズ・分割数・解像度・乱数シード・標本サイズ・LST 有効率の下限・分析対象範囲）が実行の引数と違う場合も停止する。CSV の内容（3列を int64 に揃えた値・行順込み）の SHA-256 がメタデータと違う場合も停止する。`--dataset-path` のファイル名から読める観測日時がメタデータの `observation` と違う場合（読み取れない場合を含む）も停止する（`cell_id` は観測をまたいで共通のため、別の観測のデータセットでも有効母集団の照合だけでは止まらない）
- 出力は既定の出力先の隣の `{既定のディレクトリ名}_common_evaluation/` に出し、出力名の末尾に CSV 名を付ける（既定のランを上書きしない）。来歴の入力には、データセットに加えて評価セル CSV とメタデータ JSON を記録する
- 指定しない場合の挙動（母数・標本・fold）は変わらない

**比較と区間**（`src/common/cv_paired_comparison.py`）:

- 差は fold ごとの対応のある差（比較側 − 基準側。シナリオ比較では衛星＋オープンGISデータ − 衛星データのみで、結果 JSON の `difference_direction` には `Limited − Satellite Only` と出力される）とする。比較スクリプト（`compare_common_evaluation.py`）は、両者の評価セルの内容ダイジェスト・乱数シード・決定木本数・ランダム分割の行数、または fold ごとの学習行数・テスト行数が一致しない場合は停止する。`--output-path` の名前は `_results.json` で終わる必要がある（差の CSV は末尾を `_folds.csv` に替えた名前で隣に置くため）。ランダム分割はテスト集合が1つで区間を作れないため、差の点推定だけを出す
- fold どうしは学習データを共有していて独立ではないため、素朴な t 区間は狭く出すぎる。**補正 t 区間（corrected resampled t）を主とし**、素朴な t 区間は参考として併記する。差の平均の分散を `(1/J + ρ)·s²`、自由度を `J − 1` とする。J は差の個数（単発は分割数の5、反復は分割数 × シード数）、ρ は全分割の「テスト行数 ÷ 学習行数」の平均、s² は J 個の差の標本分散（不偏分散）である。単発は Nadeau & Bengio (2003)、反復は Bouckaert & Frank (2004) の補正による。**R パッケージ correctR の `resampled_ttest`・`repkfold_ttest` と統計量・p 値が一致することをテストで確認し、補正係数は原典の本文と照合した**（Bouckaert & Frank (2004) は著者版、Nadeau & Bengio は同名の会議版。2003 年の雑誌版は未確認）。単発の k-fold 用の `kfold_ttest` は参照に使っていない。反復数の引数 n を J とすると、コードの係数が同パッケージの説明文と異なるためで（k = n = 5 で 0.5 と 0.45）、本研究の係数は原典と説明文に一致する。なお、原典は学習行数・テスト行数を一定としており、fold ごとに行数が異なる GroupKFold で比の平均を ρ に使うのは本研究の近似である。反復の自由度 `J − 1` は、原典の補正後の統計量の箇所に記述がなく、correctR の実装と補正前の統計量の記述に合わせた
- 反復（`repeat_common_evaluation.py`）は、共通集合からシードを変えて標本を抽出し直し、両シナリオの Spatial CV だけを回す（シードは標本抽出と RF の乱数の両方に使う）。シードごとに標本自体が入れ替わるため、反復の区間には分割の違いだけでなく標本の違いも含まれる。同じデータの分割し直しを想定する Bouckaert & Frank の設定とは異なる。シードごとの途中結果を保存し、中断しても続きから再開できる。途中結果を再利用するのは、標本の内容ダイジェストと実行条件（木の本数・分割数・衛星＋オープンGISデータの構成と投入列・衛星データのみの投入列・来歴と同じ範囲（`src/common/` 全体を含む）のコードのダイジェスト・両データセットの SHA-256・Python と主要ライブラリのバージョン）がどちらも一致する場合だけで、どれかが違えば違うキーを表示してそのシードを計算し直す。実行条件の記録が無い途中結果は再利用しない
- 反復の衛星＋オープンGISデータ側の構成は分析スクリプトの既定値（採用構成）を使い、**水指数だけは `--water-index` で切り替えられる**（分析スクリプトの `--water-index` と同じ値）。分光指数を衛星データのみと揃えた感度分析のための引数である。`none` 以外の値では、結果（`repeated_comparison_{CSV の stem}_wi_{構成}_*`）と途中結果の保存先（`repeat_{CSV の stem}_wi_{構成}/`）に接尾辞を付け、採用構成の結果を上書きしない。接尾辞は既定値ではなく `none` という値を基準に付ける（既定を変えても既存の出力名が動かないようにするため）。分析スクリプトの全工程ランは `--water-index ndwi --evaluation-cells {CSV}` で実行し、比較スクリプトには `--limited-results`（`ndwi` のランの結果 JSON）と `--output-path`（評価セルの CSV と同じディレクトリの `scenario_comparison_{CSV の stem}_wi_ndwi_results.json`）を明示する。共通集合は作り直さない（衛星＋オープンGISデータの非NULL要求は水指数の構成に依らず `NDVI`・`NDBI`・`NDWI`・`MNDWI` の4列で、有効母集団が変わらないため）
- 衛星＋オープンGISデータの構成どうしの差（比べる構成 − 採用構成。例: `ndwi` − `none`）は、`compare_water_index_variants.py` が上の反復・比較の保存済みの結果から求める。モデルは回し直さない。2つの反復の `_folds.csv` にある衛星＋オープンGISデータ側の fold 別指標どうしの差（反復）と、2つの比較の結果 JSON が指す全工程ランの fold 別指標どうしの差（単発）から、上と同じ補正 t 区間を求める。あわせて、構成の側が良い fold・シードの数と、主結果の差・シード間の sd に対する比を出す。次のいずれかが一致しない場合は停止する: 2つの反復の条件（評価セル・分析対象範囲・共通集合の母数・シード・シードごとの標本の内容ダイジェスト・分割数・標本数・木の本数）、単発の全工程ラン2本の評価セルの内容ダイジェスト・乱数シード・決定木本数・ランダム分割の行数（比較スクリプトと同じ検査）、全工程ランの評価セルと反復の主シードの標本の内容ダイジェスト、全工程ランと反復の決定木本数、水指数以外の構成（反復・単発の両方）。2つの反復の衛星データのみ側の fold 別指標が一致するか、反復の主シードと全工程ランの fold 別指標が一致するかは、検査して結果 JSON の `consistency_checks` に記録し、成り立たなければ警告を出す（停止はしない）。出力は評価セルの CSV と同じディレクトリの `water_index_comparison_{CSV の stem}_wi_{構成}_results.json` と、fold ごとの差の CSV（`_repeated_folds.csv`・`_single_folds.csv`）である

```bash
python -m src.analysis.compare_water_index_variants --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv --water-index ndwi
python -m src.analysis.compare_water_index_variants --evaluation-cells data/output/common_evaluation/20220906_032358_area_survey/evaluation_cells_seed42.csv --water-index ndwi
```

**構成の追加**: Esri 版・測量建物置き換え（`full`）は未対応である（032358 の Esri 版データセットが未生成・`full` のスクリプトが無いため）。測量GIS範囲は構成ではなく分析対象範囲として指定する（上記）。構成を加える場合は、その構成の有効母集団を求める関数を同じ形で用意し、積に加えて評価セルを作り直す（評価セルが変わるため、既存の比較はすべて再実行になる）。

結果は [limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8.6節を正本とする。

---

## Step 6: 評価・可視化

### 6.1 モデル評価指標

| 指標 | 用途 | 計算式 |
|------|------|--------|
| R²（決定係数） | 説明力の評価 | 1 - SS_res/SS_tot |
| RMSE | 予測精度 | √(Σ(y-ŷ)²/n) |
| MAE | 予測精度（外れ値に頑健） | Σ\|y-ŷ\|/n |
| VIF | 多重共線性の診断 | 1/(1-R²_j) |

#### 6.1.1 Spatial CV の設計

既定は **ブロック 2,700m・緩衝帯なし・Group K-Fold 5分割** とする。衛星＋オープンGISデータ・衛星データのみ・共通評価セル構築の3スクリプトで同じ値を使う。論文の性能値には **13,500m・緩衝帯なしの値を併記**する。決定の根拠と数値は [spatial_cv_design_results.md](../03_results/spatial_cv_design_results.md) 5章を正本とする。

- **読み方**: 2,700m の R² は「未知の場所への汎化性能」ではなく、同一ROI内・空間的に近い場所への内挿性能として読む。LST の比が 0.95 に達する距離（主採用の観測で 12,150〜13,050m）より小さいブロックだからである
- **既定を広げない理由**: 都心部は 2,700m でも24ブロックしかなく、広げると全域と同じ設計で比べられなくなる
- **緩衝帯を既定にしない理由**: 学習セルが大きく減る（2,700m ブロック・2,700m 緩衝帯で23.0%まで減る）
- **既存台帳**: 遡及修正しない。比較可能性を保つため既定値も変えない
- **解像度との関係**: 区画長は解像度に合わせて変えず、**物理的な長さ（m）で固定する**。空間自己相関の到達距離は物理的な距離の量であり、解像度で変わるのは区画あたりのセル数だからである。90m・300m では区画あたりのセル数が減るため、ブロック判定（非空ブロック数 10 以上・fold のテストセル数の最大/最小 1.5 以下）を満たすかを確認してから評価する
- **診断の手段**: `src/analysis/diagnose_spatial_cv_design.py`（LST のセミバリオグラム、ブロック × 緩衝帯の掃引、学習量の対照、残差の Moran's I）。緩衝帯は `src/common/spatial_cv.py`、セミバリオグラムは `src/common/semivariogram.py`、Moran's I は `src/common/residual_autocorrelation.py` にある

### 6.2 可視化一覧

| 図の種類 | 用途 | 対応RQ |
|---------|------|--------|
| LST空間分布マップ | 研究対象地域のLST可視化 | - |
| SHAP Summary Plot | 変数重要度の寄与方向可視化 | RQ1 |
| Feature Importance棒グラフ | RFの変数重要度ランキング | RQ1 |
| 散布図（LST vs 各パラメータ） | 個別の関係性確認 | RQ1 |
| 解像度・対象範囲別の性能比較グラフ | グリッド解像度・分析対象範囲による RMSE・R² と寄与順位の変化 | RQ2 |
| シナリオ別性能比較 | データ制約の影響可視化 | RQ3 |

### 6.3 可視化スクリプト設計

| スクリプト | 処理内容 |
|----------|---------|
| `src/analysis/visualize_lst.py` | LSTの空間分布マップ作成 |
| `src/analysis/visualize_model_results.py` | モデル評価結果・SHAP値の可視化 |
| `src/visualization/spatial_cv_training_control.py` | Spatial CV の緩衝帯と学習量の対照の比較（掃引の集計表から描く） |

---

## 実装スケジュール（目安）

| フェーズ | 作業内容 | スクリプト | 優先度 |
|---------|---------|----------|--------|
| **Phase 1** | GISデータ空間範囲の把握（BBox比較） | `src/analysis/analyze_spatial_extents.py` | ✅ 完了（2026-03-03） |
| **Phase 1.5** | 衛星データのみのデータセット構築 | （削除済み） | ✅ 完了 |
| **Phase 1.6** | 衛星データのみのベースライン分析（新経路・cell_id結合・主採用と旧採用の2観測。旧経路3観測日は先行結果として保持） | `src/analysis/analysis_rq3_satellite_only.py`（`src/common/analysis_dataset.py` 等の共通モジュールに処理を委譲。分析対象範囲の指定は表下の注記） | ✅ 完了 |
| **Phase 2** | オープン GIS の取得・範囲の確認 | `extract_geofabrik_roads_hanoi.py`, `fetch_gba_buildings_hanoi.py` | ✅ 完了 |
| **Phase 2** | 分析グリッド設計 + GIS由来パラメータ集計（オープン GIS） | `src/analysis/urban_params/` | ✅ 完了 |
| **Phase 3** | 近傍変数算出（今後の課題。本研究の RQ2 では扱わない） | `calc_neighborhood_vars.py` | ⚪ 今後の課題 |
| **Phase 4** | データセット結合・品質管理（空間範囲マスク含む、LST含む） | `build_dataset.py` | ✅ 完了 |
| **Phase 5** | 衛星＋オープンGISデータのシナリオ比較（RQ3。主軸） | `analysis_rq3_limited.py` など（分析対象範囲の指定は表下の注記） | ✅ 完了 |
| **Phase 5** | 測量建物置き換えの比較（RQ3。付録・余裕があれば実施） | `analysis_rq3_full.py` など | 🟢 後 |
| **Phase 6** | RQ1 本分析 | 専用スクリプトは作らない。RQ1 は衛星＋オープンGISデータの 30 m・全域の主結果で評価する（説明力は Spatial CV の MLR・RF、寄与の順位は無作為分割で学習した RF の SHAP。5.1節・6.1.1節。2026-11-23 決定） | ✅ 方針確定 |
| **Phase 6** | RQ2 本分析（主軸の2シナリオ。解像度 × 分析対象範囲） | `analysis_rq3_satellite_only.py`・`analysis_rq3_limited.py` の `--scale`・`--analysis-area` で実行し、`src/analysis/summarize_rq2_scale_area.py` で集計 | ✅ 完了（2026-11-11） |
| **Phase 6** | 可視化・図表作成 | `visualize_*.py` | 🟢 後 |

> **分析対象範囲の指定**: `analysis_rq3_satellite_only.py`・`analysis_rq3_limited.py` は `--analysis-area {roi,survey}`（既定 `roi`）を持つ。`roi` は従来どおり `IN_ANALYSIS_AREA == 1` で絞り、出力名・母数は変わらない。`survey` は測量GIS範囲（ハノイ都心部）に絞るため `IN_ANALYSIS_AREA_SURVEY == 1` を追加で要求し、`mask_survey` テーブルを結合したデータセット（`build_dataset.py --tables ... mask_survey`）を必要とする（列が無ければモデル学習前に停止する）。`survey` の出力名には末尾に `_area_survey` が付き、結果 JSON（`analysis_rq3_limited.py` は `--diagnose-only` の診断 JSON も）に `analysis_area` と `required_mask_columns` が記録される。両範囲の比較結果は [survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) を正本とする。

---

## 未確定事項・今後の検討課題

| 事項 | 現状 | 検討方向 |
|------|------|---------|
| 対象都市のROI確定 | ハノイROIは確認済み。対象はハノイ1都市に限ると決定済み（2026-10-25） | 他都市への拡張は本研究の範囲外とする（[research_positioning.md](../01_planning/research_positioning.md) §4.2 第四） |
| LSTの日付選定 | 主採用は `2022-09-06T03:23:58`、比較用は `2023-07-07T03:23:05`・`2024-11-30T03:23:36` に確定済み（[observation_selection.md](observation_selection.md) 5章・8章） | `2024-11-30` での分析は実施済み。3 観測の比較は [observation_comparison_results.md](../03_results/observation_comparison_results.md) を正本とする |
| オープンな建物データ | GlobalBuildingAtlas を衛星＋オープンGISデータのシナリオの主ソースとして採用確定・取得済み。Microsoft は保留確定 | 比較候補（Google Open Buildings / OSM）との妥当性確認をどこまで行うかを判断する |
| オープンな道路データ | OSM / Geofabrik を主ソースとして衛星＋オープンGISデータのシナリオで使用済み | 道路種別と欠測率の QA を続ける |
| 測量 GIS の意味整理 | 7 レイヤの属性と Level の中身を整理し、地図の作成者への問い合わせ事項をまとめた（[survey_gis_attribute_inventory.md](../03_results/survey_gis_attribute_inventory.md)。DH・TH・TV はレイヤ別の文書） | DH / TV の採否を判断する（付録の測量建物置き換えでも使わない。TH は不採用と判定済み） |
| 人口密度データ | `WorldPop 2020` / `LandScan 2020` / `LandScan 2023` の3版を入力として確定し、算出も実装済み（2026-08-20）。解像度と解析スケールの関係も RQ2 の割当基準として整理済み。衛星＋オープンGISデータの採用構成は `WorldPop 2020` | LandScan 2版との比較は旧世代のラン（[limited_analysis_legacy_20230707.md](../03_results/limited_analysis/limited_analysis_legacy_20230707.md) ラン8・9）のままであり、主採用の観測で測り直す（同 7章） |
| 夜間光データ | `VIIRS DNB 2023`（主候補）/ `Black Marble VNP46A4 2023`（副候補）を入力として確定し、算出も実装済み（2026-08-20）。主バンド同士の相関は Pearson r = 0.976 で差し替え関係にある。衛星＋オープンGISデータの採用構成は `VIIRS DNB 2023`（`NTL_MEAN`）を含む | 全解析スケールで実質的な内挿になるため、RQ2 には割り当てない |
| 訓練・テスト分割 | Spatial CV の設計を決定済み（6.1.1節） | 付録の測量建物置き換えでも同一評価法を維持する |
| 主軸2シナリオの分光指数の扱い | **判断済み（2026-11-18）**。衛星データのみは `NDVI`・`NDBI`・`NDWI` の3変数、衛星＋オープンGISデータの採用構成は水指数 `none`（`NDWI` を除外）のまま、主結果は採用構成どうしの比較とする。分光指数を揃えた比較（衛星＋オープンGISデータを `ndwi` で実行）は感度分析として併記した。衛星データのみを2変数に揃える案は採らない（[limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8.6.6節・[survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 7.6.5節） | 感度分析は 30m のみで行った。90m・300m（RQ2）でも同じ構成の違いを含むが、30m の結果で主結果の解釈が変わらなかったため実施していない |
| 季節変動の扱い | 主採用と `2023-07-07` は雨季、`2024-11-30` は乾季。雨季の2観測の比較は実施済み（[limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8.5節） | 乾季の `2024-11-30` での分析は実施済み。季節による結果の違いは [observation_comparison_results.md](../03_results/observation_comparison_results.md) を正本とする |

---

> **更新ルール**: 各 Phase のスクリプトを `src/` に追加・更新したら、まずこのドキュメントの実装欄を更新する。  
> そのうえで、変更内容に応じて関連文書のみを更新する。  
>
> - 測量由来 GIS の整備状況や解釈を変えた場合: [survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md)  
> - 衛星データのみのシナリオの分析結果を変えた場合: [satellite_only_analysis_results.md](../03_results/satellite_only_analysis_results.md)（旧経路）/ [satellite_only_analysis_results_cellbased.md](../03_results/satellite_only_analysis_results_cellbased.md)（新経路）  
> - 衛星＋オープンGISデータのシナリオの分析結果を変えた場合: [limited_analysis_results.md](../03_results/limited_analysis_results.md)  
> - ドキュメント構成や参照先を変えた場合: [docs/README.md](../README.md)
