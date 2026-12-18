# 3 観測の分析結果の比較（主採用・旧採用・比較用の観測）

**最終更新**: 2026-12-15  
**関連ドキュメント**: [observation_selection.md](../02_methods/observation_selection.md)（8.4・8.5・9.1・9.2節）, [lst_native_grid_replacement_results.md](lst_native_grid_replacement_results.md)（10章）, [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md)（8.5節）, [satellite_only_analysis_results_cellbased.md](satellite_only_analysis_results_cellbased.md)（7.5節）, [survey_area_comparison_results.md](survey_area_comparison_results.md), [limited_analysis_legacy_20230707.md](limited_analysis/limited_analysis_legacy_20230707.md)（2.1節）, [analysis_workflow.md](../02_methods/analysis_workflow.md)  
**前提知識**: [observation_selection.md](../02_methods/observation_selection.md) 8.5節（主採用と比較用の観測、観測どうしで比べる量）、[limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.5節（主採用と旧採用の比較の読み方と物差し）  
**対象RQ**: RQ1（支配的な説明変数）・RQ3（データ制約下での有効性評価）

---

## 1. 位置づけ

比較用の観測 `2024-11-30T03:23:36`（以下 032336。11月・乾季）で、主採用の観測と同じ構成の分析を行った。そのうえで、主採用 `2022-09-06T03:23:58`（以下 032358。9月・雨季）と旧採用 `2023-07-07T03:23:05`（以下 032305。7月・雨季）を加えた 3 観測の結果を、相対的な量で比べる。3 件とも Landsat 8 であり、センサ間の系統差は比較に入らない（[observation_selection.md](../02_methods/observation_selection.md) 8.5節）。

**本ドキュメントは主結果を置き換えない。** 主結果は主採用の観測 032358 による（衛星＋オープンGISデータは [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8章、衛星データのみは [satellite_only_analysis_results_cellbased.md](satellite_only_analysis_results_cellbased.md) 7章）。032358 と 032305 の2観測の比較は両文書（8.5節・7.5節）にあり、本ドキュメントはそれに乾季の 032336 を加えて3観測に広げたものである。

> **3 観測とも、LST・分光指数を Landsat の本来の格子（EPSG:32648・30 m）で出力した版による。** 当初の比較は、3 観測とも GEE が EPSG:4326 の格子へ最近傍法で再サンプリングした版（旧格子の版）で行っていた。主採用の観測 032358 を本来の格子で出力し直して主結果を作り直した後（[lst_native_grid_replacement_results.md](lst_native_grid_replacement_results.md)）、比較用の 2 観測も本来の格子で出力し直し、3 観測とも本来の格子の版でやり直した（同 10章、2026-12-14〜15）。032358 のランは主結果のランそのものである。旧格子の版との違いは 7章に記す。

**比べる量と比べない量**: 観測（季節）が違うと LST の分布が違うため、LST の絶対値と、°C を単位に持つ量（RMSE・MAE・平均絶対 SHAP）は観測間で比べない。比べるのは、R²、RMSE を各観測の LST の標準偏差で割った値、変数重要度の順位、平均絶対 SHAP を各観測の LST の標準偏差で割った値である（[observation_selection.md](../02_methods/observation_selection.md) 8.5節）。LST の標準偏差は各ランの最終母数（フィルタ後の全セル）で求めた値を使う。

---

## 2. 実行内容と数値の正本

### 2.1 比較用の2観測の LST・指標の出力

在庫の 032336 の指標 GeoTIFF は MNDWI の無い3バンドで、都市構造パラメータの算出と衛星＋オープンGISデータの分析が前提とする4指標を満たさなかった。そこで当初、LST と指標を GEE から EPSG:4326 の格子で再エクスポートし、`data/satellite/{lst,indices}/2024/` に置いた（ROI 内の有効画素率は LST・指標とも 93.97% で、探索結果 93.94% との差 0.03 pt。在庫の `2023/` 版とは、LST と指標の共通する3バンドが画素単位で一致した）。

その後、032305・032336 の LST と指標（4バンド）を、`--native-grid` で Landsat の本来の格子に出力し直した（[gee_calc_LST.md](../02_methods/gee_calc_LST.md) 8.4節）。旧格子の版は `data/satellite/legacy_epsg4326/{lst,indices}/{2023,2024}/` へ退避し、新版を同じ場所・同じ名前で置いた（`.gitignore` 対象）。在庫の `data/satellite/{lst,indices}/2023/` の 032336（3バンドの旧格子の版）は、選定の記録として残した。

| 確認項目 | 032305 | 032336 |
|---|---|---|
| 格子 | EPSG:32648・30 m。SR の格子に乗る（原点は 032358 と同じ） | 同左 |
| 指標のバンド | 4バンド（`NDVI`・`NDBI`・`NDWI`・`MNDWI`） | 同左 |
| ROI 内の有効画素率（GeoTIFF ／ 探索結果の実効 ROI カバー率） | LST 89.36% ／ 89.35%、指標 88.73% ／ 88.72% | LST 93.95% ／ 93.94%、指標 93.96% ／ 93.95% |
| 東西に隣り合う画素が同じ値の割合（旧格子 → 本来の格子） | 指標 6.62% → 0.00%、LST 1.27% → 0.02% | 指標 6.62% → 0.00%、LST 2.64% → 0.04% |

有効画素率は、GeoTIFF の格子を ROI の外接矩形まで広げて ROI をラスタ化し、画素中心が ROI 内の画素のうち NaN でない画素の割合として求めた。差はいずれも 0.013 pt で、許容差 1 pt 以内である。本来の格子の GeoTIFF は有効画素のある範囲で切られて ROI の全体を覆わないため、GeoTIFF の範囲内だけを分母にすると約 3 pt 高く出る（範囲外の画素を無効として数えて解消した）。記録は `data/output/native_grid_replacement/{20230707_032305,20241130_032336}/`（結果 CSV・`grid_check_{legacy,native}.json`）にある。集計に使ったスクリプトはリポジトリに保存していない。

### 2.2 分析の実行条件

主採用の観測の主結果と同じ条件で、衛星データのみ（全域）と衛星＋オープンGISデータの採用構成（変数セット `both`・建物高さ `mean`・水指数 `none`・GLC・WorldPop2020）を 30m で実行した。乱数シード 42・RF 300本・標本 10万件・ブロック 2,700m・5分割で、フィルタ条件・サンプリング・モデル設定は主採用の観測と同じである。分散0の列 `LULC_BARE_COV` は3観測とも除外された。**高温画素（[observation_selection.md](../02_methods/observation_selection.md) 8.4節。野焼き・火災と推定される植生地2か所 54画素を含む）は除外せず、そのまま使った**（他の2観測と同じく、外れ画素を除く処理をしていないため。研究者の決定）。

パラメータテーブル（`lst_*`・`idx_*`）は、032305 は 30・90・300 m、032336 は 30・300 m（旧格子の版があったスケール）を作り直した。旧格子の版は `data/output/params_legacy_epsg4326/hanoi/` へ退避した。032336 のデータセットと分析結果は従来の名前・出力先に上書きした（旧格子の版のデータセットは `data/output/datasets_legacy_epsg4326/`、標本 CSV は `data/output/samples_legacy_epsg4326/` へ退避。結果 JSON は Git の履歴にある）。032305 は、旧格子の版のデータセット・ランを過去の分析（全域・測量範囲の比較、水指数の扱いの比較など）が参照しているため、データセット名と出力先に `native_grid` を付けて分けた。

```bash
python -m src.analysis.urban_params --city hanoi --lst-file data/satellite/lst/2023/LST_Landsat8_20230707_032305Z.tif --satellite-file data/satellite/indices/2023/INDICES_Landsat8_20230707_032305Z.tif --scales 30 90 300
python -m src.analysis.urban_params --city hanoi --lst-file data/satellite/lst/2024/LST_Landsat8_20241130_032336Z.tif --satellite-file data/satellite/indices/2024/INDICES_Landsat8_20241130_032336Z.tif --scales 30 300
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario satellite_only --tables idx_20241130_032336 lst_20241130_032336 --name satellite_only_20241130_032336
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario limited --tables idx_20241130_032336 lst_20241130_032336 --name limited_20241130_032336
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario satellite_only --tables idx_20230707_032305 lst_20230707_032305 --name satellite_only_native_grid_20230707_032305
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario limited --tables idx_20230707_032305 lst_20230707_032305 --name limited_native_grid_20230707_032305
python -m src.analysis.analysis_rq3_satellite_only --dataset-path data/output/datasets/dataset_satellite_only_20241130_032336_hanoi_30m.gpkg --output-dir data/output/satellite_only_cellbased/20241130_032336 --scale 30 --random-state 42 --sample-size 100000 --block-size-m 2700 --cv-splits 5 --rf-trees 300
python -m src.analysis.analysis_rq3_limited --dataset-path data/output/datasets/dataset_limited_20241130_032336_hanoi_30m.gpkg --output-dir data/output/limited/20241130_032336 --scale 30 --random-state 42 --sample-size 100000 --block-size-m 2700 --cv-splits 5 --rf-trees 300 --variable-set both --building-height mean --population-source worldpop2020 --water-index none
python -m src.analysis.analysis_rq3_satellite_only --dataset-path data/output/datasets/dataset_satellite_only_native_grid_20230707_032305_hanoi_30m.gpkg --output-dir data/output/satellite_only_cellbased/20230707_032305_native_grid --scale 30 --random-state 42 --sample-size 100000 --block-size-m 2700 --cv-splits 5 --rf-trees 300
python -m src.analysis.analysis_rq3_limited --dataset-path data/output/datasets/dataset_limited_native_grid_20230707_032305_hanoi_30m.gpkg --output-dir data/output/limited/20230707_032305_native_grid --scale 30 --random-state 42 --sample-size 100000 --block-size-m 2700 --cv-splits 5 --rf-trees 300 --variable-set both --building-height mean --population-source worldpop2020 --water-index none
python -m src.analysis.compare_observations
```

### 2.3 数値の正本

| 内容 | ファイル |
|---|---|
| 032336 の衛星データのみ | `data/output/satellite_only_cellbased/20241130_032336/`（接頭辞 `dataset_satellite_only_20241130_032336_hanoi_30m`） |
| 032336 の衛星＋オープンGISデータ | `data/output/limited/20241130_032336/`（接頭辞 `dataset_limited_20241130_032336_hanoi_30m_both_bh_mean_wi_none`） |
| 032305 の衛星データのみ | `data/output/satellite_only_cellbased/20230707_032305_native_grid/`（接頭辞 `dataset_satellite_only_native_grid_20230707_032305_hanoi_30m`） |
| 032305 の衛星＋オープンGISデータ | `data/output/limited/20230707_032305_native_grid/`（接頭辞 `dataset_limited_native_grid_20230707_032305_hanoi_30m_both_bh_mean_wi_none`） |
| 3 観測の比較の集計 | `data/output/observation_comparison/`（`observation_metrics.csv`・`observation_feature_ranks.csv`・`observation_feature_ranks_wide.csv`・`observation_scenario_diff.csv`・`observation_comparison_results.json`） |

本ドキュメントの数値は上の集計結果から転記した。集計は [compare_observations.py](../../src/analysis/compare_observations.py) が行い、次の点を確かめてから集計する。

- 観測の識別子が `YYYYMMDD_HHMMSS` の形式で、各ランの入力データセットのファイル名に含まれる識別子と一致すること（観測の取り違えを防ぐ）
- シナリオ名が一致し、分析対象範囲が全域で、共通評価セルのランでないこと。衛星＋オープンGISデータは採用構成であること
- 6本のランの実行条件（`run_parameters`・LST の有効率の閾値・ブロック長・分割数）が一致すること
- 同じシナリオの中で、説明変数の集合が観測間で一致すること（分散0の列の除外が観測で違うと、変数の数が違うランの順位を並べることになるため）

**比較に使ったラン**:

| 観測 | 衛星データのみ | 衛星＋オープンGISデータ |
|---|---|---|
| 032358 | `satellite_only_cellbased/20220906_032358/`（7章の主結果） | `limited/20220906_032358/`（8章の主結果） |
| 032305 | `satellite_only_cellbased/20230707_032305_native_grid/` | `limited/20230707_032305_native_grid/` |
| 032336 | `satellite_only_cellbased/20241130_032336/` | `limited/20241130_032336/` |

032305 は、旧格子の版では全域・測量範囲の比較の全域ラン（`*_area_comparison/`。測量範囲の列を加えたデータセットによる）を使っていたが、本来の格子の版では 032336 と同じく測量範囲の列を持たないデータセットで実行した。測量範囲の列は全域のランの母数・標本に影響しない（全域のランは測量範囲で絞り込まない）。

**来歴**: 032305・032336 の4本と集計結果は、いずれも `provenance.git.dirty` が `false` で、入力のハッシュが新版のデータセット・ランと一致し、陳腐化チェック（`scripts/check_result_staleness.py`）で「最新」と判定された（2026-12-15）。実行条件（`run_parameters`・LST の有効率の閾値・分析対象範囲・変数の構成）は、旧格子の版のランと一致した。

---

## 3. 032336 の単独の結果

### 3.1 母数

| 段階 | 衛星データのみ | 衛星＋オープンGISデータ |
|---|---:|---:|
| データセットの行数 | 3,739,454 | 3,739,454 |
| マスク条件を満たす | 3,736,107 | 3,682,242 |
| LST が有効 | 3,509,231 | 3,463,372 |
| 説明変数がそろう（最終母数） | 3,508,992 | 3,462,895 |
| 標本 | 100,000 | 100,000 |
| Spatial CV のブロック数 | 512 | 511 |

- 説明変数の欠測による脱落は、衛星データのみで 239セル、衛星＋オープンGISデータで 477セルにとどまる
- 最終母数の LST は平均 24.99°C・標準偏差 2.02°C（衛星データのみ）、平均 25.00°C・標準偏差 2.01°C（衛星＋オープンGISデータ）である。この標準偏差は、本観測の RMSE と SHAP を割る分母に使う（他の観測の値との大小は比べない。1章）

### 3.2 モデル性能

| モデル | 評価 | 衛星データのみ R² | 衛星＋オープンGISデータ R² | 衛星データのみ RMSE ÷ LST の標準偏差 | 衛星＋オープンGISデータ RMSE ÷ LST の標準偏差 |
|---|---|---:|---:|---:|---:|
| RF | Spatial CV | 0.7362 | 0.8129 | 0.510 | 0.429 |
| Linear | Spatial CV | 0.6329 | 0.7385 | 0.603 | 0.506 |
| RF | ランダム分割 | 0.7434 | 0.8384 | 0.505 | 0.406 |
| Linear | ランダム分割 | 0.6377 | 0.7430 | 0.600 | 0.511 |

Spatial CV の RF R² の fold 間の標準偏差は、衛星データのみで 0.021、衛星＋オープンGISデータで 0.024 である。

### 3.3 変数重要度

| 順位 | 衛星データのみ（SHAP ÷ LST の標準偏差） | 衛星＋オープンGISデータ（SHAP ÷ LST の標準偏差） |
|---:|---|---|
| 1 | `NDBI` 0.431 | `NDBI` 0.501 |
| 2 | `NDVI` 0.341 | `ELEV_MEAN` 0.171 |
| 3 | `NDWI` 0.163 | `NTL_MEAN` 0.094 |
| 4 | — | `NDVI` 0.056 |
| 5 | — | `POP_DEN_WORLDPOP2020` 0.030 |
| 6 | — | `BUILD_DEN` 0.022 |
| 7 | — | `LULC_BUILT_COV` 0.019 |

- **`NDBI` がどちらのシナリオでも首位である。** Permutation 重要度（ランダム分割のテストデータでの R² の低下量）でも首位で、第2位も SHAP と同じ（衛星データのみは `NDVI`、衛星＋オープンGISデータは `ELEV_MEAN`）である
- 衛星＋オープンGISデータの第2位 `ELEV_MEAN` と第3位 `NTL_MEAN` の SHAP ÷ LST の標準偏差の差（0.077）は、SHAP の変動幅（0.04程度。4.1節）を超える。Permutation 重要度でも差が大きい（0.223 と 0.056）。このため `ELEV_MEAN` を第2位として扱う。Permutation 重要度の標本変動は測っていない
- 衛星＋オープンGISデータの第3・4位（`NTL_MEAN` と `NDVI`）は、SHAP ÷ LST の標準偏差の差が 0.038 で SHAP の変動幅より小さいため、この2変数の順位は読まない（Permutation 重要度でも 0.056 と 0.051 で近い）
- **衛星＋オープンGISデータで順位として読むのは第2位までとし、第3位以下の順位は解釈しない。** 第4位 `NDVI` と第5位 `POP_DEN_WORLDPOP2020` の差（0.026）も SHAP の変動幅より小さい。第5〜7位（0.030・0.022・0.019）は隣どうしの差が 0.008・0.003 で、第8位以下（`LULC_WATER_COV` 以下の7変数）は値自体が 0.012 以下である

---

## 4. 3 観測の比較

### 4.1 差の読み方（物差し）

差の大小は [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.5節と同じ物差しで読む。標本の入れ替わりだけによる変動は、R² で 0.003程度、SHAP 平均絶対値を LST の標準偏差で割った値で 0.04程度である（[limited_analysis_legacy_20230707.md](limited_analysis/limited_analysis_legacy_20230707.md) 2.1節の実測。旧採用の観測・衛星＋オープンGISデータで測った値）。観測間では母集団そのものが違うため、この物差しは**下限**として扱う。衛星データのみ（3変数）や、乾季の観測へ当てはめるのは外挿である。

### 4.2 モデル性能

| 指標 | シナリオ | 032358（雨季） | 032305（雨季） | 032336（乾季） |
|---|---|---:|---:|---:|
| 最終母数 | 衛星データのみ | 3,491,970 | 3,318,304 | 3,508,992 |
| 最終母数 | 衛星＋オープンGISデータ | 3,446,608 | 3,275,693 | 3,462,895 |
| RF R²（Spatial CV） | 衛星データのみ | 0.7524 | 0.6391 | 0.7362 |
| RF R²（Spatial CV） | 衛星＋オープンGISデータ | 0.8420 | 0.7556 | 0.8129 |
| Linear R²（Spatial CV） | 衛星データのみ | 0.6870 | 0.4824 | 0.6329 |
| Linear R²（Spatial CV） | 衛星＋オープンGISデータ | 0.7704 | 0.6444 | 0.7385 |
| RF の RMSE ÷ LST の標準偏差（Spatial CV） | 衛星データのみ | 0.494 | 0.598 | 0.510 |
| RF の RMSE ÷ LST の標準偏差（Spatial CV） | 衛星＋オープンGISデータ | 0.395 | 0.492 | 0.429 |
| Linear の RMSE ÷ LST の標準偏差（Spatial CV） | 衛星データのみ | 0.556 | 0.716 | 0.603 |
| Linear の RMSE ÷ LST の標準偏差（Spatial CV） | 衛星＋オープンGISデータ | 0.477 | 0.593 | 0.506 |

- **乾季の 032336 の説明力は、雨季の 032358 と 032305 の間にある。** 衛星＋オープンGISデータの RF R²（Spatial CV）は 032358 より 0.029 低く、032305 より 0.057 高い。衛星データのみでは 032358 との差が −0.016 と小さく、032305 より 0.097 高い。いずれも R² の標本変動（0.003程度）を超える
- 都心と郊外の LST 差を LST の標準偏差で割った値は、032336 が 0.14 と3観測で最も小さい（032358 は 1.10、032305 は 0.79。3観測に共通の有効画素で求めた値。[observation_selection.md](../02_methods/observation_selection.md) 8.4節。旧格子の版の GeoTIFF による選定の記録）が、説明力は最も低くはない
- R² の差の要因は切り分けていない（6章）

### 4.3 変数重要度（衛星データのみ）

| 変数 | SHAP の順位（032358 ／ 032305 ／ 032336） | SHAP ÷ LST の標準偏差（032358 ／ 032305 ／ 032336） | Permutation の順位（同） |
|---|---|---|---|
| `NDBI` | 1 ／ 1 ／ 1 | 0.567 ／ 0.432 ／ 0.431 | 1 ／ 1 ／ 1 |
| `NDVI` | 3 ／ 3 ／ 2 | 0.110 ／ 0.173 ／ 0.341 | 3 ／ 3 ／ 2 |
| `NDWI` | 2 ／ 2 ／ 3 | 0.131 ／ 0.209 ／ 0.163 | 2 ／ 2 ／ 3 |

- **`NDBI` の首位は、3観測・SHAP と Permutation のどちらでも変わらない**
- 032336 では `NDVI` が SHAP・Permutation とも第2位で、`NDWI` との SHAP ÷ LST の標準偏差の差は 0.178 と SHAP の変動幅（0.04程度）を超える。雨季の2観測では `NDWI` が第2位・`NDVI` が第3位で順位はそろうが、両者の差が 0.021・0.037 と変動幅より小さく、順位を読まないとしていた（[satellite_only_analysis_results_cellbased.md](satellite_only_analysis_results_cellbased.md) 7.5節）。ただし `NDVI` と `NDWI` は VIF が危険水準を超える共線な組であり（同 7.4節）、SHAP は相関する変数の間で寄与を分け合うため、2変数の寄与の分け方の違いを個別の物理的な効果として読まない

### 4.4 変数重要度（衛星＋オープンGISデータ）

| 変数 | SHAP の順位（032358 ／ 032305 ／ 032336） | SHAP ÷ LST の標準偏差（032358 ／ 032305 ／ 032336） | Permutation の順位（同） |
|---|---|---|---|
| `NDBI` | 1 ／ 1 ／ 1 | 0.418 ／ 0.308 ／ 0.501 | 1 ／ 1 ／ 1 |
| `LULC_BUILT_COV` | 2 ／ 2 ／ 7 | 0.140 ／ 0.186 ／ 0.019 | 5 ／ 5 ／ 7 |
| `ELEV_MEAN` | 3 ／ 4 ／ 2 | 0.130 ／ 0.136 ／ 0.171 | 2 ／ 3 ／ 2 |
| `POP_DEN_WORLDPOP2020` | 4 ／ 3 ／ 5 | 0.125 ／ 0.142 ／ 0.030 | 4 ／ 2 ／ 5 |
| `NDVI` | 5 ／ 5 ／ 4 | 0.082 ／ 0.092 ／ 0.056 | 3 ／ 4 ／ 4 |
| `NTL_MEAN` | 6 ／ 6 ／ 3 | 0.058 ／ 0.060 ／ 0.094 | 6 ／ 6 ／ 3 |
| `BUILD_DEN` | 12 ／ 12 ／ 6 | 0.002 ／ 0.003 ／ 0.022 | 11 ／ 10 ／ 6 |

表は 032358 の SHAP の上位6変数と、032336 で第6位に入った `BUILD_DEN` に限った。全14変数は `observation_feature_ranks_wide.csv` にある。

- **`NDBI` の首位は、3観測・SHAP と Permutation のどちらでも変わらない。** 032336 の SHAP ÷ LST の標準偏差（0.501）は雨季の2観測（0.418・0.308）より大きい
- **雨季の2観測では、SHAP の上位6変数の顔ぶれが一致する。** 順位の違いは第3・4位（`ELEV_MEAN` と `POP_DEN_WORLDPOP2020`）の入れ替わりだけで、両変数の差は 032358 で 0.004、032305 で 0.006 と SHAP の変動幅より小さく、観測の違いを示すものではない（032358 の全域では、格子を出し直したときにも評価セルの有無でも入れ替わる順位である。[limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.5節）
- **雨季の2観測で第2〜4位にあった `LULC_BUILT_COV` と `POP_DEN_WORLDPOP2020` は、032336 で寄与が小さくなった。** SHAP ÷ LST の標準偏差は 032358 からそれぞれ 0.121・0.095 下がり、SHAP の変動幅（0.04程度）を超える。032336 での順位（第7・5位）そのものは、3.3節のとおり解釈しない
- **`ELEV_MEAN` は SHAP ÷ LST の標準偏差が雨季の2観測で 0.130・0.136、032336 で 0.171 である。** 032336 での増加（032358 から 0.042）は SHAP の変動幅と同程度で、寄与が大きくなったとは読まない。032336 で第2位に上がったのは、主に上位の2変数が下がったためである。Permutation では 032358 と 032336 で第2位、032305 で第3位である
- `NTL_MEAN`（第6位 → 第3位）と `BUILD_DEN`（第12位 → 第6位）も順位が上がったが、SHAP ÷ LST の標準偏差の増加は 0.037・0.020 で、SHAP の変動幅より小さく、順位の変化として読まない
- `LULC_BUILT_COV` が下がり `NDBI` が上がったことは、建物・不透水面に関わる情報の寄与が、土地被覆の面積率から分光指数へ移ったように見える。SHAP は相関する変数の間で寄与を分け合うため、乾季に都市域の寄与そのものが小さくなったとは読まない。乾季に分光指数の側で何が変わったか（収穫後の裸地の NDBI など）は確かめていない（**未確認**）

### 4.5 シナリオ間の差（参考値）

| 指標（衛星＋オープンGISデータ − 衛星データのみ） | 032358 | 032305 | 032336 |
|---|---:|---:|---:|
| RF R²（Spatial CV） | +0.090 | +0.117 | +0.077 |
| Linear R²（Spatial CV） | +0.083 | +0.162 | +0.106 |
| RF の RMSE ÷ LST の標準偏差（Spatial CV） | −0.099 | −0.107 | −0.081 |
| 最終母数 | −45,362 | −42,611 | −46,097 |

RMSE ÷ LST の標準偏差は、各シナリオの最終母数の LST の標準偏差で割った値の差である。分母はシナリオでわずかに違う（衛星データのみ ／ 衛星＋オープンGISデータの順に、032358 で 2.652 ／ 2.639°C、032305 で 2.517 ／ 2.499°C、032336 で 2.023 ／ 2.014°C）。

**この差は参考値であり、RQ3 の上乗せ効果の推定には使わない。** 2つのシナリオは最終母数が4万セル余り違い、評価するセルと fold が一致しない。032358 では両シナリオに共通する評価セルと fold で比べた結果が主結果である（[limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.6節）が、032305 と 032336 では共通評価セルでの比較を行っていない。この表で言えるのは、3観測とも衛星＋オープンGISデータの R² が衛星データのみを上回るという向きまでである。

---

## 5. 結果のまとめ

- **`NDBI` は、3観測・2シナリオ・SHAP と Permutation のすべてで首位である。** 3観測の範囲では、観測と重要度の指標を変えても首位は変わらなかった
- **乾季の 032336 では、衛星＋オープンGISデータの第2位以下の構成が雨季と違う。** `LULC_BUILT_COV` と `POP_DEN_WORLDPOP2020` の寄与が変動幅を超えて小さくなり、`ELEV_MEAN` が第2位になった。雨季の2観測では SHAP の上位6変数の顔ぶれが一致し、違いは変動幅より差の小さい第3・4位の入れ替わりだけだった
- **説明力は乾季の 032336 が雨季の2観測の間にある。** 都心と郊外の LST 差を標準偏差で割った値が3観測で最も小さい乾季の観測でも、R² は3観測で最も低くはない
- 以上の3点は、旧格子の版で比べたときと同じである（7章）

---

## 6. 読み方と限界

- **母集団の違いと観測条件の違いを切り分けていない。** 観測ごとに最終母数が違い（032305 は他の2観測より17万〜19万セル少ない）、欠けているセルの性格によって説明しやすさが変わりうる。観測条件（季節・都心と郊外の LST 差）の違いとあわせて、R² と重要度の差の要因は分離できていない。切り分けには、3観測に共通するセルへ限定した評価が要る（本ドキュメントでは行っていない）
- **観測年と都市構造データの時点のずれが観測ごとに違う。** 説明変数のデータの時点は、人口 2020年、建物の輪郭 2021〜2023年ごろ（高さは 2019年ごろの画像による。推定）、土地被覆 2022年、夜間光 2023年、道路 2026年である（[論文第2章 2.3節](../../thesis/chapters/02_study_area_data/03_open_gis_data.md)）。観測年は 032358 が 2022年、032305 が 2023年、032336 が 2024年で、データの時点とのずれは観測ごとに異なる。乾季の 032336 で都市構造の変数の順位が下がったことに、このずれがどの程度効いているかは確かめていない
- **032336 には野焼き・火災と推定される高温画素が含まれる。** 除外せずに使った（2.2節）。画素単位の平均 + 6σ（37.2°C）を超える 30m のセルは、衛星＋オープンGISデータのデータセットで `LST_VALID_RATIO` が 0.5以上のセル（3,510,960セル。マスク条件を課す前）のうち 123セル（0.0035%）で、標本 10万件に入ったのは衛星データのみ・衛星＋オープンGISデータとも2セルである（旧格子の版では 3,510,596セルのうち 118セル、標本では1セル・2セル）。この中には埋立地・工場の屋根のセルも含まれる。これらの件数は、データセットと標本の CSV から LST が 37.2°C を超えるセルを数えた一時集計によるもので、集計に使ったスクリプトはリポジトリに保存していない。標本に占める割合は小さいが、結果への影響を除外して比べたことはない（**未確認**）
- **シナリオ間の差は参考値である**（4.5節）
- **単一の乱数シードによる。** 観測ごとに1本のランであり、観測間の差の物差しは他の観測・構成で測った標本変動の外挿である（4.1節）
- **Permutation 重要度はランダム分割のテストデータで測った値である。** 空間的に分けた評価での重要度ではない

---

## 7. 旧格子の版との違い

3観測とも旧格子の版（EPSG:4326 へ最近傍法で再サンプリングした GeoTIFF による）で比べていた当初の結果と、本来の格子の版の結果を比べる。旧格子の版の集計（`data/output/observation_comparison/`）と 032336 のランの結果 JSON は Git の履歴（作り直す前のコミット）にあり、032305 の旧格子の版のランは `*_area_comparison/` に残っている。差は本来の格子の版 − 旧格子の版で読む。

| 指標 | シナリオ | 032358 | 032305 | 032336 |
|---|---|---|---|---|
| 最終母数 | 衛星データのみ | 3,491,872 → 3,491,970 | 3,317,260 → 3,318,304 | 3,508,803 → 3,508,992 |
| 最終母数 | 衛星＋オープンGISデータ | 3,446,551 → 3,446,608 | 3,274,657 → 3,275,693 | 3,462,748 → 3,462,895 |
| RF R²（Spatial CV） | 衛星データのみ | 0.7475 → 0.7524 | 0.6302 → 0.6391 | 0.7365 → 0.7362 |
| RF R²（Spatial CV） | 衛星＋オープンGISデータ | 0.8392 → 0.8420 | 0.7531 → 0.7556 | 0.8062 → 0.8129 |
| Linear R²（Spatial CV） | 衛星データのみ | 0.6855 → 0.6870 | 0.4821 → 0.4824 | 0.6318 → 0.6329 |
| Linear R²（Spatial CV） | 衛星＋オープンGISデータ | 0.7652 → 0.7704 | 0.6439 → 0.6444 | 0.7369 → 0.7385 |

- **R² の変化は −0.0003〜+0.0089 で、観測間の差（0.016〜0.20）より小さい。** 3観測の説明力の並び（032358 ＞ 032336 ＞ 032305）と、3観測とも衛星＋オープンGISデータが衛星データのみを上回ることは変わらない
- **変数重要度の首位（`NDBI`）は変わらない。** 変わったのは、変動幅より差の小さい順位である。主なものは次のとおりで、このほか寄与の小さい第8位以下の変数の順位も入れ替わった（全変数は `observation_feature_ranks.csv`）
  - SHAP: 衛星＋オープンGISデータでは、032358 の第3・4位（`POP_DEN_WORLDPOP2020`・`ELEV_MEAN` → `ELEV_MEAN`・`POP_DEN_WORLDPOP2020`）、032336 の第6・7位（`LULC_BUILT_COV`・`BUILD_DEN` → `BUILD_DEN`・`LULC_BUILT_COV`）が入れ替わった。衛星データのみでは、032305 の `NDVI` と `NDWI` が入れ替わった
  - Permutation（衛星＋オープンGISデータ）: 032358 では `LULC_BUILT_COV` が第3位 → 第5位、`NDVI` が第4位 → 第3位、`POP_DEN_WORLDPOP2020` が第5位 → 第4位になった。032305 では第2・3位（`ELEV_MEAN`・`POP_DEN_WORLDPOP2020`）が、032336 では第3・4位（`NDVI`・`NTL_MEAN`）が入れ替わった
- **このため、旧格子の版で述べていた次の4点は成り立たなくなった。**
  - 「雨季の2観測で SHAP の第6位までの順位が一致する」は、上位6変数の顔ぶれの一致と第3・4位の入れ替わりに改めた（4.4節）
  - 「`ELEV_MEAN` の SHAP ÷ LST の標準偏差は3観測とも 0.12〜0.14 でほぼ変わらない」（旧格子の版では 0.122・0.135・0.130）は、032336 が 0.171 となり、増加は変動幅と同程度とする記述に改めた（同節）
  - 「`ELEV_MEAN` は Permutation で3観測とも第2位」は、032305 で第3位（第2位は `POP_DEN_WORLDPOP2020`）となった（同節）
  - 「032336 の衛星＋オープンGISデータの第3・4位（`NTL_MEAN` と `NDVI`）は Permutation では順位が逆になる」は、新版では SHAP と同じ順位となった（3.3節）
- 032336 の `ELEV_MEAN` と `NTL_MEAN` の差は 0.030 → 0.077 となり、第2位として扱う根拠が Permutation 重要度だけでなく SHAP の差にもなった（3.3節）
- 最終母数は 57〜1,044 セル増えた。032305 の衛星データのみでは、LST が有効なセルが 3,337,319 → 3,337,681（+362）、説明変数がそろうセルが 3,317,260 → 3,318,304（+1,044）で、LST と分光指数のテーブルを作り直したことによる。マスク条件を満たすセル（3,736,107）は変わらず、旧格子の版のランが測量範囲の列を持つデータセットによることは母数に影響していない。どのセルが入れ替わったかは数えていない
