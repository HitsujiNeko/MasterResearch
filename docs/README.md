# 📚 研究ドキュメント管理

**最終更新**: 2026-12-22  
**管理方針**: Single Source of Truth - docs配下のファイル一覧は本README「全ドキュメントカタログ」に一本化する（変更の経緯は `git log --follow docs/README.md` で確認）

> **このドキュメントの役割**  
> 本ディレクトリ内のすべてのドキュメントを一元管理する**唯一の真実の情報源（Single Source of Truth）**です。  
> 新しいファイルの追加や構造変更時は、このREADMEのみを更新してください。

本ディレクトリは、修士研究に関するすべてのドキュメントを研究フェーズ別に整理しています。

---

## 🗂️ ディレクトリ構造

フォルダ構成のみを示す。各フォルダ内のファイル一覧は「[全ドキュメントカタログ](#-全ドキュメントカタログ)」を正本とする。

```text
docs/
├── README.md                     # 📌 このファイル（全体索引）
├── setup.md                      # 🛠️ 環境構築ガイド
├── setup/                        # 🛠️ 個別ツールのセットアップガイド
├── 01_planning/                  # 📋 研究計画（RQ定義・GISデータ調査）
│   └── gis_data/                 # カテゴリ別GISデータ詳細
├── 02_methods/                   # 🔬 研究手法（仕様書・規約・運用ガイド）
│   └── calc_urban_params/        # calc_urban_params_guide.md の分割ファイル
├── 03_results/                   # 📊 研究結果（分析結果・学会原稿）
│   └── limited_analysis/         # limited_analysis_results.md の分割ファイル
└── 04_archive/                   # 📦 アーカイブ（旧結果・先行研究・文献管理）
    ├── code/                     # 退避したコード（参照用。規約・ruff・pytest の対象外）
    ├── 01_metadata/              # 論文メタデータ（CSV）
    ├── 02_structured_summaries/  # 論文の構造化要約
    ├── 04_pdfs/                  # 論文PDF原本（Git管理外）
    └── templates/                # 論文要約テンプレート
```

---

## 📊 全ドキュメントカタログ

> 今後追加予定のドキュメントは GitHub Issues（タスク管理の正本）で管理し、本カタログには現存ファイルのみを掲載する。

### 🛠️ ルート

| ファイル名 | 概要 | 主要な内容 | 更新契機 |
|-----------|------|-----------|--------|
| [README.md](README.md) | docs全体の索引 | ドキュメント構造、管理ルール、関連リンク | docs配下の重要ファイル追加・改名時 |
| [setup.md](setup.md) | 環境構築ガイド | `environment.yml` を正本としたセットアップ手順、依存確認、GitHub CLI セットアップ、実行例、Claude Code on the web 向けリモートセッション依存導入 | 依存関係・実行手順・ツール要件の変更時 |

### 🛠️ setup - 個別ツールのセットアップガイド

| ファイル名 | 概要 | 主要な内容 | 関連ファイル |
|-----------|------|-----------|------------|
| [qgis_mcp_setup.md](setup/qgis_mcp_setup.md) | QGIS MCP セットアップガイド | nkarasiak/qgis-mcp の導入手順、接続設定、トラブルシューティング | `.mcp.json` |

### 📋 01_planning - 研究計画

| ファイル名 | 概要 | 主要な内容 | 関連RQ |
|-----------|------|-----------|--------|
| [available_gis_data.md](01_planning/available_gis_data.md) | オープンGISデータ候補の整理（インデックス） | 評価観点、採用データ一覧、結論の要点、カテゴリ別ドキュメントへのリンク | 全RQ |
| [research_guide.md](01_planning/research_guide.md) | 研究計画書 | 研究題目、背景、RQ1-3、手法概要、期待される成果 | 全RQ |
| [research_positioning.md](01_planning/research_positioning.md) | 研究の新規性・位置づけ（研究計画書の4章を分割） | 既往研究の整理、本研究の新規性（第一・第三・第四）とその前提（第二）、先行研究との差別化の比較表、先行研究から得られた重要知見（RQ別） | 全RQ |
| [urban_structure_parameters.md](01_planning/urban_structure_parameters.md) | 都市構造パラメータの採否（正本） | 説明変数の採否ステータス（採用/保留/不採用）、概念定義・単位・根拠文献、採否軸と設計軸の区別、MNDWI の採用と NDWI との関係 | 全RQ |

> **注記**: `gis_data/` 配下の各カテゴリ詳細ファイルは [available_gis_data.md](01_planning/available_gis_data.md) Section 4 を索引の正本とし、本表には掲載しない（check-docs-consistency のカタログ比較対象外）。

### 🔬 02_methods - 研究手法

| ファイル名 | 概要 | 主要な内容 | 実装ファイル |
|-----------|------|-----------|------------|
| [analysis_workflow.md](02_methods/analysis_workflow.md) | 分析ワークフロー仕様書 | 前処理→都市構造パラメータ算出→モデル構築→評価の全工程定義、RQ別分析設計（シナリオ間比較に使う共通評価セル集合の定義・補正 t 区間を含む） | `src/` 全スクリプト |
| [analysis_rq3_satellite_only_guide.md](02_methods/analysis_rq3_satellite_only_guide.md) | RQ3衛星のみ分析コード解説 | 初心者向けに処理フロー、評価指標、Spatial CV、SHAPの読み方を整理 | `src/analysis/analysis_rq3_satellite_only.py` |
| [calc_urban_params_guide.md](02_methods/calc_urban_params_guide.md) | `urban_params` パッケージ 設計ガイド（ハブ・索引） | 本ガイドの位置づけ・正本の境界、用語と空間整合ルール、スコープ定義、更新ルール。**5〜11章は `calc_urban_params/` 配下の3ファイルへ分割済み**であり、節ごとの収録先は本ファイルの索引を参照 | `src/analysis/urban_params/`, `src/analysis/build_dataset.py` |
| [calc_urban_params_io_spec.md](02_methods/calc_urban_params/calc_urban_params_io_spec.md) | `urban_params` 入出力仕様 | 入力仕様（必須入力・パラメータセット別入力・衛星指標/LSTラスタ）、出力仕様（パラメータテーブル、品質管理列、GIS由来パラメータ、分析用データセット、新旧差異） | `src/analysis/urban_params/params/`, `src/analysis/build_dataset.py` |
| [calc_urban_params_processing_design.md](02_methods/calc_urban_params/calc_urban_params_processing_design.md) | `urban_params` 処理設計 | モジュール構成・関数責務、全シナリオ共通の正準グリッド（`cell_id` 採番・GeoPackage出力）、測量GIS有効域の定義方式（CS 図郭内枠）、格子整合とテーブル化、CRS・単位ルール、例外処理と堅牢性 | `src/analysis/urban_params/` |
| [calc_urban_params_cli_verification.md](02_methods/calc_urban_params/calc_urban_params_cli_verification.md) | `urban_params` CLI・検証 | 算出/結合フェーズのCLIオプション、現在の実装状況、ユニットテスト方針、旧wide CSVとの値照合、QGISでの目視確認、人口密度・夜間光/土地被覆クラス別面積率のCLI検証結果と目視確認（画像保存）、測量GIS有効域（`mask_survey`）の検証 | `src/analysis/urban_params/`, `src/analysis/build_dataset.py` |
| [observation_selection.md](02_methods/observation_selection.md) | 観測（シーン）選定基準とROIカバー率 | 実効ROIカバー率の指標定義、GEE再探索なしの再ランキング結果、検討した代替案、採用観測の根拠、30m/90m/300mスケールでのROIカバー率実測値、Landsat 9を加えた2022年以降の再探索結果（件数・月別欠落・センサ間のLST比較・雲の取り残しとLST雲マスクのQAビット検証・雲マスク変更後の再探索）、2022年以降の候補からの採用観測の再選定（選定基準・都心と郊外の区分・合否基準・一次選抜と最終候補・画素単位の確認と外れ画素の地物判定・主採用 2022-09-06 と比較用の観測）、主採用の変更による既存分析への影響（再実行の対象・追従が要る文書・比較可能性の限界） | `src/gee/gee_search_satellite_data.py`, `src/gee/gee_check_lst_cloud_mask.py` |
| [gee_calc_satellite_indices.md](02_methods/gee_calc_satellite_indices.md) | 衛星指標算出仕様書 | NDVI/NDBI/NDWI/MNDWI算出式、QAマスク、スケーリング、統計出力の仕様と根拠 | `src/gee/gee_calc_satellite_indices.py` |
| [data_management_guide.md](02_methods/data_management_guide.md) | データ管理ガイド | 2層運用（Git + Google Drive）、.gitignore方針、再現性確保手順 | `data/`, `.gitignore` |
| [calc_LST_report.md](02_methods/calc_LST_report.md) | LST算出レポート | SMW法の選定理由、処理結果、品質評価 | `src/gee/gee_calc_LST.py` |
| [gee_calc_LST.md](02_methods/gee_calc_LST.md) | LST算出仕様書 | gee_calc_LST.pyの詳細仕様、入出力定義 | `src/gee/gee_calc_LST.py` |
| [skill_operation_rules.md](02_methods/skill_operation_rules.md) | スキル運用ルール | 作成・変更の承認ルール（行為ベース）、`shared/` 共通リファレンス運用、プロジェクト固有ルール | `.claude/skills/` |
| [qgis_mcp_usage_guide.md](02_methods/qgis_mcp_usage_guide.md) | QGIS MCP活用ガイド | データ確認・レイヤー操作・スタイル適用・Map Theme切り替え・Processing実行・地図の確認と出力のユースケース別操作例（コミット用の図はヘッドレスPyQGISで生成）、CRS確認手順（rasterio/GeoPandas側で判定） | `qgis/` |
| [qgis_operation_guidelines.md](02_methods/qgis_operation_guidelines.md) | QGIS運用ガイドライン（本体） | QGIS作業で常に読む基本ルール。QGIS-MCPの既知の制約と回避策の台帳（対象ツール／症状／回避策／最小再現手順／確認バージョン）・新規機能の採否記録・バージョン追随ポリシーと更新チェックリスト、レイヤー命名規則、CRS統一方針、保存先ルール、ラスター疑似カラースタイル作成時の注意（classificationMin/Max・マルチバンドのband）、大規模レイヤーのクラッシュ条件の切り分け、グラフィカルな属性分類（Quantile等）でのクラッシュ、execute_code/Processing実行時の注意、Python×QGISネイティブのクロスチェック手順、検証時のプロジェクト衛生。図の生成手段・データ取得タスクの成果物は場面別の2文書に分けている | `qgis/` |
| [qgis_figure_generation.md](02_methods/qgis_figure_generation.md) | QGIS運用ガイドライン（図の生成手段） | コミット用の図（PNG）の生成手段（ヘッドレスPyQGISを既定とし、execute_codeを使う場面を限定）、ランナーの実行手順・環境変数・注意点。図を作るときに読む | `qgis/` |
| [qgis_data_acquisition_artifacts.md](02_methods/qgis_data_acquisition_artifacts.md) | QGIS運用ガイドライン（データ取得タスクの成果物） | データ取得タスクのスタイル成果物（.qml）の要否判定表・カテゴリ値ラスタの配色確認順序・.qgzを完了条件に含めない理由、スクリーンショット（視覚的検証記録）の構図・保存先・命名規則・統計値との役割分担。データ取得タスクで読む | `qgis/`, `images/` |
| [claude_workflow_regression_tests.md](02_methods/claude_workflow_regression_tests.md) | Claude Code運用ルール回帰テスト項目書 | 危険操作のブロック（deny＋hook）・カスタムコマンド・承認ゲート・セッション不変条件・スキル回帰の5観点のテスト項目書（正本・再利用）と実施結果記録 | `.claude/settings.json`, `.claude/hooks/`, `.claude/commands/`, `.claude/skills/shared/` |
| [thesis_writing_guide.md](02_methods/thesis_writing_guide.md) | 修士論文 執筆規約 | md 正本・docx 生成の位置づけ、`thesis/` のファイル構成と節ファイルのメタ情報欄、依拠する正本の追従チェック（記録と要見直しの検出）、ビルド手順と書式（reference.docx）、文体（である調・句読点「，．」）、用語統一（LST の °C・ヒートアイランドの表記・シナリオの和名・ROI と有効域の区別）、数値の有効桁、原稿の検証（表記の機械チェック・数値の正本照合・引用の原典確認）、図表・数式（pandoc-crossref）・結果の章の図の生成（`images/results/`）、引用と参考文献（S 番号での引用・本文での著者の書き方・卒業論文準拠の CSL・引用用書誌と手書きの .bib の置き場所）、未確定箇所の印（`[要出典]`・`[TBD:結果]`） | `thesis/`, `scripts/build_thesis.py`, `scripts/make_thesis_reference_docx.py`, `scripts/make_thesis_bib.py`, `scripts/make_thesis_lst_map.py`, `src/visualization/thesis_results_figures.py`, `src/doc_checks/thesis_source_tracking.py`, `src/doc_checks/thesis_notation.py`, `src/doc_checks/thesis_numbers.py` |
| [CodingRule.md](02_methods/CodingRule.md) | コーディング規約 | PEP 8準拠（ruffで自動チェック）、型ヒント、docstring規則、命名規則、import 時の副作用の禁止、ログと標準出力の使い分け、CLI スクリプトの構成と雛形、文字コード・改行コード、再現性確保、既存パッケージ優先の判断基準と依存追加の手順、規約の対象外とする第三者のコード、AIエージェントの読み取り規律 | 全Pythonスクリプト（第三者のコードを除く）・全Markdownドキュメント（AIエージェントのツール利用を含む） |

### 📊 03_results - 研究結果

| ファイル名 | 概要 | 主要な内容 | 自動生成元 |
|-----------|------|-----------|-----------|
| [GIS_IDEAS_abstract.md](03_results/GIS_IDEAS_abstract.md) | GIS-IDEAS学会用アブストラクト下書き | RQ3 衛星データのみの本文案、図表案、表現上の注意点 | `docs/03_results/`, `data/output/satellite_only/`, `src/analysis/` |
| [survey_gis_data_preparation_status.md](03_results/survey_gis_data_preparation_status.md) | 測量由来GISデータ整備状況レポート | 測量由来GISの整備、内容確認（RG・CS のレイヤ意味と、DC・GT の判定の要点。詳細は DC・GT の文書）、付録の測量建物置き換えへの接続条件 | `src/analysis/analyze_data_status.py`, `src/preprocessing/*` |
| [survey_gis_attribute_inventory.md](03_results/survey_gis_attribute_inventory.md) | 測量GIS 7レイヤの属性整理と地図の作成者への問い合わせ事項（共通） | 集計の方法と照合結果、7レイヤ共通の属性列（欠損の割合・値の種類の数・`Text` の文字コード・`ULink` の中身）、ジオメトリ型別件数、CS・RG の Level 別の中身、地図履歴書（80 件）の記載の比較、分かっていること／推定／分かっていないことの表、問い合わせ事項の一覧（割り当て表を先に求め、表がない場合の個別の質問と、表と別の質問に分ける。優先度つき）。DC・GT・DH・TH・TV の Level 別はレイヤ別の文書が正本 | `src/analysis/inventory_survey_gis_attributes.py`, `data/output/survey_gis_attribute_inventory/` |
| [survey_gis_dc_inventory.md](03_results/survey_gis_dc_inventory.md) | 測量GIS DC（建物）の Level 別確認と使える見込み | Level 別の対応表（Level 5 の面が建物の外形）、GBA との重ね合わせ、Level 5 の数字と施設の建物の再調査、判定（建物被覆率・棟数密度に条件つきで使える）、目視確認の記録 | `src/analysis/inventory_survey_gis_attributes.py`, `data/output/survey_gis_attribute_inventory/`（GBA との比較・再調査は一時集計） |
| [survey_gis_gt_inventory.md](03_results/survey_gis_gt_inventory.md) | 測量GIS GT（道路）の Level 別確認と使える見込み | Level 別の対応表（線は道路の縁、面は路面・街区など）、OSM 道路との比較、面と道路面積率の見込み（保留）、判定（道路密度には使えない）、目視確認の記録 | `src/analysis/inventory_survey_gis_attributes.py`, `data/output/survey_gis_attribute_inventory/`（OSM との比較・面の再調査は一時集計） |
| [survey_gis_dh_inventory.md](03_results/survey_gis_dh_inventory.md) | 測量GIS DH（地形）の Level 別確認と標高点の詳細 | 主な Level の推定（等高線はなく、円の記号と標高値の注記・区画を埋める模様）、目視確認の記録、標高点の詳細（注記と記号の位置のずれ・標高値の検査・外れ値と堤防・水面・図葉の境目の段差・グリッドの充足率）、グリッドの標高として使う場合の論点（水域の扱いの4案） | `src/analysis/inventory_survey_gis_attributes.py`, `data/output/survey_gis_attribute_inventory/`（標高点の詳細は一時集計） |
| [survey_gis_th_inventory.md](03_results/survey_gis_th_inventory.md) | 測量GIS TH（水系）の Level 別確認と採否の判定 | 主な Level の推定（水面の面・水域の縁・堤防・砂州の模様・水域名の注記）、同じ湖が図葉の境目で別の Level に分かれる事例、目視確認の記録、オープンな水域データ（GLC・Esri・JRC・MNDWI）との一致と食い違いの内訳、不採用の判定と理由 | `src/analysis/inventory_survey_gis_attributes.py`, `data/output/survey_gis_attribute_inventory/`（オープンな水域データとの比較は一時集計） |
| [survey_gis_tv_inventory.md](03_results/survey_gis_tv_inventory.md) | 測量GIS TV（植生・土地利用）の Level 別確認と使える見込み | 主な Level の推定（区画の面と記号の Level）、Level 2 の面の重複・入れ子、目視確認の記録、オープンな土地被覆データ・NDVI・LST との比較、区画への記号の割り当て、使える見込み（保留）と条件 | `src/analysis/inventory_survey_gis_attributes.py`, `data/output/survey_gis_attribute_inventory/`（オープンな土地被覆データとの比較・区画への割り当ては一時集計） |
| [fig2_satellite_only_workflow.mmd](03_results/fig2_satellite_only_workflow.mmd) | RQ3図表用Mermaid図 | 衛星データのみの分析フローを図2向けに整理した構成図 | `docs/03_results/`, `src/analysis/` |
| [fig3_limited_workflow.mmd](03_results/fig3_limited_workflow.mmd) | RQ3図表用Mermaid図 | Limited 分析フローを図3向けに整理した構成図。衛星指標とオープンGISの正準グリッドへの集約、cell_id結合と品質列の付与、品質フィルタ、サンプリング、MLR/Random Forest、Spatial CV、SHAP までの流れ | `docs/03_results/`, `src/analysis/` |
| [GIS_IDEAS_poster.md](03_results/GIS_IDEAS_poster.md) | GIS-IDEAS学会用ポスター原稿（衛星＋オープンGISデータ・日英対訳） | A1縦を前提とした6パネルの日英対訳原稿（背景・対象とデータ・手法・モデル性能・変数重要度・結論と限界）、用語対訳表、想定問答、参考文献、版面の実測値。実物のpptxと1対1で対応させる。数値はラン1（提出時の主結果）に限り、出所の節番号を併記する。提出済みであり、数値は旧採用の観測20230707_032305に基づく（現在の主結果は `limited_analysis_main_20220906.md` 8章） | `docs/03_results/limited_analysis_results.md`, `docs/02_methods/observation_selection.md`, `data/output/limited/20230707_032305/` |
| [fig4_limited_workflow_poster.mmd](03_results/fig4_limited_workflow_poster.mmd) | ポスター用Mermaid図 | Limited 分析フローを横流し6ステップへ簡約した図。ポスターで図中の文字が読める粒度にしたもので、処理条件を追える詳細版は fig3_limited_workflow.mmd が正本 | `docs/03_results/`, `src/analysis/` |
| [observation_air_temperature_comparison.md](03_results/observation_air_temperature_comparison.md) | 採用観測の気温と LST の対比（観測条件の記述） | 採用観測3件の衛星通過時刻の気温（NOAA ISD のノイバイ・ハドンの観測所、ERA5-Land の 2m 気温）と LST（観測所付近の 3×3 画素・ROI の統計量）の対比表、観測所の選定、取得・算出の手順と出典。LST の妥当性検証ではない | `src/preprocessing/fetch_isd_hourly_hanoi.py`, `src/analysis/compare_air_temperature_lst.py`, `data/output/air_temperature/` |
| [satellite_only_analysis_results.md](03_results/satellite_only_analysis_results.md) | 衛星データのみの分析結果（旧経路・ピクセル単位） | 3観測日のベースライン、Spatial CV、SHAP、今後の比較方針 | （2026-04-21時点のスクリプトによる記録。`analysis_rq3_satellite_only.py` はcell_id結合経路へ書き換え済みのため再現不可） |
| [satellite_only_analysis_results_cellbased.md](03_results/satellite_only_analysis_results_cellbased.md) | 衛星データのみの分析結果（cell_id結合・主採用の観測20220906_032358／旧採用の観測20230707_032305） | 分光指数3変数のベースライン。主結果は主採用の観測による7章（母数・モデル性能・変数重要度と、旧採用の観測との相対量の比較）。1〜6章は旧採用の観測による記録で、フィルタ脱落の診断（母数のファネル・脱落の空間的な集中）、物理的に等間隔なブロックによるSpatial CV、SHAP、ブロック境界の残差リークの実測を含む。衛星＋オープンGISデータと同一観測・同一格子であり、シナリオ間比較は `limited_analysis_main_20220906.md` 8.6節・`limited_analysis_multicollinearity.md` 6.7節が正本 | `src/analysis/analysis_rq3_satellite_only.py` |
| [limited_analysis_results.md](03_results/limited_analysis_results.md) | 衛星＋オープンGISデータのシナリオ分析結果（ハブ・索引。cell_id結合・主採用の観測20220906_032358／旧採用の観測20230707_032305） | 位置づけ（主結果は8章、2〜7章は旧採用の観測による記録）、数値の正本（フル表は貼らず CSV/JSON を数値の正本とする）、建物高さ・人口・夜間光の現行の定義、結果の一般化可能性の限界、衛星指標の再生成（MNDWI 追加・ROI クリップ）によるデータセットの世代の区別。**2〜8章は `limited_analysis/` 配下の4ファイルへ分割済み**（章・節番号は分割前のまま）であり、節ごとの収録先は本ファイルの索引を参照 | `src/analysis/analysis_rq3_limited.py` |
| [limited_analysis_main_20220906.md](03_results/limited_analysis/limited_analysis_main_20220906.md) | 衛星＋オープンGISデータの主結果（主採用の観測20220906_032358・8章） | 主採用の観測で採用構成を実行した結果。母数とフィルタ脱落・モデル性能・変数重要度、旧採用の観測（ラン13）との相対量の比較、共通評価セルでの衛星データのみとの比較（fold ごとの対応のある差・補正 t 区間・20シードの反復・分光指数を揃えた感度分析）、水域率の元データを JRC に差し替えた感度分析 | `src/analysis/analysis_rq3_limited.py`・`src/analysis/build_water_sensitivity_datasets.py`・`src/analysis/compare_water_sensitivity.py` |
| [limited_analysis_legacy_20230707.md](03_results/limited_analysis/limited_analysis_legacy_20230707.md) | 衛星＋オープンGISデータの旧採用の観測の台帳と結果（20230707_032305・2・4・5・7章） | 単一観測15ランの台帳（1ラン=1行）と標本統制の可否（比較してよい組み合わせ・標本変動の実測）、ランごとのモデル性能、変数重要度（変数セット軸 spectral/coverage/both・人口ソース軸・土地被覆ソース軸の比較、S10 の再現性、符号の解釈）、今後の研究の方向性 | `src/analysis/analysis_rq3_limited.py` |
| [limited_analysis_processing.md](03_results/limited_analysis/limited_analysis_processing.md) | 衛星＋オープンGISデータのラン間で共通の処理条件と診断（3章。処理条件は8章にも共通、診断・実測は旧採用の観測20230707_032305 による） | ROI・格子・観測、建物高さ列の補完、品質管理（フィルタ条件）、サンプリング、モデル設定、出力ファイル、フィルタ脱落と欠損値処理の診断（母数のファネル・水域被覆の偏り）、分析実行前のモデル前提の精査、衛星指標の再生成（MNDWI の追加）の手順と検証 | `src/analysis/analysis_rq3_limited.py` |
| [limited_analysis_multicollinearity.md](03_results/limited_analysis/limited_analysis_multicollinearity.md) | 衛星＋オープンGISデータの多重共線性と解釈上の注意（6章。旧採用の観測20230707_032305 による記録） | VIF 一覧、想定した共線構造との突き合わせ、人口3版の相関、建物高さ構成軸（both/mean/max/pc1）・水指数構成軸（ndwi/none/pc1/mndwi）の比較と採用構成の根拠（事前基準からの逸脱の経緯・先行研究との位置づけを含む）、VALID_GIS_MASK を課さなかった判断、衛星データのみとの参考比較 | `src/analysis/analysis_rq3_limited.py` |
| [spatial_cv_design_results.md](03_results/spatial_cv_design_results.md) | Spatial CV のブロック設計（主採用の観測20220906_032358） | LST のセミバリオグラム（旧採用の観測の追試を含む）、ブロックサイズ × 緩衝帯の掃引、学習量の対照、out-of-fold 残差の Moran's I による空間リークと空間的非定常性の切り分け。採用した設計（既定は 2,700m・緩衝帯なし・5分割を維持し、13,500m の値を併記）と、既存台帳を遡及しない判断の根拠を記録する | `src/analysis/diagnose_spatial_cv_design.py`, `src/visualization/spatial_cv_training_control.py`, `data/output/spatial_cv_design/` |
| [rq2_scale_area_results.md](03_results/rq2_scale_area_results.md) | グリッド解像度と分析対象範囲による説明力・寄与順位の変化（RQ2・衛星データのみ・衛星＋オープンGISデータ・主採用の観測20220906_032358） | 30m・90m・300m × 全域・都心部（測量GIS範囲）で衛星データのみと衛星＋オープンGISデータの採用構成を実行した RQ2 の本分析。実行前に固定した判定規則（区画長 2,700m 固定・ブロック判定・サンプル数の上限・境界の部分被覆セルの扱い・都心部 300m を参考値とする扱い・解像度をまたぐ比較の主指標）、ラン一覧（本体・13,500m の併記・標本数の感度・シードを変えた SHAP の順位の安定性）、90m・300m のテーブルの来歴確認とデータセットの生成、結果（全条件でブロック判定を満たし、解像度を粗くするほど説明力が上がる。衛星＋オープンGISデータの上位は NDBI と LULC_BUILT_COV で、都心部の1位は 30m では NDBI、90m・300m ではシードで入れ替わる。数値は LST・分光指数を本来の格子で出力し直した版）を記録する | `src/analysis/summarize_rq2_scale_area.py`, `src/analysis/analysis_rq3_satellite_only.py`, `src/analysis/analysis_rq3_limited.py`, `data/output/*/20220906_032358_rq2_scale*/`, `data/output/rq2_scale_area/` |
| [survey_area_comparison_results.md](03_results/survey_area_comparison_results.md) | ハノイ都心部（測量GIS範囲）と全域の分析結果の比較（衛星データのみ・衛星＋オープンGISデータ） | mask_survey を結合したデータセットで衛星データのみと衛星＋オープンGISデータを全域・測量GIS範囲の両方で回し直した比較。主採用の観測20220906_032358の結果（7章: 全域ランによる主結果の再現確認、測量GIS範囲の共通評価セルでの衛星データのみと衛星＋オープンGISデータの比較（単発・20シード反復・補正 t 区間）、全域との上乗せ効果の比較、fold の組み方による R² の揺れ、旧採用との相対比較）を測量建物置き換えの基準とする。旧採用の観測20230707_032305の結果（2〜5章: 採用構成・水指数 ndwi、境界セルの扱い、ブロック判定、LST 分布・RMSE 主体の性能比較・変数の寄与・ほぼ一定になる変数の解釈保留、都市構造変数の上乗せ効果）は記録として残す | `src/analysis/analysis_rq3_satellite_only.py`, `src/analysis/analysis_rq3_limited.py`, `src/analysis/build_common_evaluation_set.py`, `src/analysis/repeat_common_evaluation.py`, `data/output/*/20220906_032358_area_comparison/`, `data/output/common_evaluation/20220906_032358_area_survey/`, `data/output/*/20230707_032305_area_comparison/` |
| [lst_emissivity_sensitivity_results.md](03_results/lst_emissivity_sensitivity_results.md) | LST 算出の放射率が NDVI に依存することの感度分析（RQ1・主採用の観測20220906_032358） | LST の放射率を同じシーンの NDVI から求める（SMW 法）ことの影響を、ASTER GEDv3 の静的な放射率（EM0）による対照で調べた結果。旧採用の観測 032305 の LST の算出方式の確認（SMW・NDVI 由来の放射率と確定）、再出力した NDVI 版の既存 LST との画素単位の一致、ΔLST の分布・NDVI 階級別の差・NDVI と LST の相関の変化、EM0 版で両シナリオを共通評価セルで回し直した性能・寄与・順位の比較（SHAP の上位 5 変数の順位は不変・下位や他の指標では一部が動く、植生域での NDVI の効き方（傾き）は頑健でない）、結果の読み方の非対称性、RQ1 での NDVI の記述方針（研究者決定） | `src/gee/gee_export_lst_emissivity_variants.py`, `src/analysis/lst_emissivity_sensitivity.py`, `data/output/lst_emissivity_sensitivity/20220906_032358/`, `data/output/*/20220906_032358_common_evaluation_lst_em0/` |
| [build_cov_fine_res_sensitivity_results.md](03_results/build_cov_fine_res_sensitivity_results.md) | 建物被覆率の補助解像度を 5 m にした感度分析（RQ1・衛星＋オープンGISデータ・30 m・全域・主採用の観測20220906_032358） | 30 m の `BUILD_COV` を補助解像度 5 m で作り直した結果。実行時間とピークメモリ、10 m の再算出が本番テーブルと一致することの確認、10 m 版と 5 m 版の差と小さい建物の取りこぼしの減り方、テスト領域での厳密値との突合（10 m で既存の QGIS 計測を再現・5 m で λ 0.970）、共通評価セルで回し直した性能・建物の変数の寄与と順位の比較（R² と建物の寄与はほとんど変わらない）、考察の「離散化」の理由の判断（たたき台）と論文への反映案 | `src/analysis/build_cov_fine_res_sensitivity.py`, `data/output/build_cov_fine_res_sensitivity/20220906_032358/`, `data/output/limited/20220906_032358_common_evaluation_build_fine5/` |
| [building_existence_separation_results.md](03_results/building_existence_separation_results.md) | 建物高さの寄与を「建物の有無」と「高さ」に分けた分析（RQ1・衛星＋オープンGISデータ・30 m・全域・主採用の観測20220906_032358） | 建物の有無の列 `BUILD_EXISTS`（`BUILD_COV > 0 OR BUILD_DEN > 0`）を分析時に導出し、ベースライン・フラグ投入・層別（建物ありセルだけ）の 3 構成を建物テーブルの 10 m 版・5 m 版で比べた結果。GBA の建物フットプリントとの突き合わせによる判定の誤検出・見逃しの実測（5 m 版を主に使う根拠）、建物ありセルの母数と高さの分布、性能・寄与・標準化係数・VIF の比較（建物ありセルだけで学習しても `BUILD_H_MEAN` は 7 位のまま、線形回帰では有無が正・高さが負に分かれる。RF のフラグ投入は有無と高さの分離の材料にならない）、「建物高さの寄与が小さい」が0補完による見かけの結果かの判断（たたき台）、ラン2の説明の訂正 | `src/analysis/building_existence_separation.py`, `src/common/rq3_limited.py`, `data/output/building_existence_separation/20220906_032358/`, `data/output/limited/20220906_032358_be/` |
| [excluded_features_sensitivity_results.md](03_results/excluded_features_sensitivity_results.md) | NDBI と市街地の面積率を説明変数から除いた感度分析（RQ1・衛星＋オープンGISデータ・30 m・全域・主採用の観測20220906_032358） | 採用構成から `NDBI`・`LULC_BUILT_COV` を片方ずつ・両方除いた 4 構成を、同じ評価セル・同じ fold で比べた結果。実行前に固定した判断基準、説明力の差（補正 t 区間）、建物の 3 変数と `ROAD_DEN` の寄与、ほかの変数の寄与の変化（平均絶対 SHAP で最も増えるのは `NDVI`）、「建物・道路の情報を 2 変数が代わりに担っている」という解釈の判断（たたき台。建物・道路とも支持されるが、固有の証拠ではなく、道路の増えた量は小さい）、論文への反映の要否の案 | `src/analysis/compare_excluded_features.py`, `src/analysis/analysis_rq3_limited.py`, `data/output/excluded_features/20220906_032358/`, `data/output/limited/20220906_032358_ex/` |
| [grouped_importance_results.md](03_results/grouped_importance_results.md) | 相関の強い変数をまとめたグループ単位の重要度（RQ1・RQ2・衛星＋オープンGISデータ・30 m 全域と 90 m 都心部・主採用の観測20220906_032358） | 14 変数を 4 グループ（市街地系、植生・水系、地形、人口・活動）に分け、グループの Permutation 重要度と SHAP を個々の変数の順位と並べた結果。グループ分けの理由、30 m・全域（シード42）と 90 m・都心部（10シード）の値、市街地系の内訳、読み方と制約（たたき台）、ALE を見送った理由、論文への反映の要否の案 | `src/analysis/evaluate_grouped_importance.py`, `src/analysis/grouped_importance.py`, `data/output/grouped_importance/20220906_032358/` |
| [lst_native_grid_replacement_results.md](03_results/lst_native_grid_replacement_results.md) | LST・分光指数の本来の格子での出力し直しと旧版との比較（主採用の観測20220906_032358・比較用の観測20230707_032305・20241130_032336） | 主採用の観測の LST・分光指数・放射率の感度分析用の LST と放射率を、EPSG:4326 への最近傍法をやめて Landsat の本来の格子（EPSG:32648・30 m）で出力し直した結果。SR と TOA の格子の一致、GeoTIFF の格子と隣接画素の一致率（NDVI の東西 6.62% → 0.00%）、旧版の退避先、30・90・300 m のテーブルのセルの値の比較（相関・差の分布・有効と無効の入れ替わり・差の空間分布）。データセット・共通評価セル・RQ1〜RQ3 の主結果の作り直しと新旧比較（評価セルの入れ替わり、R² と SHAP の順位の変化、測量範囲 30 m の衛星＋オープンGISデータで1位が LULC_BUILT_COV から NDBI に替わったこと）。付随する分析（`wi_ndwi`・水域率の感度・水域データの一致度・放射率の感度・Spatial CV の設計・気温との比較）の作り直しと新旧比較（結論が変わったのは、放射率を EM0 にしたときの NDVI の平均 \|SHAP\| の下がり方だけ）。比較用の2観測（20230707_032305・20241130_032336）の出力し直し（格子・ROI 内の有効画素率の確認）と、観測の比較・気温との比較の作り直し | `src/gee/gee_search_satellite_data.py`, `src/gee/gee_export_lst_emissivity_variants.py`, `data/output/native_grid_replacement/` |
| [observation_comparison_results.md](03_results/observation_comparison_results.md) | 3 観測の分析結果の比較（主採用の観測20220906_032358・旧採用の観測20230707_032305・比較用の観測20241130_032336） | 乾季の比較用の観測で衛星データのみと衛星＋オープンGISデータの採用構成を実行した結果（指標の再エクスポートと整合の確認・母数・性能・変数重要度）と、雨季の2観測を加えた3観測の相対量による比較（R²・RMSE ÷ LST の標準偏差・SHAP と Permutation の順位・SHAP ÷ LST の標準偏差、シナリオ間の差は参考値）。NDBI の首位は3観測とも不変、乾季では LULC_BUILT_COV・人口の寄与が下がり ELEV_MEAN が第2位。読み方と限界（母集団と観測条件の未分離・データの時点のずれ・高温画素）。3観測とも LST・分光指数を本来の格子で出力した版により、旧格子の版との違いも記す | `src/analysis/compare_observations.py`, `data/output/observation_comparison/`, `data/output/*/20241130_032336/`, `data/output/*/20230707_032305_native_grid/` |

### 📦 04_archive - アーカイブ（旧結果・先行研究・文献管理）

| ファイル名 | 概要 | 主要な内容 | 活用場面 |
|-----------|------|-----------|---------|
| [README.md](04_archive/README.md) | 04_archiveフォルダ案内 | フォルダ構成・ファイル一覧・旧結果アーカイブ規定（文献管理の詳細は literature_management_guide.md が正本） | フォルダ構成・旧結果の確認時 |
| [literature_management_guide.md](04_archive/literature_management_guide.md) | 文献管理・活用ガイド | 3層構造の思想、Claude Code中心の文献調査フロー | 文献調査・論文追加時 |
| [previous_studies_report.md](04_archive/previous_studies_report.md) | 先行研究整理 | S1-S18の事実整理、手法・データ・結論 | 論文執筆、手法比較 |
| [limited_analysis_results_20230707_032329.md](04_archive/limited_analysis_results_20230707_032329.md) | 衛星＋オープンGISデータのシナリオ分析結果（観測20230707_032329・アーカイブ） | 旧ラン1〜13の記録。アーカイブへ移した理由（カバレッジ・建物高さの帰属方式・nodata方針の食い違い）、旧ラン番号と現行ラン番号の対応表、旧観測での台帳・モデル性能・変数重要度・多重共線性 | 旧結果の参照時（現行結果は `03_results/limited_analysis_results.md`） |
| [satellite_only_analysis_results_cellbased_20230707_032329.md](04_archive/satellite_only_analysis_results_cellbased_20230707_032329.md) | 衛星データのみの分析結果（観測20230707_032329・アーカイブ） | 旧観測での記録。アーカイブへ移した理由（観測・母数の食い違い）、現行ドキュメントとの対応表、旧ピクセル経路からの移植の等価性確認（ゴールデン比較・本ドキュメントにのみ残る） | 旧結果の参照時（現行結果は `03_results/satellite_only_analysis_results_cellbased.md`） |
| [01_metadata/papers_database.csv](04_archive/01_metadata/papers_database.csv) | 論文メタデータ | 18論文のCSVデータベース（著者、年、RQ関連度） | AI検索、フィルタリング |
| [01_metadata/papers_bibliography.csv](04_archive/01_metadata/papers_bibliography.csv) | 論文の引用用書誌 | papers_database.csv の各論文（S番号）の全著者・原典表記の題名・巻・号・ページ・DOI（Crossref と原典 PDF で照合済み）。修士論文の参考文献（.bib）の生成元 | 論文の参考文献リスト作成時 |
| [claude_project_instructions.md](04_archive/claude_project_instructions.md) | Claude Projects プロジェクト指示 | claude.ai の文献調査用プロジェクトにコピペする指示文（正本） | Claude Projects セットアップ・指示変更時 |
| [claude_project_knowledge.md](04_archive/claude_project_knowledge.md) | Claude Projects ナレッジ | 研究概要・RQ・先行研究サマリー・分析の現在地の凝縮版 | 論文追加・分析進捗時に差し替え |
| [templates/structured_summary_template.md](04_archive/templates/structured_summary_template.md) | 論文要約テンプレート | 新規論文追加時の標準フォーマット | 論文要約作成時 |
| `code/bs_horizon/` | 退避した BS-Horizon 系のコード | 測量由来 DEM の生成に使った Python・Fortran 一式（退避の理由は [04_archive/README.md](04_archive/README.md)） | DEM 選定の根拠の再現 |

**先行研究一覧（S1-S18）**:

- **S1**: Ermida et al. (2020) - SMW法 [本研究採用手法]
- **S2**: Le Ngoc Hanh (2025) - ベトナム・ダナン [地域参考]
- **S3**: Onačillová (2022) - 高解像度LST
- **S4**: Sun et al. (2019) - 機械学習による都市構造評価 [RQ1参考・RQ2グリッド比較の先例]
- **S5**: Osborne (2019) - 景観構成・配置
- **S6**: Garzón (2021) - 熱帯都市SUHI
- **S7**: Derdouri et al. (2021) - LULC変化とSUHI研究レビュー
- **S8**: Lin et al. (2024) - UFZ別2D/3D都市形態とUHI要因分析
- **S9**: Nguyen Thanh Hoan et al. (2018) - ハノイの土地利用構成とSUHI [ハノイ一次文献・RQ2スケール◎]
- **S10**: Hoang et al. (2025) - ダナンのLightGBM+SHAPによるLSTモデリング [ダナン・GBDT+SHAPの一次文献・RQ1◎]
- **S11**: Zhu et al. (2023) - 厦門島の街区スケール2D/3D都市形態と季節別LST [島嶼都市・街区単位・SVF/BF]
- **S12**: Dormann et al. (2013) - 共線性への対処法のレビューとシミュレーション比較 [方法論・VIF/|r|閾値の整理・木モデルも共線性に寛容でない]
- **S13**: Zuur et al. (2010) - 統計解析前のデータ探索の手順 [方法論・VIFの逐次除外と閾値3/10]
- **S14**: Bečić & Gašparović (2026) - ザグレブのLSTと気温の空間的乖離と土地被覆 [NDVI×NDBI共線性（r=−0.991）を別モデルで回避]
- **S15**: Shahfahad et al. (2026) - ムンバイ都市圏のSUHI強度の要因をML＋SHAP・空間XAIで評価 [相関→VIFの2段階変数選択・空間CV]
- **S16**: Toloşi & Lengauer (2011) - 相関した特徴量のグループで重要度が薄まるcorrelation bias [方法論・RFも対象・特徴量クラスタリングで補正]
- **S17**: Strobl et al. (2008) - RFの条件付きPermutation重要度 [方法論・通常の重要度は相関した変数を過大評価]
- **S18**: Szabó et al. (2016) - NDVI・NDWI・MNDWIの土地被覆クラス別の特徴と相関 [NDWIはNIR・SWIRの式（本研究と別）・MNDWIが水域強調に最良]

**構造化要約（現存ファイル）**:

- [S1_Ermida_2020.md](04_archive/02_structured_summaries/S1_Ermida_2020.md)
- [S2_LeNgocHanh_2025.md](04_archive/02_structured_summaries/S2_LeNgocHanh_2025.md)
- [S3_Onacillova_2022.md](04_archive/02_structured_summaries/S3_Onacillova_2022.md)
- [S4_Sun_2019.md](04_archive/02_structured_summaries/S4_Sun_2019.md)
- [S5_Osborne_2019.md](04_archive/02_structured_summaries/S5_Osborne_2019.md)
- [S6_Garzon_2021.md](04_archive/02_structured_summaries/S6_Garzon_2021.md)
- [S7_Derdouri_2021.md](04_archive/02_structured_summaries/S7_Derdouri_2021.md)
- [S8_Lin_2024.md](04_archive/02_structured_summaries/S8_Lin_2024.md)
- [S9_Nguyen_2018.md](04_archive/02_structured_summaries/S9_Nguyen_2018.md)
- [S10_Hoang_2025.md](04_archive/02_structured_summaries/S10_Hoang_2025.md)
- [S11_Zhu_2023.md](04_archive/02_structured_summaries/S11_Zhu_2023.md)
- [S12_Dormann_2013.md](04_archive/02_structured_summaries/S12_Dormann_2013.md)
- [S13_Zuur_2010.md](04_archive/02_structured_summaries/S13_Zuur_2010.md)
- [S14_Becic_2026.md](04_archive/02_structured_summaries/S14_Becic_2026.md)
- [S15_Shahfahad_2026.md](04_archive/02_structured_summaries/S15_Shahfahad_2026.md)
- [S16_Tolosi_2011.md](04_archive/02_structured_summaries/S16_Tolosi_2011.md)
- [S17_Strobl_2008.md](04_archive/02_structured_summaries/S17_Strobl_2008.md)
- [S18_Szabo_2016.md](04_archive/02_structured_summaries/S18_Szabo_2016.md)

---

## 🔄 ドキュメント管理のルール

### ✅ 新しいドキュメントを追加する場合

1. **適切なフェーズを選択**:
   - 📋 `01_planning/`: 研究の方向性・RQ定義
   - 🔬 `02_methods/`: 手法・ツールの詳細仕様
   - 📊 `03_results/`: 分析結果・図表
   - 📦 `04_archive/`: 参考資料・先行研究

2. **このREADME.mdを更新**:
   - 「全ドキュメントカタログ」の該当フェーズの表に行を追加する
   - 新規フォルダを作成した場合のみ「ディレクトリ構造」に追記する

3. **相互参照を設定**:
   - 新規ドキュメントの冒頭に**関連ドキュメント**セクションを追加
   - 既存ドキュメントから新規ドキュメントへのリンクを追加

4. **メタ情報を記載**:

   ```markdown
   # ドキュメントタイトル
   
   **最終更新**: 2026-02-26  
   **関連ドキュメント**: [research_guide.md], [CodingRule.md]  
   **前提知識**: RQ1-RQ3の理解
   ```

### ✅ 既存ドキュメントを更新する場合

- [ ] 冒頭の「最終更新」日付を更新
- [ ] 影響を受ける関連ドキュメントを確認
- [ ] リンク切れがないか確認

### ✅ ドキュメントを移動・削除する場合

1. **リンク切れを確認**:

   ```powershell
   # 影響範囲を確認
   grep -r "旧ファイル名" docs/
   ```

2. **影響を受けるドキュメントを更新**:
   - 相互参照しているドキュメントのリンクを修正
   - このREADME.mdのパスを更新

3. **Git履歴を保持**:

   ```bash
   git mv 旧パス 新パス
   ```

### ✅ ファイル命名規則

- **小文字とアンダースコア**: `analysis_results.md`（推奨）
- **内容が分かる名前**: ❌ `doc1.md` → ✅ `rq1_variable_importance.md`
- **日付を含める場合**: `20260226_meeting_notes.md`（YYYYMMDD形式）
- **バージョン管理**: `analysis_v1.md`より Git を使用

### ✅ 定期メンテナンス

- [ ] 週次: 全ドキュメントの整合性チェック（`/check-docs-consistency` skillを使用）
- [ ] 週次: 分析結果の陳腐化検出（`/check-result-staleness` skillを使用。来歴を現在の入力・コードと照合し、要再実行の結果を報告 Issue にまとめる）
- [ ] 月次: 外部依存のヘルスチェック・文献探索（`/paper-scout` の月次自動実行）・分析の再現性チェック（`scripts/check_reproducibility.py` で採用構成を再実行し、保存済み結果と照合する）。週次・月次の定期実行の設定と登録手順は [scheduled-tasks.md](../.github/scheduled-tasks.md) を正本とする
- [ ] 研究フェーズ移行時: ドキュメント構成の見直し
- [ ] 論文投稿前: 全ドキュメントの整合性確認

### ❌ 禁止事項

- **サブフォルダのREADME.md作成**: このdocs/README.mdに集約
  - 例外: `04_archive/README.md`のみ（文献管理が複雑なため）
- **重複記述**: 同じ内容を複数ファイルに記載しない（Single Source of Truth原則）
- **絶対パスの使用**: 相対パスを使用し移植性を確保

---

## 💡 文献管理ワークフロー

先行研究の追加は、Claude Code 上で完結する（探索 → 精読 → 登録）。探索の起点には `/paper-scout` スキルを用いる。登録済み文献（S番号）の引用関係を OpenAlex でたどり、RQ1-3 キーワードでスコアリングした未登録の文献候補を提示する（探索と提示まで。採否・精読・登録は研究者が判断する）。精読は原典 PDF を Claude Code に渡し `Read` で直接読む。登録は `/add-paper` スキルが Crossref 書誌照合込みで行う。claude.ai（Claude Projects）は壁打ち・探索補助に限定し、構造化要約の生成・登録には用いない。
手順・思想の詳細は [literature_management_guide.md](04_archive/literature_management_guide.md) を正本として参照する。
Claude Projects のセットアップは [claude_project_instructions.md](04_archive/claude_project_instructions.md)（プロジェクト指示）・[claude_project_knowledge.md](04_archive/claude_project_knowledge.md)（ナレッジ）を正本とする。

---

## 🔗 関連ディレクトリ

プロジェクト全体のトップレベル構成と、各ディレクトリの詳細を定義する正本ドキュメントを示す。

```text
MasterResearch/
├── .claude/        # Claude Code設定・カスタムスキル
├── .github/        # タスク管理ワークフロー・CI・Issueテンプレート
├── docs/           # 📌 このディレクトリ（研究ドキュメント）
├── src/            # Pythonスクリプト（GEE・前処理・分析・共通モジュール）
├── tests/          # pytestテスト
├── data/           # 研究データ（衛星・GIS・入出力。Git管理外を含む）
├── qgis/           # QGISワークスペース（プロジェクト・スタイル・テンプレート）
├── images/         # 視覚的記録（GIS図。`gis_data/` は取得データ、`urban_params/` は算出パラメータ、`limited/` は分析シナリオの検証図。Git追跡）
└── 整備データ/     # ベトナム測量データ（統合GeoPackage）
```

| ディレクトリ | 正本ドキュメント |
|------------|----------------|
| `.claude/skills/` | [skill_operation_rules.md](02_methods/skill_operation_rules.md) |
| `.github/`（タスク管理） | [task-workflow.md](../.github/task-workflow.md) / [parallel-workflow.md](../.github/parallel-workflow.md) / [scheduled-tasks.md](../.github/scheduled-tasks.md)（定期実行） / [unattended-workflow.md](../.github/unattended-workflow.md)（クラウド・無人実行） |
| `src/`・`tests/` | [CodingRule.md](02_methods/CodingRule.md)・`02_methods/` の各仕様書 |
| `data/` | [data_management_guide.md](02_methods/data_management_guide.md) |
| `qgis/` | [qgis_operation_guidelines.md](02_methods/qgis_operation_guidelines.md) / [qgis_data_acquisition_artifacts.md](02_methods/qgis_data_acquisition_artifacts.md)（スタイル成果物）/ [qgis_mcp_usage_guide.md](02_methods/qgis_mcp_usage_guide.md) |
| `images/` | [qgis_data_acquisition_artifacts.md](02_methods/qgis_data_acquisition_artifacts.md)（スクリーンショットの扱い・保存先・命名規則） |
| `整備データ/` | [survey_gis_data_preparation_status.md](03_results/survey_gis_data_preparation_status.md) |
