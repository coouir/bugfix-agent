"""나눗셈과 순위 도우미. 학생 평균, 과목 평균, 반 평균(scorecard.py)이 함께 쓴다."""
from __future__ import annotations


def divide_rounded(total: int, count: int) -> int:
    """total을 count로 나눈 값을 가장 가까운 정수로 반올림한다. 딱 절반이면 올린다. count가 0이면 0."""
    if count == 0:
        return 0
    return round(total / count)


def rank_of(value: int, values: list[int]) -> int:
    """values 안에서 value의 순위(가장 큰 값이 1위). 같은 값은 같은 순위다."""
    return 1 + sum(1 for other in values if other > value)
