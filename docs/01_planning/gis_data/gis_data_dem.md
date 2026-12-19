# 標高データ（DEM）候補の調査・選定ガイド

**最終更新**: 2026-12-19  
**関連ドキュメント**: [available_gis_data.md](../available_gis_data.md), [research_guide.md](../research_guide.md), [calc_urban_params_guide.md](../../02_methods/calc_urban_params_guide.md)  
**前提知識**: RQ1-RQ3の理解、分析シナリオ（衛星データのみ／衛星＋オープンGISデータ、付録の測量建物置き換え）の定義

---

## 1. 目的

本資料は、研究の各シナリオで利用するDEMを選定するために、オープンソースDEMの特性を調査・比較した結果をまとめる。

特に以下の2点を目的とする。

1. 候補DEMのセンサー特性・DSM/DTM分類・熱帯都市域での精度特性を整理する。
2. 測量GISの標高点との比較結果をもとに、衛星＋オープンGISデータのシナリオで採用するDEMを選定する根拠を示す。

---

## 2. シナリオ別DEMの位置づけ

| シナリオ | 使用DEM | 出典 | 備考 |
|---|---|---|---|
| **測量建物置き換え（付録）** | 衛星＋オープンGISデータと同じ FABDEM v1.2 を使う方針（建物の変数だけを測量GISに置き換えるため） | GEE経由で取得済み（衛星＋オープンGISデータと同じ） | 測量由来DEM（BSHorizon。`data/gis/dem/bshorizon/DEM_10m_m05_a100_M200.tif`、10m解像度、EPSG:5897、有効カバレッジはROIより小さい）は FABDEM を選んだときの比較（5.7節）に用いたもので、どのシナリオからも参照していない（採否は未決） |
| **衛星＋オープンGISデータ** | **FABDEM v1.2**（本資料で選定・採用確定） | GEE経由で取得済み | ハノイROIをほぼ全域カバー（ROIでcrop済みのため境界セルに欠損・部分被覆あり）。`ELEV_MEAN` / `ELEV_VALID_RATIO` として実装済み |
| **衛星データのみ** | DEMなし（衛星指標のみ） | — | — |

---

## 3. DEMのDSM/DTM特性

### 3.1 用語の定義

- **DSM（Digital Surface Model）**: 地表面の物体（建物・植生）を含む高さを表す。センサーが最初に捉えた反射面（ファーストリターン）を測定する。
- **DTM（Digital Terrain Model）**: 建物・植生を除去した純粋な地形面を表す。本来の地形高度が必要な場合に適する。

### 3.2 センサー種別とDSM/DTM分類

| データセット | DSM/DTM | センサー | 波長帯 | 植生透過性 | 垂直基準面 |
|---|---|---|---|---|---|
| Copernicus DEM GLO-30 | DSM | TanDEM-X（X帯SAR） | 3.1cm | 低い（キャノピー上面で散乱） | EGM2008 |
| NASADEM | DSM | SRTM再処理（C帯SAR） | 5.6cm | 中程度（X帯より透過性高い） | EGM96 |
| SRTMGL1 v003 | DSM | SRTM原版（C帯SAR） | 5.6cm | 中程度（NASADEMと同センサー） | EGM96 |
| TanDEM-X（DLR） | DSM | X帯SAR | 3.1cm | 低い（GLO-30と同一ミッション） | EGM2008 |
| ASTER GDEM v3 | DSM | 光学ステレオ（VNIR） | 可視/NIR | なし（雲・植生の影響を直接受ける） | EGM96 |
| FABDEM v1.2 | 準DTM | Copernicus派生（ML補正） | — | 機械学習で建物・森林バイアスを除去 | EGM2008（継承） |

---

## 4. 候補データの特性比較

### 4.1 主要候補（GEE取得済み）

#### Copernicus DEM GLO-30

- **運用機関**: DLR（ドイツ航空宇宙センター）＋Airbus Defence and Space。ESA/Copernicus経由で配布。
- **原データ**: TanDEM-X衛星（X帯SAR干渉計）。2010年12月〜2015年1月に観測。
  - GEEカタログに「The WorldDEM product is based on the radar satellite data acquired during the TanDEM-X Mission」と明記されている。
- **空間解像度**: 約30m（1 arc-second）
- **垂直基準面**: EGM2008（注：0mは平均海面と一致しない）
- **GEE Asset ID**: `COPERNICUS/DEM/GLO30`
- **処理パイプライン**:
  1. TanDEM-XのSAR干渉計データからWorldDEM™を生成。
  2. 水域（海岸・湖・河川）の平坦化処理。
  3. 海岸線・空港・不自然な地形構造のマニュアル編集。
  4. コヒーレンスに基づく高さ誤差推定（HEMバンド）。
  - ボイド補完に他データソースは使用していない（TanDEM-Xのみ）。
- **利用可能なバンド（GEE）**:
  - `DEM`: 標高値（主バンド）
  - `EDM`: Edit Data Mask（編集操作の記録）
  - `FLM`: Filling Mask（地形編集プロセスの記録）
  - `HEM`: Height Error Mask（標高値の標準偏差。0.09〜43.4mの範囲）
  - `WBM`: Water Body Mask（海洋・湖・河川の分類）
- **精度**:
  - HEMバンドとして誤差の空間分布が提供される（点推定値としての全体RMSEは非公表）。
- **熱帯都市域の特性**:
  - X帯SARは波長が短く植生透過性が低いため、密林・都市緑地ではキャノピー上面の高さを捉える傾向がある。
  - 熱帯都市の植生領域では系統的な正バイアス（実地形より過大な値）が生じやすい。
  - 建物はDSMに残存しており、地形面として利用する際には建物高さが混入する。
- **カバレッジ**: 全球
- **標高点との比較**（5.2節）: 標準偏差=3.96m, 相関係数=0.341, RMSE=6.91m（4候補中でばらつきが最も大きい）
- **参考**: [GEEカタログ](https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_DEM_GLO30), [Product Handbook](https://dataspace.copernicus.eu/sites/default/files/media/files/2024-06/geo1988-copernicusdem-spe-002_producthandbook_i5.0.pdf)

---

#### NASADEM

- **運用機関**: NASA / USGS / JPL-Caltech。NASA EOSDIS Land Processes DAAC（LP DAAC）が配布。
- **原データ**: SRTM（スペースシャトルのC帯SARレーダー）。2000年2月11〜22日の11日間のみ観測。
- **空間解像度**: 約30m（1 arc-second）
- **垂直基準面**: EGM96（ジオイド）
- **GEE Asset ID**: `NASA/NASADEM_HGT_001`
- **処理パイプライン**:
  1. SRTM原データの干渉計処理を**再処理**（位相アンラッピングの改善）。
  2. ICESat GLAS（レーザー高度計）データを地上制御点として使用し、垂直精度を向上。
  3. 残存ボイド（欠損域）を ASTER GDEM v2・ALOS PRISM（AW3D30）で補完。
  4. SRTM Water Body Dataset による水域マスクを更新。
  - NASADEMの主データはあくまでSRTM（C帯SAR）であり、ASTER GDEMはボイド補完の補助的役割。
- **利用可能なバンド（GEE）**:
  - `elevation`: 標高値（EGM96基準、ボイドなし）
  - `num`: データソースインデックス（各ピクセルがどの補助データ由来かを示す）
  - `swb`: 更新済みSRTM水域マスク（陸地/水域の区分）
- **精度**:
  - 全体のRMSEは公式ページでは非公表。SRTMの再処理改善によりNASADEMの方がSRTMGL1より精度が良い傾向。
- **熱帯都市域の特性**:
  - C帯SAR（波長5.6cm）はX帯より植生透過性が高く、熱帯域での精度はCopernicus GLO-30より良い傾向。
  - ただし、ICESat GLAS補正やASTER補完はボイド周辺域に限定的な影響を与え、全域一様ではない。
  - 取得時期は2000年であり、その後の都市開発・土地被覆変化は反映されない。
- **カバレッジ**: 南緯56°〜北緯60°（極域を除く）
- **標高点との比較**（5.2節）: 標準偏差=3.59m, 相関係数=0.381, RMSE=4.61m（**補正していない3つのDSMの中で最もばらつきが小さい**）
- **参考**: [GEEカタログ](https://developers.google.com/earth-engine/datasets/catalog/NASA_NASADEM_HGT_001), [NASA Earthdata](https://www.earthdata.nasa.gov/data/catalog/lpcloud-nasadem-hgt-001)

---

#### SRTMGL1 v003

- **運用機関**: NASA JPL / USGS。
- **原データ**: SRTM（C帯SAR）。NASADEMと全く同じ観測データ（2000年2月）が原点だが、後処理の度合いが異なる。
- **空間解像度**: 約30m（1 arc-second）
- **垂直基準面**: EGM96
- **GEE Asset ID**: `USGS/SRTMGL1_003`
- **処理パイプライン**:
  1. SRTM v3（SRTM Plus）としてボイドを補完した製品。
  2. ボイド補完ソース: ASTER GDEM2、GMTED2010、NED（米国標高データ）。
  3. NASADEMのような位相アンラッピング再処理や ICESat 補正は行っていない。
- **利用可能なバンド（GEE）**:
  - `elevation`: 標高値（単一バンドのみ）
- **精度**:
  - RMSEは公式ページでは非公表。NASADEMより前処理が少ないため、熱帯域ではNASADEM未満の精度となることが多い。
- **熱帯都市域の特性**:
  - NASADEMと同一のC帯SARを原データとするため、植生透過性の特性は同等。
  - ただし再処理・補正が少なく、ボイド補完の品質がNASADEMより劣る可能性がある。
  - 研究コミュニティでは、NASADEMの比較ベースラインとして使われることが多い。
- **カバレッジ**: 南緯56°〜北緯60°（極域を除く）
- **標高点との比較**（5.2節）: 標準偏差=3.63m, 相関係数=0.360, RMSE=6.00m
- **参考**: [GEEカタログ](https://developers.google.com/earth-engine/datasets/catalog/USGS_SRTMGL1_003)

---

### 4.2 追加検討候補

#### TanDEM-X（DLR提供の独立製品）

- **概要**: DLRとAirbus Defence and Spaceが共同運用するX帯SAR衛星ミッション。Copernicus DEM GLO-30の原衛星データと同一ミッション。
- **GEE利用可否**: GEEには独立した30m/90m製品としては公開されていない（DLRへの個別申請が必要）。
- **判断**: Copernicus GLO-30が同一のTanDEM-X観測データを原データとして作成されており、実質的に同等プロダクトを提供している。追加取得の必要なし。
  - GEEカタログ上の明示的な記載: 「The WorldDEM product is based on the radar satellite data acquired during the TanDEM-X Mission」

---

#### ASTER GDEM v3

- **運用機関**: NASA / METI（日本経済産業省）。
- **センサー**: ASTER（Terra衛星搭載）のVNIRバンドによる光学ステレオ。複数シーン（2000〜2013年取得）をモザイク。
- **GEE Asset ID**: `projects/sat-io/open-datasets/ASTER/GDEM`（コミュニティカタログ）
- **特徴**:
  - 光学センサーのため、SARと異なり電波を使わない。雲を透過できず、雲が多い地域では雲汚染アーティファクトが混入する。
  - ベトナムはモンスーン気候で年間を通じて雲量が多く、雲汚染による異常値が深刻。
  - 熱帯・モンスーン地域では信頼性が最も低い候補であり、精度はSARベースDEMに劣る。
  - なお、NASADEMおよびSRTMGL1 v003のボイド補完に **ASTER GDEM v2** が補助利用されている（主データではなく欠損域の補完用途）。
- **判断**: ベトナムの気候条件に不適。本研究での単独採用は推奨しない。

---

#### FABDEM v1.2

- **開発機関**: ブリストル大学（Laurence Hawkerら）。
- **元データ**: Copernicus DEM GLO-30（TanDEM-X由来）をベースに、ランダムフォレスト回帰で建物・森林バイアスを除去した準DTM。
- **GEE Asset ID**: `projects/sat-io/open-datasets/FABDEM`（[GEEコミュニティカタログ](https://gee-community-catalog.org/projects/fabdem/)）
  - 既存の `src/gee/download_open_dem.py` で `--dataset fabdem` を指定するだけで取得可能。
- **ライセンス**: CC BY-NC-SA 4.0（**非商用のみ**。修士論文・学術研究は非商用に該当するため利用可能）
- **論文・資料への必須帰属文**（使用時は必ずこの文言を記載すること）:
  > "FABDEM is produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved."
- **継承（SA）条件**: FABDEMを加工して派生データセットを外部公開する場合は同一ライセンス（CC BY-NC-SA）での配布が必要。研究内での利用・論文中の図表への使用は問題なし。
- **空間解像度**: 約30m（1 arc-second）
- **カバレッジ**: 南緯60°〜北緯80°
- **処理パイプライン**:
  1. 12カ国のLiDARデータを地上真値として訓練データを構築。
  2. 森林除去用・建物除去用のランダムフォレストモデルをそれぞれ学習。
  3. 補正後の標高値にピット補填・平滑化フィルタを適用。
- **精度**（公表値、Hawker et al. 2022）:
  - 都市域: MAE 1.12m（補正前1.61m）、RMSE 2.33m
  - 森林域（52°N以南）: MAE 2.88m（補正前5.15m）、RMSE 4.96m
  - フラッドプレーンの誤差の約80%が2m以下
- **熱帯都市域の特性**:
  - 建物・植生バイアスを統計的に除去しており、候補の中で最も地形面に近い値を提供する。
  - ただし、沿岸部・急峻地形では建物アーティファクトが残存する場合がある。
  - 熱帯の高密度キャノピー（カバー率50%超）では補正精度が低下する可能性がある。
- **取得方法**: GEE経由で取得可能。`download_open_dem.py --dataset fabdem` で他のDEMと同じ手順で取得できる（タイルの手動選択不要）。Bristol大学リポジトリ（<https://data.bris.ac.uk/data/dataset/s5hqmjcdj8yo2ibzi9b4ew3sn>）からの直接ダウンロードも可能だが、GEE経由の方が簡便。
- **標高点との比較**（5.2節）: 標準偏差=2.27m, 相関係数=0.481, RMSE=3.82m（**4候補中で最良**）
- **判断**: 技術的に最も望ましい準DTM候補。取得・比較を実施のうえ（5章）、**衛星＋オープンGISデータのシナリオの採用DEMとして確定**した（7章）。

---

## 5. 標高点との比較結果

比較実施日: 2026-12-18  
比較スクリプト: `src/analysis/compare_dem_to_spot_heights.py`（`python -m src.analysis.compare_dem_to_spot_heights`）  
比較出力: `data/output/dem_comparison/dem_vs_spot_heights.json`（本章の数値は、特記がなければこの出力による）

測量GISの標高点と、4 つのオープンDEMを直接比べた。以前は標高点から補間した 10 m の DEM（BSHorizon）と比べていたが、補間の誤差と入力の点の誤りが混ざるため改めた（5.7節）。

### 5.1 標高点の作り方

`data/gis/survey/merge_DH.gpkg`（EPSG:5897、高さの基準は Hòn Dấu。地図の作成は 2017 年）から作る。範囲はハノイ市の中心市街地の一部であり、ROI 全体ではない。

- **標高値**: Level 8 の注記の値
- **位置**: 対応する Level 7 の円の記号の中心。円の中心が測った地点であることは、集計と目視からの推定であり、作成者には確認していない（[survey_gis_dh_inventory.md](../../03_results/survey_gis_dh_inventory.md) 4.1節）
- **対応づけ**: 同じ位置の重複を除いたうえで、注記と円が互いに最寄りで、距離が 15 m 以内の組だけを使う

| 段階 | 注記 | 円 |
|---|---:|---:|
| 取り出した数 | 45,784 | 45,479 |
| 重複として除いた数 | 69 | 130 |

互いに最寄りの組は 44,867 組あり、15 m を超える 218 組を除いた **44,649 点**を使う。標高点の値は 0.91〜16.85 m、平均 7.33 m、標準偏差 1.87 m である。地図履歴書によると、標高点の高さの誤差は 0.3 m 未満である（[survey_gis_attribute_inventory.md](../../03_results/survey_gis_attribute_inventory.md) 4.1節）。

### 5.2 比較結果

点を EPSG:4326 に変換し、DEM の値を双線形補間で読んだ。差は「DEM − 標高点」（正 = DEM の方が高い）で、高さの基準の違いは補正していない（5.4節）。4 つの DEM すべてで、44,649 点の全点で値が得られた。

| DEM | 平均差 (m) | 中央値 (m) | MAE (m) | RMSE (m) | 標準偏差 (m) | 相関係数 | 5%ile (m) | 95%ile (m) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **FABDEM v1.2** | 3.08 | **2.70** | **3.18** | **3.82** | **2.27** | **0.481** | 0.04 | 7.06 |
| NASADEM | **2.90** | 2.90 | 3.73 | 4.61 | 3.59 | 0.381 | -3.05 | 8.65 |
| SRTMGL1 v003 | 4.77 | 4.76 | 5.09 | 6.00 | 3.63 | 0.360 | -1.20 | 10.56 |
| Copernicus GLO-30 | 5.66 | 4.96 | 5.71 | 6.91 | 3.96 | 0.341 | 0.84 | 12.59 |

DEM どうしの順位は、一定の基準の差に左右されない**標準偏差と相関係数**で判断する。どちらも FABDEM が最良である。平均差だけは NASADEM が最も小さいが、基準の差を含む値であり、差のばらつき（標準偏差）は FABDEM より大きい。

### 5.3 条件を変えた場合

どの条件でも、FABDEM は標準偏差が最も小さく、相関係数が最も高い。

| 条件 | 点の数 | 指標 | FABDEM | NASADEM | SRTMGL1 | Copernicus GLO-30 |
|---|---:|---|---:|---:|---:|---:|
| 円の中心・双線形（5.2節） | 44,649 | 標準偏差 (m) | 2.27 | 3.59 | 3.63 | 3.96 |
| | | 相関係数 | 0.481 | 0.381 | 0.360 | 0.341 |
| 注記の位置・双線形 | 44,649 | 標準偏差 (m) | 2.27 | 3.59 | 3.63 | 3.96 |
| | | 相関係数 | 0.481 | 0.381 | 0.361 | 0.341 |
| BSHorizon DEM の範囲内だけ | 39,462 | 標準偏差 (m) | 2.28 | 3.64 | 3.69 | 4.00 |
| | | 相関係数 | 0.467 | 0.365 | 0.343 | 0.319 |
| 円の中心・最近傍 | 44,649 | 標準偏差 (m) | 2.31 | 3.69 | 3.74 | 4.13 |
| | | 相関係数 | 0.475 | 0.372 | 0.352 | 0.331 |

注記と円の距離の上限を 5 m・10 m・上限なしに変えた場合と、直径 0.8 m の円だけを使った場合も、標準偏差と相関係数の順位は変わらなかった（2026-12-18 の一時集計。出力は残していない）。

水平位置の確認として、点を東西南北に 30 m 刻みで 60 m までずらし、相関係数を比べた。FABDEM と Copernicus GLO-30 は、ずらさない位置で最大になった。NASADEM と SRTMGL1 は南へ 30 m ずらした位置で最大になったが、ずらさない位置との差はわずかである（NASADEM 0.384 と 0.381、SRTMGL1 0.364 と 0.360）。座標の変換に、DEM の 1 画素（約 30 m）を大きく超えるずれはないとみられる。

### 5.4 標高 0 m とする基準面の違い（高さの基準の差）

標高は、0 m とする基準面からの高さである。基準面がデータによって違うと、同じ地点でも標高の値がずれる。基準面が高いデータほど、値は小さくなる。本資料では、このずれを「基準の差」と呼ぶ。

標高点は Hòn Dấu の平均海面（ベトナムの国家高さ基準）、FABDEM と Copernicus GLO-30 は EGM2008、NASADEM と SRTMGL1 は EGM96 を基準面とする。このため、5.2節の平均差・中央値・MAE・RMSE には、DEM の誤差のほかに基準の差が含まれる。

**Hòn Dấu と世界共通の基準の差**: Vu et al. (2020) は、Hòn Dấu の基準面と世界共通の基準面（W0 = 62,636,853.4 m²/s²）の差を約 0.7 m と報告している。どちらが高いかの明記は見当たらないが、Hòn Dấu の重力ポテンシャル（W0）の方が小さく、重力ポテンシャルは高い所ほど小さいため、Hòn Dấu の面の方が高いと読み取れる。このため、Hòn Dấu を基準とする標高の値は、世界共通の基準による値より**約 0.7 m 小さい**とみられる。論文に書かれている値は次のとおりである（出版社の HTML 版で確認した）。

- Table 2: GNSS/水準測量と重力準ジオイド GEOID_LSC の差の平均は、全国 803 点で 0.682 m（標準偏差 0.092 m）、ハノイを含む北東部（東経 105° 超・北緯 20° 超）190 点で 0.705 m（標準偏差 0.077 m）
- Table 7: Hòn Dấu の W0 は 62,636,846.81 ± 0.70 m²/s² で、世界共通の値との差は 6.60 ± 0.70 m²/s²
- Table 6 のハノイ 32 点の平均（−0.004 m）は、補正した後の残差であり、基準の差ではない

**この値は目安にとどめ、主な結果の補正には使わない**。GEOID_LSC に対する差であり、EGM2008 に対するハノイ付近の値は原典にないためである。EGM2008 の誤差は全国で標準偏差 29.1 cm とされ（同論文の序論）、ゼロ位の取り方の違いでも数十 cm 変わりうる。

目安の 0.705 m を標高点の値に足して、EGM2008 を基準とする 2 つの DEM と比べ直すと、次のようになる。標準偏差と相関係数は変わらない。

| DEM | 平均差 (m) | 中央値 (m) | MAE (m) | RMSE (m) |
|---|---:|---:|---:|---:|
| FABDEM v1.2 | 2.37 | 1.99 | 2.58 | 3.28 |
| Copernicus GLO-30 | 4.96 | 4.25 | 5.04 | 6.35 |

**EGM96 と EGM2008 の差は換算していない**。採用したのは EGM2008 基準の FABDEM であり、NASADEM・SRTMGL1 は選定時の比較相手にとどまる。比較の範囲は狭く、基準の差はほぼ一定とみられるため、順位の根拠とする標準偏差と相関係数にはほとんど影響しないと考えた（差の大きさは未確認）。

### 5.5 解釈上の注意点

- FABDEM は元の Copernicus GLO-30 より標準偏差が 1.69 m 小さく、相関係数が 0.140 高い。建物と森林による高さの偏りを除いた効果と考えられる
- それでも FABDEM は標高点より平均で約 3 m 高い。基準の差の目安（約 0.7 m）では説明しきれず、建物などの影響が残っている可能性がある
- FABDEM の差の標準偏差（2.27 m）は、標高点の値そのものの標準偏差（1.87 m）より大きく、相関係数も 0.481 にとどまる。**この範囲の中の標高の違いを、FABDEM は十分には表せない**
- 相関係数がどの DEM でも 0.5 未満にとどまるのは、この範囲の標高の幅が小さいことが一因と考えられる。起伏の大きい ROI 西部・北端の山地での精度は、この比較からは分からない
- 標高点の約 3 割（32.7%）は道路の上にある。周りより 3 m 超高い点の約半分（47.1%）は堤防の近くにあるが、全体では堤防の近くの点は 1.8% である（[survey_gis_dh_inventory.md](../../03_results/survey_gis_dh_inventory.md) 4.4節・4.5節）。水面にはほとんど点がない
- 地図の作成（2017 年）と DEM の観測（NASADEM・SRTMGL1 は 2000 年、Copernicus GLO-30 と FABDEM は 2010〜2015 年）の時期が違うため、造成などによる地形の変化も差に含まれる

### 5.6 BSHorizon DEM の基本情報

標高点から補間した DEM である。どのシナリオでも使っておらず、5.3節の範囲の絞り込みにだけ使った。

| 項目 | 値 |
|---|---|
| ファイルパス | `data/gis/dem/bshorizon/DEM_10m_m05_a100_M200.tif` |
| 生成に使ったコード | BS-Horizon 系一式（現役のコードから外し `docs/04_archive/code/bs_horizon/` に退避。Fortran の原典と Python 移植版のどちらで生成したかの記録は無い） |
| CRS | EPSG:5897（VN-2000 / TM-3 zone 482） |
| 解像度 | 10m × 10m |
| 範囲 | X: 581495–589505、Y: 2321995–2333005（単位: m） |
| nodata | -9999.0 |
| 有効ピクセル数 | 881,901 |
| 平均標高 | 6.95m |
| 標準偏差 | 1.98m |

### 5.7 旧比較（BSHorizon DEM との比較。2026-05-27 実施）

FABDEM を採用したときの根拠である。**現在は 5.2節の値を使い、この表の値は引用しない**。比較スクリプトは `src/analysis/compare_dem_rasters.py` で、差の向きは 5.2節と逆（BSHorizon − オープンDEM）である。

| DEM | 平均差 (m) | MAE (m) | RMSE (m) | 標準偏差 (m) | 相関係数 |
|---|---:|---:|---:|---:|---:|
| FABDEM v1.2 | -3.00 | 3.20 | 3.88 | 2.46 | 0.603 |
| NASADEM | -3.04 | 3.85 | 4.85 | 3.78 | 0.463 |
| SRTMGL1 v003 | -4.95 | 5.22 | 6.24 | 3.80 | 0.448 |
| Copernicus GLO-30 | -5.48 | 5.67 | 6.99 | 4.34 | 0.477 |

この比較には、次の問題がある。

- 比較の相手が観測点ではなく、補間した面である
- 補間に使った 46,254 点は DH の全 Level の点であり、標高とみなせない注記が 119 件（DEM の範囲内は 84 件）混ざっている
- 点の位置に、測った地点とみられる円の中心ではなく、約 3 m（中央値）離れた注記の位置を使っている
- 川や池の中まで補間した値を含む

FABDEM が RMSE・MAE・標準偏差・相関係数で最良であることは、新旧の比較で同じである。

---

## 6. 選定の考え方

### 6.1 精度観点

標高点との比較（5章）では、4候補の中で **FABDEM** の標準偏差が最も小さく、相関係数が最も高い。この 2 つは高さの基準の違いに左右されないため、順位の主な根拠とする。RMSE・MAE も FABDEM が最良である。NASADEM は補正していない DSM の中では最良だが、FABDEM には及ばない。

### 6.2 DSMバイアスへの対処

全候補がDSMであり、建物・植生の高さが含まれる。衛星＋オープンGISデータのシナリオでの利用に際しては以下の点を明示する必要がある。

- 記述・論文中に「利用するDEMはDSMであり、地形面高さではなく建物・植生を含む表面高さを反映する」と注記する。
- 測量GISの標高点と比べる際は、この特性差（地形 vs 表面）を考察に組み込む。

### 6.3 FABDEMの扱い

修士論文・学術研究は非商用に該当するため、CC BY-NC-SA 4.0ライセンスのもとで利用可能。標高点との比較で標準偏差2.27m・相関係数0.481と全候補中で最良の精度を示した（5.2節）。地形高度としての概念的適切さと精度の両面で最も優れた候補と判断できる。

使用する場合は4.2節に記載の帰属文を論文・資料に必ず記載すること。

---

## 7. 選定結果

### 7.1 衛星＋オープンGISデータのシナリオの採用DEM（確定）

| 採用 | データセット | 根拠 |
|---|---|---|
| ✅ **採用確定** | **FABDEM v1.2** | 標高点との比較で、4候補中の標準偏差（2.27m）・相関係数（0.481）・RMSE（3.82m）・MAE（3.18m）が最良。建物・森林バイアス除去により地形面に最も近い |
| 参考保存 | NASADEM | DSMとして精度2位。FABDEM比較の基準として保持 |
| 参考保存 | Copernicus GLO-30 | DSM（X帯SAR）。比較参照用 |
| 参考保存 | SRTMGL1 v003 | DSM（C帯SAR）。比較参照用 |
| ❌ 不採用 | ASTER GDEM v3 | ベトナムのモンスーン気候で雲汚染が深刻、信頼性不足 |
| ❌ 不採用（重複） | TanDEM-X（DLR独立版） | Copernicus GLO-30と同一の原データ、追加取得不要 |

> 研究者の判断により FABDEM v1.2 を採用確定した（CC BY-NC-SA 4.0・非商用・帰属文必須を了承のうえ）。  
> パラメータセット `elev_fabdem` の `ELEV_MEAN`（セル平均標高）および `ELEV_VALID_RATIO`（セル内のDEM有効画素率）として実装済みである。算出仕様は [calc_urban_params_io_spec.md](../../02_methods/calc_urban_params/calc_urban_params_io_spec.md) 6.4節を正本とする。

### 7.2 採用ファイルパス

```text
data/gis/dem/fabdem/fabdem_hanoi_dem.tif                    # 衛星＋オープンGISデータのシナリオで採用（確定）
data/gis/dem/nasadem/nasadem_hanoi_dem.tif                  # 参考保存（比較用）
data/gis/dem/copernicus_glo30/copernicus_glo30_hanoi_dem.tif  # 参考保存（比較用）
data/gis/dem/srtmgl1/srtmgl1_hanoi_dem.tif                  # 参考保存（比較用）
```

---

## 8. 今後の課題

1. **高さの基準の差の確定**: Hòn Dấu と EGM2008 のハノイ付近での差を確かめる。現在は、世界共通の基準に対する差（約 0.7 m）を目安として示すにとどめている（5.4節）。
2. **論文中の注記**: 採用したFABDEMが準DTM（DSMを機械学習で補正したもの）であり、高密度キャノピー・急峻地形では補正残差が残ることを明示する。あわせて垂直基準面がEGM2008であり0mが平均海面と一致しないことを記述する。
3. **`full` シナリオの標高**: 測量GISの `merge_DH.gpkg` による標高、またはFABDEMの暫定適用のいずれを採るかを判断する（現状 `full` では標高を出力しない）。

> **実施済み**: 「FABDEMの取得と比較」は完了した。取得（GEE経由）・比較（5章。採用時は BSHorizon、現在は標高点）・採用確定（7章）・`ELEV_MEAN` / `ELEV_VALID_RATIO` としての実装まで完了している。

---

## 9. 参考リソース

- [Copernicus DEM GEEカタログ](https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_DEM_GLO30)
- [NASADEM GEEカタログ](https://developers.google.com/earth-engine/datasets/catalog/NASA_NASADEM_HGT_001)
- [SRTMGL1 v003 GEEカタログ](https://developers.google.com/earth-engine/datasets/catalog/USGS_SRTMGL1_003)
- [ASTER GDEM v3 コミュニティカタログ](https://gee-community-catalog.org/projects/aster/)
- [FABDEM コミュニティカタログ](https://gee-community-catalog.org/projects/fabdem/)
- [Copernicus DEM Product Handbook](https://spacedata.copernicus.eu/collections/copernicus-digital-elevation-model)
- `src/gee/download_open_dem.py`: DEM取得スクリプト
- [Vu et al. (2020)](https://www.mdpi.com/2072-4292/12/5/817): ベトナムの高さの基準（Hòn Dấu）と世界共通の基準の差（Remote Sensing 12(5), 817）
- `src/analysis/compare_dem_to_spot_heights.py`: 標高点との比較スクリプト
- `src/analysis/compare_dem_rasters.py`: DEM どうしの比較スクリプト（旧比較）
- `.github/prompts/completed/20260602_Import_DEM.prompt.md`: タスクプロンプト（完了記録含む）
