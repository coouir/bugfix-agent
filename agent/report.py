"""종료 보고 보장(장치 report)의 재료와 문구.

루프가 쓰는 도구 기록(log)만 보고 테스트 상태를 읽고, 루프가 보내는 메시지와 저장할 보고를 만든다.
LLM도 도구도 부르지 않는다. log의 항목: {"name", "args", "result", "by"}. by는 BY_LLM 또는 BY_LOOP다.
루프가 글자를 맞춰 다시 넣은 9B의 편집(장치 repair)은 by가 BY_LLM이고 "repaired"가 참이다.
설계: 작업지시서 "W6-2 세부".
"""
import json
import re

BY_LLM, BY_LOOP = "LLM", "루프"

# 테스트 상태
UNKNOWN, FAILED, PASSED, PASSED_BY_LOOP = "모름", "실패", "9B가 확인한 통과", "루프만 확인한 통과"

REASON_LIMIT = 600       # 9B가 쓴 근거를 저장할 때의 상한 (글자 수)
LINE_LIMIT = 200         # 테스트 출력에서 옮기는 단언 줄의 상한
NAME_LIMIT = 10          # 보고에 적는 실패한 테스트 이름의 수

FORM_OPEN = "상태: 해결 또는 미완료\n근거: 무엇을 했고 어떻게 확인했는지"
FORM_UNRESOLVED = "상태: 미완료\n근거: (한두 문장)"
ONLY_FORM = "다른 글 없이 아래 두 줄로만 답하세요.\n"

# 보고를 마치지 못하고 끝난 까닭. 여기에 없는 이유(LLM 오류, 예외)는 이유의 이름을 그대로 쓴다
ENDINGS = {
    "step": "step 예산이 끝나",
    "토큰": "토큰 예산이 끝나",
    "컨텍스트": "컨텍스트 한도가 가까워",
    "도구 시간": "도구 시간 예산이 끝나",
    "patch": "patch 한도를 넘어",
    "시간 초과": "LLM 응답이 제한 시간을 넘겨",
    "형식": "답의 형식이 맞지 않아",
}
LOOP_PASS_ONLY = "루프가 돌린 보여 주는 테스트는 모두 통과했으나 9B가 작업 중에 확인한 결과가 아님"


# ---------------------------------------------------------------- 기록 읽기


def _last_tests(log: list[dict]) -> int | None:
    return next((i for i in range(len(log) - 1, -1, -1) if log[i]["name"] == "run_tests"), None)


def _edits(log: list[dict]) -> list[dict]:
    """9B의 편집. 루프가 원래 코드로 되돌린 편집(장치 guard)은 시도한 수정이 아니다."""
    return [entry for entry in log if entry["name"] == "apply_edit" and entry["by"] == BY_LLM]


def _changed(entry: dict) -> bool:
    """파일을 바꾼 편집인가. old와 new가 같은 편집은 성공해도 파일을 바꾸지 않는다."""
    args = entry["args"]
    return (entry["name"] == "apply_edit" and bool((entry["result"] or {}).get("ok"))
            and args.get("old") != args.get("new"))


def test_state(log: list[dict]) -> str:
    last = _last_tests(log)
    if last is None or any(_changed(entry) for entry in log[last + 1:]):
        return UNKNOWN
    result = log[last]["result"] or {}
    if result.get("ok") and result.get("failed") == 0 and (result.get("passed") or 0) > 0:
        return PASSED if log[last]["by"] == BY_LLM else PASSED_BY_LOOP
    return FAILED


def _tests_result(log: list[dict]) -> dict:
    last = _last_tests(log)
    return {} if last is None else log[last]["result"] or {}


def counts_text(log: list[dict]) -> str:
    result = _tests_result(log)
    if not result.get("ok"):
        return "제한 시간을 넘겨 결과 없음" if result else "결과 없음"
    return f"통과 {result.get('passed')}, 실패 {result.get('failed')}"


def failed_names(log: list[dict]) -> str:
    """마지막 run_tests에서 실패한 테스트 이름. 이름이 없으면 왜 없는지를 적는다."""
    output = _tests_result(log).get("output") or ""
    names = [name.split("::")[-1].split("[")[0]
             for name in re.findall(r"^(?:FAILED|ERROR) \S+?::(\S+)", output, re.M)]
    names = list(dict.fromkeys(name for name in names if name))
    if names:
        more = f" 외 {len(names) - NAME_LIMIT}개" if len(names) > NAME_LIMIT else ""
        return ", ".join(names[:NAME_LIMIT]) + more
    files = list(dict.fromkeys(re.findall(r"^ERROR (\S+)", output, re.M)))
    if files:
        return "테스트를 읽지 못함 (" + ", ".join(files) + ")"
    return "이름 없음 (run_tests " + counts_text(log) + ")"


def failures(log: list[dict]) -> list[tuple[str, str]]:
    """마지막 run_tests에서 실패한 테스트마다 (이름, 단언 줄). 출력이 잘려 단언 줄이 없으면 빈 글이다."""
    output, lines = _tests_result(log).get("output") or "", {}
    parts = re.split(r"^_+ (?:ERROR at \w+ of )?([A-Za-z]\S*) _+$", output, flags=re.M)
    for title, body in zip(parts[1::2], parts[2::2]):
        match = re.search(r"^E {2,}(\S.*)$", body, re.M)
        lines.setdefault(title.split("[")[0].split(".")[-1], match.group(1).strip()[:LINE_LIMIT] if match else "")
    names = [name.split("::")[-1].split("[")[0] for name in re.findall(r"^(?:FAILED|ERROR) \S+?::(\S+)", output, re.M)]
    return [(name, lines.get(name, "")) for name in dict.fromkeys(names) if name]


def assertion_line(log: list[dict]) -> str:
    """pytest 출력에서 "E   "로 시작하는 첫 줄."""
    match = re.search(r"^E {2,}(\S.*)$", _tests_result(log).get("output") or "", re.M)
    return match.group(1).strip()[:LINE_LIMIT] if match else ""


def _function_names(old, new) -> list[str]:
    """편집 인자의 def·class 이름. old와 new에서 글이 같은 것은 자리를 찾으려고 넣은 것이라 뺀다(다 빠지면 그대로 둔다)."""
    def blocks(text) -> dict:
        text = text if isinstance(text, str) else ""
        found = list(re.finditer(r"^[ \t]*(?:async[ \t]+)?(?:def|class)[ \t]+([A-Za-z_]\w*)", text, re.M))
        ends = [match.start() for match in found[1:]] + [len(text)]
        return {match.group(1): text[match.start():end].strip() for match, end in zip(found, ends)}

    before, after = blocks(old), blocks(new)
    names = list(dict.fromkeys([*before, *after]))
    return [name for name in names if before.get(name) != after.get(name)] or names


def _edited_files(edits: list[dict]) -> dict[str, list[str]]:
    files: dict[str, list[str]] = {}
    for entry in edits:
        names = files.setdefault(str(entry["args"].get("path")), [])
        names += [name for name in _function_names(entry["args"].get("old"), entry["args"].get("new"))
                  if name not in names]
    return files


def edits_text(log: list[dict]) -> str:
    """시도한 수정: 파일과 함수 이름. 결과와 상관없이 apply_edit 호출을 모두 본다."""
    files = _edited_files(_edits(log))
    if not files:
        return "없음"
    parts = [f"{path}의 {', '.join(names)}" if names else path for path, names in files.items()]
    asked = sum(not entry.get("repaired") for entry in _edits(log))          # 9B가 부른 수. 보정은 새 편집이 아니다
    return (f"{'; '.join(parts)} (apply_edit {asked}번 중 "
            f"성공 {sum(map(_changed, _edits(log)))}번)")


def _cause(log: list[dict], why: str) -> str:
    """루프가 쓰는 막힌 원인 한 가지. trace에서 확인되는 사실만 쓴다."""
    edits = _edits(log)
    if edits and not (edits[-1]["result"] or {}).get("ok"):
        kind = (edits[-1]["result"] or {}).get("error_type") or "오류"
        return f"마지막 apply_edit가 {edits[-1]['args'].get('path')}에서 {kind}로 실패함"
    calls = [(entry["name"], json.dumps(entry["args"], sort_keys=True, ensure_ascii=False))
             for entry in log if entry["by"] == BY_LLM and not entry.get("repaired")]
    repeat = 0
    while repeat < len(calls) and calls[-1 - repeat] == calls[-1]:
        repeat += 1
    if repeat >= 3:
        return f"{calls[-1][0]}를 같은 인자로 {repeat}번 이어서 부름"
    return assertion_line(log) or ("step 예산을 다 씀" if why == "step" else ending(why))


def ending(why: str) -> str:
    return f"{ENDINGS.get(why, why + '(으)로')} 작업을 마치지 못함"


# ---------------------------------------------------------------- 루프가 보내는 메시지


def request_message(log: list[dict], why: str, notice: str = "") -> str:
    """경로 B: 보고 요청. notice는 보내지 못한 알림의 표지와 사실 문장이다."""
    state = test_state(log)
    facts = [f"- 마지막 run_tests: {counts_text(log)}"]
    if state == PASSED:
        facts[0] += ". 그 뒤에 고친 파일 없음"
        form = ONLY_FORM + FORM_OPEN
    elif state == PASSED_BY_LOOP:
        facts[0] += ". 작업이 끝난 뒤 루프가 실행한 결과임"
        form = ("작업 중에 테스트 통과를 확인하지 못했으므로 상태는 미완료입니다. 근거에는 두 가지를 한두 문장으로 "
                "적으세요: 작업을 마치지 못한 까닭 한 가지, 시도한 수정의 파일과 함수 이름.\n"
                + ONLY_FORM + FORM_UNRESOLVED)
    else:
        facts.append(f"- 실패한 테스트: {failed_names(log)}")
        if assertion_line(log):
            facts.append(f"- 테스트 출력: {assertion_line(log)}")
        form = ("마지막 테스트가 모두 통과하지 않았으므로 상태는 미완료입니다. 근거에는 세 가지를 한두 문장으로 "
                "적으세요: 실패한 테스트 이름, 막힌 원인 한 가지, 시도한 수정의 파일과 함수 이름. "
                "막힌 원인은 위 대화의 코드나 테스트 출력에서 확인한 사실로 적으세요.\n"
                + ONLY_FORM + FORM_UNRESOLVED)
    facts.append(f"- 시도한 수정: {edits_text(log)}")
    head = f"[보고 요청: {why}] 지금까지의 작업을 보고하세요. 도구를 더 부를 수 없습니다."
    if why == "시간 초과":
        head += "\n앞의 답이 제한 시간 안에 오지 않았습니다. 짧게 답하세요."
    return (notice + "\n\n" if notice else "") + head + "\n\n루프가 확인한 사실:\n" + "\n".join(facts) + "\n\n" + form


def tests_notice(log: list[dict], just_run: bool) -> tuple[str, str]:
    """경로 A1(방금 실행), A2(마지막 결과)의 알림: (표지와 사실 문장, 그 뒤에 붙이는 글)."""
    if just_run:
        fact = ("[테스트 확인: 방금 실행] 마지막 편집 뒤에 테스트 결과가 없어서 run_tests를 실행했습니다. "
                f"{counts_text(log)}입니다.")
        detail = "\n" + json.dumps(_tests_result(log), ensure_ascii=False)
    else:
        fact = (f"[테스트 확인: 마지막 결과] 마지막 run_tests가 {counts_text(log)}였고 그 뒤에 고친 파일이 없습니다. "
                f"실패한 테스트: {failed_names(log)}")
        detail = ""
    return fact, (detail + "\n테스트가 모두 통과하지 않았으므로 \"해결\"로 끝낼 수 없습니다. 더 고치려면 도구를 부르세요. "
                  "더 고칠 수 없으면 아래 두 줄로 답하세요.\n"
                  "상태: 미완료\n근거: 실패한 테스트 이름, 막힌 원인 한 가지, 시도한 수정의 파일과 함수 이름")


def format_notice(kind: str) -> tuple[str, str]:
    """경로 C(답, 잘림), D(JSON)의 작업 단계 알림: (표지와 사실 문장, 그 뒤에 붙이는 글)."""
    if kind == "JSON":
        return ("[형식 확인: JSON] 도구 호출의 인자를 JSON으로 읽을 수 없어 실행하지 않았습니다.",
                " 같은 호출을 올바른 JSON 인자로 다시 보내세요.")
    if kind == "잘림":
        fact = "[형식 확인: 잘림] 답이 중간에 잘려서 받지 못했습니다. 짧게 답하세요."
    else:
        fact = "[형식 확인: 답] 받은 답에 도구 호출도 \"상태:\" 줄도 없습니다."
    return fact, " 계속하려면 도구를 부르세요. 끝내려면 아래 두 줄로 답하세요.\n" + FORM_OPEN


def format_message(log: list[dict], kind: str) -> str:
    """경로 C의 보고 단계 재요구."""
    fact = ("[형식 확인: 잘림] 답이 중간에 잘려서 받지 못했습니다. 짧게 답하세요." if kind == "잘림"
            else "[형식 확인: 답] 받은 답에 \"상태:\" 줄이 없습니다.")
    form = FORM_OPEN if test_state(log) == PASSED else FORM_UNRESOLVED
    return f"{fact} 도구를 부를 수 없습니다. {ONLY_FORM}{form}"


# ---------------------------------------------------------------- 9B의 답 읽기와 저장할 보고


def said_status(text: str) -> str | None:
    """답에 적힌 상태. 문구를 그대로 옮긴 "해결 또는 미완료"와 도구 호출을 글로 쓴 답은 상태로 보지 않는다."""
    if "<tool_call>" in text or "<function=" in text:
        return None
    match = re.search(r"상태\s*:\s*(해결|미완료)(?!\s*또는)", text)
    return match.group(1) if match else None


def _written_reason(text: str) -> str:
    """9B가 쓴 근거. "근거:" 뒤의 글이고, 없으면 "상태:" 줄을 뺀 글이다."""
    match = re.search(r"근거\s*:(.*)", text, re.S)
    body = match.group(1) if match else re.sub(r"상태\s*:\s*(?:해결|미완료)", "", text)
    body = " ".join(body.split())
    return "" if body == "(한두 문장)" else body[:REASON_LIMIT]


def unresolved(log: list[dict], why: str | None, text: str = "") -> str:
    """미완료 보고 두 줄. text는 9B의 "미완료" 답이고, 없으면 루프가 쓴다(경로 E).
    why가 None이면 9B가 작업 단계에서 스스로 끝낸 것이다."""
    written = _written_reason(text)
    tried = f"시도한 수정: {edits_text(log)}."
    state = test_state(log)
    if state == PASSED_BY_LOOP:
        body = f"{ending(why)}. {LOOP_PASS_ONLY}. {tried}" if why else f"{LOOP_PASS_ONLY}. {tried}"
    elif state == PASSED:
        body = f"마지막 run_tests가 모두 통과함({counts_text(log)}). {tried}"
    else:
        old = " (마지막 편집 전의 결과)" if state == UNKNOWN and _tests_result(log) else ""
        line = assertion_line(log)
        cause = (f"테스트 출력: {line}. " if line else "") if written else f"막힌 원인: {_cause(log, why or '형식')}. "
        body = f"실패한 테스트: {failed_names(log)}{old}. {cause}{tried}"
    mark = f"{written} [루프 확인]" if written else f"[루프 보고: {why or '형식'}]"
    return f"상태: 미완료\n근거: {mark} {body}"


def resolved(log: list[dict], why: str) -> str:
    """경로 F: 9B가 확인한 통과인데 보고가 없다. 루프가 쓴다."""
    files = []
    for path, names in _edited_files([entry for entry in _edits(log) if _changed(entry)]).items():
        files.append(f"{path}({', '.join(names)})" if names else path)
    return (f"상태: 해결\n근거: [루프 보고: {why}] 마지막 run_tests가 모두 통과함({counts_text(log)}). "
            f"그 뒤에 고친 파일 없음. 수정한 파일: {', '.join(files) or '없음'}.")


def reverted(log: list[dict], cause: str) -> str:
    """장치 guard: 되돌린 뒤 더 풀 수 없을 때의 미완료 보고. 막힌 원인은 guard.cause가 쓴 글이다."""
    if test_state(log) == FAILED:
        tests = f"실패한 테스트: {failed_names(log)}"
    else:
        tests = f"마지막 run_tests: {counts_text(log)}" + (" (되돌리기 전의 결과)" if test_state(log) == UNKNOWN else "")
    return f"상태: 미완료\n근거: [루프 보고: 되돌림] {tests}. 막힌 원인: {cause} 시도한 수정: {edits_text(log)}."


def with_facts(text: str, facts: str) -> str:
    """저장할 보고에 루프가 확인한 사실을 더한다. 더할 것이 없으면 그대로다."""
    if not facts:
        return text
    return f"{text} {facts}" if re.search(r"\[루프 (확인\]|보고: )", text) else f"{text}\n[루프 확인] {facts}"
