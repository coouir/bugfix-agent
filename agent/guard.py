"""미검증 공용 함수 변경 되돌리기(장치 guard)의 분석과 문구.

여러 곳에서 부르는데 테스트가 직접 부르지 않는 함수(대상 함수)가 원래 저장소와 달라졌는지, 어떻게 되돌리는지를 정한다.
파일의 글은 guard_tool.py가 읽어 넘기고, 되돌리는 것은 루프가 executor.call로 한다. 여기서는 LLM도 도구도 파일도 건드리지 않는다.
설계: 작업지시서 "W6-5 세부".
"""
import ast
import re
from collections.abc import Callable
from typing import NamedTuple

import notify

LEAST_STEPS = 3          # 되돌린 뒤 다시 풀 수 있는 남은 step: 편집, run_tests, 보고 요청
FUNCTION_LIMIT = 3       # 글 하나에 적는 되돌린 함수의 수
PLACE_LIMIT = 10         # 함수마다 적는 호출처의 수
SOURCE_LIMIT = 2_000     # 글에 넣는 원래 소스의 상한 (글자 수)
TEST_LIMIT = 10          # 글에 적는 실패한 테스트의 수
STRICT, LOOSE = "엄격", "완화"

HEADS = {STRICT: '[되돌림] "해결" 보고를 받아들이지 않았습니다.', LOOSE: '[되돌림] "해결" 보고를 받아들이기 전에 한 번 확인합니다.'}
LOCK = "[되돌림: 잠금]"

Place = tuple[str, str]  # (파일, 함수 이름. 메서드는 "클래스.이름")


class Change(NamedTuple):
    """원래 저장소와 달라진 함수 하나."""
    kind: str            # docstring까지 바꿨으면 STRICT, 코드만 바꿨으면 LOOSE
    old: str             # 되돌리는 apply_edit의 old와 new
    new: str
    whole: bool          # 함수만 되돌릴 수 없어 파일 전체를 되돌리는가


class Reverted(NamedTuple):
    """관문에서 되돌린 함수 하나."""
    place: Place
    kind: str
    whole: bool
    callers: tuple[Place, ...]       # STRICT: 함께 되돌린 호출처. LOOSE: 바뀐 채 둔 호출처
    failed: str                      # 되돌리지 못한 까닭. 되돌렸으면 ""


# ---------------------------------------------------------------- 코드 읽기


def is_test(path: str) -> bool:
    return path.endswith(".py") and path.startswith("tests/")


def _doc(node: ast.AST) -> str:
    return re.sub(r"\s", "", ast.get_docstring(node, clean=False) or "")


def _same(one: ast.AST, two: ast.AST) -> bool:
    return notify.shape(one) == notify.shape(two) and _doc(one) == _doc(two)


def _copies(tree: ast.AST, name: str) -> int:
    """이 이름("클래스.이름")의 정의가 파일에 몇 번 나오는가."""
    count = 0

    def visit(node, prefix):
        nonlocal count
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                count += prefix + child.name == name
            else:
                visit(child, prefix + child.name + "." if isinstance(child, ast.ClassDef) else prefix)

    visit(tree, "")
    return count


def _cut(text: str, node: ast.AST) -> tuple[list[str], int, int]:
    """(파일의 줄들, 함수의 첫 줄, 끝 줄의 다음). 데코레이터부터 센다. 줄은 ast와 같이 줄바꿈 문자로만 나눈다."""
    lines = re.findall(r"[^\n]*\n|[^\n]+", text)
    return lines, min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1, node.end_lineno


def source_of(text: str, node: ast.AST) -> str:
    lines, start, end = _cut(text, node)
    return "".join(lines[start:end])


def _change(original: str, now: str, trees: tuple, found: tuple, name: str, tick: Callable[[], None]) -> Change | None:
    """함수 name의 변화와 되돌리는 편집. 달라지지 않았으면 None. trees와 found는 (원래, 지금)의 파싱 결과와 함수들이다."""
    first, last = found
    if name in last and _same(first[name], last[name]):
        return None
    promised = bool(_doc(first[name]))
    kind = STRICT if name not in last or (promised and _doc(first[name]) != _doc(last[name])) else LOOSE
    whole = Change(kind, now, original, True)
    if name not in last or _copies(trees[0], name) != _copies(trees[1], name):
        return whole
    lines, start, end = _cut(now, last[name])
    piece = source_of(original, first[name])
    if piece.endswith("\n") and end == len(lines) and not now.endswith("\n"):
        piece = piece[:-1]                                  # 파일의 끝 모양은 지금 것을 둔다
    elif not piece.endswith("\n") and end < len(lines):
        piece += "\n"
    wanted = "".join(lines[:start]) + piece + "".join(lines[end:])
    tree = notify.parse(wanted)
    after = {} if tree is None else notify.functions(tree)
    if (after.keys() != last.keys() or not _same(after[name], first[name])
            or any(not _same(after[other], last[other]) for other in last if other != name)):
        return whole
    low, high = start, end
    while True:                                             # old가 한 곳과만 일치할 때까지 앞뒤 줄을 넓힌다
        tick()
        old = "".join(lines[low:high])
        new = "".join(lines[low:start]) + piece + "".join(lines[end:high])
        if now.count(old) == 1 and now.replace(old, new, 1) == wanted:
            return Change(kind, old, new, False)
        if low == 0 and high == len(lines):
            return whole
        low, high = max(0, low - 1), min(len(lines), high + 1)


# ---------------------------------------------------------------- 실행 하나의 기록


class Guard:
    """실행 하나의 기록. 도구 함수(guard_tool.py)가 start와 update로 채우고, 루프는 남은 결과만 읽는다."""

    def __init__(self):
        self.original: dict[str, str] | None = None         # 원래 저장소의 본 코드. None이면 장치가 움직이지 않는다
        self.now: dict[str, str] = {}                       # 그 가운데 지금의 글
        self.changed: dict[Place, Change] = {}              # 원래와 달라진 함수
        self.targets: dict[Place, dict | None] = {}         # 본 적이 있는 함수 → 호출처. 대상 함수가 아니면 None
        self.tested: dict[str, list[Place]] = {}            # 테스트 이름 → 직접 부르는 본 코드의 함수
        self.locked: list[Place] = []                       # 엄격으로 되돌린 함수
        self.asked: list[Place] = []                        # 완화로 한 번 되돌린 함수
        self.done: list[Reverted] = []                      # 관문에서 되돌린 함수 (차례대로)

    # -------------------------------- 도구 함수가 부르는 것

    def start(self, files: dict[str, str], tick: Callable[[], None] = lambda: None) -> None:
        """원래 저장소의 .py 전부. 테스트를 읽을 수 없거나 테스트가 본 코드를 직접 부르지 않으면 움직이지 않는다."""
        self.original = None
        sources = {path: text for path, text in files.items() if notify.is_source(path)}
        self._trees = {path: tree for path, text in sources.items() if (tree := notify.parse(text)) is not None}
        self._functions = {path: notify.functions(tree) for path, tree in self._trees.items()}
        tick()
        tests = {path: notify.parse(text) for path, text in files.items() if is_test(path)}
        if not tests or None in tests.values():
            return
        self._read_tests(tests)
        tick()
        if any(self.tested.values()):
            self.original, self.now = sources, dict(sources)

    def update(self, path: str, text: str, tick: Callable[[], None] = lambda: None) -> None:
        """편집 뒤의 글. 달라진 함수와 되돌리는 편집을 다시 계산한다."""
        self.changed, self.now[path] = {}, text
        changed = {}
        for file, now in self.now.items():
            first = self.original[file]
            tree = None if now == first or file not in self._trees else notify.parse(now)
            if tree is None:
                continue
            found = self._functions[file], notify.functions(tree)
            for name in self._functions[file]:
                tick()
                change = _change(first, now, (self._trees[file], tree), found, name, tick)
                if change:
                    changed[file, name] = change
                    self._look((file, name), tick)
        self.changed = changed

    def _look(self, place: Place, tick: Callable[[], None]) -> None:
        """대상 함수인가: tests/ 밖의 서로 다른 함수 notify.LEAST곳 이상이 부르고, 테스트가 직접 부르지 않는다."""
        if place in self.targets:
            return
        tick()
        path, name = place
        short = name.rsplit(".", 1)[-1]
        unique = sum(other.rsplit(".", 1)[-1] == short for names in self._functions.values() for other in names) == 1
        known = "." not in name or (unique and short not in notify.BUILTIN)     # 어느 클래스의 것인지 이름으로 알 수 있는가
        places = notify.callers(self._trees, path, name, unique) if known else {}
        tested = short in self._attributes if "." in name else (notify.module_name(path), name) in self._used
        self.targets[place] = places if len(places) >= notify.LEAST and not tested else None

    def _read_tests(self, tests: dict[str, ast.AST]) -> None:
        """테스트에 나온 이름과, 테스트마다 직접 부르는 함수. 값으로만 나온 이름도 부르는 것으로 본다."""
        self._used, self._attributes = set(), set()
        homes = {(notify.module_name(path), name): (path, name) for path, names in self._functions.items() for name in names}
        methods: dict[str, list[Place]] = {}
        for path, names in self._functions.items():
            for name in names:
                if "." in name and name.rsplit(".", 1)[-1] not in notify.BUILTIN:
                    methods.setdefault(name.rsplit(".", 1)[-1], []).append((path, name))
        shared = {}                                          # conftest.py의 함수 (fixture)
        for path, tree in tests.items():
            if path.endswith("conftest.py"):
                shared |= {name: (tree, node) for name, node in notify.functions(tree).items()}
        for path, tree in tests.items():
            local = shared | {name: (tree, node) for name, node in notify.functions(tree).items()}

            def calls(home: ast.AST, node: ast.AST, seen: set) -> set[Place]:
                names, modules, stars = notify.imports(home)
                found = set()
                for item in ast.walk(node):
                    if isinstance(item, (ast.Name, ast.arg)):
                        word = item.id if isinstance(item, ast.Name) else item.arg
                        refs = {names[word]} if word in names else {(module, word) for module in stars}
                        self._used |= refs
                        found |= {homes[ref] for ref in refs if ref in homes}
                        if word in local and word not in seen:          # 테스트 안의 도우미와 fixture를 따라간다
                            found |= calls(*local[word], seen | {word})
                    elif isinstance(item, ast.Attribute):
                        self._attributes.add(item.attr)
                        root = item.value.id if isinstance(item.value, ast.Name) else None
                        if root in modules or root in names:
                            ref = (modules[root] if root in modules else names[root][1], item.attr)
                            self._used.add(ref)
                            found |= {homes[ref]} if ref in homes else set()
                        if len(methods.get(item.attr, [])) == 1:
                            found |= set(methods[item.attr])
                return found

            calls(tree, tree, set(local))
            for name, (home, node) in local.items():
                short = name.rsplit(".", 1)[-1]
                if short.startswith("test") and home is tree:
                    self.tested[short] = sorted({*self.tested.get(short, []), *calls(home, node, {name})})

    # -------------------------------- 루프가 읽는 것

    def due(self) -> tuple[list[Place], list[Place]]:
        """"해결"을 받기 전에 되돌려야 하는 함수: (엄격, 완화)."""
        mine = [place for place in self.changed if self.targets.get(place)]
        strict = [place for place in mine if self.changed[place].kind == STRICT or place in self.locked]
        return strict, [place for place in mine if place not in strict and place not in self.asked]

    def broken(self) -> list[Place]:
        """다시 바뀐 잠긴 함수."""
        return [place for place in self.locked if place in self.changed]

    def changed_callers(self, places: list[Place]) -> list[Place]:
        """places를 원래 부르던 함수 가운데 원래와 달라진 것."""
        callers = {caller for place in places for caller in self.targets.get(place) or {}}
        return [place for place in self.changed if place in callers and place not in places]

    def source(self, place: Place) -> str:
        return source_of(self.original[place[0]], self._functions[place[0]][place[1]]).rstrip("\r\n")


# ---------------------------------------------------------------- 문구


def _more(items: list[str], limit: int, unit: str) -> str:
    return ", ".join(items[:limit]) + (f" 외 {len(items) - limit}{unit}" if len(items) > limit else "")


def listed(places) -> str:
    return _more([f"{path}의 {name}" for path, name in places], PLACE_LIMIT, "곳")


def _block(watch: Guard, item: Reverted) -> list[str]:
    """되돌린 함수 하나: 무엇을 되돌렸나, 원래 소스, 호출처의 수정."""
    (path, name), places = item.place, watch.targets[item.place]
    where = f"{len(places)}곳({listed(places)})에서 부르는데"
    if item.kind == STRICT:
        lines = [f"{path}의 {name} 함수를 원래 코드로 되돌렸습니다. 이 함수는 {where}, 테스트는 이 함수를 직접 부르지 않습니다. "
                 "그래서 이 함수를 바꾸면 다른 호출처의 결과가 맞는지 확인할 수 없습니다."]
    else:
        lines = [f"{path}의 {name} 함수를 원래 코드로 되돌렸습니다. 이 함수는 {where} 테스트는 이 함수를 직접 부르지 않습니다."]
    if item.whole:
        lines.append(f"이 함수만 따로 되돌릴 수 없어 {path} 파일 전체를 원래대로 되돌렸습니다. 그 파일의 다른 수정도 없어졌습니다.")
    source = watch.source(item.place)
    lines += ([f"지금 {name} 함수의 코드:", source] if len(source) <= SOURCE_LIMIT
              else [f"지금 {name} 함수의 코드는 깁니다. read_file로 읽으세요."])
    if item.callers and item.kind == STRICT:
        lines.append(f"{name} 함수에 맞춰 고친 호출처도 원래 코드로 되돌렸습니다: {listed(item.callers)}.")
    elif item.callers:
        lines.append(f"{name} 함수를 부르는 함수 가운데 이번에 고친 것은 그대로 두었습니다: {listed(item.callers)}. "
                     f"{name} 함수가 원래대로 돌아갔으니 이 수정이 아직 맞는지 확인하세요.")
    return lines


def _advice(watch: Guard, item: Reverted, direct: bool) -> str:
    name = item.place[1]
    if item.kind == STRICT:
        head = f"이번 실행에서 {name} 함수는 바꿀 수 없습니다. 바꾸면 다시 되돌립니다. {name} 함수는 그대로 두고, "
        if not direct:
            return head + "실패한 테스트와 관련된 다른 함수를 고치세요."
        return head + ("실패한 테스트가 직접 부르는 함수를 먼저 고치세요. "
                       "거기서 고칠 수 없으면 그 함수가 부르는 다른 함수를 고치세요.")
    if not _doc(watch._functions[item.place[0]][name]):
        return (f"{name} 함수에는 문서(docstring)가 없습니다. 원래 구현이 부르는 곳들에 필요한 동작과 다르다면 구현을 다시 고치세요. "
                "맞게 동작하고 있었다면 이 함수는 그대로 두고 부르는 쪽을 고치세요.")
    return (f"{name} 함수의 원래 구현이 위 문서(docstring)와 다르게 동작했다면, 문서는 그대로 두고 구현을 다시 고치세요. "
            "문서대로 동작하고 있었다면 이 함수는 그대로 두고 부르는 쪽을 고치세요.")


def message(watch: Guard, items: list[Reverted], counts: str, failures: list[tuple[str, str]]) -> str:
    """되돌림 글. counts는 "통과 a, 실패 b", failures는 (실패한 테스트, 단언 줄)."""
    lines = [HEADS[STRICT if any(item.kind == STRICT for item in items) else LOOSE]]
    shown = items[:FUNCTION_LIMIT]
    for item in shown:
        lines += _block(watch, item)
    if len(items) > FUNCTION_LIMIT:
        lines.append(f"이 밖에도 원래 코드로 되돌린 함수: {listed(item.place for item in items[FUNCTION_LIMIT:])}.")
    lines.append(f"되돌린 뒤 테스트: {counts}")
    lines += [f"- {name}: {line}" if line else f"- {name}" for name, line in failures[:TEST_LIMIT]]
    if len(failures) > TEST_LIMIT:
        lines.append(f"- 외 {len(failures) - TEST_LIMIT}개")
    direct = sorted({place for name, _ in failures for place in watch.tested.get(name, [])})
    if direct:
        lines.append(f"실패한 테스트가 직접 부르는 함수: {listed(direct)}")
    return "\n".join(lines + [_advice(watch, item, bool(direct)) for item in shown])


def lock_message(places: list[Place], whole: bool) -> str:
    names = ", ".join(dict.fromkeys(name for _, name in places))
    rest = ("함수만 따로 되돌릴 수 없어 파일 전체를 원래대로 되돌렸습니다." if whole
            else "같은 편집의 다른 수정은 그대로 두었습니다.")
    return (f"{LOCK} {listed(places)} 함수를 다시 원래 코드로 되돌렸습니다. 이번 실행에서 이 함수는 바꿀 수 없습니다. {rest} "
            f"{names} 함수는 그대로 두고, 실패한 테스트와 관련된 다른 함수를 고치세요.")


def notice(items: list[Reverted]) -> str:
    """보고 요청 앞에 붙이는 한 줄."""
    return f"[되돌림] {listed(item.place for item in items)} 함수를 루프가 원래 코드로 되돌렸습니다."


def cause(watch: Guard, items: list[Reverted]) -> str:
    """루프가 쓰는 막힌 원인: 관문에서 되돌렸거나 되돌리지 못한 함수마다."""
    texts = []
    for item in items:
        (path, name), places = item.place, watch.targets[item.place]
        done = (f"루프가 원래 코드로 되돌리지 못함({item.failed})" if item.failed
                else f"루프가 {'파일째 ' if item.whole else ''}원래 코드로 되돌림")
        text = (f"{path}의 {name} 함수를 바꾼 수정을 {done}. 이 함수는 {len(places)}곳({listed(places)})에서 부르는데 "
                "테스트가 직접 부르지 않아 다른 호출처의 결과를 확인할 수 없음.")
        if item.kind == STRICT and item.callers:
            text += f" 그 함수에 맞춰 고친 {listed(item.callers)}도 되돌림."
        texts.append(text)
    return " ".join(texts)


def facts(watch: Guard | None, skip: list[Reverted] = ()) -> str:
    """보고의 [루프 확인]에 더하는 글: 함수마다 어느 처리였는가. skip은 이미 막힌 원인에 적은 것이다."""
    if watch is None:
        return ""
    last = {item.place: item for item in watch.done if not item.failed}
    texts = []
    for (path, name), item in last.items():
        if item in skip:
            continue
        head = f"{path}의 {name} 함수는 루프가"
        if item.kind == LOOSE and item.place in watch.changed:
            texts.append(f"{head} 한 번 되돌린 뒤 9B가 다시 고침({LOOSE}).")
        else:
            more = f" 그 함수에 맞춰 고친 {listed(item.callers)}도 되돌림." if item.kind == STRICT and item.callers else ""
            texts.append(f"{head} 원래 코드로 되돌림({item.kind}).{more}")
    return " ".join(texts)
