"""그림동화 에이전트 팀 (LangGraph, 오케스트레이터-워커).

plan        코디네이터가 줄거리, 주인공 설정, 장면별 과제를 정한다
worker      페이지마다 한 명씩 동시에 문장 한 줄과 그림 설명을 쓴다 (Send)
review      코드가 이름, 길이, 반복을 검사하고 코디네이터가 흐름을 본다
synthesize  페이지를 순서대로 한 권으로 묶는다
"""
import json
import operator
import sys
import time
from typing import Annotated, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import BaseModel, Field

from checks import MAX_LEN, find_problems
from llm import MODEL, ask, total

# 모델에게 부탁하지 않고 코드로 막는 것
MIN_PAGES, MAX_PAGES = 4, 10
MAX_RETRY = 1       # 다시 맡기기는 한 번만
MAX_FLOW_FIXES = 2  # 흐름이 어색하다고 다시 맡길 수 있는 페이지 수


class Scene(BaseModel):
    role: str = Field(description="이 장면이 이야기에서 맡은 역할. 워커가 이것만 보고 쓸 수 있게 구체적으로")
    summary: str = Field(description="장면 요약 한 문장. 앞뒤 장면의 워커에게 준다")
    place: Literal["마을", "숲", "언덕", "바닷가", "동굴", "하늘"]
    time: Literal["아침", "낮", "노을", "밤"]


class Plan(BaseModel):
    title: str = Field(description="동화 제목")
    hero_look: str = Field(description="주인공의 외형. 모든 페이지의 그림에 똑같이 쓸 짧은 설명")
    hero_nature: str = Field(description="주인공의 성격과 말투 한 문장")
    plot: str = Field(description="전체 줄거리 세 문장 이내")
    scenes: list[Scene]


class Page(BaseModel):
    sentence: str = Field(description=f"동화 문장 한 줄. 띄어쓰기와 문장부호를 포함해 {MAX_LEN}자 이내")
    picture: str = Field(description="그림 설명 한 줄. 주인공 이름과 외형을 넣는다")
    characters: list[str] = Field(description="이 장면에 나오는 등장인물 이름")
    mood: Literal["기쁨", "슬픔", "놀람", "평온"] = Field(description="이 문장에서 주인공이 느끼는 기분. 그림의 표정이 된다")


class Fix(BaseModel):
    page: int
    reason: str = Field(description="무엇을 어떻게 고칠지 한 문장")


class Flow(BaseModel):
    fixes: list[Fix]


class State(TypedDict, total=False):
    order: dict
    t0: float
    plan: dict
    drafts: Annotated[list, operator.add]  # 다시 맡긴 결과도 덮어쓰지 않고 함께 남긴다
    todo: list
    retries: int
    reviews: Annotated[list, operator.add]
    log: Annotated[list, operator.add]     # 코디네이터가 일한 기록
    book: dict


PLAN_PROMPT = """너는 어린이 그림동화 팀의 코디네이터다. 주문을 읽고 이야기를 페이지(장면)별 과제로 나눈다.
- scenes의 개수는 주문한 페이지 수와 정확히 같아야 한다.
- 워커는 서로의 글을 보지 못하고 자기 장면의 과제만 본다. 역할이 겹치지 않게, 사건이 이어지게 나눈다.
- 처음에는 문제가 생기고, 가운데에서 애쓰고, 마지막에는 풀린다.
- 무섭거나 폭력적인 내용은 넣지 않는다. 모두 한국어로 쓴다."""

WORKER_PROMPT = f"""너는 어린이 그림동화 작가다. 맡은 한 페이지만 쓴다.
- 문장은 한 줄, {MAX_LEN}자 이내. 5~7세 아이에게 소리 내어 읽어 주는 말투(~어요, ~했어요)로 쓴다.
- 맡은 장면만 쓴다. 앞뒤 장면의 사건을 미리 말하거나 되풀이하지 않는다.
- 주인공 이름을 바꾸거나 줄이지 않는다. 그림 설명과 등장인물 목록에 이름을 그대로 넣는다."""

FLOW_PROMPT = f"""너는 어린이 그림동화 팀의 코디네이터다. 워커들이 따로 쓴 페이지를 순서대로 읽고 흐름과 말투를 본다.
- 아이가 듣다가 이야기를 놓칠 만큼 끊기거나, 말투가 혼자 다른 페이지만 고른다. 많아야 {MAX_FLOW_FIXES}쪽.
- 취향 차이는 고르지 않는다. 괜찮으면 fixes를 비운다."""


def since(state):
    return round(time.time() - state["t0"], 2)


def order_text(o):
    return f"[주인공] {o['hero']} - {o['look']}\n[잃어버린 소리] {o['sound']}\n[이야기] {o['story']}\n[페이지 수] {o['pages']}"


def latest(drafts):
    """페이지마다 가장 나중에 쓴 원고만 고른다."""
    best = {}
    for d in drafts:
        if d.get("error") is None and d["round"] >= best.get(d["page"], d)["round"]:
            best[d["page"]] = d
    return [best[n] for n in sorted(best)]


def plan(state):
    start, order, used = since(state), state["order"], []
    for _ in range(2):  # 장면 수가 틀리면 한 번만 다시 부탁한다
        p, usage = ask(PLAN_PROMPT, order_text(order), Plan)
        used.append(usage)
        if len(p.scenes) == order["pages"]:
            break
    else:
        raise RuntimeError("장면을 페이지 수에 맞게 나누지 못했어요. 다시 해 주세요.")
    return {"plan": p.model_dump(), "retries": 0,
            "todo": [{"page": i + 1, "round": 0, "fix": None} for i in range(order["pages"])],
            "log": [{"who": "기획", "start": start, "end": since(state), "usage": total(used)}]}


def hand_out(state):
    """과제마다 워커를 하나씩 동시에 띄운다. 맡길 것이 없으면 묶으러 간다."""
    if not state["todo"]:
        return "synthesize"
    return [Send("worker", {"order": state["order"], "plan": state["plan"], "t0": state["t0"], "task": t})
            for t in state["todo"]]


def brief(order, plan, task):
    scenes, i = plan["scenes"], task["page"] - 1
    text = (f"[줄거리] {plan['plot']}\n[주인공] {order['hero']} - {plan['hero_look'].rstrip('.')}. {plan['hero_nature']}\n"
            f"[내 페이지] {i + 1}쪽 / 전체 {len(scenes)}쪽\n"
            f"[내 장면] {scenes[i]['role']} (장소: {scenes[i]['place']}, 때: {scenes[i]['time']})\n"
            f"[앞 장면] {scenes[i - 1]['summary'] if i else '없음. 첫 페이지다'}\n"
            f"[뒤 장면] {scenes[i + 1]['summary'] if i + 1 < len(scenes) else '없음. 마지막 페이지다'}")
    if task["fix"]:
        text += f"\n[지난번 문장] {task['old'] or '없음'}\n[고칠 점] {task['fix']}"
    return text


def worker(job):
    task, start = job["task"], since(job)
    text = brief(job["order"], job["plan"], task)
    out = {"page": task["page"], "round": task["round"], "brief": text, "error": None, "start": start}
    try:
        page, usage = ask(WORKER_PROMPT, text, Page)
        out.update(page.model_dump(), usage=usage)
    except RuntimeError as e:  # 한 명이 실패해도 나머지 페이지는 살린다
        out.update(error=str(e), usage={"calls": 1, "tokens": 0, "usd": 0.0})
    return {"drafts": [out | {"end": since(job)}]}


def review(state):
    start, order, pages = since(state), state["order"], latest(state["drafts"])
    first, usage = state["retries"] < MAX_RETRY, {"calls": 0, "tokens": 0, "usd": 0.0}
    found = {n: [{"kind": k, "text": t} for k, t in bad] for n, bad in find_problems(pages, order["hero"]).items()}
    have = {p["page"]: p for p in pages}
    for n in range(1, order["pages"] + 1):
        if n not in have:
            found[n] = [{"kind": "missing", "text": "원고가 오지 않았다. 처음부터 쓴다"}]
    if first and have:  # 흐름은 코드로 셀 수 없어 코디네이터가 한 번만 본다
        story = "\n".join(f"{p['page']}쪽: {p['sentence']}" for p in pages)
        try:
            flow, usage = ask(FLOW_PROMPT, f"[줄거리] {state['plan']['plot']}\n\n{story}", Flow)
            for f in [f for f in flow.fixes if f.page in have][:MAX_FLOW_FIXES]:
                found.setdefault(f.page, []).append({"kind": "flow", "text": f.reason})
        except RuntimeError:
            pass  # 흐름 점검이 실패해도 코드 점검 결과로 이어 간다
    todo = [{"page": n, "round": state["retries"] + 1, "old": have[n]["sentence"] if n in have else "",
             "fix": " / ".join(b["text"] for b in bad)} for n, bad in sorted(found.items())] if first else []
    return {"todo": todo, "retries": state["retries"] + 1,
            "reviews": [{"round": state["retries"], "found": {str(n): found[n] for n in sorted(found)}}],
            "log": [{"who": "점검", "start": start, "end": since(state), "usage": usage}]}


def synthesize(state):
    start, pages = since(state), {p["page"]: p for p in latest(state["drafts"])}
    book = []
    for i, scene in enumerate(state["plan"]["scenes"], 1):  # 문장은 고쳐 쓰지 않으므로 내용이 바뀔 일이 없다
        p = pages.get(i) or {"sentence": "이 쪽은 아직 비어 있어요.", "picture": "", "characters": [], "mood": "평온"}
        book.append({"page": i, **{k: p[k] for k in ("sentence", "picture", "characters", "mood")},
                     **{k: scene[k] for k in ("place", "time")}})
    return {"book": {"title": state["plan"]["title"], "pages": book},
            "log": [{"who": "종합", "start": start, "end": since(state), "usage": total([])}]}


builder = StateGraph(State)
for node in (plan, worker, review, synthesize):
    builder.add_node(node.__name__, node)
builder.add_edge(START, "plan")
builder.add_conditional_edges("plan", hand_out, ["worker", "synthesize"])
builder.add_edge("worker", "review")
builder.add_conditional_edges("review", hand_out, ["worker", "synthesize"])
builder.add_edge("synthesize", END)
team = builder.compile()


def begin(order):
    if not MIN_PAGES <= order["pages"] <= MAX_PAGES:
        raise ValueError(f"페이지 수는 {MIN_PAGES}~{MAX_PAGES}이어야 한다")
    return {"order": order, "t0": time.time()}


def run(order):
    s = team.invoke(begin(order))
    s["usage"] = total([d["usage"] for d in s["drafts"]] + [x["usage"] for x in s["log"]])
    s["sec"] = s["log"][-1]["end"]
    return s


if __name__ == "__main__":
    wanted = sys.argv[1] if len(sys.argv) > 1 else "shwit"
    order = next(o for o in json.load(open("data/inputs.json", encoding="utf-8")) if o["id"] == wanted)
    s = run(order)
    print(MODEL, s["usage"], f"{s['sec']}초\n<{s['book']['title']}>")
    for p in s["book"]["pages"]:
        print(f"{p['page']}. {p['sentence']} ({len(p['sentence'])}자, {p['place']}/{p['time']}/{p['mood']})")
    for r in s["reviews"]:
        print("점검", r["round"], json.dumps(r["found"], ensure_ascii=False))
    print("워커", [(d["page"], d["round"], d["start"], d["end"]) for d in s["drafts"]])
