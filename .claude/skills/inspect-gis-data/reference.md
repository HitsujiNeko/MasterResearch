# GISデータ内容確認スキル — 参照情報

SKILL.md 本文から参照する詳細（提示フォーマット・チェックリスト・所見テンプレート・QGIS操作対応表）を集約する。

---

## メタデータ提示フォーマット（Step 1）

`build_data_inventory --path` の JSON 出力を、以下の要点に整理して提示する。

### ベクタ（GPKG / SHP / GeoJSON 等）

| 項目 | 値の例 | 備考 |
|---|---|---|
| ファイル | `data/gis/survey/merge_DH.gpkg` | 相対パス・サイズ・更新日時 |
| CRS | `EPSG:4326` / `null` / 空文字 | `null`・空文字はいずれも「データ側に CRS 未定義」を意味する。Step 2 で想定 CRS を設定し重なりで確定 |
| レイヤ | `elements` | 複数レイヤなら各行に展開 |
| ジオメトリ種別 | `Point` / `Unknown` | `Unknown` は混在の可能性（DGN 由来等） |
| 地物数 | 104,317 | レイヤごと |
| 属性スキーマ | `Text:str`, `Level:int32` … | 分析利用可能な属性の当たりを付ける |
| bbox | `[minx, miny, maxx, maxy]` | ROI との重なり判断に使う |

### ラスタ（GeoTIFF 等）

| 項目 | 値の例 | 備考 |
|---|---|---|
| CRS | `EPSG:4326` | |
| bbox | `[left, bottom, right, top]` | |
| 解像度 | `[xres, yres]` | LST は 30m 想定 |
| サイズ | width × height, band 数 | |
| nodata / dtype | `-9999` / `float32` | 値域確認は QGIS の `get_raster_info` で補完 |

- `error` キーがある場合は読み取り失敗。破損・非対応ドライバ等を疑い、原因をユーザーに提示する

---

## 確認チェックリスト（Step 3）

目視確認の観点。各項目について「事実」を記録し、可否の断定は避ける。

### 1. カバレッジ

- [ ] データの範囲は ROI を**覆っているか**（全域 / 一部のみ / ROI 外にはみ出す）
- [ ] 有効域は ROI 全体と一致するか（**ROI 全体と同一視しない** — CLAUDE.md 用語集）
- [ ] 空白域・欠測域はあるか

### 2. 属性（ベクタ）

- [ ] 分析に使える値を持つ属性はどれか（標高値・区分コード・面積・名称など）
- [ ] 属性値の内容は判読できるか（エンコーディング崩れ・コード体系不明はないか）
- [ ] 空値・既定値ばかりの属性はどれか

### 3. CRS

- [ ] Step 1 の `build_data_inventory` 出力で CRS は正しく認識されているか
      （**`get_layer_crs` の `authid`・`is_geographic` を根拠にしない**）
- [ ] CRS 未定義（Step 1 の `crs` が `null` または空文字）の場合、想定 CRS を `set_layer_crs` で設定したか
      （ベトナム測量データの `merge_*.gpkg` は VN-2000 / TM-3 zone 482 = `EPSG:5897`）
- [ ] 設定後、代表点を `transform_coordinates` で EPSG:4326 に変換し ROI 域内に落ちるか確認したか
- [ ] VN-2000 等の投影座標系の場合、ROI（EPSG:4326）と正しく重なるか

### 4. ジオメトリ

- [ ] ジオメトリ種別は想定どおりか（Point/Line/Polygon、混在の有無）
- [ ] 不正ジオメトリ（自己交差・空ジオメトリ）はないか
- [ ] **extent が不自然に広い / 切りの良いダミー座標**（例: `499999.1`, `999999.1`）はないか
      → 外れ値ジオメトリの混入を疑い、地物をサンプリングして実分布を確認する
- [ ] 地物数はデータ仕様と整合するか

### 5. ラスタ固有

- [ ] 値域（min/max）は物理的に妥当か（例: LST は摂氏で妥当な範囲か）
- [ ] nodata の扱いは適切か
- [ ] 解像度は分析スケール（30m 等）と整合するか

---

## 所見テンプレート（Step 4）

`gpkgの確認結果.md` / `DGNファイル内容確定結果.md` の実務フォーマットを汎用化したもの。
対象データに応じて不要な節は省く。

```markdown
## {データ名} 内容確認結果

**確認日**: {YYYY-MM-DD}
**対象ファイル**: `{相対パス}`（{サイズ} / 更新 {更新日時}）
**確認方法**: build_data_inventory（メタデータ）＋ QGIS 目視

### メタデータ要約
- CRS: {EPSG / VN-2000 / 未定義}
- レイヤ / ジオメトリ種別: {レイヤ名}（{Point/Line/Polygon/混在}）
- 地物数: {件数}
- 範囲（bbox）: {minx, miny, maxx, maxy}
- 主な属性: {属性名: 型 / 内容の当たり}

### カバレッジ所見
- ROI との関係: {ROI 全域を覆う / 一部のみ / ROI 外を含む}
- 有効域: {実際に信頼して使える範囲。ROI 全体と同一視しない}

### 属性・ジオメトリ所見
- 分析利用候補: {属性名と、そこから得られる情報}
- 利用困難: {データ不足・判読不能な属性/ジオメトリと理由}

### 確認事項・留意点
- {CRS 未定義・エンコーディング・欠測など、後続で注意すべき点}

### 次のアクション（研究者判断向けの材料）
- {想定される利用方法の選択肢を列挙。採否は断定しない}
```

---

## QGIS 操作対応表（Step 2）

詳細は [qgis_mcp_usage_guide.md](../../../docs/02_methods/qgis_mcp_usage_guide.md) の「ユースケース1: データ確認」を参照。

| 目的 | ツール | 備考 |
|---|---|---|
| 接続確認 | `ping` | クラッシュ後は `get_project_info` で状態確認 |
| ベクタ読み込み | `add_vector_layer` | **絶対パス**指定 |
| ラスタ読み込み | `add_raster_layer` | **絶対パス**指定 |
| CRS 確認 | （QGIS では行わない） | Step 1 の `build_data_inventory` 出力で判定する |
| CRS 設定（未定義時） | `set_layer_crs` | 再投影せず解釈を変える。測量データは `EPSG:5897` |
| 座標変換で妥当性確認 | `transform_coordinates` | 代表点を EPSG:4326 化し ROI 域内か確認 |
| 属性・件数確認 | `get_layer_features` | |
| ラスタ値域確認 | `get_raster_info` | min/max/バンド数/extent |
| グループ作成・移動 | `create_layer_group` → `move_layer_to_group` | ROI は `ROI` グループへ |
| 範囲へズーム | `zoom_to_layer` | |
| 描画取得（目視用） | `get_canvas_screenshot` | 再レンダリングなしの高速確認。**ファイル保存はしない**。ROI 基準でズーム |
| 図の生成（コミット用） | `src/visualization/qgis_figure.py` の `build_gis_figure` をヘッドレス PyQGIS で呼ぶ | タイトル・スケールバー・凡例つき PNG を出力・保存。`render_map(path=)` はこれらを付けられないため Git 管理外の画像に限る |
| 保存 | `save_project` | 明示指示がある時のみ。大規模レイヤはこまめに（クラッシュ対策） |

### スクリーンショットの保存先・命名規則

データ取得タスクの検証としてスクリーンショットをコミットする場合の定型。目的・対象範囲の詳細は
[qgis_data_acquisition_artifacts.md の「スクリーンショット（視覚的検証記録）の扱い」](../../../docs/02_methods/qgis_data_acquisition_artifacts.md#データ取得タスクにおけるスクリーンショット視覚的検証記録の扱い)を正本とする。

| 項目 | 定型 |
|---|---|
| 保存先パス | `images/gis_data/{カテゴリ}/{カテゴリ}_{データセット}_{ROI}.png`（英小文字スネークケース） |
| 例 | `images/gis_data/roads/roads_osm_hanoi.png` |
| 複数枚 | `_overview` / `_detail` 等の接尾辞を付す |
| 取得方法 | 再利用ヘルパー `build_gis_figure`（印刷レイアウト export）をヘッドレス PyQGIS で呼ぶ（手順は [qgis_figure_generation.md の「図の生成手段」](../../../docs/02_methods/qgis_figure_generation.md#図の生成手段ヘッドレス-pyqgis-を既定とする)）。`render_map(path=)` はタイトル・スケールバー・凡例を付けられないため Git 管理外の画像に限る。`get_canvas_screenshot` はファイル保存不可の目視用 |
| 構図 | 地図フレームは ROI 比率で固定（見切れ防止）。タイトル・スケールバーは常時、凡例はラスタに付す（単一シンボルはタイトルのみ）。ROI 基準でカバレッジ・CRS 整合・分布/外れ値が判読できること |
| 対象範囲 | 空間データ（ラスタ・ベクタ）全般。非空間データ（統計 CSV 等）は対象外 |

### 命名規則（qgis_operation_guidelines.md より）

- レイヤーグループ: データカテゴリ名（`ROI`・`建物`・`道路`・`DEM`・`測量データ` 等）
- レイヤー名: データソース略称＋カテゴリ、または技術的識別子をそのまま
- 測量データ: `測量_{略称}`（例: `測量_CS`）

### CRS 方針

- プロジェクト CRS は **EPSG:4326（WGS84）** を基準とする
- 面積・距離計算は都度 UTM 等の投影座標系へ変換（データを恒久再投影しない）
- VN-2000 データは CRS が正しく認識されているか確認し、必要に応じ EPSG:4326 に変換して重ねる
  （`merge_*.gpkg` の正本 CRS は `EPSG:5897`）

---

## 配置先の判断（Step 4）

| データ種別 | 配置先候補 |
|---|---|
| 測量 GIS データ | `docs/03_results/survey_gis_data_preparation_status.md` |
| オープン GIS データ | `docs/01_planning/gis_data/gis_data_{カテゴリ}.md` |
| 衛星データ | 対応する `docs/` の結果・調査ドキュメント |

- 既存の該当ドキュメントの構成を確認し、そのフォーマットに合わせて追記を提案する
- 新規ドキュメント作成が必要な場合は `docs/README.md` の更新も併せて提案する（サブ README は作成しない）
