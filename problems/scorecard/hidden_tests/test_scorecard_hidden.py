from scorecard import Student, class_averages, student_average, subject_average


def test_student_average_half():
    assert student_average(Student("가람", "3반", {"math": 62, "science": 63, "history": 62, "korean": 63})) == 63
    assert student_average(Student("나래", "3반", {"math": 91, "science": 92})) == 92
    assert student_average(Student("다온", "3반")) == 0


def test_subject_average_half():
    students = [Student("가람", "3반", {"history": 76}), Student("나래", "4반", {"history": 77}), Student("다온", "4반", {"math": 12})]
    assert subject_average(students, "history") == 77


def test_class_averages_half():
    students = [Student("가람", "3반", {"math": 58, "korean": 59}), Student("나래", "4반", {"math": 66}), Student("다온", "4반", {"math": 67})]
    assert class_averages(students) == {"3반": 59, "4반": 67}


def test_averages_not_at_half():
    students = [Student("가람", "3반", {"math": 40}), Student("나래", "3반", {"math": 40}), Student("다온", "3반", {"math": 41}),
                Student("라온", "4반", {"science": 55, "history": 55, "korean": 54})]
    assert subject_average(students, "math") == 40
    assert class_averages(students) == {"3반": 40, "4반": 55}
