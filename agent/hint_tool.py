"""not_found의 error 문구를 바꾸는 편집 함수 (장치 hint). 이 장치를 켠 변형에서 tools.apply_edit가 부른다.

편집은 받은 함수가 그대로 한다. 그 반환이 not_found일 때만 파일을 읽어 error의 글을 바꾸고, ok와 error_type과 키는 그대로 둔다.
여기의 함수는 도구 함수라서 executor.check_read를 쓴다 (TOOLS_SPEC.md 2절). 파일을 쓰지 않는다.
설계: 작업지시서 "W6-8 세부" 1, 6.
"""
import time
import traceback
from collections.abc import Callable

import executor
import hint

SECONDS = 2.0       # 비슷한 부분을 찾는 시간의 상한. 넘으면 찾지 못한 것으로 본다

Edit = Callable[[str, str, str], dict]


class TooLong(Exception):
    pass


def with_hint(edit: Edit) -> Edit:
    """edit를 감싼 함수. not_found가 아니면 반환은 edit의 것 그대로다."""

    def apply_edit(path: str, old: str, new: str) -> dict:
        result = edit(path, old, new)
        if result.get("error_type") != "not_found":
            return result
        ends = time.monotonic() + SECONDS

        def tick() -> None:
            if time.monotonic() > ends:
                raise TooLong

        try:
            target, _ = executor.check_read(path)
            text = hint.message(path, target.read_bytes().decode("utf-8"), old, tick)
        except TooLong:
            text = hint.not_found(path)
        except Exception:       # 글을 만들지 못하면 원래 문구를 그대로 둔다
            traceback.print_exc()
            return result
        return {**result, "error": text}

    return apply_edit
