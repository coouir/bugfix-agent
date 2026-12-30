"""multiple_matches 안내(장치 hint2)의 계산과 문구.

apply_edit가 multiple_matches로 실패했을 때, 일치한 곳의 수와 곳마다 줄 번호, 그곳만 가리키는 old 후보를 알려 주는 글을 만든다.
글만 다룬다. 파일을 읽지 않고 아무것도 고치지 않는다. 어느 곳을 고칠지와 new는 9B가 정한다.
설계: 작업지시서 "W6-9 세부" 1.
"""
from collections.abc import Callable

MAX_PLACES = 5          # 곳의 수의 상한. 넘으면 줄 번호만 알린다
MAX_LINES = 12          # 후보 하나, 앞뒤 줄 하나의 상한
MAX_CHARS = 800
SHOW_NUMBERS = 20       # 줄 번호만 알릴 때 적는 수

HEAD = "파일은 바뀌지 않았습니다. old와 일치하는 곳이 {path}에 {count}곳입니다."
EMPTY = "파일은 바뀌지 않았습니다. old가 비어 있어 {path}의 모든 자리와 일치합니다."
NEXT = "고칠 곳의 글을 old에 그대로 쓰세요."


def places(text: str, old: str) -> list[tuple[int, int]]:
    """old와 일치하는 곳마다 (첫 줄, 끝 줄). 0부터. str.count와 같이 겹치지 않게 앞에서부터 센다."""
    out, at = [], 0
    if not old:                 # 빈 old는 message가 따로 다룬다
        return out
    while (found := text.find(old, at)) >= 0:
        end = found + len(old)
        out.append((text.count("\n", 0, found), text.count("\n", 0, end - 1)))
        at = end
    return out


def risky(line: str) -> bool:
    """9B에게 역슬래시가 붙어 보이거나 옮기다 틀리기 쉬운 줄."""
    return '"' in line or "'" in line or "\\" in line


def candidate(text: str, lines: list[str], place: tuple[int, int], tick: Callable[[], None]) -> tuple[str, int, bool] | None:
    """(후보 글, 첫 줄, 따옴표·역슬래시가 든 줄을 더했는가). 일치한 줄에서 위아래로 넓혀 파일에서 한 곳과만 맞는 가장 짧은 글.
    더한 줄에 따옴표나 역슬래시가 없는 후보를 먼저 찾고, 상한 안에서 없으면 그런 줄을 더한 가장 짧은 후보를 쓴다."""
    a, b = place
    found: dict[bool, tuple[str, int, bool]] = {}
    for extra in range(MAX_LINES - (b - a + 1) + 1):
        for up in range(extra + 1):
            first, last = a - up, b + extra - up
            if first < 0 or last >= len(lines):
                continue
            tick()
            piece = "\n".join(lines[first:last + 1])
            if len(piece) > MAX_CHARS or text.count(piece) != 1:      # 도구의 한 곳 일치 규칙과 같은 셈
                continue
            quoted = any(map(risky, lines[first:a] + lines[b + 1:last + 1]))
            if quoted not in found or len(piece) < len(found[quoted][0]):
                found[quoted] = (piece, first, quoted)
        if False in found:
            return found[False]
    return found.get(True)


def _span(first: int, last: int) -> str:
    return f"{first + 1}번째 줄" + (f"부터 {last + 1}번째 줄까지" if last > first else "")


def numbers_only(path: str, spots: list[tuple[int, int]]) -> str:
    """줄 번호만 알리는 글(곳이 많거나 시간이 넘었을 때)."""
    numbers = list(dict.fromkeys(a + 1 for a, _ in spots))
    shown = ", ".join(map(str, numbers[:SHOW_NUMBERS])) + (" 등" if len(numbers) > SHOW_NUMBERS else "")
    return f"{HEAD.format(path=path, count=len(spots))} 일치한 줄: {shown}. {NEXT}"


def message(path: str, text: str, old: str, tick: Callable[[], None] = lambda: None) -> str:
    """multiple_matches의 error에 쓸 글. path는 9B가 쓴 그대로, text는 그 파일의 지금 글이다.
    tick은 시간이 넘었으면 예외를 낸다. 그 예외는 부르는 쪽이 받아 numbers_only로 바꾼다."""
    if not old:
        return f"{EMPTY.format(path=path)} {NEXT}"
    spots = places(text, old)
    if len(spots) > MAX_PLACES:
        return numbers_only(path, spots)
    lines = text.split("\n")
    parts = []
    for number, (a, b) in enumerate(spots, 1):
        got = candidate(text, lines, (a, b), tick)
        if got:
            piece, first, _ = got
            parts.append(f"[{number}] {_span(a, b)}. 이곳만 가리키는 old({_span(first, first + piece.count(chr(10)))}):\n{piece}")
            continue
        first, last = max(a - 1, 0), min(b + 1, len(lines) - 1)
        near = "\n".join(lines[first:last + 1])
        if last - first + 1 > MAX_LINES or len(near) > MAX_CHARS:
            parts.append(f"[{number}] {_span(a, b)}.")
        else:
            parts.append(f"[{number}] {_span(a, b)}. 앞뒤 줄({first + 1}번째 줄부터):\n{near}")
    return HEAD.format(path=path, count=len(spots)) + "\n\n" + "\n\n".join(parts) + f"\n\n{NEXT}"
