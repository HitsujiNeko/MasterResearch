# 建物被覆率の補助解像度を 5 m にした感度分析 結果

**最終更新**: 2026-12-17  
**関連ドキュメント**: [gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) 3.5節・3.6節, [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8章, [limited_analysis_results.md](limited_analysis_results.md), [lst_emissivity_sensitivity_results.md](lst_emissivity_sensitivity_results.md), [analysis_workflow.md](../02_methods/analysis_workflow.md) 5.3.3節, [building_existence_separation_results.md](building_existence_separation_results.md)  
**対象RQ**: RQ1（どの説明変数が LST に対して支配的か）。衛星＋オープンGISデータの主結果（30 m・全域）を材料に用いる  
**前提知識**: 建物パラメータの算出方式（[gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) 3章）、共通評価セル・補正 t 区間（[analysis_workflow.md](../02_methods/analysis_workflow.md) 5.3.3節）

---

## 1. 位置づけ

30 m の建物被覆率 `BUILD_COV` は、セルを 10 m の補助グリッド（fine セル 9 個）にラスタ化して求めるため、0/9〜9/9 の 10 段階の値しかとらない。都心部のテスト領域での突合から見積もった希釈係数は λ = 0.785 で、線形の関係では係数を約 2 割縮める程度の測定誤差を含む（[gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) 3.5節）。論文の考察（5.1.2 項）は、建物の変数の寄与が 30 m で小さく出やすい理由の第一にこの離散化を挙げているが、推測にとどまっていた。

本ドキュメントは、補助解像度を 5 m（fine セル 36 個・37 段階）にした建物テーブルを本番とは別の出力先に作り、30 m・全域の分析を同じ評価セルで回し直して、建物の変数の寄与と説明力が変わるかを調べた結果を記録する。**本番の算出方式・既定値（`--fine-res 10`）と主結果は変更しない。** 5 m でも離散化は残るため、5 m 版を厳密値と同じものとしては扱わない（3章で残る誤差を示す）。

## 2. 今回実施したこと

1. 補助解像度 5 m の建物テーブル（30 m）を作り、実行時間とピークメモリを記録した（3.1節）
2. 同じコマンドで補助解像度 10 m の建物テーブルを現行コードから作り直し、本番テーブルと一致することを確かめた（対照。3.2節）
3. 10 m 版（本番）と 5 m 版を `cell_id` で突き合わせ、差と「`BUILD_DEN > 0` かつ `BUILD_COV = 0`」のセル数を比べた（3.3節）
4. テスト領域で、建物の和集合とセルの交差から求めた厳密な被覆率と、10 m 版・5 m 版の値を比べた（3.4節）
5. 5 m 版の建物テーブルでデータセットを作り、主結果と同じ観測・評価セル・乱数シードで衛星＋オープンGISデータの分析を回し直した（4章）

## 3. 建物テーブルの比較

### 3.1 実行時間とピークメモリ

`src.analysis.urban_params` を `runpy` で実行する計測用の一時スクリプトで、終了時に Windows の `K32GetProcessMemoryInfo` からプロセスのピークワーキングセット（`PeakWorkingSetSize`）を読んだ。PC のメモリは 32 GB である。

| 補助解像度 | 実行時間 | ピークワーキングセット | ピークのコミットサイズ |
|---|---|---|---|
| 10 m（対照） | 557 秒 | 3.49 GiB | 3.52 GiB |
| 5 m | 767 秒 | 4.78 GiB | 4.81 GiB |

5 m でも手元の PC で問題なく実行できる。増分（約 1.3 GiB）は、補助グリッドの配列が 4 倍になることによる事前の見積もり（高さラスタ 0.28 → 1.12 GB と被覆マスク 0.07 → 0.28 GB で、増分約 1.05 GB）と同程度である。

### 3.2 対照（10 m の再算出）と再現性

現行コードで作り直した 10 m 版は、本番テーブル（`data/output/params/hanoi/30m/build_gba.gpkg`、2026-08-27 生成）と 4 列すべて・全 3,739,454 セルで一致した（欠測の位置を含む。`control_fine10_table_comparison_results.json`）。本番テーブルの生成後のリファクタリングは値を変えておらず、以下の差は補助解像度の違いだけによる。比較の基準には本番テーブルを用いる。

5 m 版も 2 回の実行で 4 列すべてが一致した（同じ入力から同じ結果が出る。確認用の比較で、出力はコミットしていない）。

### 3.3 10 m 版と 5 m 版の差

ROI の全セル（3,739,454）での比較である。差の向きは **5 m 版 − 10 m 版**。有効域（`IN_ANALYSIS_AREA = 1`、3,736,107 セル）でも値はほとんど同じだった（`fine10_vs_fine5_table_comparison_results.json` の `in_analysis_area`）。

| 列 | 平均（10 m → 5 m） | 差の平均 | 差の SD | 平均絶対差 | 相関 | 取りうる値の数 |
|---|---|---|---|---|---|---|
| `BUILD_COV` | 0.0785 → 0.0785 | 0.0000 | 0.051 | 0.020 | 0.958 | 10 → 37 |
| `BUILD_DEN`（棟/ha） | 9.13 → 9.13 | 0 | 0 | 0 | 1 | 同じ |
| `BUILD_H_MEAN`（m） | 5.59 → 5.61 | +0.015 | 0.76 | 0.29 | 0.992 | — |
| `BUILD_H_MAX`（m） | 6.31 → 6.53 | +0.22 | 1.49 | 0.22 | 0.974 | — |

- `BUILD_COV` は平均が変わらず、分散が 0.0320 → 0.0296 に下がった。76.1%（2,845,493 セル）のセルは同じ値である。最大の差は 0.667 だった
- `BUILD_DEN` は重心の帰属で求めるため補助解像度に依らず、完全に一致した
- 高さの 2 列は、両版で有限のセル（957,453）で比べた。欠測（有効な高さの建物が無いセル）は 10 m 版 2,781,940 → 5 m 版 2,718,438 に減り、欠測の位置が食い違うセルは 63,624 だった。5 m では細い建物でも fine セルの中心を覆いやすくなり、重なり方式の高さが得られるセルが増えるためである。`BUILD_H_MAX` が平均で上がるのも同じ理由で、小さく高い建物が拾われやすくなる

小さい建物の取りこぼし（`BUILD_DEN > 0` かつ `BUILD_COV = 0`）は大きく減った。

| 集計範囲 | `BUILD_DEN > 0` のセル | うち `BUILD_COV = 0`（10 m） | うち `BUILD_COV = 0`（5 m） |
|---|---|---|---|
| ROI の全セル | 839,181 | 117,341（14.0%） | 18,962（2.3%） |
| 有効域 | 839,152 | 117,312（14.0%） | 18,945（2.3%） |

[gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) 3.5節の値（839,102 / 117,401）は、どちらの集計範囲とも一致しなかった。本番テーブルは 3.5節の計測（2026-08-03）の後に作り直されており（同 3.7節、2026-08-27）、その間の GBA の再取得などによる差と考えられるが、原因は確かめていない（`BUILD_DEN > 0` のセルは 79 増えている。3.6節で確かめた建物の増加はテスト領域内の 1 件だけで、ROI 全域での増減は調べていない）。割合（14.0%）は同じである。

### 3.4 テスト領域での精度

[gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) 3.5節と同じテスト領域（EPSG:5897 の 587313.553, 2325238.732 – 589413.553, 2327338.732、2.1 km 四方・30 m セル 4,900 個）で比べた。厳密値は、範囲に交わる建物（13,780 件）の和集合（QGIS の `native:dissolve` に相当）とセルの交差の面積 ÷ セル面積で、Python（shapely）で求めた。実装値は `buildings.compute()` をテスト領域のグリッドで実行した値である。誤差の向きは **実装 − 厳密**。

| 補助解像度 | 相関 | 平均バイアス | 誤差 SD | 平均絶対誤差 | 最大絶対誤差 | 取りうる値 | λ（ROI の分散） | λ̂（直接） |
|---|---|---|---|---|---|---|---|---|
| 10 m | 0.952 | +0.0011 | 0.083 | 0.056 | 0.42 | 10 段階 | 0.784 | 0.894 |
| 5 m | 0.993 | −0.0004 | 0.030 | 0.020 | 0.20 | 37 段階 | 0.970 | 0.983 |

- **10 m の結果は QGIS での既存の計測（相関 0.952・平均バイアス +0.0013・誤差 SD 0.083）を再現した。** 建物同士の重なりの割合も 4.44%（既存 4.44%）で一致し、Python で求めた厳密値は QGIS の手順と同等とみなせる。平均バイアスの小さな差（+0.0011 と +0.0013）は、建物が 1 件増えた（13,779 → 13,780 件）ことによる可能性がある（未確認）
- 5 m では誤差 SD が約 3 分の 1（0.083 → 0.030）になり、厳密値が正なのに実装値が 0 になるセルも 445 → 194 に減った。ただし 0 にはならず、最大で 0.20 の誤差が残る
- λ（ROI の分散）は 3.5節と同じ式 λ = 1 − 誤差 SD² / ROI 全セルの `BUILD_COV` の分散（不偏分散）で、分散は各版のテーブルの値を使った（10 m 0.0320・5 m 0.0296）。10 m で 0.784 となり、3.5節の 0.785 を再現する（差は誤差 SD の丸め 0.083 による）。5 m では 0.970 となる。この式は真値と誤差が独立であることを仮定しており、テスト領域の分散で同じ式を当てた値（10 m で 0.906）と λ̂（直接、0.894）も一致しない。ROI 全域での真値と誤差の共分散も確かめていない。そのため、線形の関係での係数の縮みが約 21% から約 3% に減るという値は、独立性を仮定した場合の目安である
- λ̂（直接）は Cov(厳密, 実装) / Var(実装) をテスト領域のセルで求めた値で、3.6節の高さの λ̂ と同じ定義である。テスト領域は高密度な都心部で `BUILD_COV` の分散が ROI 全域より大きいため、λ（ROI の分散）より大きく出る
- 3.5節の注記どおり、誤差分散は都心部のテスト領域での値であり、ROI 全域でのセル単位の誤差分散は確かめていない。GBA の輪郭自体の検出の誤りも含まない

## 4. 分析ランの比較（032358・共通評価セル）

### 4.1 実行条件

- 評価セル: `data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv`（10 万件・GroupKFold 5 分割）。主結果のラン（[limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8章、`data/output/limited/20220906_032358_common_evaluation/`）と同じセル・同じ fold・同じ乱数シード（42）・同じ決定木本数（300）。評価セルのダイジェストが一致することを比較の前に検査した
- 衛星＋オープンGISデータの採用構成（変数セット `both`・建物高さ `mean`・水指数 `none`・土地被覆 GLC・人口 WorldPop2020）
- 5 m 版のデータセットは、既存と行数（3,739,454）・列・`cell_id` が一致し、異なるのは `BUILD_COV`・`BUILD_H_MEAN`・`BUILD_H_MAX` と、そこから決まる `VALID_GIS_MASK`・`MISSING_REASON` だけである。高さの欠測が埋まったことで `VALID_GIS_MASK` は 32,948 セルで 0 → 1、37 セルで 1 → 0 になったが、建物の無いセルの高さを 0 m とする補完（`fill_missing_building_heights`）があるため、目的変数の母数の差は 3,446,608 → 3,446,610 の 2 セルにとどまる
- 基準のランは 2026-12-02 の実行で、その後のコード変更により陳腐化チェックでは「要再実行（コード変更）」と判定される。そこで基準のデータセットを現在のコード（5 m 版のランと同じコミット）で回し直したところ、記録済みの結果 JSON の数値（評価指標・変数の寄与・目的変数の分布など）と fold ごとの指標がすべて一致した（違うのは出力先のパスだけ。確認用の実行で、出力はコミットしていない）。その後のコード変更は結果を変えておらず、以下の差は建物テーブルの違いだけによる
- 差の向きは **5 m 版 − 10 m 版**

### 4.2 モデル性能

Spatial CV の値は fold 平均、区間は fold ごとの対応のある差の 95% 補正 t 区間（自由度 4）である。

| 指標 | 10 m 版（主結果） | 5 m 版 | 差 [95% 補正 t 区間] |
|---|---|---|---|
| Spatial CV・RF の R² | 0.8386 | 0.8390 | +0.0003 [+0.0000, +0.0007] |
| Spatial CV・RF の RMSE（°C） | 1.0541 | 1.0530 | −0.0011 [−0.0022, −0.0000] |
| Spatial CV・線形回帰の R² | 0.7661 | 0.7661 | +0.0000 [−0.0001, +0.0002] |
| ランダム分割・RF の R² | 0.8581 | 0.8587 | +0.0005 |

- RF の R² は +0.0003 と、区間がかろうじて 0 を含まない程度にしか変わらない。実質的な差ではない（例えば放射率の感度分析では −0.023 だった。[lst_emissivity_sensitivity_results.md](lst_emissivity_sensitivity_results.md) 5.2節）

### 4.3 変数の寄与と順位

平均絶対 SHAP（°C）の比較である。全 14 変数の合計に占める割合も示す（`run_comparison_building_share.csv`）。

| 変数 | 10 m 版 | 5 m 版 | 順位（10 m → 5 m） | 合計に占める割合（10 m → 5 m） |
|---|---|---|---|---|
| `BUILD_H_MEAN` | 0.061 | 0.069 | 7 → 7 | 2.29% → 2.60% |
| `BUILD_DEN` | 0.0073 | 0.0064 | 12 → 13 | 0.27% → 0.24% |
| `BUILD_COV` | 0.0037 | 0.0066 | 13 → 12 | 0.14% → 0.25% |
| 建物の 3 変数の合計 | 0.072 | 0.082 | — | 2.71% → 3.09% |

- `BUILD_COV` の平均絶対 SHAP は約 1.8 倍になり、`BUILD_DEN` と順位が入れ替わった。それでも全変数の合計に占める割合は 0.25% で、14 変数中 12 位である
- 上位 5 変数（`NDBI`・`LULC_BUILT_COV`・`POP_DEN_WORLDPOP2020`・`ELEV_MEAN`・`NDVI`）は順位まで同じで、値の変化も ±0.005 以内だった。順位の Spearman 相関は平均絶対 SHAP 0.996・Permutation 重要度 0.991・不純度重要度 0.974・線形回帰の標準化係数 0.996 である。Permutation 重要度でも建物の 3 変数は 7・12・13 位（5 m 版）にとどまる

## 5. 判断（たたき台）と論文への反映案

### 5.1 考察 5.1.2 項の「第一」の理由は支持されるか

**判断（たたき台）: 離散化は、建物の変数の寄与が小さいことの主因ではない。**

- 補助解像度を 5 m にすると、`BUILD_COV` の誤差 SD は約 3 分の 1 になり、希釈係数は 0.784 → 0.970、取りこぼしのセルは 14.0% → 2.3% に減った（3章）。離散化の誤差は実際に大きく減っている
- それでも、建物の 3 変数の平均絶対 SHAP の合計に占める割合は 2.7% → 3.1%、`BUILD_COV` 単独では 0.14% → 0.25% にとどまり、Spatial CV の R² は +0.0003 しか変わらなかった（4章）
- `BUILD_COV` の平均絶対 SHAP は約 1.8 倍になった。離散化が `BUILD_COV` の寄与をある程度小さく見せていた可能性がある。ただし 5 m 版では `BUILD_H_MEAN` も変わり、モデルも学習し直しているため（値の変わらない `BUILD_DEN` の SHAP も 0.0073 → 0.0064 と動いた）、この増加を離散化だけの効果として切り分けることはできない。いずれにしても、その変化は建物の変数が全体として小さいという結論を動かす大きさではない
- このため、主結果の読み方「30 m のセルで `NDBI` と市街地の面積率を与えた後には、オープンデータの建物の変数が加える情報は小さかった」は、離散化を減らしても保たれる。第二・第三の理由（高さの精度・高さの 0 補完）と、`NDBI`・`LULC_BUILT_COV` との情報の重なりは、本分析では確かめていない（高さの 0 補完は [building_existence_separation_results.md](building_existence_separation_results.md) で検討した）

学術的な判断と論文での書き方は研究者が決める。

### 5.2 `BUILD_COV` の算出の厳密化を検討する Issue への判断材料

30 m の分析結果は `BUILD_COV` の離散化の誤差にほとんど依存しない。5 m 版で λ = 0.970 まで近づけても寄与と R² がほぼ変わらないため、面積按分による厳密化（λ = 1）でも 30 m の結論が変わる見込みは小さい。30 m の結果のために厳密化を急ぐ必要は低い、というのが本分析からの材料である（厳密化の要否自体はその Issue で判断する）。

### 5.3 論文への反映案

原稿（`thesis/`）は本分析では変更していない。反映するかと書き方は研究者が決める。案は次のとおり。

- **5.1.2 項（`thesis/chapters/05_discussion/01_rq1.md`）の「第一に，…」の段落**: 離散化を「理由の候補」から「確かめたが主因ではなかった」に改める。差し替え案:

  > 第一に，30 m の建物被覆率は 10 m の補助グリッドで離散化しており，10 段階の値しかとらない（希釈係数 0.784）．ただし，補助グリッドを 5 m にして離散化の誤差を減らした感度分析（希釈係数 0.970．3.6.3 項）でも，建物の 3 変数の平均絶対 SHAP が全変数の合計に占める割合は 2.7% から 3.1% に，Spatial CV の R² は 0.8386 から 0.8390 に変わるにとどまった．離散化は建物被覆率の寄与をいくらか小さく見せていた可能性があるが，建物の変数の寄与が小さいことの主因ではない．

  10 m の希釈係数は、5 m の 0.970 と同じ計測（3.4節）の 0.784 にそろえた。現行の原稿は同じ段落で 3.5節（gis_data_buildings.md）の 0.785 を使っている。0.785 は誤差 SD を 0.083 に丸めて求めた値で、差は丸めだけによる。どちらに統一するかは研究者が判断する。

- **3.6.3 項（`thesis/chapters/03_methods/06_comparison_design.md`）の感度分析の表**: 行を追加する案

  > | 建物被覆率の補助グリッド | 補助グリッドを 10 m から 5 m にして建物被覆率と高さを算出し直し，共通評価セルで分析する（30 m・全域のみ） | 建物被覆率の離散化の誤差の影響 |

- **5.4 節（`thesis/chapters/05_discussion/04_limitations.md`）の建物（GBA）の項**: 「30 m の建物被覆率の離散化の誤差は，都心部の一部で見積もった目安にとどまる（5.1.2 項）」に、「補助グリッドを 5 m にしても結果はほとんど変わらなかった」旨を加えるかを検討する
- 5.2 節（`thesis/chapters/05_discussion/02_rq2.md`）は、300 m への集計で小さくなる誤差の例に「建物被覆率の離散化の誤差」を挙げている。30 m での影響が小さいことと矛盾はしないが、例として残すかは研究者が判断する

## 6. データと出力

| 区分 | パス |
|---|---|
| テーブルの比較（数値の正本） | `data/output/build_cov_fine_res_sensitivity/20220906_032358/fine10_vs_fine5_table_comparison_results.json`・同 `.csv` |
| 対照（10 m の再算出）の比較 | 同ディレクトリの `control_fine10_table_comparison_results.json`・同 `.csv` |
| テスト領域の精度（数値の正本） | 同ディレクトリの `test_area_accuracy_results.json`・`test_area_cells.csv`（セルごとの厳密値と実装値） |
| ランの比較（数値の正本） | 同ディレクトリの `run_comparison_results.json`・`run_comparison_metrics.csv`・`run_comparison_importance.csv`・`run_comparison_folds.csv`・`run_comparison_building_share.csv` |
| 5 m 版のラン | `data/output/limited/20220906_032358_common_evaluation_build_fine5/` |
| 建物テーブル・データセット（Git 管理外） | `data/output/params_build_fine5/hanoi/30m/`（5 m 版の `build_gba` とコピーした他のテーブル）・`data/output/params_build_fine10/hanoi/30m/`（対照）・`data/output/datasets/dataset_limited_20220906_032358_bf5_hanoi_30m.gpkg` |

比較のスクリプトは `src/analysis/build_cov_fine_res_sensitivity.py`（サブコマンド `compare-tables`・`test-area`・`compare-runs`）である。データセット名を `bf5` と短くしたのは、worktree で実行したときに出力ファイルのパスが Windows の上限（260 文字）を超えたためである。

再現手順:

```bash
python -m src.analysis.urban_params --city hanoi --params build_gba --scales 30 --fine-res 5 --output-dir data/output/params_build_fine5
python -m src.analysis.urban_params --city hanoi --params build_gba --scales 30 --fine-res 10 --output-dir data/output/params_build_fine10
python -m src.analysis.build_cov_fine_res_sensitivity compare-tables --label control_fine10 --baseline data/output/params/hanoi/30m/build_gba.gpkg --variant data/output/params_build_fine10/hanoi/30m/build_gba.gpkg --mask data/output/params/hanoi/30m/mask_roi.gpkg --output-dir data/output/build_cov_fine_res_sensitivity/20220906_032358
python -m src.analysis.build_cov_fine_res_sensitivity compare-tables --label fine10_vs_fine5 --baseline data/output/params/hanoi/30m/build_gba.gpkg --variant data/output/params_build_fine5/hanoi/30m/build_gba.gpkg --mask data/output/params/hanoi/30m/mask_roi.gpkg --output-dir data/output/build_cov_fine_res_sensitivity/20220906_032358
python -m src.analysis.build_cov_fine_res_sensitivity test-area --fine-res 10 5 --roi-table 10 data/output/params/hanoi/30m/build_gba.gpkg --roi-table 5 data/output/params_build_fine5/hanoi/30m/build_gba.gpkg --output-dir data/output/build_cov_fine_res_sensitivity/20220906_032358
# data/output/params/hanoi/30m/ から mask_roi・road_osm・elev_fabdem・lulc_glc2022・ntl_viirs2023・pop_worldpop2020・pop_landscan2020・pop_landscan2023・idx_20220906_032358・lst_20220906_032358 を data/output/params_build_fine5/hanoi/30m/ へコピー
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario limited --tables idx_20220906_032358 lst_20220906_032358 --name limited_20220906_032358_bf5 --params-dir data/output/params_build_fine5
python -m src.analysis.analysis_rq3_limited --dataset-path data/output/datasets/dataset_limited_20220906_032358_bf5_hanoi_30m.gpkg --output-dir data/output/limited/20220906_032358_common_evaluation_build_fine5 --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
python -m src.analysis.build_cov_fine_res_sensitivity compare-runs --baseline data/output/limited/20220906_032358_common_evaluation/dataset_limited_20220906_032358_hanoi_30m_both_bh_mean_wi_none_evaluation_cells_seed42_results.json --variant data/output/limited/20220906_032358_common_evaluation_build_fine5/dataset_limited_20220906_032358_bf5_hanoi_30m_both_bh_mean_wi_none_evaluation_cells_seed42_results.json --output-dir data/output/build_cov_fine_res_sensitivity/20220906_032358
```

## 7. 次のステップ

- 5.3節の論文への反映案を研究者が判断し、原稿に反映する
- 90 m・300 m では 3.5節の λ が 0.967 以上で離散化の影響が小さいため、本分析は 30 m・全域だけを対象とした。都心部（測量GIS範囲）でも同じかは確かめていない
- 考察 5.1.2 項の第二・第三の理由（GBA の高さの精度、高さの 0 補完）と、`NDBI`・`LULC_BUILT_COV` との情報の重なりは、本分析の範囲外である（高さの 0 補完は [building_existence_separation_results.md](building_existence_separation_results.md) で検討した）
