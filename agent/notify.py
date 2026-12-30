"""호출처 알림(장치 notify)의 재료와 문구.

편집으로 정의가 달라진 함수를 여러 함수에서 부르면, 그 목록을 LLM에게 알릴 글을 만든다.
파일의 글은 notify_tool.py가 읽어 넘긴다. 여기서는 LLM도 도구도 파일도 건드리지 않는다.
설계: 작업지시서 "W6-4 세부".
"""
import ast
from collections.abc import Callable

LEAST = 2                # 부르는 곳(서로 다른 함수)이 이보다 적으면 알리지 않는다
FUNCTION_LIMIT = 3       # 한 번에 알리는 함수의 수
PLACE_LIMIT = 10         # 함수마다 적는 부르는 곳의 수
CODE_LIMIT = 120         # 코드 한 줄의 상한 (글자 수)
MODULE = "모듈 맨 바깥"

HEAD = "[호출처 알림] 방금 고친 함수를 여러 곳에서 부릅니다."
TAIL = ("이 수정은 위 곳들의 결과도 바꿀 수 있습니다. 테스트가 통과해도 테스트에 없는 곳은 확인되지 않습니다. "
        "바뀌어야 하는 곳만 바뀐다면 그대로 두세요. 바뀌면 안 되는 곳까지 바뀐다면 고친 함수를 원래대로 되돌리고, "
        "이슈와 관련된 부르는 쪽을 고치세요.")

# 내장형에도 있는 메서드 이름. x.get()이 어느 클래스의 것인지 이름으로는 알 수 없다
BUILTIN = {name for kind in (str, bytes, int, float, list, dict, set, tuple, object) for name in dir(kind)}


# ---------------------------------------------------------------- 코드 읽기


def is_source(path: str) -> bool:
    """호출처를 찾을 파일인가: tests/ 밖의 .py. 점으로 시작하는 폴더는 뺀다."""
    parts = path.split("/")
    return path.endswith(".py") and parts[0] != "tests" and not any(part.startswith(".") for part in parts)


def parse(text: str) -> ast.Module | None:
    """문법이 틀린 글은 None."""
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def functions(tree: ast.AST) -> dict[str, ast.AST]:
    """맨 바깥 함수와 클래스의 메서드("클래스.이름"). 안쪽 함수는 바깥 함수의 일부로 본다."""
    found = {}

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found[prefix + child.name] = child
            elif isinstance(child, ast.ClassDef):
                visit(child, prefix + child.name + ".")
            else:
                visit(child, prefix)

    visit(tree, "")
    return found


def shape(node: ast.AST) -> str:
    """docstring과 주석을 뺀 정의. 이것이 같으면 같은 함수로 본다."""
    body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
    return ast.dump(ast.Module(body=[*node.decorator_list, node.args, *body], type_ignores=[]))


def module_name(path: str) -> str:
    parts = path[:-len(".py")].split("/")
    return parts[-2] if parts[-1] == "__init__" and len(parts) > 1 else parts[-1]


def imports(tree: ast.AST) -> tuple[dict, dict, set]:
    """(들여온 이름 → (모듈, 원래 이름), 모듈의 별명 → 모듈, import *로 들여온 모듈). 모듈은 마지막 이름만 본다."""
    names, modules, stars = {}, {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules[alias.asname or alias.name.split(".")[0]] = alias.name.split(".")[-1]
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".")[-1]
            for alias in node.names:
                if alias.name == "*":
                    stars.add(module)
                else:
                    names[alias.asname or alias.name] = (module, alias.name)
    return names, modules, stars


def callers(trees: dict[str, ast.AST], path: str, name: str, unique: bool) -> dict[tuple[str, str], list[int]]:
    """path의 함수 name을 부르는 곳: (파일, 부르는 함수) → 줄 번호. 자기 자신은 뺀다.
    unique: 이 이름의 정의가 저장소에 하나뿐인가."""
    short, method, home, found = name.rsplit(".", 1)[-1], "." in name, module_name(path), {}
    for file, tree in trees.items():
        names, modules, stars = imports(tree)
        own = functions(tree)

        def calls_it(func) -> bool:
            if isinstance(func, ast.Name) and not method:
                if func.id in names:
                    module, original = names[func.id]
                    return original == short and (module == home or unique)
                return func.id == short and (file == path or (home in stars and short not in own))
            if isinstance(func, ast.Attribute) and func.attr == short:
                base = func.value
                root = base.id if isinstance(base, ast.Name) else None
                if method:
                    return root not in modules
                if root is not None:
                    return modules.get(root) == home or (root in names and names[root][1] == home)
                return isinstance(base, ast.Attribute) and base.attr == home
            return False

        def visit(node, where, prefix):
            for child in ast.iter_child_nodes(node):
                inside, outer = where, prefix
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    inside = where or prefix + child.name
                elif isinstance(child, ast.ClassDef) and where is None:
                    outer = prefix + child.name + "."
                if isinstance(child, ast.Call) and calls_it(child.func) and (file, inside) != (path, name):
                    lines = found.setdefault((file, inside or MODULE), [])
                    if child.lineno not in lines:
                        lines.append(child.lineno)
                visit(child, inside, outer)

        visit(tree, None, "")
    return {place: sorted(lines) for place, lines in sorted(found.items())}


# ---------------------------------------------------------------- 실행 하나의 기록


class CallSites:
    """실행 하나에서 고친 파일의 모양과 이미 알린 곳."""

    def __init__(self, least: int = LEAST):
        self.first: dict[str, dict | None] = {}     # 고친 파일의 실행 처음 모양. 파싱되지 않으면 None
        self.known: dict[str, dict | None] = {}     # 고친 파일의 마지막으로 파싱된 모양
        self.told: dict[tuple[str, str], set] = {}
        self.least = least

    @staticmethod
    def _shapes(text: str) -> dict[str, str] | None:
        tree = parse(text)
        return None if tree is None else {name: shape(node) for name, node in functions(tree).items()}

    def look(self, path: str, before: str, after: str, sources: Callable[[], dict[str, str]],
             tick: Callable[[], None] = lambda: None) -> tuple[list, list]:
        """편집 하나를 본다. (알릴 것 [(파일, 함수, 부르는 곳)], 알리지 않은 까닭 [(파일, 함수, 까닭)]).
        sources: 편집한 뒤의 본 코드(경로 → 글). 정의가 달라진 함수가 있을 때만 부른다. tick: 시간을 넘으면 예외를 낸다."""
        if path not in self.first:
            self.first[path] = self.known[path] = self._shapes(before)
        now = self._shapes(after)
        if now is None:
            return [], [(path, "", "읽지 못함")]
        old, self.known[path] = self.known[path], now
        first, names, skipped = self.first[path] or {}, [], []
        for name in now:
            if old is None or name not in old:
                skipped.append((path, name, "처음 보는 함수"))
            elif old[name] == now[name]:
                continue
            elif first.get(name) == now[name]:
                skipped.append((path, name, "처음 모양으로 되돌림"))
            else:
                names.append(name)
        items, trees, files = [], {}, sources() if names else {}
        for name in names:
            short, holding = name.rsplit(".", 1)[-1], {}
            for file, text in files.items():
                if short in text:
                    tick()
                    if file not in trees:
                        trees[file] = parse(text)
                    if trees[file] is not None:
                        holding[file] = trees[file]
            unique = sum(other.rsplit(".", 1)[-1] == short
                         for node in holding.values() for other in functions(node)) == 1
            if "." in name and (not unique or short in BUILTIN):
                skipped.append((path, name, "메서드: 어느 것인지 모름"))
                continue
            tick()
            places = callers(holding, path, name, unique)
            if len(places) < self.least:
                skipped.append((path, name, f"부르는 곳 {len(places)}"))
            elif set(places) <= self.told.get((path, name), set()):
                skipped.append((path, name, "이미 알림"))
            else:
                items.append((path, name, places))
        tick()
        return items, skipped

    def sent(self, items: list) -> None:
        """알린 것을 적는다. 상한 때문에 글에서 빠진 함수는 적지 않는다."""
        for path, name, places in items[:FUNCTION_LIMIT]:
            self.told.setdefault((path, name), set()).update(places)


def lines(items: list, files: dict[str, str]) -> list[str]:
    """LLM에게 보낼 글을 줄마다 나눈 목록."""
    out = [HEAD]
    for path, name, places in items[:FUNCTION_LIMIT]:
        out.append(f"{path}의 {name}: 부르는 곳 {len(places)}곳")
        for (file, where), numbers in list(places.items())[:PLACE_LIMIT]:
            code = files[file].split("\n")[numbers[0] - 1].strip()[:CODE_LIMIT]
            out.append(f"- {file}의 {where} {', '.join(map(str, numbers))}행: {code}")
        if len(places) > PLACE_LIMIT:
            out.append(f"- 외 {len(places) - PLACE_LIMIT}곳")
    return [*out, TAIL]
