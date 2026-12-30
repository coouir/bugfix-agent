"""도구 함수 4개와 LLM에게 줄 도구 스키마.

규격: TOOLS_SPEC.md
확인: docker compose exec --user agent sandbox python3 /opt/executor/check_tools.py
"""
from collections.abc import Callable

import executor

READ_LIMIT = 12_000     # read_file의 content 상한 (글자 수)


def _fail(error_type: str, error: str) -> dict:
    return {"ok": False, "error_type": error_type, "error": error}


def _read_text(path: str, target) -> tuple[str | None, dict | None]:
    """파일을 UTF-8로, 줄바꿈을 바꾸지 않고 읽는다. 읽지 못하면 (None, 실패 반환)을 돌려준다."""
    if target.is_dir():
        return None, _fail("file_not_found", f"파일이 아니라 폴더입니다: {path}")
    if not target.is_file():
        return None, _fail("file_not_found", f"파일이 없습니다: {path}")
    try:
        return target.read_bytes().decode("utf-8"), None
    except UnicodeDecodeError:
        return None, _fail("file_not_found", f"UTF-8 텍스트로 읽을 수 없는 파일입니다: {path}")


def _truncate(text: str, total_lines: int) -> str:
    """상한을 넘는 내용을 앞에서부터 줄 단위로 남기고, 맨 끝에 알림 한 줄을 붙인다."""
    lines = text.splitlines(keepends=True)
    kept = size = 0
    while kept < len(lines):
        # 남긴 줄과 알림을 합쳐 상한 이하여야 한다. 알림의 길이는 남긴 줄 수에 따라 달라진다
        notice = f"[잘림] 전체 {total_lines}줄 중 앞 {kept + 1}줄만 담았습니다."
        if size + len(lines[kept]) + len(notice) > READ_LIMIT:
            break
        size += len(lines[kept])
        kept += 1
    if kept:
        return "".join(lines[:kept]) + f"[잘림] 전체 {total_lines}줄 중 앞 {kept}줄만 담았습니다."
    # 온전한 줄을 하나도 담지 못하면 첫 줄을 글자 수로 자른다
    notice = f"\n[잘림] 전체 {total_lines}줄 중 첫 줄의 앞부분만 담았습니다."
    return lines[0][:READ_LIMIT - len(notice)] + notice


def list_files(path: str = ".") -> dict:
    target, _ = executor.check_read(path)
    if target is None:
        return _fail("path_denied", f"작업 공간 밖의 경로입니다: {path}")
    if target.is_file():
        return _fail("file_not_found", f"폴더가 아니라 파일입니다: {path}")
    if not target.is_dir():
        return _fail("file_not_found", f"폴더가 없습니다: {path}")
    workspace = executor.WORKSPACE.resolve()
    files = sorted(item.relative_to(workspace).as_posix() for item in target.rglob("*") if item.is_file())
    return {"ok": True, "files": files}


def read_file(path: str) -> dict:
    target, _ = executor.check_read(path)
    if target is None:
        return _fail("path_denied", f"작업 공간 밖의 경로입니다: {path}")
    text, failure = _read_text(path, target)
    if failure:
        return failure
    total_lines = len(text.splitlines())
    content = text if len(text) <= READ_LIMIT else _truncate(text, total_lines)
    return {"ok": True, "content": content, "total_lines": total_lines}


def edit_once(path: str, old: str, new: str) -> dict:
    """apply_edit가 하는 편집. 반환도 apply_edit의 반환이다."""
    # 판정 순서: 작업 공간 밖 → tests/ 아래 → 파일 없음 → 일치 수 → 저장
    target, _ = executor.check_read(path)
    if target is None:
        return _fail("path_denied", f"작업 공간 밖의 경로입니다: {path}")
    if target.relative_to(executor.WORKSPACE.resolve()).parts[:1] == ("tests",):
        return _fail("path_denied", f"tests/ 아래 파일은 수정할 수 없습니다: {path}")
    text, failure = _read_text(path, target)
    if failure:
        return failure
    count = text.count(old)
    if count == 0:
        return _fail("not_found", f"old와 일치하는 곳이 없습니다: {path}")
    if count > 1:
        return _fail("multiple_matches", f"old와 일치하는 곳이 두 곳 이상입니다: {path}")
    reply = executor.write_file(path, text.replace(old, new, 1))
    if reply["status"] != "success":
        return _fail("path_denied", f"파일을 저장하지 못했습니다: {path}")
    if old == new:
        return {"ok": True, "message": f"old와 new가 같아 파일 내용은 바뀌지 않았습니다: {path}"}
    return {"ok": True, "message": f"한 곳을 바꿔 저장했습니다: {path}"}


_edit = edit_once       # apply_edit가 부르는 함수. my_agent.main이 실행마다 use로 건다


def use(edit: Callable[[str, str, str], dict]) -> None:
    """apply_edit가 부를 함수를 건다. edit는 edit_once이거나 그것을 감싼 함수다(apply_edit를 감싸면 끝없이 자기를 부른다)."""
    global _edit
    _edit = edit


def apply_edit(path: str, old: str, new: str) -> dict:
    return _edit(path, old, new)


def run_tests() -> dict:
    reply = executor.run_tests()
    if reply.get("status") != "success":
        return _fail("timeout", "테스트를 실행하지 못했습니다.")
    if reply["timed_out"]:
        return _fail("timeout", "테스트가 제한 시간 30초 안에 끝나지 않았습니다.")
    return {"ok": True, "passed": reply["passed"], "failed": reply["failed"], "output": reply["output"]}


# OpenAI chat completions의 tools 인자에 그대로 넣을 리스트 (도구 4개)
TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "list_files",
        "description": "폴더 아래에 있는 모든 파일의 경로 목록을 돌려줍니다.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string",
                     "description": "작업 공간 기준 폴더 경로이며, 주지 않으면 \".\"(작업 공간 전체)입니다."},
        }, "required": []}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "파일 하나의 내용과 전체 줄 수를 돌려줍니다.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "작업 공간 기준 파일 경로입니다."},
        }, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "apply_edit",
        "description": "파일에서 old와 일치하는 곳이 정확히 한 곳일 때 그 부분을 new로 바꿔 저장합니다.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "작업 공간 기준 파일 경로입니다."},
            "old": {"type": "string", "description": "바꿀 대상인 기존 문자열입니다."},
            "new": {"type": "string", "description": "old 자리에 넣을 문자열입니다."},
        }, "required": ["path", "old", "new"]}}},
    {"type": "function", "function": {
        "name": "run_tests",
        "description": "tests/ 아래의 테스트를 실행하고 통과 수, 실패 수, "
                       "pytest 출력(4,000자를 넘으면 마지막 4,000자)을 돌려줍니다.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
]
