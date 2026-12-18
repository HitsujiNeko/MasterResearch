# LST・分光指数の本来の格子での出力し直しと旧版との比較 結果

**最終更新**: 2026-12-18  
**関連ドキュメント**: [gee_calc_LST.md](../02_methods/gee_calc_LST.md), [observation_selection.md](../02_methods/observation_selection.md) 8.4節・9.2節, [analysis_workflow.md](../02_methods/analysis_workflow.md), [lst_emissivity_sensitivity_results.md](lst_emissivity_sensitivity_results.md), [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md), [survey_area_comparison_results.md](survey_area_comparison_results.md), [rq2_scale_area_results.md](rq2_scale_area_results.md), [spatial_cv_design_results.md](spatial_cv_design_results.md), [observation_air_temperature_comparison.md](observation_air_temperature_comparison.md), [observation_comparison_results.md](observation_comparison_results.md), [gis_data_water.md](../01_planning/gis_data/gis_data_water.md)  
**対象RQ**: RQ1〜RQ3 に共通する入力（目的変数 `LST` と分光指数）の作り直し  
**前提知識**: 正準グリッドと `cell_id`、`urban_params` によるラスタの集計（`Resampling.average`）

---

## 1. 位置づけ

主採用の観測 `2022-09-06T03:23:58`（032358）の LST・分光指数は、これまで GEE から EPSG:4326（0.000269° の格子）へ
**最近傍法で再サンプリング**して出力していた。Landsat の本来の格子（UTM 48N の 30 m）と画素の大きさが合わないため、
一部の画素が隣へ複製されていた（NDVI で東西に隣り合う画素の 6.62% が同じ値）。

本ドキュメントは、この観測を Landsat の本来の格子（EPSG:32648・30 m、GEE 側の再サンプリングなし）で出力し直し、
パラメータテーブル（`lst_*`・`idx_*`）を新版に置き換えた結果と、旧版とのセルの値の違いを記録する。
分析の格子（EPSG:5897 の正準グリッド）と `cell_id` は変わらない。本来の格子の GeoTIFF から解析格子への
集計は、他のラスタと同じく `urban_params` の `Resampling.average` で 1 回だけ行う。

置き換えの対象は、はじめは主採用の観測だけだった。のちに、観測の比較
（[observation_comparison_results.md](observation_comparison_results.md)）に用いる比較用の2観測
`2023-07-07T03:23:05`（032305）・`2024-11-30T03:23:36`（032336）も同じ手順で置き換え、3観測とも本来の格子の版にそろえた（10章）。
観測の選定で比べたその他の観測の GeoTIFF・テーブルは、選定の記録として旧格子のまま残す。

> **データセット・分析結果の状態**: パラメータテーブルに続いて、データセット（`data/output/datasets/`）、
> 共通評価セル、RQ1〜RQ3 の主結果（衛星データのみ・衛星＋オープンGISデータの通常ラン、全域・測量範囲の比較、
> 共通評価セルでのシナリオ比較と 20 シードの反復評価、RQ2 の全ランと集計）を新版で作り直した（6章・7章）。
> 続いて、主結果に付随する分析（水域の指標を NDWI にしたランとその比較、水域率の感度分析、水域データの一致度、
> 放射率の感度分析、Spatial CV の設計、観測の LST と気温の比較）も新版で作り直した（9章）。
> 観測の比較と、比較用の2観測を使う気温との比較は、比較用の2観測を置き換えた後に作り直した（10章）。

## 2. 実施したこと

1. 出力スクリプトに、本来の格子で出力する選択肢 `--native-grid` を加えた（[gee_calc_LST.md](../02_methods/gee_calc_LST.md)）。
   格子は SR の反射バンド（`SR_B4`）の投影から取り、TOA の熱赤外（`B10`）の格子と一致しなければ出力しない
2. 主採用の観測の LST（NDVI 版）・分光指数（NDVI・NDBI・NDWI・MNDWI）、放射率の感度分析用の NDVI 版・EM0 版の
   LST と放射率を、本来の格子で GEE から Google Drive へ出力した（6 ファイル）
3. 出力した GeoTIFF の格子と隣接画素の一致率を、旧版と比べた（3章）
4. 旧版の GeoTIFF とテーブルを退避し、新版を同じ場所・同じ名前で配置して、`urban_params` でテーブルを作り直した
   （30・90・300 m。EM0 版は 30 m）
5. 旧版・新版のテーブルを `cell_id` で突き合わせ、列ごとの差を比べた（4章・5章）

## 3. 出力した GeoTIFF の格子

SR（`SR_B4`）と TOA（`B10`）の格子は一致し、出力は止まらなかった。GEE が返した SR の格子は
EPSG:32648・30 m・原点 (436785, 2512515) である。

| 項目 | 旧版 | 新版 |
|---|---|---|
| 座標系 | EPSG:4326 | EPSG:32648 |
| 画素の大きさ | 0.000269°（約 28〜30 m） | 30 m |
| 原点（左上） | (105.28803°, 21.38547°) | (529905, 2365005)。SR の格子の原点から東へ 3,104 画素・南へ 4,917 画素で、格子に乗っている |
| 画素数（幅 × 高さ） | 2,717 × 3,047 | 2,537 × 2,677 |

6 ファイルとも同じ格子である。探索スクリプトで出力した LST と、感度分析用のスクリプトで出力した NDVI 版の LST は、
バイト単位で同一だった（SHA-256 が一致。`diff_extremes.json`）。新版の LST の値域は、GeoTIFF の中で値を持つ画素（雲などのマスクと ROI での切り取りの後の有効画素、
3,492,758 画素）について 23.0〜52.87 °C（平均 32.21 °C）で、
[observation_selection.md](../02_methods/observation_selection.md) 8.4節の旧版の最大値（52.86〜52.87 °C）と同程度である。

**隣接画素の一致率**: 東西・南北に隣り合う画素の組のうち、両方が有効な組を母数とし、値が完全に一致する組の割合を数えた。

| バンド | 旧版 東西 | 旧版 南北 | 新版 東西 | 新版 南北 |
|---|---:|---:|---:|---:|
| NDVI・NDBI・NDWI・MNDWI（4 バンドとも同じ） | 6.62% | 0.57% | 0.00% | 0.00% |
| LST（NDVI 版） | 1.34% | 0.18% | 0.01% | 0.01% |
| LST（EM0 版） | 1.47% | 0.36% | 0.15% | 0.15% |
| 放射率（NDVI 版） | 9.70% | 5.20% | 4.74% | 4.77% |
| 放射率（EM0 版） | 78.26% | 78.15% | 76.65% | 77.96% |

最近傍法による複製は、新版ではなくなった。新版の放射率に残る一致は、NDVI 版では放射率の上限（0.990）での頭打ち、
EM0 版では元の ASTER GEDv3 が 100 m の粗い格子であることによると考えられる（**推定**。一致率だけからは原因を特定できない）。旧版の LST の一致率が分光指数より低い理由
（同じ最近傍法なら同じ程度に複製されるはずである）は確かめていない（**未確認**）。

## 4. セルの値の比較

旧版・新版のテーブルを `cell_id` で突き合わせた。差は新版 − 旧版で、両方が有効なセルについて求めた。
`cell_id` の集合と件数は、全スケールで旧版と一致した（30 m 3,739,454・90 m 417,694・300 m 38,235）。

| 解像度 | 列 | 両方が有効なセル | 有効→無効 | 無効→有効 | 相関係数 | 差の標準偏差 | 差の絶対値の平均 | 差の 1% 点 | 差の 99% 点 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 30 m | LST | 3,496,724 | 303 | 361 | 0.9983 | 0.157 °C | 0.103 °C | −0.457 °C | 0.451 °C |
| 30 m | NDVI | 3,497,518 | 301 | 294 | 0.9875 | 0.037 | 0.023 | −0.111 | 0.112 |
| 30 m | NDBI | 3,497,518 | 301 | 294 | 0.9838 | 0.028 | 0.019 | −0.082 | 0.081 |
| 30 m | NDWI | 3,497,518 | 301 | 294 | 0.9876 | 0.033 | 0.019 | −0.103 | 0.103 |
| 30 m | MNDWI | 3,497,518 | 301 | 294 | 0.9876 | 0.039 | 0.021 | −0.136 | 0.135 |
| 90 m | LST | 390,590 | 33 | 40 | 0.9989 | 0.125 °C | 0.082 °C | −0.366 °C | 0.360 °C |
| 90 m | NDVI | 390,660 | 34 | 33 | 0.9960 | 0.020 | 0.013 | −0.059 | 0.059 |
| 300 m | LST | 35,743 | 5 | 3 | 0.9995 | 0.074 °C | 0.049 °C | −0.209 °C | 0.201 °C |
| 300 m | NDVI | 35,748 | 5 | 4 | 0.9991 | 0.009 | 0.005 | −0.022 | 0.022 |

- 差の平均の絶対値はすべての列で 0.0004 未満（LST は最大で 300 m の −0.00035 °C）であり、全体の平均では系統的なずれは見られない
  （局所的な差の分布は 5章）
- 差の広がりは解像度を粗くするほど小さくなる。複製による誤差は隣のセルとの間で打ち消し合うためと考えられる（**推定**）
- 有効・無効が入れ替わるセルは、30 m でも 595〜664 件（全セルの 0.02%）である
- 30 m の LST の差が 1 °C を超えるセルは 2,160 件（両方が有効なセルの 0.06%）、3 °C を超えるセルは 5 件、
  5 °C を超えるセルは 1 件（+5.4 °C）である（件数と上位のセルは `diff_extremes.json`）
- `LST_VALID_RATIO` の差の 1%〜99% 点は、30 m・90 m ではすべて 0、300 m でも −0.006〜0.010 で、値が変わるのは有効域の境界の一部のセルに限られる
- NDBI・NDWI・MNDWI の 90 m・300 m、`LST_VALID_RATIO` の全解像度の値は、数値の正本（下記の CSV）に載せている

**EM0 版の LST（30 m）**: 相関係数 0.9983、差の標準偏差 0.147 °C、差の絶対値の平均 0.094 °C で、NDVI 版と同程度である。
ただし差が 5 °C を超えるセルが 13 件あり、最大は旧版 69.7 °C → 新版 41.4 °C だった（`diff_extremes.json`）。EM0 版の放射率は ASTER GEDv3
（100 m）から取り、0.48 程度の低い値の画素を含む。この画素がどの位置に当たるかが格子の変更でずれたためと考えられる（**推定**）。
EM0 版は放射率の感度分析の対照であり、主結果には用いない。

## 5. 差の空間分布

30 m の差を、`cell_id` の行・列から並べ直して地図にした（`main_diff_map_30m_LST.png`・`main_diff_map_30m_NDVI.png`。色の範囲は LST ±3 °C、NDVI ±0.2）。

- 差の大きいセルは、紅河の両岸、水田と集落の境目など、値が急に変わる境界に線状に集まっている。値が一様な場所では差はほぼ 0 である
- 全体に薄い縞模様が見える。旧版の最近傍法による複製が一定の間隔で起きていたことを反映していると考えられる（**推定**）

## 6. データセットと共通評価セルの作り直し

新版のテーブルからデータセット 8 個（全域 30 m の 2 シナリオ、測量範囲の列を加えた 30・90・300 m の 2 シナリオ）を
作り直し、共通評価セル（全域・測量範囲）を作り直した。旧版のデータセットは `data/output/datasets_legacy_epsg4326/` に
退避した（Git 管理外）。データセットの行数は旧版と同じである。

共通評価セルの4構成の有効母集団と共通集合（`LST_VALID_RATIO` が 0.5 以上などの条件を満たすセル）は、
有効・無効が入れ替わるセル（4章）の分だけ変わった。

| 範囲 | 構成 | 旧版 | 新版 | 外れたセル | 加わったセル |
|---|---|---:|---:|---:|---:|
| 全域 | 衛星データのみ | 3,491,872 | 3,491,970 | 624 | 722 |
| 全域 | 衛星＋オープンGISデータ（WorldPop2020） | 3,446,551 | 3,446,608 | 355 | 412 |
| 全域 | 共通集合 | 3,422,216 | 3,422,243 | 327 | 354 |
| 測量範囲 | 衛星データのみ | 111,278 | 111,292 | 2 | 16 |
| 測量範囲 | 衛星＋オープンGISデータ（WorldPop2020） | 110,376 | 110,386 | 2 | 12 |
| 測量範囲 | 共通集合 | 110,376 | 110,386 | 2 | 12 |

共通集合からシード 42 で抽出する 10 万件の評価セルは、全域では旧版と 3,060 件（3.06%）しか重ならず、
ほぼ全件が入れ替わった。抽出は `cell_id` の昇順に並べた共通集合の中の位置で行うため、母集団にセルが数百件
増減するだけで、選ばれるセルが入れ替わるためである。測量範囲では共通集合の 9 割以上を抽出するため、
96,788 件（96.8%）が重なった。全域の評価セルを使う結果（7.2節）の新旧の差には、値の変化と標本の入れ替わりの
両方が含まれる。外れた・加わったセルの位置と、有効・無効が入れ替わった理由は確かめていない（**未確認**。
有効域の境界で `LST_VALID_RATIO` が閾値をまたいだセルと考えられる）。

## 7. 分析結果の新旧比較

各ランは、旧版の結果 JSON に記録された実行条件（データセット・分析範囲・解像度・サンプル数・乱数シード・
CV の分割数とブロックの大きさ・評価セル）のまま、同じ出力先に再実行した。80 本すべてで、新旧の実行条件が一致し、
結果 JSON の来歴（コードの未コミットの変更なし・入力の SHA-256 が新しいデータセットと一致）を確かめた。
差は新版 − 旧版である。R² は Spatial CV の fold の平均、SHAP の順位は平均絶対 SHAP の降順（1 が最大）である。

### 7.1 RQ1・RQ3 の主なラン（30 m）

| シナリオ | 範囲 | 評価セル | RF の R² | MLR の R² | SHAP の上位3変数（旧版 → 新版） |
|---|---|---|---|---|---|
| 衛星データのみ | 全域 | なし | 0.7475 → 0.7524 | 0.6855 → 0.6870 | NDBI・NDWI・NDVI（変わらない） |
| 衛星データのみ | 全域 | あり | 0.7528 → 0.7547 | 0.6935 → 0.6938 | NDBI・NDWI・NDVI（変わらない） |
| 衛星データのみ | 測量範囲 | なし | 0.8311 → 0.8269 | 0.7819 → 0.7832 | NDBI・NDVI・NDWI（変わらない） |
| 衛星データのみ | 測量範囲 | あり | 0.7710 → 0.7762 | 0.7110 → 0.7189 | NDBI・NDVI・NDWI（変わらない） |
| 衛星＋オープンGISデータ | 全域 | なし | 0.8392 → 0.8420 | 0.7652 → 0.7704 | NDBI・LULC_BUILT_COV・POP_DEN_WORLDPOP2020 → NDBI・LULC_BUILT_COV・ELEV_MEAN |
| 衛星＋オープンGISデータ | 全域 | あり | 0.8399 → 0.8386 | 0.7662 → 0.7661 | NDBI・LULC_BUILT_COV・ELEV_MEAN → NDBI・LULC_BUILT_COV・POP_DEN_WORLDPOP2020 |
| 衛星＋オープンGISデータ | 測量範囲 | なし・あり | 0.8519 → 0.8548 | 0.8494 → 0.8517 | LULC_BUILT_COV・NDBI・POP_DEN_WORLDPOP2020 → **NDBI**・LULC_BUILT_COV・POP_DEN_WORLDPOP2020 |

- 表の RF の R² の変化は −0.004〜+0.005、MLR の R² の変化は −0.0001〜+0.008 で、衛星データのみの変数の順位は全く変わらない
- 衛星＋オープンGISデータの測量範囲では、1位と2位が入れ替わり、1位が `LULC_BUILT_COV` から `NDBI` になった
  （評価セルの有無で結果は同じ。旧版でも同じだった）
- 衛星＋オープンGISデータの全域では、3位の `POP_DEN_WORLDPOP2020` と `ELEV_MEAN` が入れ替わった（評価セルの有無で逆向き）。
  順位の Spearman 相関は 0.94〜0.99 である

### 7.2 共通評価セルでのシナリオ比較と反復評価

衛星＋オープンGISデータ − 衛星データのみ の差（数値の正本は `evaluation_comparison.csv`）。区間は反復評価では
反復 k 分割の補正後の 95% 区間、1回の比較では fold の差の補正後の 95% 区間である。

| 範囲 | 比較 | 指標 | 旧版 | 新版 | 新版の区間 |
|---|---|---|---:|---:|---|
| 全域 | 1回（シード42） | RF の R² の差 | 0.0871 | 0.0839 | 0.0746〜0.0932 |
| 全域 | 20 シードの反復 | RF の R² の差 | 0.0861 | 0.0828 | 0.0761〜0.0895 |
| 全域 | 20 シードの反復 | MLR の R² の差 | 0.0739 | 0.0715 | 0.0564〜0.0865 |
| 測量範囲 | 1回（シード42） | RF の R² の差 | 0.0808 | 0.0786 | 0.0056〜0.1515 |
| 測量範囲 | 20 シードの反復 | RF の R² の差 | 0.0765 | 0.0731 | 0.0365〜0.1098 |
| 測量範囲 | 20 シードの反復 | MLR の R² の差 | 0.1338 | 0.1288 | 0.0764〜0.1812 |

- 6 指標（MLR・RF の R²・RMSE・MAE）× 2 範囲 × 2 比較の 24 項目すべてで、差の向きは変わらず、
  旧版の差は新版の区間に入る。差の変化は最大で 0.014（測量範囲の MLR の RMSE）である
- 差の絶対値は 24 項目すべてで少し縮んだ（R² の差で 0.0005〜0.0055）。全域では評価セルがほぼ入れ替わっている（6章）ため、
  値の変化と標本の入れ替わりのどちらによるかは分けられない

### 7.3 RQ2 のラン

RQ2 の全ラン（解像度 × 範囲の主ラン、ブロック 13.5 km、シード 43〜51、母数をそろえたラン）を作り直した。
ブロックの基準を満たさないランは 0 本で、旧版と同じである。非空ブロック数は、80 本のうち全域 30 m・90 m の 8 本
（RQ1・RQ3 のランを含む）で 1〜2 個変わった。

| シナリオ | 範囲 | RF の R²（30 m） | RF の R²（90 m） | RF の R²（300 m） | 1位の変数 |
|---|---|---|---|---|---|
| 衛星データのみ | 全域 | 0.7475 → 0.7524 | 0.8089 → 0.8114 | 0.8607 → 0.8609 | NDBI（全解像度で変わらない） |
| 衛星データのみ | 測量範囲 | 0.8311 → 0.8269 | 0.8350 → 0.8367 | 0.8987 → 0.8942 | NDBI（全解像度で変わらない） |
| 衛星＋オープンGISデータ | 全域 | 0.8392 → 0.8420 | 0.8751 → 0.8792 | 0.9062 → 0.9062 | NDBI（全解像度で変わらない） |
| 衛星＋オープンGISデータ | 測量範囲 | 0.8519 → 0.8548 | 0.8901 → 0.8914 | 0.9246 → 0.9225 | 30 m は LULC_BUILT_COV → **NDBI**、90・300 m は LULC_BUILT_COV のまま |

- シード 43〜51 の測量範囲のランでも、衛星＋オープンGISデータの 30 m は 9 本すべてで1位が `LULC_BUILT_COV` から
  `NDBI` に変わった。シード 42 と合わせ、30 m の測量範囲では新版の 10 シードの1位が `NDBI` にそろう
  （旧版では 10 シードとも `LULC_BUILT_COV`）。順位の Spearman 相関は 0.96 以上である
- シードのランの R² の変化は、30 m で衛星データのみ −0.022〜+0.036・衛星＋オープンGISデータ −0.003〜+0.011 で、
  90・300 m では ±0.006 以内である
- ブロック 13.5 km のランの R² の変化は 0.0002〜0.0230（最大は衛星データのみの 90 m）で、1位は全件 `NDBI` のままである
- 300 m の有効セル数が旧版と同じため、母数をそろえたラン（30 m を 300 m の有効セル数に抽出）のサンプル数は
  旧版と同じ（衛星データのみ 34,962・衛星＋オープンGISデータ 34,897）で、R² は 0.7461 → 0.7540・0.8337 → 0.8361 である
- 衛星データのみのランは、80 本の比較のうち全件で変数の順位が旧版と同じである

### 7.4 まとめ

- 衛星＋オープンGISデータが衛星データのみより説明力が高いという RQ3 の結論の向きと大きさは、新版でも変わらない
- 衛星データのみの変数の順位（`NDBI` が1位）は、すべてのランで変わらない
- 結論に関わる変化は、衛星＋オープンGISデータの測量範囲 30 m で1位が `LULC_BUILT_COV` から `NDBI` に替わったことである。
  旧版で「測量範囲では `LULC_BUILT_COV` が1位」としていた記述は見直しが要る。90・300 m では `LULC_BUILT_COV` が1位のままなので、
  測量範囲では解像度によって1位が変わることになる
- 新版の値が旧版の値より正しいとまでは言えない。新版は最近傍法による複製（3章）を含まない点で、入力の作り方として
  適切である

## 8. 数値の正本とファイル

すべて `data/output/native_grid_replacement/20220906_032358/` にある（Git 管理）。

| ファイル | 内容 |
|---|---|
| `gee_search_satellite_data_results.csv` | LST・分光指数の出力時の結果 CSV（格子の列 `native_grid_crs`・`native_grid_transform` を含む） |
| `export_tasks.json` | 放射率の感度分析用（NDVI 版・EM0 版）の出力タスクの一覧と格子 |
| `grid_check_legacy.json`・`grid_check_native.json` | 旧版・新版の GeoTIFF の格子・値域・隣接画素の一致率 |
| `main_cell_comparison.{csv,json}` | 30・90・300 m の `lst_*`・`idx_*` の比較（数値の正本） |
| `em0_cell_comparison.{csv,json}` | EM0 版の `lst_*`（30 m）の比較 |
| `main_diff_map_30m_{LST,NDVI}.png`・`em0_diff_map_30m_LST.png` | 30 m の差の地図 |
| `selfcheck_cell_comparison.{csv,json}` | 比較の手順の妥当性の確認。旧版どうしを比べ、全スケール・全列で差が 0、有効・無効の入れ替わりが 0 になった |
| `diff_extremes.json` | 30 m の LST（主結果・EM0 版）の差の絶対値が 1・3・5 °C を超えるセルの件数と上位 20 セル、新版の GeoTIFF 6 ファイルの SHA-256 |
| `evaluation_population_comparison.{csv,json}` | 共通評価セルの4構成の有効母集団・共通集合の増減と、評価セル（シード 42・10 万件）の重なり（6章） |
| `analysis_run_comparison.{csv,json}` | 分析ラン 80 本の新旧の指標（母数・サンプル数・ブロック数・Spatial CV とランダム分割の R²・RMSE）と SHAP の上位変数・順位相関（7.1節・7.3節） |
| `analysis_run_shap_comparison.csv` | ラン × 変数の平均絶対 SHAP と順位の新旧 |
| `evaluation_comparison.{csv,json}` | 共通評価セルでのシナリオ比較・20 シードの反復評価の新旧（7.2節） |

JSON に記録したファイルの場所は、記録した時点のものである。その後の退避・配置で、次のとおり変わった。

| JSON | 記録した場所 | 今の場所 |
|---|---|---|
| `grid_check_legacy.json` | `data/satellite/{lst,indices}/2022/`・`data/satellite/lst_emissivity_sensitivity/{ndvi,em0}/2022/` | `data/satellite/legacy_epsg4326/` の下の同じ構成 |
| `grid_check_native.json` | `data/satellite/native_grid_staging/` の下（ダウンロード後の仮置き場。今はない） | 記録した場所から `native_grid_staging/` を除いた場所（旧版と同じ場所・同じ名前） |
| `selfcheck_cell_comparison.json` | `data/output/params/hanoi`（当時は旧版） | `data/output/params_legacy_epsg4326/hanoi` |

`main_cell_comparison.json`・`em0_cell_comparison.json`・`diff_extremes.json` は、置き換えた後に記録したため、今の場所と同じである。

旧版は削除せず、次の場所へ退避した（Git 管理外。比較はいつでもやり直せる）。

| 旧版 | 退避先 |
|---|---|
| GeoTIFF（`data/satellite/{lst,indices}/2022/`・`data/satellite/lst_emissivity_sensitivity/{ndvi,em0}/2022/`） | `data/satellite/legacy_epsg4326/` の下に同じ構成で |
| テーブル（`data/output/params/hanoi/{30,90,300}m/` の `lst_20220906_032358`・`idx_20220906_032358`） | `data/output/params_legacy_epsg4326/hanoi/{30,90,300}m/` |
| EM0 版のテーブル（`data/output/params_lst_em0/hanoi/30m/` の `lst_20220906_032358`・`idx_20220906_032358`） | `data/output/params_lst_em0_legacy_epsg4326/hanoi/30m/` |
| データセット（`data/output/datasets/` の `dataset_{satellite_only,limited}_20220906_032358_hanoi_30m`・`dataset_{satellite_only,limited}_masksurvey_20220906_032358_hanoi_{30,90,300}m`） | `data/output/datasets_legacy_epsg4326/` |
| 分析結果（6章・7章で作り直したもの。共通評価セルの CSV `evaluation_cells_seed42.csv` を含む） | 退避せず上書きした。旧版は Git の履歴にある。9章で作り直した付随する分析も同じ |

`params_lst_em0/hanoi/30m/idx_20220906_032358.gpkg` は、作り直した `params/hanoi/30m/` の新版をコピーし直した
（EM0 版の LST と分光指数の格子をそろえるため）。

再現手順（プロジェクトルートで実行）:

```powershell
python -m src.gee.gee_search_satellite_data --config-path data/input/gee_search_info_2022to2024.csv --export --native-grid --target-observation-datetimes 2022-09-06T03:23:58 --output-csv-path data/output/native_grid_replacement/20220906_032358/gee_search_satellite_data_results.csv
python -m src.gee.gee_export_lst_emissivity_variants --observation-datetime 2022-09-06T03:23:58 --native-grid
# 配置先にある旧版の GeoTIFF・テーブルを先に退避する（退避先は上の表。手作業）
# Drive の *_native_grid フォルダから、data/satellite/{lst,indices}/2022/・data/satellite/lst_emissivity_sensitivity/{ndvi,em0}/2022/ へ配置（手作業）
python -m src.analysis.urban_params --city hanoi --lst-file data/satellite/lst/2022/LST_Landsat8_20220906_032358Z.tif --satellite-file data/satellite/indices/2022/INDICES_Landsat8_20220906_032358Z.tif --scales 30 90 300
python -m src.analysis.urban_params --city hanoi --lst-file data/satellite/lst_emissivity_sensitivity/em0/2022/LST_Landsat8_20220906_032358Z.tif --scales 30 --output-dir data/output/params_lst_em0
# data/output/params/hanoi/30m/idx_20220906_032358.gpkg を data/output/params_lst_em0/hanoi/30m/ へコピー
```

データセット・共通評価セル・比較の作り直し（プロジェクトルートで実行）:

```powershell
# 旧版のデータセット（8章の表の行。masksurvey 版を含む）を先に data/output/datasets_legacy_epsg4326/ へ退避する（手作業。build_dataset は同じ名前のファイルを上書きする）
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario satellite_only --tables idx_20220906_032358 lst_20220906_032358 --name satellite_only_20220906_032358
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario limited --tables idx_20220906_032358 lst_20220906_032358 --name limited_20220906_032358
# 30・90・300 m のそれぞれで、測量範囲の列を加えたデータセットを作る（limited も同様）
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario satellite_only --tables idx_20220906_032358 lst_20220906_032358 mask_survey --name satellite_only_masksurvey_20220906_032358
python -m src.analysis.build_common_evaluation_set --satellite-only-dataset data/output/datasets/dataset_satellite_only_20220906_032358_hanoi_30m.gpkg --limited-dataset data/output/datasets/dataset_limited_20220906_032358_hanoi_30m.gpkg
python -m src.analysis.build_common_evaluation_set --satellite-only-dataset data/output/datasets/dataset_satellite_only_masksurvey_20220906_032358_hanoi_30m.gpkg --limited-dataset data/output/datasets/dataset_limited_masksurvey_20220906_032358_hanoi_30m.gpkg --analysis-area survey
# 分析ラン 80 本: 旧版の結果 JSON に記録された実行条件で、同じ出力先に再実行する（下記）
python -m src.analysis.compare_common_evaluation --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv --satellite-only-results <衛星データのみの評価セルのラン> --limited-results <衛星＋オープンGISデータの評価セルのラン>
python -m src.analysis.repeat_common_evaluation --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv --n-seeds 20
python -m src.analysis.repeat_common_evaluation --evaluation-cells data/output/common_evaluation/20220906_032358_area_survey/evaluation_cells_seed42.csv --n-seeds 20
python -m src.analysis.summarize_rq2_scale_area --observation 20220906_032358
```

格子の確認、セルの値の比較、分析ランの再実行と新旧比較は、Git 管理外の使い捨てスクリプトで行った。比べた列・指標・一致率の数え方は 3章・4章・7章に書いたとおりである。
再実行の引数は、旧版の結果 JSON の `dataset_path`・`analysis_area`・`lst_valid_ratio_threshold`・`run_parameters`・`spatial_cv`・`evaluation_cells`
（衛星＋オープンGISデータは変数の設定も）から組み立て、再現性チェックの 14 構成の引数と一致することを確かめた。
比較の手順は、旧版どうしを比べて差が 0 になることを確かめた。再実行後の再現性チェック（`scripts/check_reproducibility.py --all`）は 14 構成すべてで一致した。

- 一致率: 隣り合う画素の組のうち、両方が有効な組を母数とし、値が完全に一致する組の割合
- 差: 両方が有効なセルについての新版 − 旧版
- 有効・無効の入れ替わり: 値が欠損（NaN）かどうかが旧版と新版で異なるセルの件数

## 9. 付随する分析の作り直し

主結果に付随する分析を、新版のテーブル・データセット・GeoTIFF で作り直した（2026-12-05〜08）。
**分析の設定は変えず、入力だけを新版にして、旧版と同じ場所に上書きした**（旧版は Git の履歴にある）。
数値の正本は各分析の結果 JSON・CSV で、本章は新旧の違いの要約である。差は新版 − 旧版で読む。

### 9.1 作り直した分析と確かめたこと

| 分析 | 作り直した結果 | 数値を更新した文書 |
|---|---|---|
| 放射率の感度（EM0 版） | `lst_emissivity_sensitivity/20220906_032358/`、EM0 版のデータセット2本とラン2本 | [lst_emissivity_sensitivity_results.md](lst_emissivity_sensitivity_results.md) |
| 水域率の感度 | 派生データセット6本、評価セル、7版のラン、比較（`limited/20220906_032358_water{,_sensitivity}/`） | [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.7節 |
| 水域データの一致度 | `open_gis/water_sources_agreement_hanoi_20220906_*`、食い違いの図 | [gis_data_water.md](../01_planning/gis_data/gis_data_water.md) 7章 |
| 気温との比較 | `air_temperature/` | [observation_air_temperature_comparison.md](observation_air_temperature_comparison.md) |
| 水指数を NDWI にしたラン（`wi_ndwi`） | 全域・都心部の全工程ラン、単発の比較、20 シードの反復、採用構成との差 | [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.6.6節、[survey_area_comparison_results.md](survey_area_comparison_results.md) 7.6.5節 |
| Spatial CV の設計 | `spatial_cv_design/20220906_032358/`（セミバリオグラム、3本の掃引、学習量の対照の図） | [spatial_cv_design_results.md](spatial_cv_design_results.md) |

- 各結果 JSON で、来歴の `git.dirty` が `false`、入力のハッシュが新版のデータセット・ラン結果と一致し、実行条件（引数・`run_parameters`）が旧版の来歴と同じであることを確かめた
- 気温との比較は、LST の GeoTIFF が投影座標系になったため、観測所の経緯度をラスタの CRS へ変換して画素を探すようにコードを直してから実行した。2023・2024年の観測（EPSG:4326）の出力は、直す前と同じだった
- 都心部の `wi_ndwi` の反復は途中で止まったため、シード 42〜47 は完了済みの途中結果（標本・実行条件・コードのダイジェストが一致）を再利用し、48〜61 を計算し直した
- Spatial CV の設計の掃引は、旧版の途中結果があると実行条件の違いで止まるため、外してから全 50 設定を計算し直した（約 8 時間）
- 作り直した後の陳腐化チェック（`scripts/check_result_staleness.py`、2026-12-08）では、主採用の観測（032358）の結果は観測の比較を除いてすべて最新だった。観測の比較はこの時点では旧格子のまま残り、のちに作り直した（10章）

### 9.2 新旧の違い

| 分析 | 主な数値（旧版 → 新版） | 結論 |
|---|---|---|
| 放射率の感度 | EM0 版 − NDVI 版の RF の R²（Spatial CV）: 衛星＋オープンGISデータ −0.0240 → −0.0229、衛星データのみ −0.0319 → −0.0307。平均 \|SHAP\| の順位の Spearman 相関（衛星＋オープンGISデータ）0.978 → 0.996。`NDVI` の平均 \|SHAP\| の変化率: 衛星＋オープンGISデータ −20% → −2%、衛星データのみ −17% → −9% | 上位5変数の順位が放射率の取り方によらないこと、植生域の `NDVI` の傾きが EM0 版で消えることは変わらない。**`NDVI` の寄与の大きさが下がるという旧版の所見は、衛星＋オープンGISデータでほぼ消えた**。弱さは主に植生域の傾きとして読む |
| 水域率の感度 | JRC 版 − GLC 版の性能の差: R² で 0.003 未満 → 0.004 未満。線形回帰の MAE で区間が0を含まない版: 2つ → 3つ（差は 0.013°C 未満）。水域率 +0.1 あたりの LST の変化: −0.13〜−0.19°C → −0.12〜−0.18°C | 性能の差が小さいこと、上位5変数の顔ぶれ、水域の係数の符号（負）は変わらない。GLC を継続する方針は据え置く |
| 水域データの一致度 | 変わったのは MNDWI に関わる値だけである。GLC と MNDWI 0 以上の IoU 0.431 → 0.426、MNDWI 0 以上の水域セル 387,102 → 385,926。GLC との IoU が最大になる MNDWI の閾値: +0.15〜+0.20（同値）→ +0.20 | 閾値の調整だけでは食い違いが解消しないことは変わらない |
| 気温との比較 | 主採用の観測の観測所付近の LST − 気温: ハドン +6.66 → +6.91°C。全観測での幅 +3.8〜+6.7 → +3.8〜+6.9°C | LST がどの地点・観測でも気温より高いことは変わらない |
| 水指数を NDWI にしたラン | `ndwi` − 採用構成の RF の RMSE（20 シードの平均）: 全域 −0.0075 → −0.0074°C、都心部 −0.004°C 前後で変わらない。都心部の上位変数の1位: `LULC_BUILT_COV` → `NDBI`（採用構成と同じ。7.4節） | 採用構成（`NDWI` を除外）の主結果は「わずかに控えめな見積もり」という読みは変わらない |
| Spatial CV の設計 | LST の比が 0.95 に達する距離: 12,150m（3本とも）→ 12,150〜13,050m。RF のシナリオ間の差（緩衝帯 2,700m まで）: 0.066〜0.088 → 0.062〜0.084。線形モデルで順位が逆転する設定: 緩衝帯 2,700m では 2,700m・13,500m のブロック → 13,500m のブロックだけ（緩衝帯 12,150m は両版とも逆転）。2,700m の fold 間の sd（RF）: 衛星＋オープンGISデータ 0.003 → 0.018、衛星データのみ 0.008 → 0.016 | 既定の 2,700m・緩衝帯なしを維持し、論文の性能値に 13,500m・緩衝帯なしの値を併記する判断は、新しい数値でも成り立つため据え置く |

### 9.3 まとめ

- 付随する分析の結論は、放射率の感度の1点を除いて変わらなかった
- 変わった1点は、放射率を EM0 にしたときの `NDVI` の平均 \|SHAP\| の下がり方である。旧版では衛星＋オープンGISデータで約2割下がったが、新版では 2% だった。植生域の傾きが消えることは変わらないため、「植生域での `NDVI` の効き方は頑健でない」という読みは保つ
- Spatial CV の設計は数値が変わったが、判断の根拠（併記する 13,500m が 0.95 到達距離以上であること、RF の順位が設計によらないこと）は保たれた

## 10. 比較用の2観測の出力し直し

観測の比較（[observation_comparison_results.md](observation_comparison_results.md)）は、出力方法をそろえるため、3観測とも旧格子の版で比べていた。
主採用の観測だけを置き換えた後もこの状態が残り、比較では主採用の観測について主結果と違う版（旧格子の版）を使う必要があった。
そこで、比較用の2観測 `2023-07-07T03:23:05`（032305）・`2024-11-30T03:23:36`（032336）の LST・分光指数も本来の格子で出力し直し、
3観測とも本来の格子の版で観測の比較と気温との比較をやり直した（2026-12-14〜15）。放射率の感度分析用の版（[gee_calc_LST.md](../02_methods/gee_calc_LST.md) 8.3節）は、比較用の観測では使わないため出力していない。

### 10.1 出力した GeoTIFF の格子と有効画素率

2観測とも、SR（`SR_B4`）と TOA（`B10`）の格子は一致し、出力は止まらなかった。GEE が返した SR の格子の原点は、032305 が (437385, 2512515)、
032336 が (434385, 2512215) で、出力の原点はいずれも主採用の観測と同じ (529905, 2365005) である（それぞれの SR の格子から東へ 3,084・3,184 画素、
南へ 4,917・4,907 画素で、格子に乗っている）。3観測の GeoTIFF は同じ格子に乗る。画素数（幅 × 高さ）は 032305 が 2,537 × 2,674、032336 が 2,537 × 2,688 で、
高さが観測ごとに違うのは、出力の範囲が有効画素のある範囲で切られるためである。

| 項目 | 032305 | 032336 |
|---|---|---|
| 東西に隣り合う画素が同じ値の割合（指標 4バンド・旧版 → 新版） | 6.62% → 0.00% | 6.62% → 0.00% |
| 同（LST） | 1.27% → 0.02% | 2.64% → 0.04% |
| 南北（指標・旧版 → 新版） | 0.57% → 0.00% | 0.57% → 0.00% |
| LST の値域・平均（新版の GeoTIFF の有効画素） | 23.73〜51.69 °C・35.47 °C | 13.50〜63.27 °C・24.99 °C |
| ROI 内の有効画素率（LST ／ 指標） | 89.36% ／ 88.73% | 93.95% ／ 93.96% |
| 探索結果の実効 ROI カバー率（LST ／ 指標） | 89.35% ／ 88.72% | 93.94% ／ 93.95% |

- 最近傍法による複製は、主採用の観測と同じく新版ではなくなった。LST の値域は旧版と同じ（小数第2位まで）で、平均は 032305 で 35.46 → 35.47 °C、032336 で 24.99 °C（同じ）である
- ROI 内の有効画素率は、GeoTIFF の格子を ROI の外接矩形まで広げて ROI をラスタ化し、画素中心が ROI 内の画素のうち NaN でない画素の割合として求めた。
  探索結果（GEE 上の集計）との差は 0.013 pt で、許容差 1 pt 以内である。新版の GeoTIFF は ROI の全体を覆わないため、GeoTIFF の範囲内だけを分母にすると
  約 3 pt 高く出る（032305 で 92.63%、032336 で 97.11%）。範囲外の画素を無効として数えると一致した。旧版の GeoTIFF は ROI の外接矩形を覆うため、この違いは出ない
- 探索結果 CSV の LST の統計量・実効 ROI カバー率は、既存の探索結果（`data/output/gee_search_satellite_data_results.csv`）と一致した（実効 ROI カバー率の差は 0.0001 pt 以下）
- 主採用の観測（032358）では、GeoTIFF による ROI 内の有効画素率の確認はしていない

### 10.2 作り直したものと結果

| 対象 | 内容 | 置き場所 |
|---|---|---|
| GeoTIFF | 2観測の LST・指標を置き換えた | `data/satellite/{lst,indices}/{2023,2024}/`（旧版は `data/satellite/legacy_epsg4326/` の下の同じ構成） |
| テーブル | 032305 は 30・90・300 m、032336 は 30・300 m（旧版があったスケール） | `data/output/params/hanoi/`（旧版は `data/output/params_legacy_epsg4326/hanoi/`） |
| データセット・ラン（30 m・全域、2シナリオ） | 032336 は従来の名前・出力先に上書きした。032305 は旧格子の版のデータセット・ランを過去の分析が参照しているため、名前と出力先に `native_grid` を付けて分けた | 032336 の旧版のデータセットは `data/output/datasets_legacy_epsg4326/`、標本 CSV は `data/output/samples_legacy_epsg4326/`。032305 の旧版は元の場所のまま |
| 観測の比較の集計 | 3観測とも本来の格子の版で集計し直した | `data/output/observation_comparison/` |
| 気温との比較 | 2024-11-30 の LST を `2024/` の新版から読むようにして作り直した | `data/output/air_temperature/` |

- **観測の比較**: R² の変化は −0.0003〜+0.0089 で、主な結果（`NDBI` が3観測・2シナリオ・2指標で首位、3観測とも衛星＋オープンGISデータが衛星データのみを上回る、乾季の説明力が雨季の2観測の間）は変わらなかった。
  変動幅より差の小さい順位の入れ替わりにより、「雨季の2観測で SHAP の第6位までの順位が一致する」「`ELEV_MEAN` の寄与が3観測でほぼ同じ」など4つの記述を改めた（[observation_comparison_results.md](observation_comparison_results.md) 7章）
- **気温との比較**: 変わったのは有効画素数と、ハドンの2行（LST − 観測所の気温が `2023-07-07` で +6.57 → +6.69°C、`2024-11-30` で +4.44 → +4.61°C）などで、
  LST がどの地点・観測でも気温より高いことは変わらない（[observation_air_temperature_comparison.md](observation_air_temperature_comparison.md) 1.1節）
- 032305 の旧格子の版を使う過去の分析（全域・測量範囲の比較、水指数の扱いの比較、付録の指数の関係の確認など）は作り直していない（研究者の決定）。旧格子の版のデータセットは元の場所に残っている。
  このうち水指数の扱いの比較と指数の関係の確認の結論（指数の間の共線性・画素ごとの恒等式）は、格子の違いによらないと考えられる（**推定**。新版では確かめていない）
- 作り直した4本のランと集計は、来歴の `git.dirty` が `false`、入力のハッシュが新版のデータセット・ランと一致し、実行条件が旧版と同じで、陳腐化チェックで「最新」だった（2026-12-15）

### 10.3 数値の正本と再現手順

- 格子・有効画素率: `data/output/native_grid_replacement/{20230707_032305,20241130_032336}/`（`gee_search_satellite_data_results.csv`・`grid_check_legacy.json`・`grid_check_native.json`）。
  `grid_check_legacy.json` の場所は退避後（`data/satellite/legacy_epsg4326/` の下）、`grid_check_native.json` は配置後の場所で記録した。
  ROI 内の有効画素率と探索結果との照合は `grid_check_native.json` の `valid_ratio_and_grid_check` にある
- 分析の結果と集計: [observation_comparison_results.md](observation_comparison_results.md) 2.3節
- 格子・有効画素率の確認は Git 管理外の使い捨てスクリプトで行った。項目と数え方は 10.1 に書いたとおりである

```powershell
python -m src.gee.gee_search_satellite_data --config-path data/input/gee_search_info_2022to2024.csv --export --native-grid --target-observation-datetimes 2023-07-07T03:23:05 --output-csv-path data/output/native_grid_replacement/20230707_032305/gee_search_satellite_data_results.csv
python -m src.gee.gee_search_satellite_data --config-path data/input/gee_search_info_2022to2024.csv --export --native-grid --target-observation-datetimes 2024-11-30T03:23:36 --output-csv-path data/output/native_grid_replacement/20241130_032336/gee_search_satellite_data_results.csv
# 配置先にある旧版の GeoTIFF・テーブル・032336 のデータセットを先に退避する（退避先は 10.2 の表。手作業）
# Drive の *_native_grid フォルダから、data/satellite/{lst,indices}/{2023,2024}/ へ配置（手作業）
# テーブル・データセット・ラン・集計は observation_comparison_results.md 2.2節のコマンドで作り直す
python -m src.analysis.compare_air_temperature_lst
```
