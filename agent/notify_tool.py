"""호출처 알림을 붙인 편집 함수 (장치 notify). 이 장치를 켠 변형에서 tools.apply_edit가 부른다.

편집은 tools.edit_once가 그대로 한다. 성공해서 파일이 바뀌었고 알릴 것이 있을 때만 반환에 키 하나(notice)를 더한다.
여기의 함수는 도구 함수라서 executor.WORKSPACE와 executor.check_read를 쓴다 (TOOLS_SPEC.md 2절).
설계: 작업지시서 "W6-4 세부".
"""
import sys
import time
import traceback
from collections.abc import Callable

import executor
import notify

KEY = "notice"
SECONDS = 2.0       # 편집 한 번에서 호출처를 찾는 시간의 상한. 넘으면 알리지 않는다


class TooLong(Exception):
    pass


def _read(path: str) -> tuple[str, str] | None:
    """(작업 공간 기준 경로, 글). 호출처를 찾을 파일이 아니거나 읽을 수 없으면 None."""
    target, _ = executor.check_read(path)
    if target is None or not target.is_file():
        return None
    name = target.relative_to(executor.WORKSPACE.resolve()).as_posix()
    if not notify.is_source(name):
        return None
    try:
        return name, target.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _sources(tick: Callable[[], None]) -> dict[str, str]:
    """tests/ 밖의 .py를 모두 읽는다."""
    files = {}
    for item in sorted(executor.WORKSPACE.rglob("*.py")):
        tick()
        found = _read(item.relative_to(executor.WORKSPACE).as_posix())
        if found:
            files[found[0]] = found[1]
    return files


def with_call_sites(edit: Callable[[str, str, str], dict], least: int = notify.LEAST) -> Callable[[str, str, str], dict]:
    """edit(tools.edit_once)에 호출처 알림을 붙인 함수. 이미 알린 곳의 기록은 여기서 만든 함수 하나에만 있다."""
    sites = notify.CallSites(least)

    def look(path: str, before: str, after: str) -> list[str]:
        ends, files = time.monotonic() + SECONDS, {}

        def tick() -> None:
            if time.monotonic() > ends:
                raise TooLong

        def sources() -> dict[str, str]:
            files.update(_sources(tick))
            return files

        items, _ = sites.look(path, before, after, sources, tick)
        if not items:
            return []
        sites.sent(items)
        return notify.lines(items, files)

    def apply_edit(path: str, old: str, new: str) -> dict:
        try:
            before = _read(path)
        except Exception:           # 알림의 준비가 실패해도 편집은 그대로 한다
            before = None
        result = edit(path, old, new)
        if before is None or not result["ok"] or old == new:
            return result
        try:
            found = look(*before, before[1].replace(old, new, 1))
        except TooLong:
            print(f"[호출처 알림] {SECONDS}초를 넘어 알리지 않음: {path}", file=sys.stderr)
            found = []
        except Exception:
            traceback.print_exc()
            found = []
        return {**result, KEY: found} if found else result

    return apply_edit
