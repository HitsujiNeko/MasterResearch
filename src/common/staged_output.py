"""出力を一時ファイルに書いてから置き換える処理の共通部分をまとめたモジュール。

既存の出力を先に削除してから書き出すと、書き出しの途中で失敗したときに
既存の出力を失う。そこで、新しい出力は出力先と同じディレクトリの一時ファイルに
書き、すべて成功してから ``Path.replace()`` で置き換える。同じディレクトリ
（＝同じファイルシステム）の中の置き換えはアトミックに行われるため、置き換えが
失敗しても既存の出力はそのまま残る。

GeoPackage は SQLite の付随ファイル（``-wal`` など）も組で扱う必要があるため、
置き換えには ``src.common.geopackage.replace_geopackage`` を使う。本モジュールは
GeoTIFF・JSON など、付随ファイルを持たない単一のファイルを対象とする。
一時ファイルの名前は ``staging_path()`` で GeoPackage と共通にそろえる。
"""

from __future__ import annotations

from pathlib import Path


def staging_path(output_path: Path) -> Path:
    """出力先と同じディレクトリに置く一時ファイルのパスを返す。

    名前は ``{stem}.tmp{suffix}``（例: ``roads.gpkg`` → ``roads.tmp.gpkg``）とする。
    拡張子を残すのは、GDAL などが拡張子で形式を判定する場合に書き出し方が
    変わらないようにするためである。

    Args:
        output_path: 最終的な出力先のパス。

    Returns:
        一時ファイルのパス。
    """
    return output_path.with_name(f"{output_path.stem}.tmp{output_path.suffix}")


def replace_file(temp_path: Path, output_path: Path) -> None:
    """書き出し済みの一時ファイルで出力先を置き換える。

    **Windows では、出力先を QGIS などが開いたままだと置き換えが失敗する。** 素の
    ``PermissionError`` では原因を読み取りにくいため、対処を示す日本語のメッセージへ
    包み直す。書き出し済みの一時ファイルは、取得し直さずに手動で回収できるよう残す。

    Args:
        temp_path: 書き出し済みの一時ファイルのパス。
        output_path: 置き換え先のパス。

    Raises:
        OSError: 置き換えに失敗した場合。元の例外は ``__cause__`` に保持する。
    """
    try:
        Path(temp_path).replace(output_path)
    except OSError as error:
        raise OSError(
            f"出力先への置き換えに失敗しました: {output_path}。"
            " 出力先のファイルがQGISなど他のアプリケーションで開かれていないか確認してください。"
            f" 書き出し済みの一時ファイルは残しています: {temp_path}"
        ) from error
