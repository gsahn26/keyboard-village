"""Claude를 부르지 않고 상한과 점검이 코드로 지켜지는지 본다: python test_team.py"""
import threading
import time

import graph
from checks import find_problems

ORDER = {"hero": "도곡이", "look": "키보드", "sound": "도곡", "story": "소리를 찾는다", "pages": 5}
USAGE = {"calls": 1, "tokens": 10, "usd": 0.0}


def fake(broken):
    """broken(페이지 번호)가 돌려주는 문장을 쓰는 가짜 모델. 몇 명이 동시에 일했는지도 센다."""
    seen = {"now": 0, "most": 0, "worker": 0, "flow": 0}
    lock = threading.Lock()

    def ask(system, text, shape, max_tokens=0):
        if shape is graph.Plan:
            scene = graph.Scene(role="역할", summary="요약", place="숲", time="밤")
            return graph.Plan(title="책", hero_look="작다", hero_nature="밝다", plot="줄거리", scenes=[scene] * 5), USAGE
        if shape is graph.Flow:
            seen["flow"] += 1
            return graph.Flow(fixes=[graph.Fix(page=n, reason="어색하다") for n in (1, 2, 3, 4)]), USAGE
        with lock:
            seen["worker"] += 1
            seen["now"] += 1
            seen["most"] = max(seen["most"], seen["now"])
        time.sleep(.05)
        with lock:
            seen["now"] -= 1
        n = int(text.split("[내 페이지] ")[1].split("쪽")[0])
        sentence = broken(n)
        if sentence is None:
            raise RuntimeError("연결 실패")
        return graph.Page(sentence=sentence, picture="도곡이", characters=["도곡이"], mood="기쁨"), USAGE
    return ask, seen


def test_retry_once():
    graph.ask, seen = fake(lambda n: "가" * 60 if n == 5 else f"쪽{n} 이야기{n} 좋아요{n}")
    s = graph.run(ORDER)
    assert seen["most"] == 5, "워커 다섯이 동시에 일해야 한다"
    again = sorted(d["page"] for d in s["drafts"] if d["round"])
    assert again == [1, 2, 5], "흐름은 2쪽까지, 코드 점검은 걸린 쪽만 다시 맡긴다"
    assert max(d["round"] for d in s["drafts"]) == 1 and seen["flow"] == 1, "계속 틀려도 한 번만 다시 맡긴다"
    assert s["reviews"][-1]["found"]["5"][0]["kind"] == "length", "남은 문제는 숨기지 않고 기록한다"
    assert s["usage"]["calls"] == 1 + 5 + 1 + 3


def test_one_worker_fails():
    graph.ask, _ = fake(lambda n: None if n == 3 else f"쪽{n} 이야기{n} 좋아요{n}")
    s = graph.run(ORDER)
    assert len(s["book"]["pages"]) == 5 and "비어" in s["book"]["pages"][2]["sentence"]


def test_page_limit():
    for n in (3, 11):
        try:
            graph.begin({**ORDER, "pages": n})
        except ValueError:
            continue
        raise AssertionError("쪽 수 상한이 지켜지지 않았다")


def test_checks():
    page = lambda n, s, pic="도곡이": {"page": n, "sentence": s, "picture": pic, "characters": ["도곡이"]}
    found = find_problems([page(1, "어느 날 아침 소리가 사라졌어요."), page(2, "어느 날 숲에 갔어요."),
                           page(3, "가" * 41), page(4, "달이 떴어요.", "도고기")], "도곡이")
    assert {n: [k for k, _ in bad] for n, bad in found.items()} == {2: ["repeat"], 3: ["length"], 4: ["name"]}


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("통과", name)
