"""편집 보정(장치 repair)의 계산과 문구.

9B가 쓴 apply_edit의 old가 파일과 공백이나 역슬래시만 다를 때, 파일의 실제 글로 맞춘 old와 new를 만든다.
글만 다룬다. LLM도 도구도 부르지 않고 작업 공간을 읽지 않는다. 넣는 것은 루프가 한다.
설계: 작업지시서 "W6-7 세부".
"""
import posixpath
import re
from typing import NamedTuple

import notify

LEAST = 10              # old에서 공백과 역슬래시를 뺀 글자 수의 하한
QUOTES = "따옴표"        # 바꾼 줄의 따옴표 앞 역슬래시를 빼야 문법이 맞는 것

HEAD = "[편집 보정]"
DONE = (HEAD + " 방금 실패한 apply_edit는 old가 파일과 띄어쓰기나 역슬래시만 달랐습니다. "
        "루프가 old를 파일의 글자로 맞춰 같은 편집을 넣었고 성공했습니다.")
NOW = " {path}에는 지금 그 편집이 반영되어 있습니다."
TAIL = " 같은 편집을 다시 하지 마세요. 바꾸지 않은 줄은 파일의 원래 글자 그대로 두었습니다."
UNQUOTED = " 바꾼 줄에서 따옴표 앞의 역슬래시는 뺐습니다."


class Fix(NamedTuple):
    why: str            # ""(넣는다), QUOTES(넣는다), 그 밖은 넣지 않는 까닭
    path: str = ""      # 작업 공간 기준 경로
    old: str = ""       # 파일의 실제 글
    new: str = ""       # 만든 글
    after: str = ""     # 넣은 뒤의 파일

    @property
    def fits(self) -> bool:
        return self.why in ("", QUOTES)


def squeeze(text: str) -> str:
    return re.sub(r"[\s\\]", "", text)


def _indent(line: str) -> str:
    return re.match(r"[^\S\n]*", line).group()


def _parses(path: str, text: str) -> bool:
    return not path.endswith(".py") or notify.parse(text) is not None


def _places(lines: list[str], wanted: list[str]) -> list[list[int]]:
    """wanted의 줄들과 이어서 같은 줄 번호들. 빈 줄은 빼고, 공백과 역슬래시를 뺀 글로 견준다."""
    kept = [(i, squeeze(line)) for i, line in enumerate(lines) if squeeze(line)]
    size = len(wanted)
    return [[i for i, _ in kept[at:at + size]] for at in range(len(kept) - size + 1)
            if wanted and [line for _, line in kept[at:at + size]] == wanted]


def _same_line(line: str, pairs: list[tuple[str, str]]) -> str:
    """new의 한 줄. 들여쓰기를 빼고 old의 어느 줄과 글자까지 같으면(9B가 바꾸지 않은 줄) 글자는 파일의 것으로 하고,
    들여쓰기는 9B가 new에 쓴 대로 둔다."""
    real = {ours[len(_indent(ours)):] for wrote, ours in pairs if wrote.strip() == line.strip()}
    return _indent(line) + real.pop() if line.strip() and len(real) == 1 else line


def fix(path: str, text: str, old: str, new: str) -> Fix:
    """path의 지금 글 text에 9B의 old와 new를 맞춘 것. 넣지 않을 것이면 why에 까닭이 있다."""
    if "\r\n" in text and "\n" not in text.replace("\r\n", ""):         # 줄바꿈이 모두 CRLF: LF로 맞추고 끝에 되돌린다
        found = fix(path, *(part.replace("\r\n", "\n") for part in (text, old, new)))
        return found._replace(**{name: getattr(found, name).replace("\n", "\r\n") for name in ("old", "new", "after")})
    if len(squeeze(old)) < LEAST:
        return Fix("너무 짧음")
    lines, wrote = text.split("\n"), [line for line in old.split("\n") if squeeze(line)]
    places = _places(lines, [squeeze(line) for line in wrote])
    if len(places) != 1:
        return Fix("여러 곳" if places else "없음")
    real = [lines[i] for i in places[0]]
    bare = _indent(wrote[0]) == "" != _indent(real[0])                  # 첫 줄을 들여쓰기 없이 적었는가
    if any(_indent(a) != _indent(b) for a, b in list(zip(wrote, real))[bare:]):
        return Fix("들여쓰기가 다름")
    actual = "\n".join(lines[places[0][0]:places[0][-1] + 1])
    actual = actual[len(_indent(real[0])):] if bare else actual
    if text.count(actual) != 1:
        return Fix("여러 곳")
    if squeeze(old) != squeeze(new) and squeeze(old) in squeeze(new) and squeeze(new) in squeeze(text):
        return Fix("이미 들어감")                                       # 다시 넣으면 더한 줄이 두 번 들어간다
    made = "\n".join(_same_line(line, list(zip(wrote, real))) for line in new.strip("\n").split("\n"))
    if made == actual:
        return Fix("바뀌는 것이 없음")
    after = text.replace(actual, made, 1)
    if not _parses(path, text) or _parses(path, after):
        return Fix("", path, actual, made, after)
    if '\\"' in old or "\\'" in old:                                    # old에도 같은 표기가 있을 때만
        files = {line.strip() for line in real}
        plain = "\n".join(line if line.strip() in files else re.sub(r"\\([\"'])", r"\1", line) for line in made.split("\n"))
        after = text.replace(actual, plain, 1)
        if plain != actual and _parses(path, after):
            return Fix(QUOTES, path, actual, plain, after)
    return Fix("문법")


def workspace_path(path: str) -> str:
    """9B가 쓴 path를 작업 공간 기준 경로로 바꾼다. 작업 공간 밖이면 목록에 없는 이름이 된다."""
    return posixpath.normpath(path.strip().removeprefix("/workspace/"))


def message(done: Fix, kept: bool) -> str:
    """9B에게 보낼 글. kept: 넣은 편집이 그대로 있는가(잠금이 되돌리지 않았는가)."""
    return fact(done, kept) + (TAIL if kept else "") + (UNQUOTED if done.why == QUOTES else "")


def fact(done: Fix, kept: bool) -> str:
    """보고 요청 앞에 붙일 글. 도구를 더 부를 수 없으므로 사실만 적는다."""
    return DONE + (NOW.format(path=done.path) if kept else "")


def facts(fixes: list[Fix] | None) -> str:
    """종료 보고에 적을 사실."""
    return f"루프가 글자를 맞춰 넣은 편집 {len(fixes)}번." if fixes else ""
