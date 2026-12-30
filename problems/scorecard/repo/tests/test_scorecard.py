from scorecard import Student, is_honor, student_average, subject_average


def test_half_is_rounded_up():
    assert student_average(Student("하나", "1반", {"korean": 84, "math": 85})) == 85


def test_honor_uses_rounded_average():
    assert is_honor(Student("두리", "1반", {"korean": 80, "math": 89})) is True


def test_average_below_half_is_rounded_down():
    assert student_average(Student("세찬", "2반", {"korean": 70, "math": 71, "science": 72, "history": 72})) == 71


def test_subject_average_skips_absent_students():
    students = [Student("하나", "1반", {"math": 60}), Student("두리", "1반", {"korean": 90}), Student("세찬", "2반", {"math": 71}),
                Student("네모", "2반", {"math": 72})]
    assert subject_average(students, "math") == 68
