"""성적표 계산.

- 학생 평균: 그 학생이 본 과목 점수의 평균.
- 과목 평균: 그 과목을 본 학생들의 점수 평균. 보지 않은 학생은 세지 않는다.
- 반 평균: 반 학생들의 모든 점수의 평균.
평균은 모두 정수로 적는다. 소수 첫째 자리에서 반올림하고, 딱 절반(.5)이면 올린다.
점수는 0부터 100까지의 정수다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from rounding import divide_rounded, rank_of

SUBJECTS = ("korean", "math", "science", "history")
HONOR_AVERAGE = 85          # 학생 평균이 이 점수 이상이면 우등


@dataclass
class Student:
    name: str
    classroom: str
    scores: dict[str, int] = field(default_factory=dict)     # 과목 -> 점수. 보지 않은 과목은 없다


def check_scores(student: Student) -> None:
    """계산할 수 있는 점수인지 검사한다. 문제가 있으면 ValueError."""
    for subject, score in student.scores.items():
        if subject not in SUBJECTS:
            raise ValueError(f"없는 과목입니다: {subject}")
        if not 0 <= score <= 100:
            raise ValueError(f"점수가 잘못되었습니다: {student.name} {subject}")


def student_average(student: Student) -> int:
    """학생 평균. 본 과목이 없으면 0."""
    check_scores(student)
    return divide_rounded(sum(student.scores.values()), len(student.scores))


def is_honor(student: Student) -> bool:
    """우등인지. 성적표에 적는 학생 평균으로 정한다."""
    return student_average(student) >= HONOR_AVERAGE


def subject_average(students: list[Student], subject: str) -> int:
    """과목 평균. 그 과목을 본 학생이 없으면 0."""
    taken = []
    for student in students:
        check_scores(student)
        if subject in student.scores:
            taken.append(student.scores[subject])
    return divide_rounded(sum(taken), len(taken))


def class_averages(students: list[Student]) -> dict[str, int]:
    """반마다의 반 평균."""
    scores: dict[str, list[int]] = {}
    for student in students:
        check_scores(student)
        scores.setdefault(student.classroom, []).extend(student.scores.values())
    return {classroom: divide_rounded(sum(values), len(values)) for classroom, values in scores.items()}


def ranking(students: list[Student]) -> dict[str, int]:
    """학생 이름 -> 학생 평균의 순위."""
    averages = {student.name: student_average(student) for student in students}
    return {name: rank_of(average, list(averages.values())) for name, average in averages.items()}
