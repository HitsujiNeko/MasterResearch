"""`scout_search` のテスト。"""

from __future__ import annotations

from pathlib import Path

from src.literature import scout_search


def test_short_openalex_id() -> None:
    """OpenAlex の URL 形式の ID から末尾の W 番号を取り出し、None は None のまま返す。"""
    assert scout_search.short_openalex_id("https://openalex.org/W123") == "W123"
    assert scout_search.short_openalex_id("https://openalex.org/W456/") == "W456"
    assert scout_search.short_openalex_id(None) is None


def test_read_starting_papers_all(csv_path: Path) -> None:
    """S 番号を指定しなければ、登録済みの全文献を起点として DOI とともに読む。"""
    papers = scout_search.read_starting_papers(csv_path, None)
    assert [p[0] for p in papers] == ["S1", "S2", "S3"]
    assert papers[0][2] == "10.3390/rs13214256"
    assert papers[1][2] is None  # S2 は DOI なし


def test_read_starting_papers_filtered(csv_path: Path) -> None:
    """指定した S 番号（大文字小文字を問わない）の文献だけを起点として読む。"""
    papers = scout_search.read_starting_papers(csv_path, ["S1", "s3"])
    assert [p[0] for p in papers] == ["S1", "S3"]


# ---------------------------------------------------------------------------
# 起点解決
# ---------------------------------------------------------------------------
def test_title_similarity() -> None:
    """タイトルの類似度は同一なら 1.0、空なら 0.0、別の論文なら低い値になる。"""
    assert (
        scout_search.title_similarity("Urban Heat Island Study", "Urban Heat Island Study") == 1.0
    )
    assert scout_search.title_similarity("Urban Heat Island", "") == 0.0
    # 無関係なタイトルは低い類似度
    assert (
        scout_search.title_similarity(
            "Assessment of Temperature Change in Da Nang City",
            "Internet of Things is a revolutionary approach",
        )
        < 0.5
    )
