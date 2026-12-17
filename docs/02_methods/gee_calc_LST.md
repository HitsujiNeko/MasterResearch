# gee_calc_LST.py 仕様（Landsat 8 / 9 LST）

**最終更新**: 2026-12-14  
**関連ドキュメント**:  

- 処理結果レポート → [calc_LST_report.md](calc_LST_report.md)  
- コーディング規約 → [CodingRule.md](CodingRule.md)  
- 実装コード → [src/gee/gee_calc_LST.py](../../src/gee/gee_calc_LST.py)  
- SMWモジュール → [src/landsat/lst_smw.py](../../src/landsat/lst_smw.py)  
- 放射率の切り替え出力 → [src/gee/gee_export_lst_emissivity_variants.py](../../src/gee/gee_export_lst_emissivity_variants.py)（8.3 参照）  
- 本来の格子での出力と旧版との比較 → [lst_native_grid_replacement_results.md](../03_results/lst_native_grid_replacement_results.md)（8.4 参照）  
- 採用先行研究 → [previous_studies_report.md S1](../04_archive/previous_studies_report.md)  
- セットアップ → [setup.md](../setup.md)  
- ドキュメント全体 → [docs/README.md](../README.md)

**前提知識**: GEE Python API、Landsat 8 / 9データ構造

---

## 1. 概要

Google Earth Engine（GEE）Python APIを用いて、Landsat 8 / Landsat 9のLSTを算出する。  
`lst_method` により **Simple法** または **SMW法** を選択できるが、  
本研究では **SMW法** を使用する。

### 1.1 実装の由来

本研究で採用している LST 算出手法は、先行研究整理で **S1** として位置づけている  
**Ermida et al. (2020)** の SMW（Statistical Mono-Window）法である。  
本プログラムは、その先行研究で公開されている GEE JavaScript 実装を、研究用に Python へ書き直したものである。  
移植元は主に [`src/js/modules/Landsat_LST.js`](../../src/js/modules/Landsat_LST.js) を起点とする一連のモジュールであり、  
Python 側では [`src/gee/gee_calc_LST.py`](../../src/gee/gee_calc_LST.py) と [`src/landsat/lst_smw.py`](../../src/landsat/lst_smw.py) に再構成している。

特に SMW 手法は、以下の JavaScript モジュールを Python 関数へ対応づけて移植している。

- `compute_NDVI.js` → `compute_ndvi()`
- `compute_FVC.js` → `compute_fvc()`
- `compute_emissivity.js` / `ASTER_bare_emiss.js` → `get_aster_emissivity()`, `compute_emissivity()`
- `NCEP_TPW.js` → `get_atmospheric_water_vapor()`
- `SMWalgorithm.js` / `SMW_coefficients.js` → `apply_smw_algorithm()`

---

## 2. 入力

### 2.1 設定CSV

**ファイル**: `data/input/gee_calc_LST_info.csv`

| キー | 説明 | 例 |
|---|---|---|
| `roi_shapefile_path` | ROIのShapefile | `data/gis/boundaries/hanoi/hanoi_ROI_EPSG4326.shp` |
| `start_date` | 開始日 | `2023-07-01` |
| `end_date` | 終了日 | `2023-08-31` |
| `cloud_threshold` | 雲量閾値（現行コードでは未使用） | `30` |
| `valid_pixel_threshold` | 有効ピクセル比（%） | `50` |
| `output_epsg` | 出力EPSG | `4326` |
| `lst_method` | `simple` or `smw` | `smw` |
| `gee_project_id` | GCPプロジェクトID | `YOUR_GCP_PROJECT_ID` |
| `city_name` | 都市名（Driveフォルダ命名に使用） | `hanoi` |
| `drive_root_folder` | Driveルート名（未指定時はMasterResearch_Data） | `MasterResearch_Data` |
| `drive_export_folder` | エクスポート先フォルダ名の明示指定（任意） | `MasterResearch_Data_LST_hanoi_2023` |
| `sensors` | 処理するセンサ（`;` 区切りで `L8` / `L9`）。列がない・空欄の場合は `L8` のみ | `L8;L9` |

### 2.2 ROI Shapefile

現行の `main()` は `load_roi_from_shapefile()` で ROI を読み込む。  
この関数は特定の属性列に依存せず、Shapefile 内の地物をすべて使う（複数の地物は 1 つの ROI に統合する）。  
CRS が EPSG:4326 でない場合は EPSG:4326 へ再投影し、CRS が未定義の場合はエラーにする。  
特定の行政区画だけを使う場合は、その区画だけを含む Shapefile を用意する。

---

## 3. 使用データ

- **Landsat 8 C02 T1_L2（SR）**: `LANDSAT/LC08/C02/T1_L2`
- **Landsat 8 C02 T1_TOA（B10）**: `LANDSAT/LC08/C02/T1_TOA`
- **Landsat 9 C02 T1_L2（SR）**: `LANDSAT/LC09/C02/T1_L2`
- **Landsat 9 C02 T1_TOA（B10）**: `LANDSAT/LC09/C02/T1_TOA`
- **ASTER GED v3**: `NASA/ASTER_GED/AG100_003`
- **NCEP/NCAR Reanalysis**: `NCEP_RE/surface_wv`

> 注記: `NCEP_RE/surface_wv` は Earth Engine カタログ上で deprecated 扱い。  
> 本研究の SMW 再現性を優先し、現時点では同データセットを継続利用する。  
> 実装では、既知の deprecation 警告のみを限定的に抑制している。

---

## 4. 処理フロー

1. GEE認証
2. CSV読込
3. ROI読込（Shapefile → ee.Geometry）
4. 設定の `sensors` に従い、センサごとに SR/TOA コレクションを取得（以降の手順をセンサごとに行い、結果は観測日時の順に並べて保存する）
5. SR と TOA を同一シーンの `system:index` で対応付け
6. 雲・影マスク（QA_PIXEL）
7. LST計算（`simple` または `smw`）
8. ROI内の統計量算出
9. CSV保存、必要に応じてGeoTIFFエクスポート

---

## 5. LST計算

### 5.1 Simple法（`lst_method="simple"`）

`ST_B10` を使用し、温度変換のみ。

$$
T_{\text{K}} = ST\_B10 \times 0.00341802 + 149.0
$$
$$
T_{\text{C}} = T_{\text{K}} - 273.15
$$

### 5.2 SMW法（`lst_method="smw"`）

Ermida et al. (2020) に準拠。

- **NDVI**: `SR_B5`/`SR_B4` を反射率スケールに変換して計算  
  `SR = SR_B* × 0.0000275 − 0.2`
- **FVC**:
  $$
  FVC = \left(\frac{NDVI - 0.2}{0.86 - 0.2}\right)^2
  $$
- **ASTER emissivity**（ASTER GEDv3。2000〜2008 年の平均・100 m。Band 13・14 を
  $\varepsilon = 0.6820\,\varepsilon_{13} + 0.2578\,\varepsilon_{14} + 0.0584$ で Landsat の熱赤外バンドへ換算する）:
  - EM_bare（裸地放射率）: ASTER の NDVI から求めた FVC で、ASTER 放射率から植生の寄与を除いたもの
    $\varepsilon_{bare} = (\varepsilon_{ASTER} - 0.99\,FVC_{ASTER}) / (1 - FVC_{ASTER})$
  - EM0（植生補正なし）: ASTER 放射率をそのまま換算したもの。観測シーンの NDVI に依存しない
- **emissivity選択**（`EM` バンド）:
  - `use_ndvi=True` → EMd: 観測シーンの FVC で裸地と植生を混合する
    $\varepsilon = 0.99\,FVC + (1 - FVC)\,\varepsilon_{bare}$
  - `use_ndvi=False` → EM0。EM0 は SR の雲マスクを引き継がないため、雲の画素にも値が入る。呼び出し側で SR の有効画素に限る必要がある（`gee_scene_export.build_lst_image` が行う。8.3節）  
  ※ `calculate_lst_smw()` の引数。既定は `True`。どちらの場合も、`QA_PIXEL` の水域（bit 7）は 0.99、雪（bit 5）は 0.989 に置き換える。
- **TPW**:
  - NCEPの当日00:00〜翌日00:00（UTC）を対象
  - 近い2時刻で線形補間
  - 当日データ無しなら `-999`（後段でマスク）
  - 6 kg/m²刻みで `TPWpos` を作成
- **SMW本体**:
  $$
  LST_{\text{K}} = A \times \frac{T_b}{\varepsilon} + \frac{B}{\varepsilon} + C
  $$
  $$
  LST_{\text{C}} = LST_{\text{K}} - 273.15
  $$

---

## 6. 雲マスク（SRのみ）

`QA_PIXEL` を使用し、  
bit 2（Cirrus）・bit 3（Cloud）・bit 4（Cloud Shadow）・bit 5（Snow）がすべて 0 の画素を残す。

ビット定義は USGS の [Landsat Collection 2 Quality Assessment Bands](https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands)（Landsat 8-9 QA_PIXEL Bit Index）による。
Dilated Cloud（bit 1）・Fill（bit 0）と `QA_RADSAT` は用いない（衛星指標側の `cloud_mask_sr` はこれらも除外する）。

原典 JavaScript 実装の SR マスク（`cloudmask.js` の `sr`）は bit 3・bit 4 のみを用いる。
bit 2・bit 5 を加えるのは原典からの意図的な差分であり、根拠は 8.1 に記す。

---

## 7. 出力

### 7.1 CSV

**ファイル**: `data/output/gee_calc_LST_results.csv`

主要列:

- `satellite`（`Landsat8` / `Landsat9`）
- `mean_temp_c`, `min_temp_c`, `max_temp_c`, `std_temp_c`（摂氏）
- `valid_pixel_ratio`（%）
- `cloud_cover`（Landsatメタデータ）
- `exported`（GeoTIFF出力有無）

### 7.2 GeoTIFF

**ファイル名**: `LST_{センサ}_YYYYMMDD_HHMMSSZ.tif`（センサは `Landsat8` / `Landsat9`、観測日時 UTC）  
**内容**: LST（摂氏）1バンド  
**CRS**: CSVの `output_epsg` を使用（30 m）。`gee_search_satellite_data.py`・`gee_export_lst_emissivity_variants.py` に
`--native-grid` を指定した場合は、Landsat の本来の格子（EPSG:32648・30 m）で出力する（8.4）

**Google Drive出力先フォルダ**:

- `drive_export_folder` が設定されている場合は、そのフォルダへ出力
- 未設定の場合は以下の規則で自動生成
  - `{drive_root_folder}_LST_{city_name}_{YYYY}`
  - 例: `MasterResearch_Data_LST_hanoi_2023`

---

## 8. 実装上の注意

- 対応センサは **Landsat 8 と Landsat 9**。センサは設定の `sensors` 列で選び、SMW 係数はセンサ別に切り替える（8.2 参照）。
- LSTは **摂氏（°C）出力**。
- `cloud_threshold` は現行コードで未使用。
- 分析に用いる LST は `use_ndvi=True`（EMd）で算出している。`gee_calc_LST.py`・`gee_search_satellite_data.py` の設定 CSV には放射率を切り替える列が無く、EM0 による LST は専用スクリプトで出力する（8.3）。

### 8.1 原典実装からの意図的な差分

- 原典 JavaScript 実装の `LST` バンドはケルビンだが、本研究では **摂氏（°C）へ変換して出力**する。
- 雲マスクに **bit 2（Cirrus）と bit 5（Snow）を加える**（原典は bit 3・bit 4 のみ）。原典の条件では、
  LST 最小値が -102.2°C となる観測があった。原典のマスクを通った異常画素（LST < -20°C）を調べると、Snow・Cirrus の
  フラグが立っており（異常画素が300画素以上の4観測で、Snow が約 50〜100%、Cirrus が 50〜99%）、
  Cloud の信頼度に「高」は無かった（Cloud フラグ自体は、原典のマスクを通った画素なので定義上 0 である）。
  対象地域（ハノイ）で雪は考えにくいため、低温の雲が雪・氷と判定されたと考えられる（推定）。
  検証の結果と候補ごとの比較は [observation_selection.md](observation_selection.md) 7.5 に記す。
  Dilated Cloud（bit 1）は加えない。bit 1 を加えると閾値未満の画素が残る異常観測は7件から5件に減るが、
  -102.2°C の観測では閾値未満の画素が 161,982 → 145,707 画素にしか減らず、主な異常は解消しなかった。

### 8.2 原典実装に合わせて維持している点

- SMW の係数テーブル（A, B, C）は原典（`SMW_coefficients.js`）のセンサ別の値（`coeff_SMW_L8` / `coeff_SMW_L9`）をそのまま用い、`lst_smw.SMW_COEFFICIENTS` でセンサごとに切り替える。
- ASTER 放射率の補間係数（c13, c14, c）は Landsat 8 の値を Landsat 9 にも用いる。原典の `compute_emissivity.js` は L4/L5/L7 以外を Landsat 8 の係数で処理し、`Landsat_LST.js` は Landsat 9 もこの経路で処理するため。
- `TPW` は **当日 UTC の NCEP データ**のみを対象にし、最も近い2時刻で線形補間する。
- SR と TOA の対応付けは、**同一シーンの `system:index`** を基準に行う。

### 8.3 放射率を切り替えた LST の出力（感度分析用）

EMd は観測シーンの NDVI から作るため、説明変数の NDVI が目的変数の LST の算出式に入る。
その影響を調べる対照として、[gee_export_lst_emissivity_variants.py](../../src/gee/gee_export_lst_emissivity_variants.py) で
EMd による LST（NDVI 版）と EM0 による LST（EM0 版）を 1 観測分だけ出力する。
EM0 版は放射率の精度が分析用の LST より高いことを意味しない（ASTER GEDv3 は過去の平均で、観測時点の植生・市街化を反映しない）。

- NDVI 版・EM0 版の LST と放射率（`EM` バンド）を、放射率ごとに別の Drive フォルダ（`MasterResearch_Data_LST_emissivity_{ndvi,em0}_{YYYYMMDD_HHMMSS}`）へ出力する。LST の出力条件（雲マスク・ROI クリップ・格子）とファイル名は `gee_search_satellite_data.py` と同じ。`--native-grid` で本来の格子で出力する（8.4）
- EM0 は ASTER から直接取るため、SR の雲マスクを引き継がない（NDVI 由来の EMd は NDVI 経由で引き継ぐ）。TOA の B10 も未マスクのため、そのままでは雲の画素にも LST が入る。そこで EM0 版は、全バンドを雲マスク後の SR から求めた NDVI の有効画素に限る（`gee_scene_export.build_lst_image`）。NDVI 版の出力は変わらない
- 起動したタスクの一覧は JSON（`data/output/lst_emissivity_sensitivity/{YYYYMMDD_HHMMSS}/export_tasks.json`）に記録する
- 観測は UTC の観測日時（`--observation-datetime`）で 1 つに特定し、一致するシーンが 1 件でない場合は止める
- 既存の結果 CSV（`gee_calc_LST_results.csv`・`gee_search_satellite_data_results.csv`）には書き込まない。既存の出力 JSON がある場合は `--overwrite` なしでは止める
- Drive からダウンロードした GeoTIFF は `data/satellite/lst_emissivity_sensitivity/{ndvi,em0}/{YYYY}/` に置く（手作業。既存の `data/satellite/lst/` は上書きしない）

```bash
python -m src.gee.gee_export_lst_emissivity_variants --observation-datetime 2022-09-06T03:23:58
```

### 8.4 本来の格子での出力（`--native-grid`）

既定の出力（`output_epsg`・30 m）では、GEE が Landsat の本来の格子（UTM 48N・30 m）から EPSG:4326 の格子へ
**最近傍法で再サンプリング**する。画素の大きさが合わないため一部の画素が隣へ複製され、主採用の観測の NDVI では
東西に隣り合う画素の 6.62% が同じ値になっていた。そこで主採用の観測（`2022-09-06T03:23:58`）の LST・分光指数と、
8.3 の NDVI 版・EM0 版の LST と放射率は、本来の格子で出力し直した。続いて、観測の比較に用いる比較用の2観測
（`2023-07-07T03:23:05`・`2024-11-30T03:23:36`）の LST・分光指数も本来の格子で出力し直した。比較の結果は
[lst_native_grid_replacement_results.md](../03_results/lst_native_grid_replacement_results.md) に記す。

- 格子は SR の反射バンド（`SR_B4`）の投影（座標系と `crsTransform`）から取り、`Export.image.toDrive` に `crs` と
  `crsTransform` を渡す（`scale` は渡さない）。ハノイ（WRS-2 path/row 127/045）では EPSG:32648・30 m である
- LST は TOA の熱赤外（`B10`）と SR から求めるため、同じシーンの TOA の `B10` の格子が SR と一致することを出力前に確かめ、
  一致しなければどのタスクも起動せずに止める
- GeoTIFF から解析格子（EPSG:5897 の正準グリッド）への集計は、他のラスタと同じく `urban_params` の `Resampling.average` で行う。
  GEE から EPSG:5897 の格子で直接出力しないのは、集計を GEE 側の再サンプリングに置き換えることになり、本来の格子の値が残らないため
- 既定の出力と同じファイル名になるため、Drive のフォルダ名に `_native_grid` を付けて分ける。ダウンロード後の配置先は既定と同じ
  （旧版は退避してから置き換える。退避先は結果文書の 6章）
- `gee_search_satellite_data.py` では、`--export` と `--target-observation-datetimes` の指定、および既定と異なる
  `--output-csv-path` を必須とする（既定の結果 CSV の上書きと、条件を満たす全シーンの出力を防ぐため）。出力するのは
  指定した観測日時のシーンだけで、同じ日の別シーンは条件を満たしても出力しない（探索は観測日単位で絞り込むため）。
  観測日時は1つだけ指定できる（格子の確認はシーンごとに出力の直前で行うため、複数にすると、後の観測で止まったときに
  先の観測のタスクだけが起動し、結果 CSV に記録されない）。結果 CSV に格子の列（`native_grid_crs`・`native_grid_transform`）を加える
- `gee_export_lst_emissivity_variants.py` では、タスクの一覧 JSON の既定の出力先を
  `data/output/native_grid_replacement/{YYYYMMDD_HHMMSS}/` に分け、`output_epsg`・`scale_m` の代わりに格子（`native_grid`）を記録する
- 既定の挙動は変えていない。本来の格子で出力し直したのは、主採用の観測と比較用の2観測だけである。
  観測の選定で比べたその他の観測は、旧格子の出力のままである
- 出力した GeoTIFF の範囲は ROI の外接矩形ではなく、有効画素のある範囲で切られる（観測ごとに高さが違う）。
  ROI 内の有効画素率を GeoTIFF から求めるときは、格子を ROI の外接矩形まで広げ、範囲外の画素を無効として数える
  （GeoTIFF の範囲内だけを分母にすると約 3 pt 高く出る）

```bash
python -m src.gee.gee_search_satellite_data --config-path data/input/gee_search_info_2022to2024.csv --export --native-grid --target-observation-datetimes 2022-09-06T03:23:58 --output-csv-path data/output/native_grid_replacement/20220906_032358/gee_search_satellite_data_results.csv
python -m src.gee.gee_export_lst_emissivity_variants --observation-datetime 2022-09-06T03:23:58 --native-grid
python -m src.gee.gee_search_satellite_data --config-path data/input/gee_search_info_2022to2024.csv --export --native-grid --target-observation-datetimes 2023-07-07T03:23:05 --output-csv-path data/output/native_grid_replacement/20230707_032305/gee_search_satellite_data_results.csv
python -m src.gee.gee_search_satellite_data --config-path data/input/gee_search_info_2022to2024.csv --export --native-grid --target-observation-datetimes 2024-11-30T03:23:36 --output-csv-path data/output/native_grid_replacement/20241130_032336/gee_search_satellite_data_results.csv
```
