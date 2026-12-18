# LST 算出の放射率が NDVI に依存することの感度分析 結果

**最終更新**: 2026-12-18  
**関連ドキュメント**: [limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.9節・[limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8章, [satellite_only_analysis_results_cellbased.md](satellite_only_analysis_results_cellbased.md) 7章, [gee_calc_LST.md](../02_methods/gee_calc_LST.md) 5.2節・8.3節, [analysis_workflow.md](../02_methods/analysis_workflow.md) 5.3.3節, [research_guide.md](../01_planning/research_guide.md)  
**対象RQ**: RQ1（どの説明変数が LST に対して支配的か）。RQ3 の2シナリオの結果を材料に用いる  
**前提知識**: SMW 法による LST の算出（[gee_calc_LST.md](../02_methods/gee_calc_LST.md)）、共通評価セル・補正 t 区間（[analysis_workflow.md](../02_methods/analysis_workflow.md) 5.3.3節）

---

## 1. 位置づけ

本研究の LST は SMW 法（S1 Ermida et al., 2020）で算出しており、地表面放射率を**同じシーンの NDVI から**求めている（FVC = ((NDVI − 0.2)/(0.86 − 0.2))²、ε = 0.99·FVC + (1 − FVC)·ε_bare。[gee_calc_LST.md](../02_methods/gee_calc_LST.md) 5.2節）。説明変数の `NDVI` が目的変数 `LST` の算出式に入るため、RQ1 で NDVI の寄与を論じると、算出式に由来する見かけの結びつきを「植生の効果」として読むおそれがある。

本ドキュメントは、放射率を NDVI に依存させない対照（ASTER GEDv3 の静的な放射率 EM0）で LST を作り直し、モデルの性能と変数の寄与・順位がどう変わるかを調べた結果を記録する。あわせて、旧採用の観測の LST がどの方式で算出されたかを確かめた結果（[limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.9節の記述の訂正の根拠）を記録する。

### 1.1 EM0 版の位置づけと結果の読み方

- **EM0 版は主たる LST の候補ではなく、感度分析の対照である。** EM0 は参照実装の `use_ndvi=false`（放射率を ASTER から直接得る）にあたる正式な選択肢だが、S1 の地上検証（Landsat 8 の全体の RMSE は、結論の値で 2.1 °C 相当、外れ値除去後の各局の平均で 1.9 °C 相当）は NDVI 補正ありの構成で行われている。S6 Garzón et al. (2021) では熱帯都市の地上 LST との比較で ASTER GEDv3 の放射率が劣った（R² 0.27。Sentinel-2 由来 Fcover は 0.78）。ASTER GEDv3 は 2000〜2008 年の平均（100 m）であり、その後の市街化や観測時点の植生を反映しない
- **結果の読み方は非対称である。** EM0 版は「同じシーンの NDVI への依存」を外す代わりに「放射率の精度の低下」を持ち込む
  - EM0 版でも性能・寄与・順位がほとんど変わらない → NDVI の二重利用による水増しの懸念は小さいことを支持する。ただし、EM0 の誤差が NDVI への依存の影響を打ち消した場合も同じ結果になりうるため、この比較だけでは懸念が小さいと確定できない
  - 大きく変わる → 依存の除去によるのか、EM0 の誤差によるのかを本分析だけでは区別できない
- 放射率は物理的にも植生に依存するため、物理的に妥当な放射率ほど植生と無関係にはならない。本分析が答えるのは「同じシーンの NDVI を算出式から外しても結論が保たれるか（頑健性）」である
- LST 算出アルゴリズム（SMW・RTE・Split-Window・USGS Level-2 の `ST_B10` など）の違いへの頑健性は扱わない。先行研究の算出法も大半が NDVI 由来の放射率を使うため、算出法を揃えても NDVI の二重利用の問いには答えられず、別の問いになるためである

## 2. 今回実施したこと

1. 旧採用の観測 `2023-07-07T03:23:05`（032305）の既存 LST GeoTIFF がどの方式で作られたかを、点の値の照合で確かめた（3章）
2. 主採用の観測 `2022-09-06T03:23:58`（032358）について、NDVI 版（分析に用いる LST と同じ条件）と EM0 版の LST・放射率を、現行のコードで GEE から同時に再出力した。4章・5章の数値は、Landsat の本来の格子（EPSG:32648・30 m）で出力し直した版による（[lst_native_grid_replacement_results.md](lst_native_grid_replacement_results.md)。EPSG:4326 へ再サンプリングしていた旧版との違いは同文書の9章）。EM0 は ASTER から直接取るため SR の雲マスクを引き継がないので、EM0 版は全バンドを雲マスク後の SR から求めた NDVI の有効画素に限った（初回の出力ではこの処理が無く、雲の画素にも EM0 版の LST が入っていた。修正して出し直した結果を本ドキュメントに記録する）
3. 再出力した NDVI 版が既存の LST GeoTIFF と画素単位で一致することを確かめ、2 つの LST の差が放射率だけに由来することを担保した（4.1節）
4. ΔLST = LST(NDVI 版) − LST(EM0 版) の分布・NDVI 階級別の傾向・NDVI と LST の相関の変化を集計した（4章）
5. EM0 版の LST でパラメータテーブル・データセットを作り直し、衛星データのみ・衛星＋オープンGISデータ（採用構成）を既存と同じ共通評価セルで実行して、NDVI 版のランと比べた（5章）

## 3. 旧採用の観測（032305）の LST の算出方式の確認

### 3.1 方法

既存の LST GeoTIFF（`data/satellite/lst/2023/LST_Landsat8_20230707_032305Z.tif`、シーン `LC08_127045_20230707`）の有効画素から 500 点を無作為に選び（乱数シード 42、画素の中心）、同じグリッド（EPSG:4326・既存 GeoTIFF のアフィン変換）で GEE から 3 方式の LST を取得して既存の値と比べた。許容差は 0.001 °C とした。

- SMW 法・NDVI 由来の放射率（分析に用いる LST の条件）
- SMW 法・ASTER GEDv3 の静的な放射率（EM0）
- Simple 法（Collection 2 Level-2 の `ST_B10` のスケーリングのみ）

値は現行のコードで算出した。既存 GeoTIFF の作成（2026-04-06）の後に雲マスクの条件が変わっている（Cirrus・Snow の追加）が、500 点のうち現行のマスクで欠測になった点はなかった。

### 3.2 結果

差は「方式 − 既存 GeoTIFF」である。

| 方式 | 比べた点 | 許容差以内の点 | 差の平均 | 差の絶対値の中央値 | 差の絶対値の最大 |
|---|---|---|---|---|---|
| SMW・NDVI 由来の放射率 | 500 | **500** | 0.000 °C | 0.000 °C | 2.8×10⁻¹³ °C |
| SMW・EM0 | 500 | 33 | +0.290 °C | 0.180 °C | 2.309 °C |
| Simple（`ST_B10`） | 500 | 0 | +8.430 °C | 8.440 °C | 16.106 °C |

**032305 の LST は SMW 法・NDVI 由来の放射率で算出されていた。** [limited_analysis_processing.md](limited_analysis/limited_analysis_processing.md) 3.9節の旧記述（`ST_B10` をスケーリングしている）は誤りであり、同節を訂正した。

数値の正本は照合時の出力 `data/output/lst_emissivity_sensitivity/20230707_032305_method_check/method_check_results.json`（コミット 125eb34 の時点。その後削除）である。照合に用いたスクリプトの機能と出力は、照合を終えた時点で取り除いた（結果が週次の陳腐化チェックで要再実行と判定され続けるのを避けるため）。

Simple 法が SMW 法より平均で 8.4 °C 高い理由は調べていない（未確認。本分析の範囲外）。

## 4. 放射率による LST の差（032358）

### 4.1 再出力した NDVI 版の一致

再出力した NDVI 版は、既存の LST GeoTIFF（`data/satellite/lst/2022/LST_Landsat8_20220906_032358Z.tif`）と**有効画素の位置（3,492,758 画素）・値ともに完全に一致した**（差の絶対値の最大 0）。EM0 版との差は放射率の違いだけに由来する。

### 4.2 差の分布

集計は各ラスタで有効な画素（雲マスク・ASTER GED の欠測を除く）に限り、ROI 全体ではない。画素単位（30 m）で、分析のセル集計・欠測除去を経ていない。

| 項目 | 値 |
|---|---|
| 有効画素数 | NDVI 版・EM0 版とも 3,492,758（位置も一致） |
| ΔLST の平均（標準偏差） | −0.364 °C（0.325） |
| ΔLST の中央値 [5〜95 パーセンタイル] | −0.338 [−0.880, +0.012] °C |
| ΔLST の最小 / 最大 | −41.283 / +0.775 °C |
| Δε（NDVI 版 − EM0 版）の平均 | +0.0086 |

ΔLST が負であることは、EM0 版の LST の方が高いことを意味する。

### 4.3 NDVI 階級別の差

| NDVI 階級 | 画素数 | ΔLST の中央値（NDVI 版 − EM0 版） | ΔLST の 5〜95 パーセンタイル | Δε の平均 |
|---|---|---|---|---|
| −1.0〜0.0 | 125,902 | 0.000 | −0.358〜0.000 | +0.0016 |
| 0.0〜0.2 | 170,143 | 0.000 | −0.041〜+0.065 | −0.0001 |
| 0.2〜0.4 | 549,842 | −0.011 | −0.077〜+0.058 | +0.0003 |
| 0.4〜0.6 | 862,656 | −0.186 | −0.353〜−0.060 | +0.0044 |
| 0.6〜0.8 | 1,471,455 | −0.539 | −0.818〜−0.322 | +0.0130 |
| 0.8〜1.0 | 312,159 | −0.854 | −1.353〜−0.599 | +0.0221 |

階級は左端のみ下限を含み、他は（下限, 上限]。**差は植生の多い画素に集中し、NDVI 0.4 以下では中央値がほぼ 0 である**（NDVI が負の階級には 5 パーセンタイルで −0.36 °C 程度の裾がある）。 空間的にも、差が大きいのは西部の山地・森林と北部の植生地で、都心部はほぼ 0 である（`lst_difference_map.png`）。

### 4.4 NDVI と LST の相関

| 組 | Pearson r（画素単位） |
|---|---|
| NDVI と LST（NDVI 版） | −0.224 |
| NDVI と LST（EM0 版） | −0.136 |
| NDVI と ΔLST | −0.779 |

NDVI 由来の放射率を外すと、NDVI と LST の負の相関は約 4 割弱まる。NDVI と ΔLST には強い負の相関があるが、比例ではない（NDVI 0.4 以下では中央値がほぼ 0 で、それより上で大きくなる。4.3節）。

### 4.5 外れ値

|ΔLST| > 3 °C の画素は 1,084（有効画素の 0.03%）である。これらの画素では EM0 が 0.476〜0.916（中央値 0.895）と低く、NDVI は 0.617〜0.893 だった（`lst_difference_results.json` の `large_differences`）。EM0 は ASTER GEDv3 の値をそのまま用いるため、ASTER 側の異常値と考えられる（推定・未確認）。外れ値は少数であり、5章の分析で除外はしていない。外れ値は分析の目的変数にも届いており、欠測除去後のデータセット全体での LST の最大は NDVI 版 52.85 °C に対し EM0 版 69.47 °C である（両シナリオの `target_distribution`）。評価セル 10 万件に含まれるかは確かめていない。

## 5. 分析ランの比較（032358・共通評価セル）

### 5.1 実行条件

- 評価セル: `data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv`（10 万件・ブロック 2,700 m・GroupKFold 5 分割）。NDVI 版のラン（[limited_analysis_main_20220906.md](limited_analysis/limited_analysis_main_20220906.md) 8.6節・[satellite_only_analysis_results_cellbased.md](satellite_only_analysis_results_cellbased.md) 7章）と同じセル・同じ fold・同じ乱数シード（42）・同じ決定木本数（300）
- 衛星＋オープンGISデータは採用構成（変数セット `both`・建物高さ `mean`・水指数 `none`・土地被覆 GLC・人口 WorldPop2020）
- EM0 版のデータセットは、既存と行数（3,739,454）・列・`cell_id` が一致し、異なるのは `LST` の値だけで、欠測の位置と `LST_VALID_RATIO` は一致する。目的変数の母数も両版で同じである（衛星＋オープンGISデータ 3,446,608 セル・衛星データのみ 3,491,970 セル）
- 差の向きは **EM0 版 − NDVI 版**

### 5.2 モデル性能

Spatial CV の値は fold 平均、区間は fold ごとの対応のある差の 95% 補正 t 区間（自由度 4）である。

| シナリオ | 指標 | NDVI 版 | EM0 版 | 差（EM0 版 − NDVI 版）[95% 補正 t 区間] |
|---|---|---|---|---|
| 衛星＋オープンGISデータ | Spatial CV・RF の R² | 0.8386 | 0.8158 | −0.0229 [−0.0323, −0.0135] |
| 衛星＋オープンGISデータ | Spatial CV・線形回帰の R² | 0.7661 | 0.7402 | −0.0258 [−0.0357, −0.0160] |
| 衛星＋オープンGISデータ | Spatial CV・RF の RMSE（°C） | 1.0541 | 1.0754 | +0.0212 [−0.0110, +0.0535] |
| 衛星＋オープンGISデータ | ランダム分割・RF の R² | 0.8581 | 0.8405 | −0.0176 |
| 衛星データのみ | Spatial CV・RF の R² | 0.7547 | 0.7240 | −0.0307 [−0.0377, −0.0236] |
| 衛星データのみ | Spatial CV・線形回帰の R² | 0.6938 | 0.6688 | −0.0250 [−0.0326, −0.0175] |
| 衛星データのみ | Spatial CV・RF の RMSE（°C） | 1.3014 | 1.3176 | +0.0162 [−0.0078, +0.0403] |
| 衛星データのみ | ランダム分割・RF の R² | 0.7592 | 0.7298 | −0.0294 |

- **R² は両シナリオ・両モデルで下がり（Spatial CV で 0.023〜0.031、ランダム分割で 0.018〜0.029）、Spatial CV の区間は 0 を含まない。** RMSE の差は区間が 0 を含む。ただし RF の MAE は両シナリオとも区間が 0 を含まずに悪化した（衛星＋オープンGISデータ +0.011 °C [+0.005, +0.017]、衛星データのみ +0.009 °C [+0.005, +0.013]。`run_comparison_results.json`）。誤差が変わらないとは読まない
- 目的変数の分布は、欠測除去後のデータセット全体（上記の母数。評価セル 10 万件ではない）で、衛星＋オープンGISデータが平均 32.221 → 32.586 °C・標準偏差 2.639 → 2.514 °C、衛星データのみが 32.210 → 32.574 °C・2.652 → 2.529 °C だった。EM0 版は LST の散らばりが小さく、R² の低下の一部はこれによる可能性がある（推定。評価セルでの分布は確かめていない）

### 5.3 変数の寄与と順位

順位の Spearman 相関と上位 5 変数（衛星データのみは 3 変数）を示す。

| シナリオ | 寄与の指標 | 順位の Spearman 相関 | 上位の一致 |
|---|---|---|---|
| 衛星＋オープンGISデータ | 平均 \|SHAP\| | 0.996 | **順番まで同じ**（`NDBI` → `LULC_BUILT_COV` → `POP_DEN_WORLDPOP2020` → `ELEV_MEAN` → `NDVI`） |
| 衛星＋オープンGISデータ | Permutation 重要度 | 0.969 | 顔ぶれは同じ。`LULC_BUILT_COV` が 5 位 → 2 位 |
| 衛星＋オープンGISデータ | 不純度重要度 | 0.938 | 顔ぶれは同じ。`LULC_BUILT_COV` が 5 位 → 1 位、`NDBI` が 1 位 → 2 位 |
| 衛星＋オープンGISデータ | 標準化係数（絶対値） | 0.829 | 顔ぶれが変わる。`NDVI` が 11 位 → 3 位 |
| 衛星データのみ | 4 指標すべて | 1.000 | `NDBI` → `NDWI` → `NDVI` で変わらない |

`NDVI` の値の変化は次のとおりである。

| シナリオ | 寄与の指標 | NDVI 版 | EM0 版 | 変化 |
|---|---|---|---|---|
| 衛星＋オープンGISデータ | 平均 \|SHAP\| | 0.2103 | 0.2056 | −2% |
| 衛星＋オープンGISデータ | Permutation 重要度 | 0.0854 | 0.1060 | +24% |
| 衛星＋オープンGISデータ | 標準化係数 | +0.0243 | +0.1168 | 符号は正のまま増加 |
| 衛星データのみ | 平均 \|SHAP\| | 0.2918 | 0.2662 | −9% |
| 衛星データのみ | Permutation 重要度 | 0.0890 | 0.0836 | −6% |
| 衛星データのみ | 標準化係数 | −0.2796 | −0.2395 | 負のまま縮小 |

- 衛星＋オープンGISデータでは、`NDBI` の平均 |SHAP| が 1.0977 → 0.8711 に下がり、`LULC_BUILT_COV` が 0.3888 → 0.5304 に上がった。両変数の順位（1・2 位）は変わらない
- 衛星＋オープンGISデータの標準化係数の `NDVI` の大きな変化は、`NDVI` が `NDBI`・土地被覆と強く相関すること（VIF。[limited_analysis_multicollinearity.md](limited_analysis/limited_analysis_multicollinearity.md) 6章）による係数の不安定さを含むと考えられる（推定）

### 5.4 NDVI の SHAP 依存図の比較（目視）

各ランの `*_shap_dependence_NDVI.png` を NDVI 版と EM0 版で見比べた（数値化はしていない）。

| シナリオ | NDVI < 0.2（水域・裸地） | NDVI ≥ 0.2（植生域） |
|---|---|---|
| 衛星＋オープンGISデータ | 両版とも強い負の寄与（最小は NDVI 版 −2.5 前後・EM0 版 −3.0 前後）で、形はほぼ変わらない | NDVI 版では NDVI が上がるにつれ寄与が +0.3 前後から −0.2 前後へ下がる（植生の冷却効果に見える傾き）。**EM0 版ではこの下向きの傾きが消え、0 前後から +0.25 前後へわずかに上がる** |
| 衛星データのみ | 両版とも強い負の寄与で、ほぼ変わらない | 両版とも NDVI 0.75 以上で急に下がる形が残る。最小は −2.0 前後 → −1.5 前後に弱まる |

衛星＋オープンGISデータの植生域での傾きの幅は、NDVI 版の下がり（約 0.5）と EM0 版の上がり（約 0.25）を合わせて約 0.75 であり、4.3節の ΔLST の NDVI 0.2 → 0.85 での変化（約 0.85 °C）に近い大きさである。**この傾きの相当部分は、LST の算出式に NDVI が入っていることで説明できる可能性がある**（推定）。一方で、EM0 の誤差が植生域の実際の冷却を見えなくした可能性も残り、本分析では区別できない（1.1節）。

## 6. 解釈と RQ1 での記述方針

### 6.1 解釈（たたき台）

- **平均 |SHAP| の上位 5 変数の順位は、放射率の取り方によらず順番まで変わらなかった。** 衛星データのみでは 3 変数の順位が 4 指標とも全く同じだった。衛星＋オープンGISデータの平均 |SHAP| では、寄与の小さい下位の変数どうしが入れ替わった（`BUILD_DEN` 12→11 位・`LULC_WETLAND_COV` 11→12 位。順位の Spearman 相関 0.996）。一方、衛星＋オープンGISデータの Permutation 重要度・不純度重要度・標準化係数では順位が動いた（5.3節）。この結果は、平均 |SHAP| で報告する上位の変数の順位が NDVI の二重利用で水増しされている懸念は小さいことを支持する。ただし、EM0 の誤差が依存の影響を打ち消した可能性も残り、この EM0 対照だけでは懸念が小さいと確定できない（1.1節）
- **植生域での NDVI の効き方は頑健でない。** 衛星＋オープンGISデータでは、NDVI の植生域での負の傾きが EM0 版で消える。この傾きは植生の冷却効果として読める形だが、放射率の算出式に由来する部分を含みうる。一方、NDVI の平均 |SHAP| の大きさは、衛星＋オープンGISデータでほぼ変わらない（−2%。衛星データのみは −9%）。傾きが変わっても、平均 |SHAP| という全体の大きさには表れにくい
- 水域・裸地（NDVI < 0.2）での NDVI の強い寄与と、衛星データのみでの高 NDVI 域の下がり方は、EM0 版でも残る
- R² の低下（0.02〜0.03 程度）と、植生域の傾きの消失は、依存の除去によるのか EM0 の誤差によるのかを区別できない

### 6.2 RQ1 での記述方針（2026-11-13 研究者決定）

- **主たる LST は NDVI 版（SMW 法・NDVI 由来の放射率）のままとする。** S1 および多くの先行研究の構成と整合する。EM0 版を主たる LST にしない理由は 1.1節のとおり
- RQ1 では、変数の寄与の**上位の順位**（平均 |SHAP| の上位 5 変数）は放射率の算出方法によらず変わらないことを、本感度分析を根拠に記述する。寄与の小さい下位の変数どうしの入れ替わりや、Permutation 重要度など他の指標では一部の順位が動くことも併記する
- 一方で、**NDVI の寄与の大きさ、特に植生域で冷却効果に見える傾きは、放射率の算出方法に左右され、一部は LST の算出式に由来しうる**ことを、限界として明記する
- 植生の冷却効果の根拠として、NDVI の SHAP（寄与の大きさ・依存図の傾き）を単独で用いない

本来の格子で作り直した結果（2026-12-08）でも、上位 5 変数の順位は変わらず、植生域の傾きが EM0 版で消える点も変わらなかったため、方針は据え置く。ただし、旧版で見られた NDVI の平均 |SHAP| の低下（衛星＋オープンGISデータで約 2 割）は、新版では −2% と小さい。限界として書くのは、主に植生域での傾き（依存図の形）である。

## 7. データと出力

| 区分 | パス |
|---|---|
| 再出力した LST・放射率（Git 管理外） | `data/satellite/lst_emissivity_sensitivity/{ndvi,em0}/2022/` |
| 出力タスクの記録 | `data/output/lst_emissivity_sensitivity/20220906_032358/export_tasks.json` |
| LST の差の集計（数値の正本） | `data/output/lst_emissivity_sensitivity/20220906_032358/lst_difference_results.json`・`lst_difference_by_ndvi_class.csv` |
| LST の差の図 | 同ディレクトリの `lst_difference_map.png`・`lst_difference_by_ndvi_class.png` |
| ランの比較（数値の正本） | 同ディレクトリの `run_comparison_results.json`・`run_comparison_metrics.csv`・`run_comparison_importance.csv`・`run_comparison_folds.csv` |
| EM0 版のラン | `data/output/limited/20220906_032358_common_evaluation_lst_em0/`・`data/output/satellite_only_cellbased/20220906_032358_common_evaluation_lst_em0/` |
| EM0 版のパラメータテーブル・データセット（Git 管理外） | `data/output/params_lst_em0/hanoi/30m/`・`data/output/datasets/dataset_{limited,satellite_only}_20220906_032358_lstem0_hanoi_30m.gpkg` |

再現手順:

```bash
python -m src.gee.gee_export_lst_emissivity_variants --observation-datetime 2022-09-06T03:23:58 --native-grid
# Drive から data/satellite/lst_emissivity_sensitivity/{ndvi,em0}/2022/ へ配置（手作業）
python -m src.analysis.lst_emissivity_sensitivity lst-diff --observation-datetime 2022-09-06T03:23:58
python -m src.analysis.urban_params --city hanoi --lst-file data/satellite/lst_emissivity_sensitivity/em0/2022/LST_Landsat8_20220906_032358Z.tif --scales 30 --output-dir data/output/params_lst_em0
# data/output/params/hanoi/30m/ から mask_roi・build_gba・road_osm・elev_fabdem・lulc_glc2022・ntl_viirs2023・pop_worldpop2020・pop_landscan2020・pop_landscan2023・idx_20220906_032358 を data/output/params_lst_em0/hanoi/30m/ へコピー
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario limited --tables idx_20220906_032358 lst_20220906_032358 --name limited_20220906_032358_lstem0 --params-dir data/output/params_lst_em0
python -m src.analysis.build_dataset --city hanoi --scale 30 --scenario satellite_only --tables idx_20220906_032358 lst_20220906_032358 --name satellite_only_20220906_032358_lstem0 --params-dir data/output/params_lst_em0
python -m src.analysis.analysis_rq3_satellite_only --dataset-path data/output/datasets/dataset_satellite_only_20220906_032358_lstem0_hanoi_30m.gpkg --output-dir data/output/satellite_only_cellbased/20220906_032358_common_evaluation_lst_em0 --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
python -m src.analysis.analysis_rq3_limited --dataset-path data/output/datasets/dataset_limited_20220906_032358_lstem0_hanoi_30m.gpkg --output-dir data/output/limited/20220906_032358_common_evaluation_lst_em0 --evaluation-cells data/output/common_evaluation/20220906_032358/evaluation_cells_seed42.csv
python -m src.analysis.lst_emissivity_sensitivity compare-runs --observation-datetime 2022-09-06T03:23:58 --pair limited {NDVI 版の results.json} {EM0 版の results.json} --pair satellite_only {NDVI 版の results.json} {EM0 版の results.json}
```

## 8. 次のステップ

- 修士論文の RQ1 の章で、6.2節の方針に沿って NDVI の寄与と限界を記述する
- 植生の効果を NDVI 以外の変数（土地被覆の樹木被覆率など）で示せるかは未検討である。衛星＋オープンGISデータでは `LULC_TREE_COV` の寄与が小さく（平均 |SHAP| 0.02 前後）、現状では代わりの根拠にならない
- ASTER GEDv3 の異常値（4.5節）の確認、EM0 以外の NDVI に依存しない放射率（土地被覆クラス別の放射率・Sentinel-2 Fcover など）による確認は行っていない。前者は依存を `LULC_*` へ移すだけで、後者は別センサの植生量に依存するため、いずれも NDVI の二重利用の問いへの答えは限られる（1.1節）
