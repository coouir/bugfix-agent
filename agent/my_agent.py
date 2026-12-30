"""Python 저장소의 버그를 고치는 LangGraph 단일 에이전트: python3 /agent/my_agent.py <문제 이름>"""
# 출처: SYSTEM의 문구, client, 기본 루프(State, model, run_tools, route, graph)와 main의 뼈대는
# 수업에서 받은 AGENT_SPEC.md 4절의 최소 예시를 바탕으로 했다. 변형 고르기와 장치(report, guard, observe, hint2 등)는 이 프로젝트에서 더했다.
import json
import operator
import os
import re
import sys
import traceback
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

import executor
import guard
import guard_tool
import hint2_tool
import hint_tool
import notify_tool
import observe
import observe_tool
import repair
import report
import tools

# 변형 이름 → 켜는 장치. 환경 변수 AGENT_VARIANT가 없으면 DEFAULT_VARIANT(최종 구성)로 돈다
VARIANTS = {"baseline": (), "report": ("report",), "report+guard": ("report", "guard"),     # 최종 구성까지의 앞 단계
            "report+guard+observe": ("report", "guard", "observe"),                         # W7까지의 최종 구성 (final-1)
            # 아래는 재 보고 채택하지 않은 변형이다(맨 끝 hint2는 빼고). 비교를 다시 돌릴 수 있게 남겼고, 환경 변수로 고를 때만 켜진다
            "callers": ("callers",), "report+values": ("report", "values"), "report+notify": ("report", "notify"),
            "report+guard+observe+repair": ("report", "guard", "observe", "repair"),
            "report+guard+observe+hint": ("report", "guard", "observe", "hint"),
            "report+guard+observe+hint2": ("report", "guard", "observe", "hint2")}         # 최종 구성 (W6-9, 사용자 결정)
DEFAULT_VARIANT = "report+guard+observe+hint2"

SYSTEM = """당신은 Python 저장소의 버그를 고치는 코딩 에이전트입니다.
도구로 파일을 살펴보고, 본 코드를 고치고, 테스트로 확인하세요. tests/ 아래 파일은 고치지 않습니다.
끝낼 때는 도구를 부르지 말고 아래 두 줄로 답하세요.
상태: 해결 또는 미완료
근거: 무엇을 했고 어떻게 확인했는지"""

# 장치 callers (W6-1): 시스템 프롬프트의 둘째 줄 뒤에 넣는 한 줄
CALLERS = ("함수를 고치기 전에 그 함수를 부르는 곳을 모두 찾으세요. "
           "list_files로 파일 목록을 보고, read_file로 파일을 읽어 그 함수 이름이 나오는 곳을 찾습니다. "
           'apply_edit를 부를 때는 도구 호출 앞의 글에 "부르는 곳: "으로 시작하는 한 줄로 '
           "그 파일과 함수 이름을 모두 적으세요. "
           "부르는 곳 모두에서 동작이 바뀌어야 맞으면 그 함수를 고치고, "
           "바뀌면 안 되는 곳이 있으면 그 함수는 그대로 두고 이슈와 관련된 부르는 쪽을 고치세요.")

# 장치 values (W6-3): 같은 자리에 넣는 한 줄
VALUES = ("번호나 순서처럼 외워서 아는 값을 코드에 써야 할 때는 "
          "기억나거나 머릿속으로 계산한 숫자나 목록을 그대로 쓰지 마세요. "
          "답을 확실히 아는 예시 하나를 골라, 비교할 값을 코드가 그 예시에서 같은 식으로 계산하게 쓰세요. "
          "예를 들어 f(x) == 숫자 대신 f(x) == f(예시)로 씁니다. "
          "실행해서 출력된 번호가 기억한 번호와 다르면 기억이 틀린 것이니 출력된 번호를 쓰세요. "
          "단, 이슈나 테스트가 요구하는 값과 코드의 출력이 다르면 코드가 틀린 것이니 코드를 고치세요.")


def system_prompt(devices: tuple) -> str:
    lines = SYSTEM.split("\n")
    if "callers" in devices:
        lines.insert(2, CALLERS)
    if "values" in devices:
        lines.insert(2, VALUES)
    return "\n".join(lines)

client = OpenAI(base_url=os.environ["OPENAI_BASE_URL"], api_key=os.environ["KAU_API_KEY"],
                http_client=executor.http_client(), timeout=180)


class State(TypedDict):
    messages: Annotated[list[dict], operator.add]


def model(state: State) -> dict:
    response = client.chat.completions.create(
        model=os.environ["MODEL_NAME"], messages=state["messages"], tools=tools.TOOL_SCHEMAS,
        **executor.sampling_kwargs(extra_body={"chat_template_kwargs": {"enable_thinking": False}}))
    message = response.choices[0].message
    entry = {"role": "assistant", "content": message.content or ""}
    if message.tool_calls:
        entry["tool_calls"] = [{"id": c.id, "type": "function",
                                "function": {"name": c.function.name, "arguments": c.function.arguments}}
                               for c in message.tool_calls]
    return {"messages": [entry]}


def run_tools(state: State) -> dict:
    results = []
    for call in state["messages"][-1]["tool_calls"]:
        args = json.loads(call["function"]["arguments"] or "{}")
        reply = executor.call(call["function"]["name"], **args)
        content = reply["result"] if reply["status"] == "success" else reply["message"]
        results.append({"role": "tool", "tool_call_id": call["id"],
                        "content": json.dumps(content, ensure_ascii=False)})
    return {"messages": results}


def route(state: State) -> str:
    return "tools" if state["messages"][-1].get("tool_calls") else END


graph = StateGraph(State)
graph.add_node("model", model)
graph.add_node("tools", run_tools)
graph.add_edge(START, "model")
graph.add_conditional_edges("model", route, ["tools", END])
graph.add_edge("tools", "model")
app = graph.compile()


# ---------------------------------------------------------------- 장치 report (W6-2): 종료 보고 보장
#
# 어떤 경로로 끝나든 "상태:"와 "근거:"를 남긴다. "해결"은 코드가 통과를 확인했을 때만 받는다.
# 작업 단계의 요청은 위의 model과 같고, 다음 요청이 마지막이면 tools를 빼고 보고를 요청한다.

CONTEXT_LIMIT = 16_384      # 요청 하나의 컨텍스트 한도 (토큰)
ANSWER_TOKENS = 2_340       # 보통 답 하나의 최대 (180초 × 초당 13토큰)
REPORT_TOKENS = 300         # 두 줄 보고의 자리
CONTEXT_LAST = 13_300       # 다음 요청이 이보다 크면 보고로 넘어간다
TOOL_SECONDS_LEFT = 30      # run_tests 한 번의 한도
OMITTED = "[생략: 보고할 자리를 남기려고 루프가 뺐습니다]"


class ReportState(TypedDict):
    messages: list[dict]
    log: list[dict]             # 도구 기록 (report.py)
    size: int                   # 다음 요청의 크기 어림 (토큰)
    reply: dict                 # 마지막 응답: text, finish, calls
    reporting: bool             # 보고 요청을 보낸 뒤인가
    retried: bool               # 형식을 이미 한 번 다시 요구했는가
    why: str                    # 보고를 요청했거나 끝난 이유
    notice: str                 # 다음 보고 요청에 쓸 알림
    goto: str                   # 다음 노드
    final: tuple | None         # (상태, 근거)
    watch: guard.Guard | None   # 장치 guard의 기록. 없으면 None
    seen: observe.Observer | None       # 장치 observe의 기록. 없으면 None
    fixes: list[repair.Fix] | None      # 장치 repair가 넣은 편집. 장치가 없으면 None


def estimate(text: str) -> int:
    return len(text) // 2 + 20


def over_budget() -> str | None:
    """실행기가 다음 도구 호출이나 요청을 막을 상태인가. 막히면 보고를 남길 수 없으므로 부르기 전에 본다."""
    used = executor.usage()
    budget = used["budget"]
    if (used["tokens"] or 0) > budget["max_tokens"]:
        return "토큰"
    if used["tool_seconds"] >= budget["max_tool_seconds"]:      # usage()는 0.1초로 반올림한다
        return "도구 시간"
    if used["patch_lines"] > budget["max_patch_lines"]:
        return "patch"
    return None


def last_request(size: int) -> str | None:
    """다음 요청을 보고 요청으로 써야 하는 이유. 아직 아니면 None."""
    used = executor.usage()
    budget = used["budget"]
    if used["steps"] >= budget["max_steps"] - 1:
        return "step"
    if (used["tokens"] or 0) + size + ANSWER_TOKENS > budget["max_tokens"]:
        return "토큰"
    if size >= CONTEXT_LAST:
        return "컨텍스트"
    if used["tool_seconds"] > budget["max_tool_seconds"] - TOOL_SECONDS_LEFT:
        return "도구 시간"
    return None


def error_name(error: Exception) -> str:
    if isinstance(error, APITimeoutError):          # APIConnectionError의 하위 클래스라 먼저 본다
        return "시간 초과"
    if isinstance(error, APIStatusError):
        return f"LLM 오류 {error.status_code}"
    if isinstance(error, APIConnectionError):
        return "LLM 오류 연결"
    traceback.print_exception(error)
    return f"예외 {type(error).__name__}"


def ask(messages: list[dict], **extra) -> dict:
    """LLM 요청 하나. 응답에서 글, 끝난 이유, 도구 호출, 다음 요청의 크기를 꺼낸다."""
    response = client.chat.completions.create(
        model=os.environ["MODEL_NAME"], messages=messages, **extra,
        **executor.sampling_kwargs(extra_body={"chat_template_kwargs": {"enable_thinking": False}}))
    choice, used = response.choices[0], response.usage
    calls = [{"id": c.id, "type": "function",
              "function": {"name": c.function.name, "arguments": c.function.arguments}}
             for c in choice.message.tool_calls or []]
    size = used.prompt_tokens + used.completion_tokens if used else sum(
        estimate(json.dumps(m, ensure_ascii=False)) for m in messages)
    return {"reply": {"text": choice.message.content or "", "finish": choice.finish_reason, "calls": calls},
            "size": size}


def call_tool(name: str, args: dict, by: str) -> tuple[dict, str]:
    """도구를 부르고 (도구 기록, LLM에게 보여 줄 글)을 돌려준다."""
    reply = executor.call(name, **args)
    content = reply["result"] if reply["status"] == "success" else reply["message"]
    result = content if isinstance(content, dict) else None
    return {"name": name, "args": args, "result": result, "by": by}, json.dumps(content, ensure_ascii=False)


def checked(log: list[dict]) -> list[dict]:
    """마지막 편집 뒤의 테스트 결과가 없으면 루프가 run_tests를 한 번 부른다. step은 쓰지 않는다."""
    if report.test_state(log) != report.UNKNOWN or over_budget():
        return log
    return log + [call_tool("run_tests", {}, report.BY_LOOP)[0]]


def parsed_args(call: dict) -> dict | None:
    try:
        args = json.loads(call["function"]["arguments"] or "{}")
    except ValueError:
        return None
    return args if isinstance(args, dict) else None


# ---------------------------------------------------------------- 장치 guard (W6-5): 미검증 공용 함수 변경 되돌리기
#
# "해결"로 저장하기 전에, 테스트가 직접 부르지 않는 공용 함수가 바뀌었으면 원래 코드로 되돌리고 다시 풀게 한다.
# 작업 공간은 guard_tool.py의 apply_edit만 읽는다. 여기서는 그 기록과 executor.call만 쓰고, 되돌리는 편집 말고는 쓰지 않는다.

ROOM = 1_000                # 되돌림 글의 자리 (토큰). 되돌리기 전에 다시 풀 수 있는지 볼 때 쓴다


def can_retry(size: int) -> bool:
    """되돌린 뒤 9B가 고치고 테스트로 확인할 수 있는가."""
    used = executor.usage()
    return not over_budget() and used["budget"]["max_steps"] - used["steps"] >= guard.LEAST_STEPS and not last_request(size)


def revert(watch: guard.Guard, log: list[dict], place: guard.Place) -> str:
    """함수 하나를 원래 코드로 되돌리고 log에 적는다. 되돌리지 못하면 그 까닭을 돌려준다."""
    if place not in watch.changed:                  # 앞의 되돌리기(파일 전체)로 이미 원래와 같다
        return ""
    why = over_budget()
    if why:
        return f"{why} 예산을 넘음"
    change = watch.changed[place]
    entry, _ = call_tool("apply_edit", {"path": place[0], "old": change.old, "new": change.new}, report.BY_LOOP)
    log.append(entry)
    if (entry["result"] or {}).get("ok") and place not in watch.changed:
        return ""
    return (entry["result"] or {}).get("error_type") or "되돌린 결과가 원래와 다름"


def run_tests(log: list[dict]) -> bool:
    """루프가 테스트를 돌린다. 모두 통과했는가."""
    if over_budget():
        return False
    log.append(call_tool("run_tests", {}, report.BY_LOOP)[0])
    return report.test_state(log) == report.PASSED_BY_LOOP


def gate(state: ReportState, log: list[dict], working: bool) -> tuple[list[dict], str, str]:
    """"해결"로 저장하기 전의 관문: (log, 다음, 글). 다음은 "그대로"(움직이지 않음), "통과", "다시"(글을 보낸다),
    "끝"(글이 미완료 보고다). working: 작업 단계에서 9B가 "해결"을 쓴 때인가."""
    watch = state["watch"]
    if watch is None:
        return log, "그대로", ""
    strict, loose = watch.due()
    if not (working and can_retry(state["size"] + ROOM)):
        loose = []                                  # 다시 판단할 기회를 줄 수 없으면 지금과 똑같이 진행한다
    if not strict and not loose:
        return log, "그대로", ""
    log, items, passed = list(log), [], False
    try:
        for place in strict + loose:
            kind = guard.STRICT if place in strict else guard.LOOSE
            whole = place in watch.changed and watch.changed[place].whole
            kept = [] if kind == guard.STRICT else watch.changed_callers([place])
            failed = revert(watch, log, place)
            items.append(guard.Reverted(place, kind, whole, tuple(kept), failed))
            marks = watch.locked if kind == guard.STRICT else watch.asked
            if not failed and place not in marks:
                marks.append(place)
        if not any(item.failed for item in items):
            passed = run_tests(log)
            callers = [] if passed or report.test_state(log) == report.UNKNOWN else watch.changed_callers(strict)
            if callers:                             # 되돌린 함수에 맞춰 고친 호출처도 되돌린다 (엄격만)
                undone = [place for place in callers if not revert(watch, log, place)]
                items = [item._replace(callers=tuple(place for place in undone if place in watch.targets[item.place]))
                         if item.kind == guard.STRICT else item for item in items]
                passed = run_tests(log)
    except Exception as error:
        why = error_name(error)
        items = items or [guard.Reverted(place, guard.STRICT, False, (), why) for place in (strict or loose)]
        items = [item._replace(failed=item.failed or why) for item in items]
    watch.done += items
    failed = any(item.failed for item in items)
    if passed and not failed:
        return log, "통과", guard.notice(items)
    if working and not failed and report.test_state(log) == report.FAILED:
        text = guard.message(watch, items, report.counts_text(log), report.failures(log))
        if can_retry(state["size"] + estimate(text)):
            return log, "다시", text
    text = report.reverted(log, guard.cause(watch, items))
    return log, "끝", report.with_facts(text, guard.facts(watch, items))


def with_guard_facts(state: ReportState, text: str) -> str:
    """저장할 보고에 되돌린 함수를 적는다. 되돌린 것이 없으면 그대로다."""
    return report.with_facts(text, guard.facts(state["watch"]))


def relock(watch: guard.Guard | None, log: list[dict], notes: list) -> None:
    """9B의 편집이 잠긴 함수를 다시 바꿨으면 그 자리에서 되돌린다."""
    for place in watch.broken() if watch else []:
        whole = place in watch.changed and watch.changed[place].whole
        if not revert(watch, log, place):
            notes.append((place, whole))


# ---------------------------------------------------------------- 장치 observe (W6-6): 실행 값 알림
#
# 9B가 고친 뒤에도 테스트가 실패하면, 9B가 새로 쓴 비교식의 실제 값을 재서 알린다. 고치는 것은 9B가 한다.
# 값을 찍는 줄을 넣고, 테스트를 돌리고, 빼고, 다시 테스트를 돌린다. 모두 executor.call이고 trace에 남는다. log에는 넣지 않는다.

MEASURE_SECONDS = 95        # 남은 도구 시간이 이보다 적으면 재지 않는다: 테스트 30 × 3(재기, 뺀 뒤, 9B의 다음) + 편집 5


def tests_failed(log: list[dict], start: int) -> str:
    """9B가 고친 뒤 이번 응답에서 부른 run_tests가 실패했고 그 뒤에 바뀐 파일이 없으면 그 출력. 아니면 ""."""
    last = report._last_tests(log)
    if last is None or last < start or log[last]["by"] != report.BY_LLM or report.test_state(log) != report.FAILED:
        return ""
    if not any(report._changed(entry) for entry in report._edits(log[:last])):
        return ""
    result = log[last]["result"] or {}
    output = result.get("output") or ""
    return output if result.get("ok") and result.get("failed") and observe.named_failure(output) else ""


def can_measure(seen: observe.Observer, plan: observe.Plan) -> bool:
    """찍는 줄을 넣은 채로 예산을 넘지 않는가. 넘으면 실행기가 그 자리에서 실행을 끝내 줄이 제출 코드에 남는다."""
    used = executor.usage()
    budget = used["budget"]
    added = observe.patch_lines(seen.original, plan.files) - observe.patch_lines(seen.original, seen.now)
    return (not over_budget() and budget["max_tool_seconds"] - used["tool_seconds"] >= MEASURE_SECONDS
            and used["patch_lines"] + added <= budget["max_patch_lines"])


def probe_call(name: str, args: dict) -> dict:
    """재는 데 쓰는 도구 호출의 결과. 예외가 나도 넣은 줄을 빼야 하므로 멈추지 않는다."""
    try:
        return call_tool(name, args, report.BY_LOOP)[0]["result"] or {}
    except Exception:
        traceback.print_exc()
        return {}


def take_out(seen: observe.Observer, plan: observe.Plan, before: dict[str, str]) -> list[str]:
    """넣은 줄을 뺀다. 재기 전과 글이 다른 파일은 파일째 되돌린다. 그래도 다른 파일을 돌려준다."""
    for path, old, new in plan.edits:
        probe_call("apply_edit", {"path": path, "old": new, "new": old})
    for path in before:
        if seen.now[path] != before[path]:
            probe_call("apply_edit", {"path": path, "old": seen.now[path], "new": before[path]})
    return [path for path in before if seen.now[path] != before[path]]


def measure(state: ReportState, log: list[dict], start: int) -> tuple[str, str, list[str]]:
    """조건이 맞으면 실행 값을 잰다. (알릴 글, 보고 요청 앞에 붙일 글, 찍는 줄을 빼지 못한 파일). 알릴 것이 없으면 글은 ""."""
    seen, output = state["seen"], tests_failed(log, start)
    if seen is None or not output:
        return "", "", []
    try:
        plan = seen.plan(state["watch"].locked if state["watch"] else [])
        if plan is None or not can_measure(seen, plan):
            return "", "", []
    except Exception:               # 분석이 실패하면 재지 않는다. 아직 아무것도 넣지 않았다
        traceback.print_exc()
        return "", "", []
    before = dict(seen.now)
    seen.measured.append(before)
    seen.measuring = True
    put = [probe_call("apply_edit", {"path": path, "old": old, "new": new}).get("ok") for path, old, new in plan.edits]
    tests = probe_call("run_tests", {}) if all(put) else {}
    left = take_out(seen, plan, before)
    seen.measuring = False
    if left:
        return "", "", left
    after = probe_call("run_tests", {})         # 실행기가 기억하는 "마지막 run_tests 때의 파일"을 뺀 뒤의 것으로 둔다
    if any(observe.failed_tests(result.get("output") or "") != observe.failed_tests(output) for result in (tests, after)):
        print("[실행 값] 테스트 결과가 재기 전과 달라 값을 쓰지 않음", file=sys.stderr)
        return "", "", []
    count = len(seen.rounds)
    try:
        seen.add(plan, tests["output"])
        text = seen.notice()
        return text, seen.notice(last=True) if text else "", []
    except Exception:               # 글을 만들지 못하면 보내지도 보고에 적지도 않는다. 코드는 이미 재기 전과 같다
        traceback.print_exc()
        del seen.rounds[count:]
        return "", "", []


def stuck(log: list[dict], left: list[str]) -> str:
    """찍는 줄을 빼지 못했을 때의 미완료 보고."""
    return (f"상태: 미완료\n근거: [루프 보고: 실행 값] 실패한 테스트: {report.failed_names(log)}. 막힌 원인: 루프가 값을 재려고 넣은 줄을 "
            f"{', '.join(left)}에서 빼지 못함. 시도한 수정: {report.edits_text(log)}.")


# ---------------------------------------------------------------- 장치 repair (W6-7): 편집 보정
#
# 9B의 apply_edit가 파일과 공백이나 역슬래시만 달라 실패했으면, 루프가 파일의 글자로 맞춰 같은 편집을 넣는다.
# 파일의 지금 글은 장치 observe의 기록(seen.now)에서 본다. 넣은 편집은 9B의 편집으로 다룬다.


def mend(state: ReportState, log: list[dict]) -> repair.Fix | None:
    """방금 실패한 9B의 apply_edit를 글자만 맞춰 다시 넣고 log에 적는다. 넣지 않았으면 None."""
    entry, seen, fixes = log[-1], state["seen"], state["fixes"]
    if (fixes is None or seen is None or seen.original is None or entry["name"] != "apply_edit"
            or (entry["result"] or {}).get("error_type") != "not_found"):
        return None
    args = entry["args"]
    try:
        path = repair.workspace_path(args["path"])
        if path not in seen.now:
            return None
        fix = repair.fix(path, seen.now[path], args["old"], args["new"])
        if not fix.fits or over_budget():
            return None
        used = executor.usage()     # 넣은 편집으로 patch 한도를 넘으면 루프 때문에 실행이 끝난다
        added = observe.patch_lines(seen.original, {**seen.now, path: fix.after}) - observe.patch_lines(seen.original, seen.now)
        if used["patch_lines"] + added > used["budget"]["max_patch_lines"]:
            return None
    except Exception:               # 분석이 실패하면 보정하지 않는다. 아직 아무것도 넣지 않았다
        traceback.print_exc()
        return None
    done, _ = call_tool("apply_edit", {"path": args["path"], "old": fix.old, "new": fix.new}, report.BY_LLM)
    if not (done["result"] or {}).get("ok"):
        return None
    log.append({**done, "repaired": True})
    fixes.append(fix)
    return fix


def work(state: ReportState) -> dict:
    """작업 단계의 요청. 기준선의 model과 같은 요청이다."""
    try:
        answer = ask(state["messages"], tools=tools.TOOL_SCHEMAS)
    except Exception as error:
        why = error_name(error)
        return {"why": why, "goto": "ask_report" if why == "시간 초과" else "close"}
    reply = answer["reply"]
    if reply["finish"] == "length" or not reply["calls"] or any(parsed_args(c) is None for c in reply["calls"]):
        return {**answer, "goto": "judge"}
    entry = {"role": "assistant", "content": reply["text"], "tool_calls": reply["calls"]}
    return {**answer, "messages": state["messages"] + [entry], "goto": "tools"}


def act(state: ReportState) -> dict:
    """LLM이 부른 도구를 차례로 실행하고, 다음 요청이 마지막인지 본다."""
    messages, log, size = list(state["messages"]), list(state["log"]), state["size"]
    why, notes, mended = None, [], []
    try:
        for call in state["reply"]["calls"]:
            why = over_budget()
            if why:
                break
            entry, content = call_tool(call["function"]["name"], parsed_args(call), report.BY_LLM)
            log.append(entry)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
            size += estimate(content)
            fix = mend(state, log)
            relock(state["watch"], log, notes)
            if fix:
                mended.append((fix, state["seen"].now[fix.path] == fix.after))      # 잠금이 되돌렸으면 거짓
        why = why or over_budget()
    except Exception as error:
        why = error_name(error)
    done = {"messages": messages, "log": log, "size": size, "retried": False}
    if why:
        return {**done, "why": why, "goto": "close"}
    values, short, left = measure(state, log, len(state["log"]))
    if left:
        return {**done, "final": ("미완료", with_guard_facts(state, stuck(log, left))), "goto": "close"}
    text = guard.lock_message(list(dict.fromkeys(place for place, _ in notes)), any(whole for _, whole in notes)) if notes else ""
    text, short = ("\n\n".join(filter(None, [*(say(*item) for item in mended), text, more]))
                   for say, more in ((repair.message, values), (repair.fact, short)))
    size += estimate(text) if text else 0
    why = last_request(size)
    if text and not why:
        done["messages"] = messages + [{"role": "user", "content": text}]
    return {**done, "size": size, "why": why or "", "notice": short if why else "", "goto": "ask_report" if why else "model"}


def shortened(messages: list[dict], size: int) -> tuple[list[dict], int]:
    """보고 요청이 컨텍스트 한도를 넘을 것 같으면 마지막 응답의 도구 결과를 뺀다."""
    if size + REPORT_TOKENS <= CONTEXT_LIMIT:
        return messages, size
    start = max((i for i, m in enumerate(messages) if m.get("tool_calls")), default=len(messages))
    out = []
    for index, message in enumerate(messages):
        if index > start and message["role"] == "tool":
            size -= estimate(message["content"]) - estimate(OMITTED)
            message = {**message, "content": OMITTED}
        out.append(message)
    return out, size


def ask_report(state: ReportState) -> dict:
    """보고 요청(경로 B)과 보고 단계의 재요구(경로 C). tools를 뺀다."""
    log, notice = checked(state["log"]), state["notice"]
    if report.test_state(log) == report.PASSED:
        log, move, text = gate(state, log, False)
        if move == "끝":
            return {"log": log, "final": ("미완료", text), "goto": "close"}
        notice = "\n".join(filter(None, [notice, text]))
    why = over_budget()
    if why:
        return {"log": log, "why": why, "goto": "close"}
    text = notice if state["reporting"] else report.request_message(log, state["why"], notice)
    messages, _ = shortened(state["messages"] + [{"role": "user", "content": text}], state["size"] + estimate(text))
    done = {"messages": messages, "log": log, "notice": "", "reporting": True}
    try:
        return {**done, **ask(messages), "goto": "judge"}
    except Exception as error:
        return {**done, "why": error_name(error), "goto": "close"}


def with_answer(state: ReportState) -> list[dict]:
    """받은 글을 대화에 붙인다. 빈 글과 잘린 글은 붙이지 않는다. 깨진 도구 호출도 글만 붙인다."""
    reply = state["reply"]
    if not reply["text"] or reply["finish"] == "length":
        return state["messages"]
    return state["messages"] + [{"role": "assistant", "content": reply["text"]}]


def next_turn(state: ReportState, log: list[dict], notice: tuple[str, str]) -> dict:
    """작업 단계에서 알림을 보내고 잇는다. 다음이 마지막 요청이면 알림의 사실 문장만 보고 요청 앞에 붙인다."""
    done = {"log": log, "messages": with_answer(state)}
    why = over_budget()
    if why:
        return {**done, "why": why, "goto": "close"}
    fact, rest = notice
    size = state["size"] + estimate(fact + rest)
    why = last_request(size)
    if why:
        return {**done, "why": why, "notice": fact, "goto": "ask_report"}
    return {**done, "messages": done["messages"] + [{"role": "user", "content": fact + rest}], "size": size,
            "goto": "model"}


def ask_again(state: ReportState, kind: str) -> dict:
    """형식에 안 맞는 답(경로 C, D의 JSON): 한 번만 다시 요구한다."""
    if state["retried"]:
        return {"why": "형식", "goto": "close"}
    if not state["reporting"]:
        return {**next_turn(state, state["log"], report.format_notice(kind)), "retried": True}
    used = executor.usage()
    if over_budget() or used["steps"] >= used["budget"]["max_steps"]:
        return {"why": "형식", "goto": "close"}
    return {"messages": with_answer(state), "notice": report.format_message(state["log"], kind), "retried": True,
            "goto": "ask_report"}


def judge(state: ReportState) -> dict:
    """도구 호출이 없거나 읽을 수 없는 답을 가른다 (경로 A1, A2, C, D의 JSON)."""
    reply, log, reporting = state["reply"], state["log"], state["reporting"]
    if reply["finish"] == "length":
        return ask_again(state, "잘림")
    if reply["calls"] and not reporting:
        return ask_again(state, "JSON")
    said = report.said_status(reply["text"])
    if said is None:
        return ask_again(state, "답")
    if said == "해결" and not reporting:
        log, move, text = gate(state, log, True)
        if move == "다시":
            return {"log": log, "messages": with_answer(state) + [{"role": "user", "content": text}],
                    "size": state["size"] + estimate(text), "goto": "model"}
        if move == "끝":
            return {"log": log, "final": ("미완료", text), "goto": "close"}
    just_run = report.test_state(log) == report.UNKNOWN
    log = checked(log)
    if said == "미완료":
        text = report.unresolved(log, state["why"] if reporting else None, reply["text"])
        return {"log": log, "final": ("미완료", with_guard_facts(state, text)), "goto": "close"}
    tests = report.test_state(log)
    if tests == report.PASSED or (tests == report.PASSED_BY_LOOP and not reporting):
        return {"log": log, "final": ("해결", with_guard_facts(state, reply["text"])), "goto": "close"}
    if reporting:
        text = report.unresolved(log, state["why"])
        return {"log": log, "final": ("미완료", with_guard_facts(state, text)), "goto": "close"}
    return next_turn(state, log, report.tests_notice(log, just_run))


def close(state: ReportState) -> dict:
    """받은 보고가 없으면 루프가 쓴다 (경로 E, F)."""
    if state["final"]:
        return {}
    log = checked(state["log"])
    if report.test_state(log) == report.PASSED:
        log, move, text = gate(state, log, False)
        if move == "끝":
            return {"log": log, "final": ("미완료", text)}
    if report.test_state(log) == report.PASSED:
        return {"log": log, "final": ("해결", with_guard_facts(state, report.resolved(log, state["why"])))}
    return {"log": log, "final": ("미완료", with_guard_facts(state, report.unresolved(log, state["why"])))}


def report_graph():
    built = StateGraph(ReportState)
    for name, node in (("model", work), ("tools", act), ("judge", judge), ("ask_report", ask_report),
                       ("close", close)):
        built.add_node(name, node)
    built.add_edge(START, "model")
    for name, targets in (("model", ["tools", "judge", "ask_report", "close"]),
                          ("tools", ["model", "ask_report", "close"]),
                          ("judge", ["model", "ask_report", "close"]),
                          ("ask_report", ["judge", "close"])):
        built.add_conditional_edges(name, lambda state: state["goto"], targets)
    built.add_edge("close", END)
    return built.compile()


def run_with_report(messages: list[dict], watch: guard.Guard | None = None, seen: observe.Observer | None = None,
                    fixes: list[repair.Fix] | None = None) -> tuple[str, str]:
    state = {"messages": messages, "log": [], "size": 0, "reply": {}, "reporting": False, "retried": False,
             "why": "", "notice": "", "goto": "", "final": None, "watch": watch, "seen": seen,
             "fixes": fixes}
    try:
        for state in report_graph().stream(state, {"recursion_limit": 200}, stream_mode="values"):
            pass
    except Exception as error:      # 노드에서 잡지 못한 예외. 마지막으로 끝난 노드까지의 기록으로 보고를 쓴다
        why = error_name(error)
        try:
            state = {**state, **close({**state, "why": why, "final": None})}
        except Exception as again:
            state = {"final": ("미완료", f"상태: 미완료\n근거: [루프 보고: {error_name(again)}] {report.ending(why)}.")}
    status, text = state["final"]
    try:
        text = report.with_facts(text, seen.facts()) if seen and status == "미완료" else text
    except Exception:
        traceback.print_exc()
    return status, report.with_facts(text, repair.facts(fixes))


def main(problem: str) -> None:
    variant = os.environ.get("AGENT_VARIANT") or DEFAULT_VARIANT
    if variant not in VARIANTS:
        sys.exit(f"AGENT_VARIANT의 값을 알 수 없습니다: {variant}. 쓸 수 있는 값: {', '.join(VARIANTS)}")
    executor.start(problem)
    issue = (executor.PROBLEMS / problem / "issue.md").read_text(encoding="utf-8")
    edit, watch, seen = tools.edit_once, None, None
    if "notify" in VARIANTS[variant]:
        edit = notify_tool.with_call_sites(tools.edit_once)
    if "guard" in VARIANTS[variant]:
        watch = guard.Guard()
        edit = guard_tool.with_guard(tools.edit_once, watch)
    if "observe" in VARIANTS[variant]:
        seen = observe.Observer(issue)
        edit = observe_tool.with_observe(edit, tools.edit_once, seen)
    if "hint" in VARIANTS[variant]:
        edit = hint_tool.with_hint(edit)
    if "hint2" in VARIANTS[variant]:
        edit = hint2_tool.with_hint2(edit)      # not_found는 W6-8의 글, multiple_matches는 W6-9의 글
    tools.use(edit)         # 등록하는 것은 어느 변형이든 tools.py의 함수 4개다
    executor.register(variant=variant, list_files=tools.list_files, read_file=tools.read_file,
                      apply_edit=tools.apply_edit, run_tests=tools.run_tests)
    messages = [{"role": "system", "content": system_prompt(VARIANTS[variant])},
                {"role": "user", "content": "다음 이슈를 해결하세요.\n\n" + issue}]
    status = reason = None
    try:
        if "report" in VARIANTS[variant]:
            status, reason = run_with_report(messages, watch, seen, [] if "repair" in VARIANTS[variant] else None)
        else:
            final = app.invoke({"messages": messages}, {"recursion_limit": 200})
            text = final["messages"][-1]["content"]
            match = re.search(r"상태\s*:\s*(해결|미완료)", text)
            if match:
                status, reason = match.group(1), text
    except executor.BudgetExceeded:
        pass    # 실행기가 이미 finish를 했다. 아래 finish는 저장된 결과를 돌려준다
    finally:
        executor.finish(status=status, reason=reason)


if __name__ == "__main__":
    main(sys.argv[1])
