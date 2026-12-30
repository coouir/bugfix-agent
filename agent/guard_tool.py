"""되돌리기에 쓸 기록을 남기는 편집 함수 (장치 guard). 이 장치를 켠 변형에서 tools.apply_edit가 부른다.

편집은 tools.edit_once가 그대로 하고 반환도 그대로다. 첫 편집 전에 원래 저장소의 .py를 읽어 두고, 편집이 성공하면
달라진 함수를 guard.Guard에 다시 계산해 둔다. 되돌리는 것은 루프가 정한다.
여기의 함수는 도구 함수라서 executor.WORKSPACE와 executor.check_read를 쓴다 (TOOLS_SPEC.md 2절).
설계: 작업지시서 "W6-5 세부" 3.
"""
import sys
import time
import traceback
from collections.abc import Callable

import executor
import guard

SECONDS = 2.0       # 편집 한 번에서 읽고 계산하는 시간의 상한. 넘으면 그 편집에서는 움직이지 않는다


class TooLong(Exception):
    pass


def _read(path: str) -> tuple[str, str] | None:
    """(작업 공간 기준 경로, 글). .py가 아니거나 읽을 수 없으면 None."""
    target, _ = executor.check_read(path)
    if target is None or target.suffix != ".py" or not target.is_file():
        return None
    try:
        return target.relative_to(executor.WORKSPACE.resolve()).as_posix(), target.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _all(tick: Callable[[], None]) -> dict[str, str]:
    """작업 공간의 .py 전부. 읽지 못한 테스트 파일은 파싱되지 않는 글로 둔다(장치가 움직이지 않게)."""
    files = {}
    for item in sorted(executor.WORKSPACE.rglob("*.py")):
        tick()
        name = item.relative_to(executor.WORKSPACE).as_posix()
        if any(part.startswith(".") for part in name.split("/")):
            continue
        found = _read(name)
        if found:
            files[found[0]] = found[1]
        elif guard.is_test(name):
            files[name] = "("
    return files


def with_guard(edit: Callable[[str, str, str], dict], watch: guard.Guard) -> Callable[[str, str, str], dict]:
    """edit(tools.edit_once)를 감싼 함수. 반환은 edit의 것 그대로이고 기록은 watch에 남는다."""
    ready = False

    def timed(work: Callable[[Callable[[], None]], None], path: str) -> None:
        ends = time.monotonic() + SECONDS

        def tick() -> None:
            if time.monotonic() > ends:
                raise TooLong

        try:
            work(tick)
        except TooLong:
            print(f"[되돌림] {SECONDS}초를 넘어 계산하지 않음: {path}", file=sys.stderr)
        except Exception:           # 분석이 실패해도 편집은 그대로 한다
            traceback.print_exc()

    def apply_edit(path: str, old: str, new: str) -> dict:
        nonlocal ready
        if not ready:               # 첫 편집 전: 아직 원래 저장소다
            ready = True
            timed(lambda tick: watch.start(_all(tick), tick), path)
        result = edit(path, old, new)
        if watch.original is not None and result["ok"] and old != new:
            def look(tick: Callable[[], None]) -> None:
                found = _read(path)
                if found and found[0] in watch.original:
                    watch.update(*found, tick)
            timed(look, path)
        return result

    return apply_edit
