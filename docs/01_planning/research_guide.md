# 研究計画書

**最終更新**: 2026-12-08  
**関連ドキュメント**: [research_positioning.md](research_positioning.md)（4章の分割先）, [analysis_workflow.md](../02_methods/analysis_workflow.md), [urban_structure_parameters.md](urban_structure_parameters.md), [available_gis_data.md](available_gis_data.md), [previous_studies_report.md](../04_archive/previous_studies_report.md), [CLAUDE.md](../../CLAUDE.md)  
**前提知識**: LST・ROI・データシナリオ（衛星データのみ／衛星＋オープンGISデータ、付録の測量建物置き換え）の定義（[CLAUDE.md](../../CLAUDE.md) 最小用語集）

## 1. 研究題目（仮）

ベトナム・ハノイを対象とした地表面温度と都市構造の関係性評価に関する研究

## 2. 研究背景・問題意識

### 2.1 社会的背景

近年ハノイでは急速な都市化と人口集中に伴い都市ヒートアイランド現象が顕在化しており都市環境の悪化や住民の健康リスクが懸念されている。この結びつきはハノイにおいて定量的にも示されており、Derdouri et al. (2021)のレビュー<sup>[7]</sup>は、ハノイ内城部で市街地（urban areas）が1%増加すると地表面温度が0.075〜0.108°C上昇すると推定したTran et al. (2017)の結果を報告している。これはハノイにおいて都市化と地表面温度の上昇の関連が定量的に示された一例であり、都市構造のどの要素がこの上昇に関与しているかを検討する必要がある。

### 2.2 学術的背景

都市ヒートアイランド現象を対象とした研究は、これまで主にリモートセンシング技術を用いた地表面温度（LST）の算出およびその空間分布特性の把握を中心に発展してきた。特にLandsatシリーズなどの中分解能衛星データを用いたLST推定手法は多くの研究で確立されており、近年ではGoogle Earth Engine（GEE）を活用した大規模・長期時系列解析も一般化しつつある<sup>[1]</sup>。

一方で、LSTと都市構造の関係性を定量的に評価する研究においては、都市構造をNDVIやNDBIといった限られた指標で表現する例が多い。実際、ベトナム・ダナン市を対象とした研究では、著者自身が、NDVI・NDBIのみの評価では建物高さや人口密度などを捉えられないと限界を明記している<sup>[2]</sup>。このように、建物形態、道路構造、水域、人口集積などを含む包括的な都市構造の影響を同時に評価した研究は限定的である。

また、都市構造要因を複数同時に扱う場合でも、相関分析や単純な回帰分析に留まるケースが多い。機械学習を用いた研究では、Random Forestによる変数重要度評価<sup>[4]</sup>や、Multiple Linear Regressionによる寄与率の定量化<sup>[6]</sup>、近年では勾配ブースティング<sup>[8]</sup><sup>[10]</sup>や木ベースのアンサンブル<sup>[15]</sup>とSHAPを組み合わせた寄与の解釈などの試みがあるものの、各要因の寄与度を体系的に比較し、かつ空間スケールの影響を明示的に扱った研究は依然として限定的である。特に、空間スケールの影響については、近傍効果（隣接セルの影響）を考慮した分析<sup>[5]</sup>が英国などのデータ整備が進んだ地域で行われているものの、途上国都市への適用例は少ない（本研究では近傍効果の分析は今後の課題とし、集計単位と対象範囲の比較を扱う。§4.2 第三）。ハノイでは移動窓によるスケール別評価が行われているが<sup>[9]</sup>、そこでの説明変数は土地利用3クラスの被覆率に限られており、多様な都市構造パラメータについて集計単位や対象範囲を変えて関係性の変化を比べる設計は検討されていない。

さらに、SUHI研究の対象の多くは発展途上国の都市であるが<sup>[7]</sup>、測量データや詳細な都市データを用いた研究は、英国の詳細な地形図を用いたS5<sup>[5]</sup>のようにデータ整備が進んだ地域で行われており、途上国大都市ではそうしたデータが制約される。熱帯・亜熱帯途上国都市（コロンビア<sup>[6]</sup>、ベトナム<sup>[2]</sup>等）を対象とした研究もあるが、データ制約下における分析手法の体系的な検証は不十分である。オープンデータを主とした分析例は現れつつあり<sup>[10]</sup>、オープンデータだけで構成し、空間的自己相関を考慮した検証（空間ブロックによる交差検証）を行った例もある<sup>[15]</sup>。しかしこれらはデータの構成を1通りに固定しており、衛星データだけの構成にオープンGISデータを加えたときに説明力と変数の寄与順位がどう変わるかを、同一の検証設計のもとで比べた研究は見当たらない。このような背景から、データ制約下においても適用可能な分析手法を検討し、都市構造とLSTの関係を定量的に把握することが学術的課題として残されている。

### 2.3 問題意識

* 既往研究・既存手法の限界を調査する必要がある

## 3. 研究目的・研究課題

### 3.1 研究目的

本研究の目的は植生・水域などの土地被覆、建物・道路などの人工構造物、人口と人間活動、地形といった都市を構成する要素が地表面温度分布に与える影響を定量的に明らかにしヒートアイランド現象の発生要因を空間的に把握することである。また途上国大都市を対象とすることで社会主義国家や途上国といった要因によるデータ制約下における分析手法の有効性を検証することも重要な目的の一つである。

### 3.2 研究課題（Research Questions）

RQ1：ハノイを対象として、Landsat 8/9（30m）のLSTと都市構造パラメータを組み合わせた場合、空間的自己相関を考慮した検証のもとで、どの説明変数がLSTに対して支配的か？
RQ2：都市構造パラメータとLSTの関係性（説明力と変数の寄与順位）は、空間集計単位（グリッド解像度）と分析対象範囲（都心部／郊外を含む全域）の違いによってどのように変化するか？
RQ3：詳細な測量データが限定的な条件下において、衛星データにオープンGISデータを加えることで、LST分布の説明力と変数の寄与順位はどの程度変わるか？

### 3.3 期待される成果

本研究により都市構造と熱環境の関係が定量的に示されることでハノイにおける持続可能な都市計画や環境改善施策の立案に資する科学的知見を提供できると期待される。また人工衛星データと統計解析・機械学習を組み合わせた分析枠組みは、主軸の2シナリオ（衛星データのみ／衛星＋オープンGISデータ）がいずれも衛星データとオープンデータだけで構成されるため、他都市でも同じ手順で適用できる形で提示する。ただし本研究の検証はハノイ1都市に限られるため他都市への一般化は本研究の範囲外とし（§4.2 第四）、急速に都市化が進むアジア諸都市への適用は今後の課題とする。さらにデータ制約下でも実施可能な分析手法を提示することで国際的な都市環境研究の発展にも寄与することが期待される。

成果は以下の形態で提示する。

* 修士論文としての成果
* 可視化成果（地図・モデル）
* 将来的な応用可能性

---

## 4. 研究の新規性・位置づけ

本章の本文（4.1 既往研究の整理、4.2 本研究の新規性、4.3 先行研究との差別化、4.4 先行研究から得られた重要知見（RQ別整理））は [research_positioning.md](research_positioning.md) に置く。要点は次のとおりである。

* 新規性は次の3点に置く。第一に、建物高さを含む都市構造パラメータの包括的評価（指標を増やすことや建物高さを用いること一般ではなく、ベトナム都市（ハノイ）で建物高さを変数セットに含める点に絞る）。第三に、空間集計単位と対象範囲による関係性の変化の明示的評価（グリッド解像度を変える比較そのものではなく、説明変数の拡張・Spatial CV・分析対象範囲の比較軸をハノイで組み合わせる点に置く）。第四に、データ制約下での適用可能性の検証（オープンデータで分析すること自体ではなく、衛星データのみと衛星＋オープンGISデータを同じ検証設計で比べる点に置く）
* 寄与度評価の検証設計（機械学習＋SHAP・空間的自己相関を考慮した検証。第二）は先例があるため新規性とはせず、第三・第四の比較を成り立たせる前提とする
* 測量GISは主軸の比較に含めず、建物の変数を測量GISから算出したものに置き換えた場合の結果（測量建物置き換え）を付録で扱う

> 本計画書の本文中の §4.1〜§4.4 への参照は、[research_positioning.md](research_positioning.md) の同じ節を指す。

---

## 5. 研究手法

### 5.1 全体像と本節の位置づけ

本研究は「データ取得 → 前処理 → 指標算出 → データ統合 → モデル構築 → 評価・考察」の順で分析を進める。

各ステップの入出力・グリッド設計・スクリプト構成・実行順序は [analysis_workflow.md](../02_methods/analysis_workflow.md) を正本とし、フロー全体像の図は [fig2_satellite_only_workflow.mmd](../03_results/fig2_satellite_only_workflow.mmd) に用意している。本節では、**手法選定の方針と根拠、およびRQとの対応**のみを示す。

分析シナリオ（衛星データのみ／衛星＋オープンGISデータ、付録の測量建物置き換え）の定義と、コード上の識別子（`satellite_only` / `limited` / `full`）との対応は [CLAUDE.md](../../CLAUDE.md) の最小用語集を正本とし、本計画書では再掲しない。

### 5.2 LSTの算出

本研究では、Ermida et al. (2020)<sup>[1]</sup>で確立されたSMW（Statistical Mono-Window）法を基にLST（地表面温度）を算出する。同手法はGEE上での実装が公開されており、Landsatシリーズを用いたLST算出の標準手法として広く用いられているため、本研究の基盤として採用する。

算出手順・実装仕様・観測日の選定は以下を参照する。

* [calc_LST_report.md](../02_methods/calc_LST_report.md) - 処理手順とレポート
* [gee_calc_LST.md](../02_methods/gee_calc_LST.md) - スクリプト仕様
* [analysis_workflow.md](../02_methods/analysis_workflow.md) - 観測日・空間範囲・雲マスクの扱い

**採用にあたって認識している制約**：

1. **TCWV（Total Column Water Vapor）の粗さ**  
   SMW法で使用するNCEP/NCAR TCWV再解析データは**空間解像度2.5°（約275km）**と粗く<sup>[1]</sup>、熱帯・沿岸都市では局所的な大気水蒸気量の変動を捉えきれない可能性がある（原典はこの影響を検証していない）。ベトナム都市では海岸線の影響を受けるため、この制約に留意する。

2. **放射率（Emissivity）推定の重要性**  
   Garzón et al. (2021)<sup>[6]</sup>では、Sentinel-2由来のFcover（Fractional Vegetation Cover）を用いた放射率推定により、**R²=0.78**（ASTER-GEDv3はR²=0.27。差が出たのは主に9月の観測で、1月はモデル間の誤差が同程度）を報告している。ベトナム都市でもSentinel-2とLandsat 8の同期観測データが利用可能な場合、**Fcover放射率モデルの導入を検討**する。

3. **雲被覆への対応**  
   ハノイは雨季に雲が多く、1年を通した安定的なLSTデータの取得が難しい。雲マスクにより欠損が生じるため、観測日の選定と有効画素数の確保が分析設計上の制約となる。具体的な観測日・マスク方針は [analysis_workflow.md](../02_methods/analysis_workflow.md) で管理する。

### 5.3 都市構造パラメータの考え方

**都市構造パラメータ**とは、LSTの分布に影響を与えうる都市の構成要素（植生・水域などの土地被覆、建物・道路などの人工構造物、人口と人間活動、地形）を、集計単位ごとの割合・密度・平均値などとして定量化した説明変数の総称を指す。衛星画像から算出する分光指数（NDVI・NDBI・NDWI等）と、GISデータから算出する**物理的都市構造指標**（建物・道路・土地被覆・人口等に由来する被覆率・密度・高さ）の両方を含む。

分光指数に物理的都市構造指標を組み合わせるのは、S2<sup>[2]</sup>で著者自身が「NDVI/NDBIのみでは建物高さ・人口密度を捉えられない」と明記し、S4<sup>[4]</sup>でも建物密度が支配的変数として抽出されているためである。S8<sup>[8]</sup>が2D形態と3D形態を分けて扱っている点も踏まえ、建物指標の扱いを検討する。

異種データを同一グリッド上で対応付けるための前処理と分析手順は [analysis_workflow.md](../02_methods/analysis_workflow.md) の Step 1〜Step 3 を正本とする。パラメータそのものについては、次のとおり正本が分かれる。

* **どの説明変数を採用するか**（採否ステータス・概念定義・単位・根拠文献・対応RQ）: [urban_structure_parameters.md](urban_structure_parameters.md)
* **採用済みパラメータの出力仕様**（列名・算出方法・実装状況）: [calc_urban_params_io_spec.md](../02_methods/calc_urban_params/calc_urban_params_io_spec.md) 6章
* **データソースの候補比較**（空間解像度・ライセンス・カバレッジ）: [available_gis_data.md](available_gis_data.md)

**近傍変数**とは、当該ピクセル（即時効果）だけでなく、その周囲の同心円リング範囲で算出した都市構造パラメータを指す。S5<sup>[5]</sup>は30m解像度において、建物・硬質面で周辺リングの構成が当該ピクセルより重要であることを示している（最上位は当該ピクセルの自然被覆）。ただし本研究ではRQ2の比較軸をグリッド解像度と分析対象範囲とし（§4.2 第三）、**近傍変数は今後の課題とする**。リング幅・変数命名・実装方針の設計案は同ワークフローの Step 3.3 に残している。

### 5.4 モデルの段階設計

本研究では、都市構造パラメータとLSTの関係性を定量的に評価するため、複数の分析手法を段階的に適用する。線形・非線形モデルを組み合わせることで、結果の頑健性と解釈性を両立させることを狙いとする。各手法のハイパーパラメータ・実装ライブラリ・評価指標の定義は [analysis_workflow.md](../02_methods/analysis_workflow.md) の Step 5〜Step 6 を、衛星データのみのシナリオにおける Spatial CV の仕様は [analysis_rq3_satellite_only_guide.md](../02_methods/analysis_rq3_satellite_only_guide.md) を正本とする。

**段階1：重回帰分析（MLR）による基礎的関係性の把握**

線形関係を把握し、標準化係数から各パラメータの寄与率を定量化する。この段階を置くのは、線形モデルの寄与率をRF/GBDT+SHAPの寄与順位と比べる基準にするためである。S6<sup>[6]</sup>も標準化係数から寄与率を示しているが（モデルR²=0.82）、時系列のPCA成分を用いた回帰であり、単時点のグリッドで回帰する本研究の値とは直接比較できない。あわせて多重共線性を確認する（VIFの基準と扱いは同ワークフローの4.2節）。

**段階2：RF/GBDTによる非線形関係と変数重要度の評価**

非線形関係や変数間の相互作用を考慮した上で、各パラメータの相対的重要度を評価する。S4<sup>[4]</sup>がRFにより支配的変数を特定し、S5<sup>[5]</sup>がGBMで変数の重要性を検証しており（S5が対象とした近傍変数は本研究では今後の課題とする。§5.3）、いずれも本研究の手法選定に直接接続する。ただしS4では全データでの適合度R²>0.9に対しランダムな10分割CVの最良値が0.66で、このCVも空間的な分離はしていない。**空間的自己相関による性能の過大評価を検証段階で必ず確認する**必要がある。また、説明変数どうしが強く相関すると、RFの変数重要度は個別の変数ごとには読めない（相関した変数の重要度が過大になる<sup>[17]</sup>、または相関した変数の間で薄まる<sup>[16]</sup>）うえ、樹木モデルも回帰より共線性に寛容というわけではない<sup>[12]</sup>。相関の強い変数群の寄与は個別でなくまとめて解釈する（注意の詳細と実際の確認は同ワークフローの Step 5 手法3と、[limited_analysis_multicollinearity.md](../03_results/limited_analysis/limited_analysis_multicollinearity.md) 6.5節）。

**段階3：SHAP値による解釈性の向上**

機械学習モデルのブラックボックス性を緩和し、各変数の寄与を正負に分けて解釈する。MLRの寄与率と比較することで線形・非線形効果を分離できる。S8<sup>[8]</sup>はXGBoost+SHAPにより2D/3D形態指標の寄与を分離しており、S2<sup>[2]</sup>が挙げた建物高さの限界と同じ論点を扱う先例として、RQ1への対応手段の有効性を示す（発表順はS8が先行。§4.1参照）。

**RQとの対応**

| Research Question | 主要な手法 |
|-------------------|---------|
| **RQ1：支配的説明変数** | MLR寄与率、RF/GBDT変数重要度、SHAP値 |
| **RQ2：集計単位・対象範囲の影響** | グリッド解像度（30/90/300m）・分析対象範囲（都心部／全域）の比較 |
| **RQ3：データ制約下適用** | 衛星データのみと衛星＋オープンGISデータの間の説明力・寄与順位の比較（測量建物置き換えは付録） |

以上により、単一手法に依存しない多角的な分析を実現し、研究結果の頑健性を高める。

## 6. 使用データ

### 6.1 データの3層構造とRQ3の対応

本研究で用いるデータは、入手可能性の観点から3層に整理される。

| データの層 | 位置づけ |
|---|---|
| **衛星由来データ** | 目的変数であるLSTと、衛星由来の都市構造指標。全球で一貫して入手可能 |
| **オープンGISデータ** | 全球・広域で公開され、測量データを持たない都市でも入手可能な都市構造データ |
| **測量GISデータ** | 現地測量に由来する高精度データ。利用可能地域が限定的 |

このうち衛星由来データだけの構成と、オープンGISデータを加えた構成の2つが、RQ3で比較する主軸のシナリオに対応しており、本研究の設計の骨子をなす。測量GISデータは主軸に含めず、付録で建物の変数の出どころを置き換えるために用いる（§4.2 第四）。

| シナリオ | 使用するデータ | 成立する範囲 | 扱い |
|---|---|---|---|
| 衛星データのみ | 衛星由来データのみ | ROI全体 | 主軸 |
| 衛星＋オープンGISデータ | 衛星由来データ ＋ オープンGISデータ | オープンGISの有効カバレッジとROIの共通部分 | 主軸 |
| 測量建物置き換え | 衛星＋オープンGISデータのうち、建物の変数（建物被覆率・棟数密度）を測量GISデータから算出したものに置き換える | 測量GISの有効域 | 付録（余裕があれば実施） |

表の範囲は各シナリオが成立する範囲である。シナリオ間で比べる際は、比べるシナリオに共通する範囲に揃える。主軸の2シナリオの比較は、全域（ROIの解析対象域）と都心部（測量GISの有効域）の両方で行い、RQ2の分析対象範囲の軸（§4.2 第三）と揃える。付録の比較は、測量建物置き換えが成立する都心部で、衛星＋オープンGISデータと比べる。

シナリオの定義は [CLAUDE.md](../../CLAUDE.md) の最小用語集を、対象範囲の具体的なマスク方針は [analysis_workflow.md](../02_methods/analysis_workflow.md) を正本とする。

### 6.2 各層の研究上の位置づけ

**衛星由来データ**は、広域・時系列で一貫して取得できる点に利点がある一方、都市構造を直接的に表現するものではなく、土地被覆や表面特性を通じた間接的な指標である点に留意する必要がある。この限界こそが、S2<sup>[2]</sup>の「NDVI/NDBIのみでは不十分」という指摘の背景にある。

**オープンGISデータ**は、測量データが整備されていない都市でも入手できるため、データ制約下での分析（衛星＋オープンGISデータのシナリオ）において中心的な役割を担う。他の途上国大都市への一般化は本研究の範囲外だが（§4.2 第四）、同じ手順を他都市へ適用する際にも前提となるデータ層である。ただし、データセットによっては対象地域を完全には覆わない場合があり、**有効カバレッジをROI全体と同一視してはならない**（[CLAUDE.md](../../CLAUDE.md) 最小用語集）。この点はRQ3の評価において決定的に重要である。

**測量GISデータ**は、建物や道路など都市構造を詳細に表現しうる高精度データである。ただし本研究の測量GISでは、道路は両側の縁で描かれていて道路密度に使えず、建物も Level 5 の面に絞る条件つきでしか使えず、建物高さの属性も持たない。また測量の時点（2015〜2017年）は主採用の観測と 5〜7 年ずれる（[survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md) 2.7節）。このため本研究では測量GISを比較の基準とはせず、主軸の比較にも含めない。付録で、衛星＋オープンGISデータの建物の変数を測量GISから算出したものに置き換え、建物データの出どころによって結果がどの程度変わるかを確かめる（§4.2 第四）。RQ3の核心は、衛星データのみにオープンGISデータを加えたときの説明力と寄与順位の変化である。

### 6.3 データ採用の判断

採用した個別のデータセット、候補の比較・評価、空間解像度・座標系・作成年・ライセンス・カバレッジの詳細は、以下を正本とする。本計画書では個別データセット名を再掲しない。

* [available_gis_data.md](available_gis_data.md) - オープンGISデータの評価と採用データ一覧
* [gis_data/](gis_data/) - カテゴリ別（道路・建物・標高・土地利用・人口密度・夜間光・水域・POI・不透水面率・公園近接距離）の詳細
* [survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md) - 測量GISの整備状況と既知の欠落
* [gee_calc_LST.md](../02_methods/gee_calc_LST.md) - 衛星データの取得仕様

---

## 7. 研究設計上の論点

本計画書では、研究設計そのものに関わる未解決の論点を記す。実装レベルの検討課題は [analysis_workflow.md](../02_methods/analysis_workflow.md)「未確定事項・今後の検討課題」を、タスクの進捗は GitHub Issues / Project を正本とする。

**測量データが存在しない地域での適用可能性をどう評価するか**

本研究は、衛星＋オープンGISデータのシナリオの結果を測量データという基準と照らして確かめる設計を取らない（§6.2）。オープンGISデータの値そのものの妥当性は、付録の測量建物置き換え（建物の2変数に限る）で部分的に確かめられるにとどまり、測量データが存在しない地域ではこの確認もできない。オープンGISデータの妥当性をどう検証するかは、RQ3の一般化可能性に直結する論点として残っている。

**主軸の2シナリオで分光指数の扱いが異なる（判断済み・2026-11-18）**

衛星データのみのシナリオは分光指数3変数（`NDWI` を含む）のままである一方、衛星＋オープンGISデータのシナリオは共線性への対処として `NDWI` を除いた構成を採用している。主結果はこの採用構成どうしの比較とし、水域を表す変数としてオープンGISの土地被覆（`LULC_WATER_COV`）を用い、`NDWI` を除外したこと（`NDWI` 除外による性能低下を許容した判断。[limited_analysis_multicollinearity.md](../03_results/limited_analysis/limited_analysis_multicollinearity.md) 6.5節）もオープンGISデータを加えた効果の一部として読む。両変数の情報の代替関係は検証していない。分光指数を揃えた比較（衛星＋オープンGISデータを `NDWI` を含む構成で実行）は感度分析として併記し、30m の全域・都心部とも差はほとんど変わらなかった。感度分析が示すのは性能差の小ささである（[limited_analysis_main_20220906.md](../03_results/limited_analysis/limited_analysis_main_20220906.md) 8.6.6節・[survey_area_comparison_results.md](../03_results/survey_area_comparison_results.md) 7.6.5節）。衛星データのみを2変数に揃える比較は行わない。

---

## 8. 参考文献

**主要文献（本文中の上付き番号に対応）**

[1] **Ermida, S.L., Soares, P., Mantas, V., Göttsche, F.-M., Trigo, I.F.** (2020).  
Google Earth Engine open-source code for Land Surface Temperature estimation from the Landsat series.  
*Remote Sensing*, 12 (9), 1471.  
<https://www.mdpi.com/2072-4292/12/9/1471>  
→ **SMW法によるLST算出の標準手法**（本研究で採用）

[2] **Le Ngoc Hanh, Tran Thi An** (2025).  
Assessment of Temperature Change in Da Nang City, Vietnam, Using Remote Sensing and Cloud-Computing Approach.  
*The GIS-IDEAS Journal*.  
→ **ベトナム都市の先行事例**。著者が人口密度・建物高さ等を捉えられないことを限界として明記

[3] **Onačillová, K., Gallay, M., Paluba, D., Péliová, A., Tokarčík, O., Laubertová, D.** (2022).  
Combining Landsat 8 and Sentinel-2 Data in Google Earth Engine to Derive Higher Resolution Land Surface Temperature Maps in Urban Environment.  
*Remote Sensing*, 14 (16), 4076.  
<https://www.mdpi.com/2072-4292/14/16/4076>  
→ **ダウンスケーリング手法**（重回帰R²=0.642、再集計整合R²=0.829）

[4] **Sun, Y., Gao, C., Li, J., Wang, R., Liu, J.** (2019).  
Quantifying the effects of urban form on land surface temperature in subtropical high-density urban areas using machine learning.  
*Remote Sensing*, 11 (8), 959.  
<https://www.mdpi.com/2072-4292/11/8/959>  
→ **Random Forest変数重要度**（NDVI・建物密度が支配的）、100m/200m/400mスケール比較、RQ1・RQ2参考

[5] **Osborne, P.E., Alvares-Sanches, T.** (2019).  
Quantifying how landscape composition and configuration affect urban land surface temperatures using machine learning and neutral landscapes.  
*Computers, Environment and Urban Systems*, 76, 80–90.  
<https://doi.org/10.1016/j.compenvurbsys.2019.04.003>  
→ **近傍リング設計**（30-60m/60-90m/90-120m）、RQ2の参考文献（近傍リングは本研究では今後の課題）

[6] **Garzón, J., Molina, I., Velasco, J., Calabia, A.** (2021).  
A Remote Sensing Approach for Surface Urban Heat Island Modeling in a Tropical Colombian City Using Regression Analysis and Machine Learning Algorithms.  
*Remote Sensing*, 13 (21), 4256.  
<https://doi.org/10.3390/rs13214256>  
→ **コロンビアの都市**でのMLR寄与率定量化（NDWI 51.46%）、**Fcover放射率**（R²=0.78）

[7] **Derdouri, A., Wang, R., Murayama, Y., Osaragi, T.** (2021).  
Understanding the Links between LULC Changes and SUHI in Cities: Insights from Two-Decadal Studies (2001–2020).  
*Remote Sensing*, 13 (18), 3654.  
<https://doi.org/10.3390/rs13183654>  
→ **SUHI研究の体系的レビュー**（133都市）。**ハノイ都心部の知見**（市街地1%増加→LST 0.075–0.108°C上昇、Tran et al. 2017の推定を引用）

[8] **Lin, A., Wu, H., Luo, W., Fan, K., Liu, H.** (2024).  
How does urban heat island differ across urban functional zones? Insights from 2D/3D urban morphology using geospatial big data.  
*Urban Climate*, 53, 101787.  
<https://doi.org/10.1016/j.uclim.2023.101787>  
→ **2D/3D都市形態とXGBoost+SHAP**（R²=0.83）。建物高さを2D/3D形態に分けて扱う指標設計（S2が挙げる、建物高さを捉えられないという限界と同じ論点。ただし発表順はS8が先行）

[9] **Nguyen, T. H., Liou, Y.-A., Nguyen, K.-A., Sharma, R. C., Tran, D.-P., Liou, C.-L., Dao, D. C.** (2018).  
Assessing the Effects of Land-Use Types in Surface Urban Heat Islands for Developing Comfortable Living in Hanoi City.  
*Remote Sensing*, 10 (12), 1965.  
<https://doi.org/10.3390/rs10121965>  
→ **ハノイの一次文献**。土地利用3クラスの被覆率でLSTを回帰（510m窓、多変量R²≈0.9・RMSE 1.77°C）。**移動窓サイズ別の評価**と「300m未満では構成を表現できない」との指摘

[10] **Hoang, N.-D., Tran, V.-D., Huynh, T.-C.** (2025).  
From Data to Insights: Modeling Urban Land Surface Temperature Using Geospatial Analysis and Interpretable Machine Learning.  
*Sensors*, 25 (4), 1169.  
<https://doi.org/10.3390/s25041169>  
→ **ベトナム・ダナンでのLightGBM+SHAP**（テストR² 0.85/0.92/0.91）。被覆率型変数が全年でSHAP上位3位以内。空間スケールは半径3画素1通り・Spatial CVの実施報告なし・大気補正なし

[11] **Zhu, Z., Shen, Y., Fu, W., Zheng, D., Huang, P., Li, J., Lan, Y., Chen, Z., Liu, Q., Xu, X., Yao, X.** (2023).  
How does 2D and 3D of urban morphology affect the seasonal land surface temperature in Island City? A block-scale perspective.  
*Ecological Indicators*, 150, 110221.  
<https://doi.org/10.1016/j.ecolind.2023.110221>  
→ **厦門島の街区単位での2D/3D形態と季節別LST**（街区1,215・9指標）。相関＋RF相対寄与率（SHAPなし・RFの精度指標の報告なし）。SVF・BFなど3D指標の候補、沿岸の島嶼都市でのMNDWIの弱い正相関（秋・冬）

[12] **Dormann, C.F., Elith, J., Bacher, S., Buchmann, C., Carl, G., Carré, G., García Marquéz, J.R., Gruber, B., Lafourcade, B., Leitão, P.J., Münkemüller, T., McClean, C., Osborne, P.E., Reineking, B., Schröder, B., Skidmore, A.K., Zurell, D., Lautenbach, S.** (2013).  
Collinearity: a review of methods to deal with it and a simulation study evaluating their performance.  
*Ecography*, 36 (1), 27–46.  
<https://doi.org/10.1111/j.1600-0587.2012.07348.x>  
→ **共線性への対処法の整理とシミュレーション**。|r|>0.7・VIF>10 を一般的な目安として整理し、樹木モデルは回帰より共線性に寛容というわけではないと結論

[14] **Bečić, D., Gašparović, M.** (2026).  
Spatial Decoupling of Surface and Atmospheric Urban Heat: Differential Land Cover Associations in Zagreb.  
*Atmosphere*, 17 (5), 466.  
<https://doi.org/10.3390/atmos17050466>  
→ **ザグレブの行政地区218単位でのLSTと地上気温の結合・乖離**。NDVI×NDBI r=−0.991（同時投入ならVIF 55.6）のため別モデルで評価。ML・交差検証なし、集計単位は1通り

[15] **Shahfahad, Talukdar, S., Naikoo, M.W., Raj, H., Poddar, S., Islam, M.R., Rihan, M., Rahman, A.** (2026).  
Predicting surface urban heat island intensity and its drivers using machine learning and spatial XAI for achieving SDG-11.  
*Computational Urban Science*, 6, 56.  
<https://doi.org/10.1007/s43762-026-00291-4>  
→ **ムンバイ都市圏での木ベースML+SHAP+空間ブロックCV**（オープンデータのみ。空間CVのR² 0.767〜0.780）。30m画素の単一スケールで、データ条件の比較なし

[16] **Toloşi, L., Lengauer, T.** (2011).  
Classification with correlated features: unreliability of feature ranking and solutions.  
*Bioinformatics*, 27 (14), 1986–1994.  
<https://doi.org/10.1093/bioinformatics/btr300>  
→ **相関した特徴量での重要度の偏り**。ゲノムデータでの分類を対象とし、相関した特徴量のグループが大きいほど各特徴量の重要度が薄まることを、RFを含むモデルで示す（SHAPは扱わない）

[17] **Strobl, C., Boulesteix, A.-L., Kneib, T., Augustin, T., Zeileis, A.** (2008).  
Conditional variable importance for random forests.  
*BMC Bioinformatics*, 9, 307.  
<https://doi.org/10.1186/1471-2105-9-307>  
→ **RFの変数重要度が相関した説明変数へ偏ること**。通常の Permutation 重要度は相関した説明変数を過大評価するとして、条件付きの重要度を提案（SHAPは扱わない）

番号は文献データベースのS番号に合わせている。本文で上付き番号により引用しないS13・S18は載せていない（扱いは [research_positioning.md](research_positioning.md) §4.1 冒頭）。

**その他の参考文献**

* 詳細な先行研究レビューは [previous_studies_report.md](../04_archive/previous_studies_report.md) を参照
* PDF精読済み文献の構造化要約は `docs/04_archive/02_structured_summaries/` に格納

---

## 9. 別ドキュメントの参照一覧

本計画書が委譲している内容の正本を以下に示す。

**プロジェクト全体の構成**：

* [docs/README.md](../README.md) - ドキュメント構造の全体像（Single Source of Truth）
* [CLAUDE.md](../../CLAUDE.md) - 最小用語集（データシナリオの呼び名とコード上の識別子の対応等の正本）・AI支援の最小方針

**研究の新規性・位置づけ（§4の分割先）**：

* [research_positioning.md](research_positioning.md) - 既往研究の整理・本研究の新規性・先行研究との差別化・RQ別の重要知見（§4.1〜§4.4の本文）

**分析手法（§5の委譲先）**：

* [analysis_workflow.md](../02_methods/analysis_workflow.md) - 分析ワークフロー仕様書。入出力・グリッド設計・近傍変数・モデル・実装スケジュール・未確定事項の正本
* [urban_structure_parameters.md](urban_structure_parameters.md) - 都市構造パラメータの採否（採用 / 保留 / 不採用）の正本
* [calc_urban_params_io_spec.md](../02_methods/calc_urban_params/calc_urban_params_io_spec.md) - 採用済みパラメータの出力仕様（列名・算出方法・実装状況）の正本
* [analysis_rq3_satellite_only_guide.md](../02_methods/analysis_rq3_satellite_only_guide.md) - 衛星データのみのシナリオの分析仕様（Spatial CV 等）
* [fig2_satellite_only_workflow.mmd](../03_results/fig2_satellite_only_workflow.mmd) - ワークフロー図
* [gee_calc_LST.md](../02_methods/gee_calc_LST.md) - LST算出スクリプトの仕様書
* [calc_LST_report.md](../02_methods/calc_LST_report.md) - Landsat 8 LST算出の処理手順とレポート
* [CodingRule.md](../02_methods/CodingRule.md) - Pythonコーディング規約（PEP 8準拠）

**使用データ（§6の委譲先）**：

* [available_gis_data.md](available_gis_data.md) - オープンGISデータの評価・採用データ一覧
* [gis_data/](gis_data/) - カテゴリ別の候補比較・採用判断・解像度・ライセンス・カバレッジ（10ファイル）
* [survey_gis_data_preparation_status.md](../03_results/survey_gis_data_preparation_status.md) - 測量由来GISの整備状況
* [survey_gis_attribute_inventory.md](../03_results/survey_gis_attribute_inventory.md) - 測量GIS 7レイヤの属性整理と問い合わせ事項

**分析結果**：

* [satellite_only_analysis_results.md](../03_results/satellite_only_analysis_results.md) - 衛星データのみのシナリオの分析結果（旧経路・ピクセル単位・3観測日）
* [satellite_only_analysis_results_cellbased.md](../03_results/satellite_only_analysis_results_cellbased.md) - 衛星データのみのシナリオの分析結果（新経路・cell_id結合・1観測日）
* [GIS_IDEAS_abstract.md](../03_results/GIS_IDEAS_abstract.md) - 学会発表用アブストラクト

**文献レビュー**：

* [previous_studies_report.md](../04_archive/previous_studies_report.md) - 先行研究の整理・要約（S1-S18。詳細分析は S1-S11）
* [papers_database.csv](../04_archive/01_metadata/papers_database.csv) - 文献メタデータ管理（RQ関連度評価含む）
* [02_structured_summaries/](../04_archive/02_structured_summaries/) - PDF精読済み文献の構造化要約（S1-S18）
* [claude_project_instructions.md](../04_archive/claude_project_instructions.md) - claude.ai（Claude Projects）に論文分析を依頼する際のプロジェクト指示

---

## 補足：この計画書の位置づけ

本計画書は、研究の全体像（背景・目的・RQ・新規性・手法の方針・データの位置づけ）を定義する。新規性・位置づけ（§4）の本文は [research_positioning.md](research_positioning.md) に分割して置き、本計画書には要点のみを残す。

**実装詳細・データ採用判断・進捗は本計画書に書かない。** それぞれ §5・§6・§7 に示した委譲先を正本とし、本計画書からは参照する。この分担により、実装の進行に伴って計画書が陳腐化することを防ぐ。

用語の定義は [CLAUDE.md](../../CLAUDE.md) の最小用語集を正本とする。本研究に固有の「都市構造パラメータ」「近傍変数」の定義のみ §5.3 に置く。
