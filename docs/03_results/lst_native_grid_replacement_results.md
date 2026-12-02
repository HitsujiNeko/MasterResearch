# LST・分光指数の本来の格子での出力し直しと旧版との比較 結果

**最終更新**: 2026-12-02  
**関連ドキュメント**: [gee_calc_LST.md](../02_methods/gee_calc_LST.md), [observation_selection.md](../02_methods/observation_selection.md) 8.4節・9.2節, [analysis_workflow.md](../02_methods/analysis_workflow.md), [lst_emissivity_sensitivity_results.md](lst_emissivity_sensitivity_results.md), [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md)  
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

置き換えの対象は主採用の観測だけである。4つの観測を比べた観測の比較
（[observation_comparison_results.md](observation_comparison_results.md)・`data/output/observation_comparison/`）と、
その他の観測の GeoTIFF・テーブルは、選定の記録として旧格子のまま残す。

> **データセット・分析結果の状態**: 本ドキュメントの時点では、パラメータテーブルだけを新版に置き換えている。
> データセット（`data/output/datasets/`）と分析結果（衛星データのみ・衛星＋公開GISデータ・RQ2・放射率の感度分析）は
> 旧版のテーブル・GeoTIFF から作ったままであり、作り直すまで陳腐化した状態である。第4章・第5章の数値は、
> 作り直しが終わるまで更新しない。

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

## 6. 数値の正本とファイル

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

格子の確認とセルの値の比較は、Git 管理外の使い捨てスクリプトで行った。比べた列・指標・一致率の数え方は 3章・4章に書いたとおりである。

- 一致率: 隣り合う画素の組のうち、両方が有効な組を母数とし、値が完全に一致する組の割合
- 差: 両方が有効なセルについての新版 − 旧版
- 有効・無効の入れ替わり: 値が欠損（NaN）かどうかが旧版と新版で異なるセルの件数
