"""`agreement` のテスト。"""

from __future__ import annotations

import numpy as np
import pytest
from sklearn.metrics import cohen_kappa_score, confusion_matrix

from src.common import agreement


def _kappa_by_previous_formula(confusion: np.ndarray) -> float:
    """置き換え前の式（観測一致率と偶然一致率）で kappa を求める参照値。"""
    total = float(confusion.sum())
    observed = float(np.trace(confusion)) / total
    expected = float(np.sum(confusion.sum(axis=1) / total * (confusion.sum(axis=0) / total)))
    return (observed - expected) / (1.0 - expected)


class TestCohensKappa:
    """cohens_kappa のテスト。"""

    def test_matches_sklearn_on_expanded_labels(self) -> None:
        """全画素のラベル配列を sklearn に渡した場合と一致する。"""
        rng = np.random.default_rng(42)
        labels_a = rng.integers(0, 5, size=5000)
        labels_b = np.where(rng.random(5000) < 0.6, labels_a, rng.integers(0, 5, size=5000))
        confusion = confusion_matrix(labels_a, labels_b, labels=np.arange(5))

        assert agreement.cohens_kappa(confusion) == pytest.approx(
            cohen_kappa_score(labels_a, labels_b), rel=1e-12
        )

    def test_matches_previous_formula(self) -> None:
        """置き換え前の式と相対 1e-9 以内で一致する。"""
        rng = np.random.default_rng(42)
        confusion = rng.integers(0, 10**7, size=(6, 6))

        assert agreement.cohens_kappa(confusion) == pytest.approx(
            _kappa_by_previous_formula(confusion), rel=1e-9
        )

    def test_matches_hand_calculated_value(self) -> None:
        """手計算の値と一致する（観測 0.7・偶然 0.5 → kappa 0.4）。"""
        confusion = np.array([[35, 15], [15, 35]])

        assert agreement.cohens_kappa(confusion) == pytest.approx(0.4)

    def test_billions_of_pixels_do_not_overflow(self) -> None:
        """数十億画素の行列でも桁あふれせず、参照値と一致する。"""
        confusion = np.array([[3_000_000_000, 40_000_000], [50_000_000, 1_000_000_000]])

        assert agreement.cohens_kappa(confusion) == pytest.approx(
            _kappa_by_previous_formula(confusion), rel=1e-12
        )

    def test_narrow_integer_dtype_is_accepted(self) -> None:
        """uint8 の行列でも、桁あふれせず int64 と同じ値になる。"""
        confusion = np.array([[200, 30], [20, 100]], dtype=np.uint8)

        assert agreement.cohens_kappa(confusion) == pytest.approx(
            agreement.cohens_kappa(confusion.astype(np.int64))
        )

    def test_returns_builtin_float(self) -> None:
        """結果 JSON に書き出せるよう、組み込みの float を返す。"""
        assert type(agreement.cohens_kappa(np.array([[9, 1], [2, 8]]))) is float

    def test_worse_than_chance_is_negative(self) -> None:
        """すべて不一致なら kappa は負（-1）になる。"""
        assert agreement.cohens_kappa(np.array([[0, 50], [50, 0]])) == pytest.approx(-1.0)

    def test_class_absent_from_both_axes_is_ignored(self) -> None:
        """どちらにも現れないクラスは kappa に影響しない。"""
        with_empty_class = np.array([[9, 1, 0], [2, 8, 0], [0, 0, 0]])

        assert agreement.cohens_kappa(with_empty_class) == pytest.approx(
            agreement.cohens_kappa(np.array([[9, 1], [2, 8]]))
        )

    @pytest.mark.parametrize(
        "confusion",
        [[[5, 1, 2], [1, 4, 3]], [[5, 1], [1, 4], [2, 3]], [5, 1, 1, 4]],
        ids=["more_columns", "more_rows", "one_dimensional"],
    )
    def test_rejects_non_square_matrix(self, confusion: list) -> None:
        """正方でない行列は、一部の画素を黙って捨てずに例外にする。"""
        with pytest.raises(ValueError, match="正方"):
            agreement.cohens_kappa(np.array(confusion))

    @pytest.mark.parametrize(
        "confusion",
        [[[0, 0], [0, 10]], [[0, 0, 0], [0, 7, 0], [0, 0, 0]]],
        ids=["last_class", "middle_class"],
    )
    @pytest.mark.filterwarnings("ignore:.*have only one label in common.*")
    def test_single_class_at_any_position_gives_zero(self, confusion: list[list[int]]) -> None:
        """単一クラスは行列のどの位置でも 0 を返す。"""
        assert agreement.cohens_kappa(np.array(confusion)) == 0.0

    def test_perfect_agreement_gives_one(self) -> None:
        """完全一致では kappa が 1 になる。"""
        confusion = np.array([[50, 0], [0, 50]])

        assert agreement.cohens_kappa(confusion) == pytest.approx(1.0)

    def test_chance_level_agreement_gives_zero(self) -> None:
        """偶然と同水準の一致では kappa がほぼ 0 になる。"""
        confusion = np.array([[25, 25], [25, 25]])

        assert agreement.cohens_kappa(confusion) == pytest.approx(0.0)

    def test_empty_matrix_gives_zero(self) -> None:
        """総画素数 0 では 0 を返す（ゼロ除算しない）。"""
        assert agreement.cohens_kappa(np.zeros((2, 2), dtype=int)) == 0.0

    def test_single_class_matrix_gives_zero(self) -> None:
        """1クラスしか現れず偶然一致率が 1 の場合は 0 を返す。"""
        assert agreement.cohens_kappa(np.array([[10, 0], [0, 0]])) == 0.0
