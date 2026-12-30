"""실행 값 알림에 쓸 기록을 남기는 편집 함수 (장치 observe). 이 장치를 켠 변형에서 tools.apply_edit가 부른다.

편집은 받은 함수가 그대로 하고 반환도 그대로다. 첫 편집 전에 원래 저장소의 .py를 읽어 두고, 편집이 끝날 때마다 그 파일의
지금 글을 observe.Observer에 적어 둔다. 루프가 값을 재는 동안은 장치 guard를 거치지 않고 tools.edit_once를 바로 부른다.
작업 공간을 읽는 것은 guard_tool.py의 읽기 함수다. 여기의 함수는 도구 함수라서 쓸 수 있다 (TOOLS_SPEC.md 2절).
설계: 작업지시서 "W6-6 세부" 3, 6.
"""
import sys
import time
import traceback
from collections.abc import Callable

import guard_tool
import observe

Edit = Callable[[str, str, str], dict]


def with_observe(edit: Edit, plain: Edit, seen: observe.Observer) -> Edit:
    """edit를 감싼 함수. 재는 동안은 plain(tools.edit_once)을 부른다."""
    ready = False

    def apply_edit(path: str, old: str, new: str) -> dict:
        nonlocal ready
        if not ready:               # 첫 편집 전: 아직 원래 저장소다
            ready = True
            ends = time.monotonic() + guard_tool.SECONDS

            def tick() -> None:
                if time.monotonic() > ends:
                    raise guard_tool.TooLong

            try:
                seen.start(guard_tool._all(tick))
            except guard_tool.TooLong:
                print(f"[실행 값] {guard_tool.SECONDS}초를 넘어 읽지 않음", file=sys.stderr)
            except Exception:       # 읽지 못해도 편집은 그대로 한다
                traceback.print_exc()
        result = (plain if seen.measuring else edit)(path, old, new)
        if seen.original is not None:
            found = guard_tool._read(path)
            if found and found[0] in seen.original:
                seen.now[found[0]] = found[1]
        return result

    return apply_edit
