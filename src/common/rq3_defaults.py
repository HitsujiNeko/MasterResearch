"""RQ3 の分析（衛星データのみ・衛星＋オープンGISデータ）で共通する実行条件の既定値。

2つの分析スクリプトの引数の既定値であり、共通評価セルの生成・比較・反復・診断の
スクリプトも同じ値を使う。
"""

DEFAULT_SCALE_M = 30
# Spatial CV のブロックサイズ（m）の既定値（`--block-size-m` の help に性質の説明がある）
DEFAULT_BLOCK_SIZE_M = 2_700
DEFAULT_LST_VALID_RATIO_THRESHOLD = 0.5
DEFAULT_SAMPLE_SIZE = 100_000
DEFAULT_RANDOM_STATE = 42
DEFAULT_CV_SPLITS = 5
DEFAULT_SHAP_SAMPLE_SIZE = 2_000
DEFAULT_SHAP_BACKGROUND_SIZE = 500
DEFAULT_RF_TREES = 300
