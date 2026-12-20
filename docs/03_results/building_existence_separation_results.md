# 建物高さの寄与を「建物の有無」と「高さ」に分けた分析 結果

**最終更新**: 2026-12-20  
**関連ドキュメント**: [limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8章, [limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.2節・3.9節, [limited_analysis_multicollinearity.md](limited_analysis/limited_analysis_multicollinearity.md) 6.4節, [limited_analysis_results.md](limited_analysis_results.md), [build_cov_fine_res_sensitivity_results.md](build_cov_fine_res_sensitivity_results.md), [excluded_features_sensitivity_results.md](excluded_features_sensitivity_results.md), [gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) 3.5節, [analysis_workflow.md](../02_methods/analysis_workflow.md) 5.3.3節  
**対象RQ**: RQ1（どの説明変数が LST に対して支配的か）。衛星＋オープンGISデータの主結果（30 m・全域）を材料に用いる  
**前提知識**: 建物高さ列の0補完（[limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.2節）、建物パラメータの算出方式（[gis_data_buildings.md](../01_planning/gis_data/gis_data_buildings.md) 3章）、共通評価セル・補正 t 区間（[analysis_workflow.md](../02_methods/analysis_workflow.md) 5.3.3節）

---

## 1. 位置づけ

衛星＋オープンGISデータでは、高さが取れる建物の無いセルで建物高さ（`BUILD_H_MEAN`）が NULL になる。そのうち `BUILD_COV == 0 AND BUILD_DEN == 0` のセルは「建物が無い ⇒ 高さ 0 m」として0補完している（[limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.2節）。主結果の有効母集団では、この0補完のセルが約 7 割を占める（4章）。このため `BUILD_H_MEAN` の値には「建物が無い（0 m）」と「建物がある場合の高さ」が混ざり、主結果での `BUILD_H_MEAN` の寄与の小ささ（[limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.4節）が「高さが効かない」ことによるのか、0補完という表現の副作用なのかを分けられなかった（[limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.9節「建物高さ0補完の構造的な従属」）。

本ドキュメントは、建物の有無を表す 2 値の列 `BUILD_EXISTS` を分析時に導出し、次の 3 構成を主結果と同じ条件で比べた結果を記録する。**主結果・採用構成・既定値（`--building-existence none`）は変更しない。**

| 構成 | `--building-existence` | 内容 | 評価に使うセル |
|---|---|---|---|
| ベースライン | `none`（既定） | 主結果と同じ（0補完・フラグなし） | 共通評価セル（seed 42） |
| フラグ投入 | `flag` | `BUILD_EXISTS` を説明変数に加える | 共通評価セル（seed 42）。ベースラインと同じセル・同じ fold |
| 層別 | `stratify` | `BUILD_EXISTS = 1` のセルだけで学習・評価する | 層の母集団から 10 万件を seed 42 で抽出し、GroupKFold で分割する |

層別は母集団が違う（共通評価セルは0補完のセルを含むため使えない）。このため、層別とほかの 2 構成との差は標本の違いと切り分けられない。差の区間はベースラインとフラグ投入の間だけで求める。

## 2. 今回実施したこと

1. `BUILD_EXISTS`（`BUILD_COV > 0 OR BUILD_DEN > 0`）を分析時に導出し、3 構成を切り替える引数 `--building-existence` を分析スクリプトに加えた。データセットは作り直していない。フィルタ後の母集団で「0補完したセル ⇔ `BUILD_EXISTS = 0`」が成り立つことを、実行のたびに検査する
2. `BUILD_EXISTS` の判定を GBA の建物フットプリントと突き合わせ、誤検出と見逃しを建物テーブルの 10 m 版（主結果）と 5 m 版（補助解像度 5 m。[build_cov_fine_res_sensitivity_results.md](build_cov_fine_res_sensitivity_results.md)）の両方で数えた（3章）
3. 2 つの版 × 3 構成の 6 ランを、主採用の観測 032358・30 m・全域・採用構成で実行し、比べた（5章）

## 3. `BUILD_EXISTS` の定義と判定の見逃し

### 3.1 定義

`BUILD_EXISTS = 1` は「建物の重心がセル内にある（`BUILD_DEN > 0`）、または建物が補助グリッドのセルの中心を 1 つ以上覆う（`BUILD_COV > 0`）」ことを表す。建物高さの0補完の条件のちょうど否定であり、**厳密な「建物の有無」ではない。** 隣のセルの建物がわずかに張り出しているだけのセルは `BUILD_EXISTS = 0` になる。基準は GBA であり、GBA が現地の建物を欠く分は含まない。`BUILD_COV`・`BUILD_DEN` に NULL は無く（両版の全 3,739,454 セル）、判定できないセルは無かった。

### 3.2 見逃しの実測

建物（GBA、3,071,511 件・ポリゴン 3,071,523 個）とセルの交差面積を shapely で求め、セルごとに合計した（建物同士の重なりは二重に数える）。交差面積が 0 なのに `BUILD_EXISTS = 1` のセルを**誤検出**、交差面積が 0.01 m² を超えるのに `BUILD_EXISTS = 0` のセルを**見逃し**とする。ROI の全セル（3,739,454）での値である。

| 区分 | 10 m 版（主結果） | 5 m 版 |
|---|---|---|
| `BUILD_EXISTS = 1` | 957,536 | 1,021,036 |
| 　`BUILD_COV > 0` かつ `BUILD_DEN > 0` | 721,840 | 820,219 |
| 　`BUILD_COV > 0` かつ `BUILD_DEN = 0`（隣のセルからの張り出しだけ） | 118,355 | 181,855 |
| 　`BUILD_COV = 0` かつ `BUILD_DEN > 0`（主に小さい建物） | 117,341 | 18,962 |
| 建物フットプリントがかかるセル（交差面積 > 0） | 1,120,587 | 同じ |
| 誤検出 | 27 | 27 |
| **見逃し** | **160,913**（`BUILD_EXISTS = 0` の 5.8%） | **97,413**（同 3.6%） |
| 見逃しセルの建物面積（中央値 / 90 パーセンタイル） | 11.1 m² / 46.9 m² | 4.5 m² / 15.4 m² |
| 同（セル面積に占める割合の中央値 / 90 パーセンタイル） | 1.2% / 5.2% | 0.5% / 1.7% |

- `BUILD_EXISTS = 1` は「建物がある」の十分条件としてほぼ誤りがない（誤検出は 27 セル）
- `BUILD_EXISTS = 0` には建物片を含むセルが混ざる。ただし、その大半は隣のセルの建物のごく小さな張り出しである
- 主結果の有効母集団（4章）に限っても割合はほぼ同じだった（見逃し 10 m 版 153,989・5 m 版 93,102。`building_existence_misses.csv` の `valid_population`）
- 本分析に先立ち、リポジトリに収録していない一時スクリプトで 10 m 版を同じ方法で数えていた（フットプリントがかかるセル 1,120,572・見逃し 160,897）。本スクリプトの値はこれより 15〜16 セル多い。候補セルの選び方が違う（一時スクリプトはラスタ化の `all_touched`、本スクリプトは建物の外接矩形が重なるセルをすべて候補にする）ため、ラスタ化では拾われないごく細い張り出しの分と考えられる（未確認）。ほかの値（957,536・内訳の 3 区分・誤検出 27）は一致し、見逃しセルの建物面積の分位点も表示桁（中央値 11 m²・90 パーセンタイル 47 m²）で一致した

### 3.3 主に使う版

**5 m 版を主に使う。** 見逃しが 10 m 版の約 6 割（160,913 → 97,413）に減り、見逃しセルの建物面積も小さい。5 m では細い建物でも補助グリッドのセルの中心を覆いやすくなり、`BUILD_COV > 0` で拾われるためである（「小さい建物」が 117,341 → 18,962 に減った）。10 m 版は論文の主結果の数値につなげるために併せて記録し、判定の定義を変えたときの感度として読む。

## 4. 建物ありセルの母数と高さの分布

主結果の有効母集団（`build_valid_population`・WorldPop2020・分析対象範囲 roi・`LST_VALID_RATIO >= 0.5`）での値である。

| 版 | 有効母集団 | `BUILD_EXISTS = 1`（層の母数） | 0補完のセル（`BUILD_EXISTS = 0`） |
|---|---|---|---|
| 5 m 版 | 3,446,610 | 984,141（28.6%） | 2,462,469（71.4%） |
| 10 m 版 | 3,446,608 | 923,252（26.8%） | 2,523,356（73.2%） |

層別の構成には 10 万件の標本を十分に確保できる。建物ありセルでの `BUILD_H_MEAN`（m）の分布は次のとおりである。

| 版 | 件数 | 平均 | SD | 最小 | 25% | 中央値 | 75% | 最大 |
|---|---|---|---|---|---|---|---|---|
| 5 m 版 | 984,141 | 5.63 | 6.11 | 0.006 | 3.31 | 4.79 | 6.54 | 169.4 |
| 10 m 版 | 923,252 | 5.64 | 6.07 | 0.006 | 3.27 | 4.80 | 6.61 | 169.4 |

層別の標本（10 万件）の LST は平均 34.77 °C・SD 2.29 °C（5 m 版）で、ベースラインの標本（平均 32.22 °C・SD 2.64 °C）より高く、ばらつきが小さい。

## 5. 3 構成の比較

### 5.1 実行条件

- 主採用の観測 `2022-09-06T03:23:58Z`・30 m・全域・採用構成（変数セット `both`・建物高さ `mean`・水指数 `none`・土地被覆 GLC・人口 WorldPop2020）
- ベースラインとフラグ投入の評価セル: `data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv`（10 万件・GroupKFold 5 分割・2,700 m ブロック）。主結果と同じセル・同じ fold・同じ乱数シード（42）・同じ決定木本数（300）
- 今回回し直したベースラインは、既存の主結果のラン（10 m 版: `data/output/limited/20220906_032358_common_evaluation/`、5 m 版: `data/output/limited/20220906_032358_common_evaluation_build_fine5/`）と評価指標・平均絶対 SHAP・評価セルのダイジェストがすべて一致した。以下の差は構成の違いだけによる
- 差の向きは **フラグ投入 − ベースライン**。区間は fold ごとの対応のある差の 95% 補正 t 区間（自由度 4）

### 5.2 モデル性能

Spatial CV の値は fold 平均である。

| 指標 | 版 | ベースライン | フラグ投入 | 差 [95% 補正 t 区間] | 層別（参考） |
|---|---|---|---|---|---|
| Spatial CV・RF の R² | 5 m | 0.8390 | 0.8390 | −0.00001 [−0.00003, +0.00000] | 0.7558 |
| | 10 m | 0.8386 | 0.8386 | −0.00001 [−0.00002, +0.00000] | 0.7472 |
| Spatial CV・線形回帰の R² | 5 m | 0.7661 | 0.7686 | +0.0024 [+0.0012, +0.0037] | 0.6892 |
| | 10 m | 0.7661 | 0.7681 | +0.0020 [+0.0011, +0.0029] | 0.6823 |
| Spatial CV・RF の RMSE（°C） | 5 m | 1.0530 | 1.0530 | +0.00004 [−0.00001, +0.00009] | 1.1309 |
| Spatial CV・線形回帰の RMSE（°C） | 5 m | 1.2695 | 1.2628 | −0.0066 [−0.0096, −0.0037] | 1.2759 |

- **RF はフラグを加えても変わらない。** ただし、これは建物の有無の効果が無いことを意味しない。有効母集団では `BUILD_EXISTS = 1` と `BUILD_H_MEAN > 0` が完全に同じ条件であり（5.3節）、RF は `BUILD_H_MEAN` だけで建物の有無とまったく同じ分割を作れるため、フラグは新しい情報を加えない
- **線形回帰はフラグで R² がわずかに上がる**（+0.002 前後で、区間は 0 を含まない）。0補完のもとでは、建物なしセルの高さが 0 のため `BUILD_EXISTS × BUILD_H_MEAN` は `BUILD_H_MEAN` と同じ値になり、建物ありセルの中の高さの傾きは高さの項だけで表せる。表せないのは建物の有無による切片の差で、フラグはこの切片の差を表す（交互作用を補うわけではない）
- 層別の R² が低いのは、層の LST のばらつきが小さい（分散で約 25% 小さい。4章）ことに加え、RMSE も大きい（RF 1.053 → 1.131 °C）ためである。標本が違うため、この差を「建物ありセルで予測が難しい」とまでは断定しない

### 5.3 変数の寄与と順位

建物の変数の値と順位（括弧内。説明変数はベースライン・層別 14、フラグ投入 15）である。5 m 版を示す（10 m 版の `BUILD_H_MEAN` は SHAP・不純度重要度で 3 構成とも 7 位、Permutation 重要度でベースライン・フラグ投入 8 位・層別 7 位。`BUILD_EXISTS` はいずれも 15 位）。

| 指標 | 変数 | ベースライン | フラグ投入 | 層別 |
|---|---|---|---|---|
| 平均絶対 SHAP（°C） | `BUILD_H_MEAN` | 0.069（7） | 0.068（7） | 0.106（7） |
| | `BUILD_COV` | 0.0066（12） | 0.0066（12） | 0.026（8） |
| | `BUILD_DEN` | 0.0064（13） | 0.0064（13） | 0.025（9） |
| | `BUILD_EXISTS` | — | 0.0012（15） | — |
| Permutation 重要度 | `BUILD_H_MEAN` | 0.0070（7） | 0.0069（7） | 0.0225（7） |
| | `BUILD_EXISTS` | — | 0.0000（15） | — |
| RF 不純度重要度 | `BUILD_H_MEAN` | 0.0071（7） | 0.0070（7） | 0.0297（7） |
| | `BUILD_EXISTS` | — | 0.0001（15） | — |

| 平均絶対 SHAP が全変数の合計に占める割合 | ベースライン | フラグ投入 | 層別 |
|---|---|---|---|
| `BUILD_H_MEAN`（5 m 版） | 2.60% | 2.57% | 4.25% |
| 建物の変数の合計（5 m 版） | 3.09% | 3.11% | 6.31% |
| 建物の変数の合計（10 m 版） | 2.71% | 2.73% | 5.40% |

- **フラグ投入では、`BUILD_EXISTS` は RF のどの重要度でも最下位で、`BUILD_H_MEAN` の寄与と順位はほとんど変わらない。** ただし、この結果から RF での「有無」と「高さ」の寄与は分けられない。有効母集団では0補完のセルがちょうど `BUILD_EXISTS = 0` のセルであり（実行のたびに検査している）、建物ありセルの `BUILD_H_MEAN` の最小値は 0.006 m で 0 より大きい（4章）。このため `BUILD_EXISTS = 1` と `BUILD_H_MEAN > 0` は完全に同じ条件で、`BUILD_H_MEAN` の低い閾値（例えば 1 m 以下）での分割は、建物の有無とほぼ同じ分け方になる。`BUILD_EXISTS` の寄与がほぼ 0 だったことは、有無ちょうどの分割がほとんど最良の分割にならなかったことを示唆するが、`BUILD_H_MEAN` の寄与に有無の成分が含まれていないことまでは示さない。RF で有無と高さを分ける材料になるのは層別（次項）だけである
- **層別では、建物の変数の寄与が大きくなる**（`BUILD_H_MEAN` の平均絶対 SHAP は 0.069 → 0.106 °C、建物の変数の合計の割合は 3.1% → 6.3%）。それでも `BUILD_H_MEAN` は 7 位のままで、上位は `NDBI`（0.865）・`POP_DEN_WORLDPOP2020`（0.526）・`LULC_BUILT_COV`（0.300）・`ELEV_MEAN`（0.297）が占める（ベースラインは `NDBI`・`LULC_BUILT_COV`・`POP_DEN_WORLDPOP2020`・`ELEV_MEAN`・`NDVI` の順）
- 層別で寄与が大きくなるのは、建物ありセルの中では建物の変数のばらつきが LST のばらつきに対して相対的に大きくなるためと考えられる。標本が違うため、値の差を構成の効果とは切り分けられない

### 5.4 標準化係数（線形回帰）と `BUILD_H_MAX` の符号の逆転

採用構成（`mean`）では `BUILD_H_MAX` をモデルに入れない。旧採用の観測 032305 の `both` 構成で見られた `BUILD_H_MEAN`（+0.0714）と `BUILD_H_MAX`（−0.1030）の符号の逆転は、共線性によるアーティファクトだったと結論づけている（[limited_analysis_multicollinearity.md](limited_analysis/limited_analysis_multicollinearity.md) 6.4.3節。共線性を解消した 3 構成では、いずれも −0.026〜−0.031 に収束した）。本分析では `both` 構成は回さず、採用構成での建物の変数の標準化係数を構成ごとに記録する（ランダム分割の線形回帰。括弧内は絶対値の順位）。

| 変数 | 版 | ベースライン | フラグ投入 | 層別 |
|---|---|---|---|---|
| `BUILD_H_MEAN` | 5 m | −0.020（12） | −0.041（9） | −0.050（7） |
| | 10 m | −0.021（12） | −0.041（9） | −0.045（7） |
| `BUILD_EXISTS` | 5 m | — | **+0.083**（6） | — |
| | 10 m | — | **+0.077**（6） | — |
| `BUILD_COV` | 5 m | +0.048（7） | +0.024（12） | +0.048（8） |
| `BUILD_DEN` | 5 m | −0.032（9） | −0.047（8） | −0.060（6） |

- **フラグを加えると、建物の有無は正、高さは負に分かれ、高さの係数の大きさは約 2 倍になる**（−0.020 → −0.041）。ベースラインの `BUILD_H_MEAN` の係数には、逆向きの 2 つの効果（建物がある → 高温、同じ建物ありセルの中では高い → 低温）が0補完で混ざっていた可能性がある。ただし、この比較だけでは0補完の効果を切り分けられない（6.1節）
- 層別でも高さの係数は負（−0.050）で、フラグ投入と同じ向きである。ただし、標準化は構成ごとの学習標本の平均と標準偏差で行うため（`src/common/regression_models.py`）、標本の違う層別とフラグ投入の標準化係数の大きさは直接比べられない。同じ構成どうしでは、2 版で向きと大きさはそろっている
- いずれも大きさは上位の変数（`NDBI` など）よりかなり小さい。高さが負に効く理由（建物の影・建物の素材・高層の建物の立地など）は本分析では確かめていない

### 5.5 VIF

| 構成 | 版 | 全変数の最大（変数） | `BUILD_EXISTS` | `BUILD_H_MEAN` | 10 を超える変数 |
|---|---|---|---|---|---|
| ベースライン | 5 m | 3.64（`BUILD_COV`） | — | 1.73 | なし |
| フラグ投入 | 5 m | 3.89（`BUILD_COV`） | 2.98 | 1.93 | なし |
| | 10 m | 3.43（`BUILD_COV`） | 3.14 | 1.95 | なし |
| 層別 | 5 m | 6.20（`NDBI`） | — | 1.34 | なし |

**`BUILD_EXISTS` は危険水準（10）を超える多重共線性を持ち込んでいない。** `BUILD_EXISTS` は `BUILD_COV`・`BUILD_DEN` から決定的に決まるが、その関係は「0 より大きいか」という非線形の関係であり、線形の従属は小さい。

## 6. 判断（たたき台）

### 6.1 「建物高さの寄与が小さい」は0補完による見かけの結果か

**判断（たたき台）: 主結果の「建物高さの寄与は小さい」という観察は、0補完による見かけの結果とは言えない。建物ありセルだけで学習しても寄与は小さいままだった。ただし、0補完は高さの寄与をいくらか小さく見せていた可能性がある。線形回帰では、建物の有無を加えると高さの係数の絶対値が約 2 倍になった。**

- 建物ありセルだけで学習しても（層別）、`BUILD_H_MEAN` は 7 位のままで、平均絶対 SHAP は全変数の合計の 4.3% にとどまる（5.3節）。割合はベースラインの 2.6% から約 1.6 倍になり、建物の変数の合計も 3.1% から 6.3% に増えるため、0補完が高さの寄与をいくらか小さく見せていた可能性はある。ただし標本が違うため、この増加を0補完の効果とは切り分けられない。少なくとも、順位を変えるほどの希釈は見られなかった
- RF のフラグ投入では `BUILD_H_MEAN` の寄与・順位・R² はほとんど変わらなかったが、有効母集団では `BUILD_EXISTS = 1` と `BUILD_H_MEAN > 0` が同じ条件のため、この結果は判断の材料にならない（5.3節）。RF で「有無」と「高さ」を分ける根拠は層別だけである
- 線形回帰では、同じ評価セルで `BUILD_EXISTS` を加えると、高さの標準化係数の絶対値が約 2 倍になった（−0.020 → −0.041。5.4節）。0補完のもとで、建物の有無による切片の差を高さの項が一部担っていた可能性はあるが、この比較だけでは0補完の効果を切り分けられない。標準化係数で高さの効き方を述べる場合は、フラグ投入の値を併記するのがよい（層別は標本が違うため、標準化係数の大きさを直接比べられない）
- 判定の見逃し（3章）は `BUILD_EXISTS = 0` に小さな建物片を含むセルを残すが、見逃しの少ない 5 m 版でも 10 m 版と同じ結論になった

学術的な判断と論文での書き方は研究者が決める。

### 6.2 既存の記述の訂正

[limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.2節は、`VALID_GIS_MASK == 1` を課したラン2を「建物が存在するセルへ限定する」ランと説明していた。`VALID_GIS_MASK` は建物・道路の指標のどれかが 0 より大きいセルを 1 とする列で（`src/analysis/build_dataset.py`）、道路だけがあるセルも含むため、ラン2でも0補完のセルが 32.24% 残る。同節の記述を訂正した。**これまでのランに、建物ありセルだけに限定した評価は無かった。本分析の層別がそれにあたる。**

## 7. データと出力

| 区分 | パス |
|---|---|
| 判定の見逃し（数値の正本） | `data/output/building_existence_separation/20220906_032358/building_existence_misses_results.json`・`building_existence_misses.csv` |
| 3 構成の比較（数値の正本） | 同ディレクトリの `fine5/`・`fine10/` の `configuration_comparison_results.json`・`configuration_comparison_{metrics,importance,vif,folds,building_share}.csv` |
| 6 ランの出力 | `data/output/limited/20220906_032358_be/`（標本の CSV は Git 管理外） |
| データセット（Git 管理外） | `data/output/datasets/dataset_limited_20220906_032358_hanoi_30m.gpkg`（10 m 版）・`dataset_limited_20220906_032358_bf5_hanoi_30m.gpkg`（5 m 版） |

スクリプトは `src/analysis/building_existence_separation.py`（サブコマンド `diagnose-misses`・`compare-runs`）と、分析スクリプトの `--building-existence` である。`compare-runs` は、3 ランの構成と実行条件（データセット・変数セット・建物高さ・水指数・人口・分析対象範囲・`LST_VALID_RATIO` の閾値・乱数シード・決定木本数などのモデル設定・空間 CV の分割数とブロックサイズ）が記録されていてそろっていること、フラグ投入の説明変数がベースラインに `BUILD_EXISTS` を足したものであること、層別の説明変数がベースラインと同じ（分散0で除いた列を除く）であること、ベースラインとフラグ投入の評価セルのダイジェストが同じことを検査してから比べる。

再現手順（5 m 版。10 m 版は `--dataset-path` と比較の入出力を読み替える）:

```bash
python -m src.analysis.building_existence_separation diagnose-misses --dataset fine10 data/output/datasets/dataset_limited_20220906_032358_hanoi_30m.gpkg --dataset fine5 data/output/datasets/dataset_limited_20220906_032358_bf5_hanoi_30m.gpkg --output-dir data/output/building_existence_separation/20220906_032358
# MODE は none・flag（共通評価セルを使う）
python -m src.analysis.analysis_rq3_limited --dataset-path data/output/datasets/dataset_limited_20220906_032358_bf5_hanoi_30m.gpkg --output-dir data/output/limited/20220906_032358_be --variable-set both --building-height mean --water-index none --population-source worldpop2020 --analysis-area roi --scale 30 --lst-valid-ratio-threshold 0.5 --sample-size 100000 --random-state 42 --cv-splits 5 --block-size-m 2700 --shap-sample-size 2000 --shap-background-size 500 --rf-trees 300 --building-existence MODE --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
# 層別は共通評価セルを使わない
python -m src.analysis.analysis_rq3_limited --dataset-path data/output/datasets/dataset_limited_20220906_032358_bf5_hanoi_30m.gpkg --output-dir data/output/limited/20220906_032358_be --variable-set both --building-height mean --water-index none --population-source worldpop2020 --analysis-area roi --scale 30 --lst-valid-ratio-threshold 0.5 --sample-size 100000 --random-state 42 --cv-splits 5 --block-size-m 2700 --shap-sample-size 2000 --shap-background-size 500 --rf-trees 300 --building-existence stratify
python -m src.analysis.building_existence_separation compare-runs --baseline data/output/limited/20220906_032358_be/dataset_limited_20220906_032358_bf5_hanoi_30m_both_bh_mean_wi_none_evaluation_cells_seed42_results.json --flag data/output/limited/20220906_032358_be/dataset_limited_20220906_032358_bf5_hanoi_30m_both_bh_mean_wi_none_be_flag_evaluation_cells_seed42_results.json --stratify data/output/limited/20220906_032358_be/dataset_limited_20220906_032358_bf5_hanoi_30m_both_bh_mean_wi_none_be_stratify_results.json --output-dir data/output/building_existence_separation/20220906_032358/fine5
```

## 8. 次のステップ

- 6.1節の判断と論文（考察 5.1.2 項の「第三」の理由・建物高さの0補完）への反映を研究者が判断する。原稿は本分析では変更していない
- フラグ投入では、RF の `BUILD_EXISTS` の寄与は最下位だった一方、線形回帰では標準化係数が 6 位（+0.08）だった。RF では `BUILD_H_MEAN` の低い閾値の分割が建物の有無とほぼ同じ分け方になるため、`BUILD_EXISTS` の寄与が小さくても、有無の情報が使われていないとは言えない（5.3節）。`NDBI` と市街地の面積率を説明変数から除いた感度分析（[excluded_features_sensitivity_results.md](excluded_features_sensitivity_results.md)）で `--building-existence flag` を組み合わせた場合に `BUILD_EXISTS` の寄与が表に出るかは、確かめていない。RF で有無と高さを分けるには、本分析の層別のように建物ありセルだけで比べる設計が要る
- 判定を厳密にして見逃しのセルを「建物あり」へ移すと、それらのセルは高さが NULL のため非NULL要求のフィルタで母数から外れる。本分析では現行の定義のまま見逃しの規模を記録するにとどめた
- 都心部・他の解像度・他の観測では確かめていない
