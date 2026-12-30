"""편집 실패의 error 문구를 바꾸는 편집 함수 (장치 hint2). 이 장치를 켠 변형에서 tools.apply_edit가 부른다.

not_found는 W6-8의 안내(hint_tool.with_hint)를 그대로 쓰고, multiple_matches는 여기서 글을 바꾼다.
편집은 받은 함수가 그대로 한다. 실패했을 때만 파일을 읽어 error의 글을 바꾸고, ok와 error_type과 키는 그대로 둔다.
여기의 함수는 도구 함수라서 executor.check_read를 쓴다 (TOOLS_SPEC.md 2절). 파일을 쓰지 않는다.
설계: 작업지시서 "W6-9 세부" 1, 6.
"""
import time
import traceback
from collections.abc import Callable

import executor
import hint2
import hint_tool

SECONDS = 2.0       # 후보를 찾는 시간의 상한(W6-8과 같다). 넘으면 줄 번호만 알린다

Edit = Callable[[str, str, str], dict]


class TooLong(Exception):
    pass


def with_hint2(edit: Edit) -> Edit:
    """edit를 감싼 함수. not_found는 W6-8의 글, multiple_matches는 이 장치의 글이다. 그 밖은 edit의 반환 그대로다."""
    inner = hint_tool.with_hint(edit)

    def apply_edit(path: str, old: str, new: str) -> dict:
        result = inner(path, old, new)
        if result.get("error_type") != "multiple_matches":
            return result
        ends = time.monotonic() + SECONDS

        def tick() -> None:
            if time.monotonic() > ends:
                raise TooLong

        try:
            target, _ = executor.check_read(path)
            text = target.read_bytes().decode("utf-8")
            try:
                words = hint2.message(path, text, old, tick)
            except TooLong:
                words = hint2.numbers_only(path, hint2.places(text, old))
        except Exception:       # 글을 만들지 못하면 원래 문구를 그대로 둔다
            traceback.print_exc()
            return result
        return {**result, "error": words}

    return apply_edit
