"""실행 값 알림(장치 observe)의 분석과 문구.

9B가 새로 쓴 비교식이 실패한 테스트에서 어떤 값으로 계산됐는지 재는 데 쓸 편집을 만들고, 테스트 출력에서 값을 읽어
LLM에게 보낼 글을 만든다. 파일의 글은 observe_tool.py가 읽어 넘기고, 재는 것은 루프가 executor.call로 한다.
여기서는 LLM도 도구도 파일도 건드리지 않는다.
설계: 작업지시서 "W6-6 세부".
"""
import ast
import difflib
import re
from typing import NamedTuple

import notify

ROUNDS = 4               # 한 실행에서 재는 횟수
TARGETS = 5              # 한 번에 재는 비교식의 수
TEST_LIMIT = 3           # 글에 적는 테스트, 줄, 한 줄의 값, 글자 수의 상한
LINE_LIMIT = 10
VALUE_LIMIT = 3
VALUE_CHARS = 80
COMPARE_CHARS = 120
FACT_LIMIT = 2           # 종료 보고에 적는 어긋남의 수
PRINTED = 200            # 찍는 값의 상한 (글자 수)

MARK = "[[observe:"      # 값을 찍는 줄의 표식. scripts/aggregate.py와 failure_analysis.py도 이 글로 찾는다
HEAD = "[실행 값] 테스트가 실패해서, 고친 함수의 조건식 값을 실행으로 쟀습니다. 코드는 그대로입니다."
TAIL = ("이 값은 기억이나 계산이 아니라 실행 결과입니다. 결과가 거짓인 식이 모두 잘못된 것은 아닙니다. "
        "이 테스트에서 결과가 달라야 하는 식을 찾으세요. 그 식의 실행 값과 코드에 적은 값이 다르면, "
        "식이 틀렸는지 적은 값이 틀렸는지 정하고 고치세요.")
AGAIN = ("앞에서 쟀을 때도 이 식의 값은 같았습니다({value}). 적은 값만 바꿔서는 실행 값이 달라지지 않습니다. "
         "적은 값을 실행 값에 맞추거나 식을 고치세요.")

# 다시 계산하면 상태가 바뀌는 호출. 이름으로만 본다
STATEFUL = {"next", "input", "open", "pop", "popitem", "popleft", "read", "readline", "readlines", "send"}
CLOSED = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda, ast.match_case)   # 이름이 안에서만 정해진다


class Target(NamedTuple):
    """잴 비교식 하나."""
    path: str
    function: str
    line: int                        # 비교식의 줄 (재기 전 코드)
    text: str                        # 비교식
    sides: tuple[str, ...]           # 리터럴이 아닌 쪽 (식)
    written: str                     # 적은 값. 리터럴인 쪽이 없으면 ""
    numbers: tuple[int, ...]         # 적은 값에 든 정수
    wrong: bool | None               # 결과가 이 값이면 어긋남. 어긋남을 보지 않는 식이면 None
    at: int                          # 이 줄 앞에 찍는 줄을 넣는다
    reach: str                       # 이 비교식이 계산되는 조건. 언제나 계산되면 ""


class Plan(NamedTuple):
    """한 번 재는 데 쓸 편집: (파일, old, new). 뺄 때는 old와 new를 바꾼다."""
    targets: list[Target]
    edits: list[tuple[str, str, str]]
    files: dict[str, str]            # 줄을 넣은 뒤의 파일


class Round(NamedTuple):
    """한 번 잰 결과."""
    targets: list[Target]
    values: dict[str, dict[int, list[list]]]     # 테스트 → 비교식 번호 → 값들. 값 하나는 [식의 값..., 결과]
    code: dict[str, str]                         # 잰 코드


# ---------------------------------------------------------------- 잴 비교식


def _literal(node: ast.AST) -> bool:
    try:
        ast.literal_eval(node)
        return True
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False


def _compares(tree: ast.AST) -> set[str]:
    return {ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Compare)}


def _measurable(node: ast.AST) -> bool:
    """한 번 더 계산해도 되는 식인가."""
    for item in ast.walk(node):
        if isinstance(item, (ast.NamedExpr, ast.Await, ast.Yield, ast.YieldFrom)):
            return False
        if isinstance(item, ast.Call):
            name = item.func.attr if isinstance(item.func, ast.Attribute) else getattr(item.func, "id", "")
            if name in STATEFUL:
                return False
    return True


def _place(compare: ast.Compare, above: dict, lines: list[str]) -> tuple[ast.stmt, str] | None:
    """(비교식이 든 문장, 그 비교식이 계산되는 조건). 잴 수 없는 자리면 None."""
    node, reach = compare, []                       # reach: (조건, 참이어야 하는가)
    while not isinstance(node, ast.stmt):
        outer = above[node]
        if isinstance(outer, CLOSED):
            return None
        if isinstance(outer, ast.BoolOp):
            before = outer.values[:outer.values.index(node)]
            reach = [(value, isinstance(outer.op, ast.And)) for value in before] + reach
        if isinstance(outer, ast.IfExp) and node is not outer.test:
            reach = [(outer.test, node is outer.body)] + reach
        node = outer
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return None
    while (isinstance(node, ast.If) and isinstance(above[node], ast.If) and above[node].orelse == [node]
           and lines[node.lineno - 1].lstrip().startswith("elif")):
        node = above[node]
        reach = [(node.test, False)] + reach
    if not all(_measurable(item) for item in (compare, *(test for test, _ in reach))):
        return None
    if lines[node.lineno - 1].encode()[:node.col_offset].strip():
        return None                                 # 줄 가운데에서 시작하는 문장
    return node, " and ".join(f"({ast.unparse(test)})" if want else f"(not ({ast.unparse(test)}))" for test, want in reach)


def wrong_result(node: ast.Compare) -> bool | None:
    """결과가 이 값이면 적은 값과 실행 값이 어긋난 것이다. 한쪽만 리터럴인 ==, !=, in, not in이 아니면 None."""
    left, right, op = _literal(node.left), _literal(node.comparators[0]), node.ops[0]
    if left != right and isinstance(op, (ast.Eq, ast.NotEq)):
        return isinstance(op, ast.NotEq)
    if right and not left and isinstance(op, (ast.In, ast.NotIn)):
        return isinstance(op, ast.NotIn)
    return None


def _target(path: str, name: str, node: ast.Compare, above: dict, lines: list[str]) -> Target | None:
    ends = (node.left, node.comparators[0])
    sides = [side for side in ends if not _literal(side)]
    found = _place(node, above, lines) if sides else None
    if not found:
        return None
    written = next((side for side in ends if _literal(side)), None)
    numbers = [n.value for n in ast.walk(written) if isinstance(n, ast.Constant) and type(n.value) is int] if written else []
    return Target(path, name, node.lineno, ast.unparse(node), tuple(map(ast.unparse, sides)),
                  ast.unparse(written) if written else "", tuple(numbers), wrong_result(node), found[0].lineno, found[1])


def _lines(text: str) -> list[str]:
    """줄바꿈까지 든 줄들. ast와 같이 줄바꿈 문자로만 나눈다."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def _probe(number: int, target: Target, line: str) -> str:
    """값을 찍는 한 줄. 테스트의 stdout과 섞이지 않게 stderr로 찍는다."""
    values = ", ".join(f"repr({side})[:{PRINTED}]" for side in target.sides)
    body = (f"__import__('sys').stderr.write('\\n{MARK}{number}]] ' + repr([{values}, bool({target.text})]) + '\\n')")
    pad, end = re.match(r"[ \t]*", line).group(), "\r\n" if line.endswith("\r\n") else "\n"
    return pad + (f"if {target.reach}: " if target.reach else "") + body + end


def _with_probes(text: str, targets: list[tuple[int, Target]]) -> tuple[str, int, int]:
    """(찍는 줄을 넣은 글, 처음 넣은 자리, 마지막으로 넣은 자리). 자리는 원래 글의 줄 차례다."""
    lines = _lines(text)
    out, places = list(lines), sorted({target.at - 1 for _, target in targets})
    for place in reversed(places):
        out[place:place] = [_probe(number, target, lines[place]) for number, target in targets if target.at - 1 == place]
    return "".join(out), places[0], places[-1]


def _edit(text: str, wanted: str, first: int, last: int) -> tuple[str, str]:
    """text를 wanted로 바꾸는 apply_edit의 old와 new. 양쪽에서 한 곳과만 일치할 때까지 앞뒤 줄을 넓힌다."""
    lines, after = _lines(text), _lines(wanted)
    added = len(after) - len(lines)
    low, high = first, last + 1
    while True:
        old, new = "".join(lines[low:high]), "".join(after[low:high + added])
        if (text.count(old) == 1 and wanted.count(new) == 1 and text.replace(old, new, 1) == wanted
                and wanted.replace(new, old, 1) == text):
            return old, new
        if low == 0 and high == len(lines):
            return text, wanted
        low, high = max(0, low - 1), min(len(lines), high + 1)


# ---------------------------------------------------------------- 테스트 출력


def failed_tests(output: str) -> list[str]:
    return sorted(set(re.findall(r"^(?:FAILED|ERROR) (\S+)", output, re.M)))


def named_failure(output: str) -> bool:
    """실패한 테스트의 이름이 있는가. 테스트를 읽지 못했으면 이름이 없다."""
    return re.search(r"^FAILED \S+?::\S", output, re.M) is not None


def read_values(output: str) -> dict[str, dict[int, list[list]]]:
    """실패한 테스트의 출력에 찍힌 값. 처음 나온 차례이고 같은 값은 한 번만 남긴다."""
    found: dict[str, dict[int, list[list]]] = {}
    parts = re.split(r"^_+ ([A-Za-z]\S*) _+$", output, flags=re.M)
    for title, body in zip(parts[1::2], parts[2::2]):
        for number, text in re.findall(r"^" + re.escape(MARK) + r"(\d+)\]\] (\[.*\])\r?$", body, re.M):
            try:
                value = ast.literal_eval(text)
            except (ValueError, SyntaxError):
                continue
            rows = found.setdefault(title.split("[")[0].split(".")[-1], {}).setdefault(int(number), [])
            if value not in rows:
                rows.append(value)
    return found


# ---------------------------------------------------------------- 실행 하나의 기록


def patch_lines(original: dict[str, str], now: dict[str, str]) -> int:
    """실행기(_count_patch_lines)와 같은 방법으로 센 바뀐 줄의 수."""
    count = 0
    for path, text in now.items():
        diff = difflib.unified_diff(original[path].splitlines(keepends=True), text.splitlines(keepends=True), f"a/{path}", f"b/{path}")
        count += sum(line.startswith(("+", "-")) and not line.startswith(("--- a/", "+++ b/")) for line in diff)
    return count


class Observer:
    """실행 하나의 기록. 도구 함수(observe_tool.py)가 original과 now를 채우고, 루프는 plan을 받아 재고 add로 남긴다."""

    def __init__(self, issue: str = ""):
        self.issue = issue
        self.original: dict[str, str] | None = None     # 원래 저장소의 본 코드. None이면 장치가 움직이지 않는다
        self.now: dict[str, str] = {}                   # 그 가운데 지금의 글
        self.measuring = False                          # 재는 동안의 apply_edit는 장치 guard를 거치지 않는다
        self.measured: list[dict[str, str]] = []        # 이미 잰 코드
        self.rounds: list[Round] = []                   # 잰 결과 (차례대로). 테스트 결과가 달라져 버린 것은 없다

    def start(self, files: dict[str, str]) -> None:
        """원래 저장소의 .py 전부. 처음 편집하기 전에 한 번 부른다."""
        sources = {path: text for path, text in files.items() if notify.is_source(path)}
        trees = {path: tree for path, text in sources.items() if (tree := notify.parse(text)) is not None}
        self._shapes = {path: {name: notify.shape(node) for name, node in notify.functions(tree).items()} for path, tree in trees.items()}
        self._compares = set().union(*map(_compares, trees.values()))
        text = "\n".join([*files.values(), self.issue])
        self._numbers = {int(run.replace("_", "").replace(",", "")) for run in re.findall(r"\d[\d_,]*", text)}
        self._numbers |= {int(run) for run in re.findall(r"\d+", text)}
        self._numbers |= {node.value for tree in map(notify.parse, files.values()) if tree for node in ast.walk(tree)
                          if isinstance(node, ast.Constant) and type(node.value) is int}
        self.original, self.now = sources, dict(sources)

    def plan(self, locked: list[tuple[str, str]] = ()) -> Plan | None:
        """지금 코드를 재는 편집. 이미 쟀거나, 네 번을 썼거나, 잴 비교식이 없으면 None."""
        if self.original is None or len(self.measured) >= ROUNDS or self.now in self.measured:
            return None
        chosen: dict[str, list[tuple[int, Target]]] = {}
        targets, files = [], dict(self.now)
        for target in self._targets(locked):
            if len(targets) == TARGETS:
                break
            group = [*chosen.get(target.path, []), (len(targets), target)]
            text = _with_probes(self.now[target.path], group)[0]
            if notify.parse(text) is None:              # 넣으면 문법이 틀리는 식은 뺀다
                continue
            chosen[target.path], files[target.path] = group, text
            targets.append(target)
        if not targets:
            return None
        edits = []
        for path, group in chosen.items():
            wanted, first, last = _with_probes(self.now[path], group)
            edits.append((path, *_edit(self.now[path], wanted, first, last)))
        return Plan(targets, edits, files)

    def _targets(self, locked) -> list[Target]:
        """달라진 함수 안의 새 비교식. 파일과 줄 차례다."""
        found = []
        for path, text in sorted(self.now.items()):
            tree = None if text == self.original[path] else notify.parse(text)
            if tree is None:
                continue
            lines, above = text.split("\n"), {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            for name, function in notify.functions(tree).items():
                if (path, name) in locked or self._shapes.get(path, {}).get(name) == notify.shape(function):
                    continue
                nodes = [node for node in ast.walk(function) if isinstance(node, ast.Compare) and len(node.ops) == 1
                         and ast.unparse(node) not in self._compares]
                for node in sorted(nodes, key=lambda node: (node.lineno, node.col_offset)):
                    target = _target(path, name, node, above, lines)
                    if target:
                        found.append(target)
        return sorted(found, key=lambda target: (target.path, target.line))

    def add(self, plan: Plan, output: str) -> None:
        """재는 테스트의 출력에서 읽은 값을 남긴다."""
        self.rounds.append(Round(plan.targets, read_values(output), dict(self.now)))

    # -------------------------------- 문구

    def notice(self, last: bool = False) -> str:
        """방금 잰 것을 알리는 글. 읽은 값이나 어긋남이 없으면 "". last: 다음이 보고 요청이라 값의 줄만 적는다."""
        now = self.rounds[-1]
        lines = []                                      # (어긋남이 아닌가, 테스트, 줄)
        for test, found in now.values.items():
            for number, values in sorted(found.items()):
                target = now.targets[number]
                lines.append((not any(mismatched(target, value) for value in values), test,
                              self._line(target, test, number, values, last)))
        if all(fine for fine, _, _ in lines):
            return ""
        lines.sort(key=lambda line: line[0])            # 어긋남인 줄을 먼저 적는다
        tests = list(dict.fromkeys(test for _, test, _ in lines))[:TEST_LIMIT]
        shown = [line for _, test, line in lines if test in tests][:LINE_LIMIT]
        more = [f"- 외 {len(lines) - len(shown)}개"] if len(lines) > len(shown) else []
        return "\n".join([HEAD, *shown, *more, *([] if last else [TAIL])])

    def _line(self, target: Target, test: str, number: int, values: list[list], last: bool) -> str:
        def one(value: list) -> str:
            sides = ", ".join(f"`{_clip(side, COMPARE_CHARS)}`의 실제 값은 {_clip(text, VALUE_CHARS)}" for side, text in zip(target.sides, value))
            return f"{sides}, 결과는 {'참' if value[-1] else '거짓'}"

        more = [f"외 {len(values) - VALUE_LIMIT}가지"] if len(values) > VALUE_LIMIT else []
        parts = [f"- {test}: {target.path} {target.line}행 `{_clip(target.text, COMPARE_CHARS)}` → "
                 + " / ".join([*map(one, values[:VALUE_LIMIT]), *more])]
        parts += [f"숫자 {n}: 원래 코드와 이슈에 없는 값입니다" for n in dict.fromkeys(target.numbers) if n not in self._numbers]
        text = ". ".join(parts)
        same = "" if last else self._unmoved(target, test, values)
        return f"{text}. {AGAIN.format(value=same)}" if same else text + ("." if len(parts) > 1 else "")

    def _unmoved(self, target: Target, test: str, values: list[list]) -> str:
        """적은 정수만 바꿨는데 실행 값이 앞에서 잰 것과 같으면 그 값. 아니면 ""."""
        if not target.numbers or not any(mismatched(target, value) for value in values):
            return ""
        code = None
        for before in reversed(self.rounds[:-1]):
            if any(other.text == target.text for other in before.targets):
                return ""                               # 앞에서도 같은 비교식이었다: 적은 값을 바꾼 것이 아니다
            for number, other in enumerate(before.targets):
                then = before.values.get(test, {}).get(number)
                if not then or other.sides != target.sides or not other.numbers or other.numbers == target.numbers:
                    continue
                code = code or set().union(*(_compares(tree) for tree in map(notify.parse, self.rounds[-1].code.values()) if tree))
                if other.text in code:
                    continue                            # 앞의 비교식이 지금도 있다: 하나를 더 쓴 것이다
                if [value[:-1] for value in then] != [value[:-1] for value in values]:
                    return ""
                return _clip(", ".join(dict.fromkeys(value[0] for value in values)), VALUE_CHARS)
        return ""

    def facts(self) -> str:
        """미완료 보고의 [루프 확인]에 더하는 글: 마지막으로 잰 어긋남."""
        if not self.rounds:
            return ""
        last, texts = self.rounds[-1], {}
        for found in last.values.values():
            for number, values in sorted(found.items()):
                target = last.targets[number]
                value = next((value for value in values if mismatched(target, value)), None)
                if value:
                    texts.setdefault(number, f"{target.path}의 {target.function} 함수에서 `{_clip(target.sides[0], COMPARE_CHARS)}`의 실제 값 "
                                             f"{_clip(value[0], VALUE_CHARS)}, 코드에 적은 값 {_clip(target.written, VALUE_CHARS)}")
        if not texts:
            return ""
        later = " (그 뒤에 고침)" if self.now != last.code else ""
        return f"마지막으로 잰 값: {'; '.join(list(texts.values())[:FACT_LIMIT])}{later}."


def mismatched(target: Target, value: list) -> bool:
    """적은 값과 실행 값이 어긋났는가."""
    return target.wrong is not None and value[-1] is target.wrong


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"
