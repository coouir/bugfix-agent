"""not_found 안내(장치 hint)의 계산과 문구.

apply_edit가 not_found로 실패했을 때, 파일에서 old와 가장 비슷한 부분과 처음 다른 줄을 알려 주는 글을 만든다.
글만 다룬다. 파일을 읽지 않고 아무것도 고치지 않는다. 다시 쓰는 것은 9B가 한다.
설계: 작업지시서 "W6-8 세부" 1.
"""
import re
from collections.abc import Callable
from difflib import SequenceMatcher
from typing import NamedTuple

LEAST = 10              # 공백과 역슬래시를 뺀 old가 이보다 짧으면 찾지 않는다
CLOSE = 0.6             # 비슷한 정도가 이보다 작으면 찾지 못한 것으로 본다
TOP = 20                # 어림으로 고른 뒤 자세히 견주는 자리의 수
MAX_LINES = 40          # 보여 주는 글의 상한
MAX_CHARS = 2_000
QUOTE = 120             # 처음 다른 줄을 옮길 때의 상한

HEAD = "파일은 바뀌지 않았습니다. old와 글자까지 같은 곳이 {path}에 없습니다."
READ = " 파일을 다시 읽고 old를 파일에서 그대로 옮기세요."
COPY = "위의 글을 띄어쓰기와 따옴표까지 그대로 old에 쓰세요."
NEWLINE = "old의 {n}번째 줄에 줄바꿈이 역슬래시와 n이라는 글자로 적혀 있습니다. 파일에서는 실제 줄바꿈입니다."
NO_BACKSLASH = " 파일의 이 부분에는 역슬래시가 없습니다."
SHOWN_BACKSLASH = " 이 글의 따옴표 앞에 보이는 역슬래시는 전달하면서 붙은 표시입니다."      # 루프의 json.dumps가 붙인다


class Place(NamedTuple):
    first: int          # 파일의 첫 줄과 끝 줄 (0부터)
    last: int
    ratio: float        # 비슷한 정도
    newline: bool       # old가 줄바꿈을 역슬래시와 n으로 적었는가


def squeeze(text: str) -> str:
    return re.sub(r"[\s\\]", "", text)


def _best(lines: list[tuple[int, str]], wanted: list[str], tick: Callable[[], None]) -> tuple[float, int, int] | None:
    """(비슷한 정도, 첫 줄, 끝 줄). 빈 줄을 뺀 파일의 줄들에서 wanted와 같은 수의 이어진 줄을 모두 견준다."""
    size = min(len(wanted), len(lines))
    if not size:
        return None
    match = SequenceMatcher(None, autojunk=False)
    match.set_seq2("\n".join(wanted))
    rough = []
    for at in range(len(lines) - size + 1):
        tick()
        match.set_seq1("\n".join(line for _, line in lines[at:at + size]))
        rough.append((match.quick_ratio(), -at))
    best = (0.0, 0)
    for upper, at in sorted(rough, reverse=True)[:TOP]:
        if upper < best[0]:
            break
        tick()
        match.set_seq1("\n".join(line for _, line in lines[-at:-at + size]))
        best = max(best, (match.ratio(), at))
    start, end = -best[1], -best[1] + size - 1

    def edge(line: str, inside: range, outside: range, now: int) -> int:
        return next((i for i in (*inside, *outside) if lines[i][1] == line), now)

    # old가 없는 줄을 더 적었으면 다음 코드까지 들어오고, 가운데 줄을 빼고 적었으면 끝 줄이 밖으로 밀린다.
    # old의 첫 줄과 끝 줄이 자리의 안이나 가까운 곳에 있으면 거기에 맞춘다
    first = edge(wanted[0], range(start, end + 1), range(start - 1, max(start - 1 - size, -1), -1), start)
    last = edge(wanted[-1], range(end, start - 1, -1), range(end + 1, min(end + 1 + size, len(lines))), end)
    if first <= last:
        start, end = first, last
    return best[0], lines[start][0], lines[end][0]


def closest(text: str, old: str, tick: Callable[[], None] = lambda: None) -> Place | None:
    """파일에서 old와 가장 비슷한 자리. 찾지 못하면 None. tick은 시간이 넘었으면 예외를 낸다."""
    if len(squeeze(old)) < LEAST:
        return None
    lines = [(i, line) for i, line in enumerate(map(squeeze, text.split("\n"))) if line]
    found = []
    for newline in (False, True) if "\\n" in old else (False,):
        wanted = [line for line in map(squeeze, (old.replace("\\n", "\n") if newline else old).split("\n")) if line]
        best = _best(lines, wanted, tick)
        if best:
            found.append(Place(best[1], best[2], best[0], newline))
    place = max(found, key=lambda one: (one.ratio, not one.newline), default=None)
    return place if place and place.ratio >= CLOSE else None


def shown(lines: list[str], place: Place) -> list[str]:
    """보여 줄 줄들. 파일의 글 그대로이고 온전한 줄만 담는다."""
    out, size = [], 0
    for line in lines[place.first:place.last + 1]:
        if len(out) == MAX_LINES or size + len(line) > MAX_CHARS:
            break
        out.append(line)
        size += len(line) + 1
    return out


def _cut(line: str, at: int = 0) -> str:
    """긴 줄은 다른 글자(at) 둘레만 옮긴다."""
    start = 0 if len(line) <= QUOTE else max(0, min(at - QUOTE // 3, len(line) - QUOTE))
    return ("…" if start else "") + line[start:start + QUOTE] + ("…" if start + QUOTE < len(line) else "")


def _first_difference(lines: list[str], old: str, place: Place) -> tuple[str, str]:
    """(처음 다른 줄을 짚는 글, old의 그 줄)."""
    wrote = old.split("\n")
    skip = next(i for i, line in enumerate(wrote) if squeeze(line))     # old 앞의 빈 줄
    for number, line in enumerate(wrote[skip:], skip + 1):
        at = place.first + number - 1 - skip
        real = lines[at] if at < len(lines) else None
        one, two = line.strip(), (real or "").strip()
        if place.newline and "\\n" in line and "\\n" not in two:
            return NEWLINE.format(n=number), line
        if real is None or at > place.last:
            return f"old의 {number}번째 줄 '{_cut(one)}'은 파일의 이 자리에 없습니다." if one else "", line
        if line == real or (number == skip + 1 and real.endswith(line)) or (number == len(wrote) and one and real.startswith(line)):
            continue                                                    # 첫 줄의 앞과 끝 줄의 뒤는 덜 적어도 맞는다
        if not one and not two:
            return f"old의 {number}번째 줄(빈 줄)은 공백의 수가 파일과 다릅니다.", line
        if not one or not two:
            mine, theirs = (f"'{_cut(part)}'" if part else "빈 줄" for part in (one, two))
            return f"old의 {number}번째 줄 {mine}의 자리가 파일에서는 {theirs}입니다.", line
        if one == two:
            mine, theirs = (len(part) - len(part.lstrip()) for part in (line, real))
            if mine == theirs:
                return f"old의 {number}번째 줄 '{_cut(one)}'은 줄 앞뒤의 공백이 파일과 다릅니다.", line
            return f"old의 {number}번째 줄 '{_cut(one)}'은 들여쓰기가 {mine}칸인데 파일에서는 {theirs}칸입니다.", line
        at = next((i for i, (a, b) in enumerate(zip(one, two)) if a != b), min(len(one), len(two)))
        return f"old의 {number}번째 줄 '{_cut(one, at)}'이 파일에서는 '{_cut(two, at)}'입니다.", line
    return "", ""


def difference(lines: list[str], old: str, place: Place) -> str:
    """처음 다른 줄 하나. 그 줄에 파일에 없는 역슬래시가 있으면 그것도 적는다."""
    text, line = _first_difference(lines, old, place)
    part = "\n".join(lines[place.first:place.last + 1])
    if text and "\\" in line and "\\" not in part:
        text += NO_BACKSLASH + (SHOWN_BACKSLASH if '"' in part else "")
    return text


def not_found(path: str) -> str:
    """비슷한 부분을 찾지 못했을 때의 글."""
    return HEAD.format(path=path) + READ


def message(path: str, text: str, old: str, tick: Callable[[], None] = lambda: None) -> str:
    """not_found의 error에 쓸 글. path는 9B가 쓴 그대로, text는 그 파일의 지금 글이다."""
    place = closest(text, old, tick)
    if place is None:
        return not_found(path)
    lines = text.split("\n")
    part = shown(lines, place)
    if not part:                                                        # 첫 줄부터 상한보다 길다
        return not_found(path)
    end = place.first + len(part)
    where = f"{place.first + 1}번째 줄" + (f"부터 {place.last + 1}번째 줄까지" if place.last > place.first else "")
    where += f"이고, 길어서 {end}번째 줄까지만 보입니다" if end <= place.last else "입니다"
    last = " ".join(filter(None, [difference(lines, old, place), COPY]))
    return f"{HEAD.format(path=path)} 가장 비슷한 부분은 {where}:\n" + "\n".join(part) + f"\n\n{last}"
