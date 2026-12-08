<!--
見出し: 付録
状態: 執筆中
依拠する正本:
  - docs/03_results/limited_analysis/limited_analysis_multicollinearity.md @ 5d2eaf93f2
  - docs/03_results/spatial_cv_design_results.md @ 8f171b7531
  - docs/03_results/rq2_scale_area_results.md @ 01474d2770
-->

# 付録

[TBD:本文]

<!--
付録 A・B は第3章（3.5.2 項・3.3.3 項）から参照している．付録の項の番号と並びは付録の執筆時に決める．
付録 A に書く内容: LST のセミバリオグラムの図と表，ブロックの大きさ × 緩衝帯の比較，学習量の対照，
ブロック数と fold のばらつき，残差の Moran の I．正本は docs/03_results/spatial_cv_design_results.md の 4 章．
セミバリオグラムの図は images/ に未作成（2026-11-24 時点）．
測量建物置き換え（測量 GIS データの詳しい内容を含む）は，本文では付録に示す前提で書いている（2026-12-08 時点で未実施）．
実施しない場合は，次の記述を削除・修正する: 1.4 節の RQ3 の段落の最後の文，1.5 節の付録の文，2.4.1 項の表の測量 GIS データの行（「付録でのみ用いる」），
2.4.2 項の測量 GIS データの用途とデータの詳しい内容の文，2.4.3 項の表の測量建物置き換えの行と表の後の段落の最後の文，3.6.2 項の測量建物置き換えの文．
-->

## 付録 A　Spatial CV のブロック設計の詳細

[TBD:本文]

## 付録 B　分光指数の間の関係

正規化差分 $\mathrm{ND}(x, y) = (x - y)/(x + y)$ には，$\operatorname{atanh}(\mathrm{ND}) = \frac{1}{2}\ln(x/y)$ という性質がある．このため，緑（G）・赤（R）・近赤外（NIR）・短波赤外（SWIR1）の 4 つのバンドから作る指数の間には，画素ごとに @eq:ndwi_identity と @eq:mndwi_identity の関係が成り立つ．これは本研究で導いた関係である．

$$ \operatorname{atanh}(\mathrm{NDWI}) = \frac{1}{2}\ln\frac{G}{R} - \operatorname{atanh}(\mathrm{NDVI}) $$ {#eq:ndwi_identity}

$$ \operatorname{atanh}(\mathrm{MNDWI}) = \operatorname{atanh}(\mathrm{NDWI}) - \operatorname{atanh}(\mathrm{NDBI}) $$ {#eq:mndwi_identity}

したがって，NDVI と NDBI をモデルに含めると，NDWI と MNDWI がそれ以上に加える情報は，いずれも緑と赤の反射率の比だけである．MNDWI が NIR を含まないことは，NDVI との 2 変数の相関を下げても，3 つの指数の組での共線性を断つ理由にはならない．セルで平均した値では近似になるが，比較用の観測（2023 年 7 月 7 日）の標本でほぼ成り立つことを確かめた．ただし，この関係が示すのは，NDWI を除くと失われる成分を緑と赤の比として書けることまでであり，その成分が水域の情報を含まないことは示さない．

## 付録 C　説明変数の分布図

衛星＋公開GISデータの 14 変数と，衛星データのみで用いる NDWI の分布を @fig:urban_parameters_all に示す．描き方は 4.1.4 項の @fig:urban_parameters_main と同じで，RQ2 の 300 m のセルで集計した値を，300 m・全域の有効セルについて描いた．NDWI だけは衛星データのみの有効セル，その他の変数は衛星＋公開GISデータの有効セルである．変数の並びは @tbl:urban_parameters に合わせた．

![説明変数の分布（300 m のセルで集計した値を，300 m・全域の有効セルについて描いた．NDWI は衛星データのみ，その他は衛星＋公開GISデータの有効セル）．建物被覆率と土地被覆クラス別面積率は 0〜1 で，その他の変数は有効セルの値の 2〜98 パーセンタイルで色の範囲を切り，範囲の外の値はカラーバーの端の色で示す．赤線は ROI，灰色は ROI の中で有効セルに含まれない部分を示す](images/results/urban_parameters_all_300m.png){#fig:urban_parameters_all width=100%}
