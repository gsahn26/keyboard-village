"""팀과 단일 에이전트를 같은 입력으로 두 번씩 돌려 비교한다.

단일 에이전트의 호출 예산은 같은 회차에 팀이 실제로 쓴 호출 횟수다.
실행하면 output/runs.json(전체 기록)과 output/compare.md(표와 원고)를 쓴다.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import baseline
import graph
from checks import count
from llm import MODEL

HERE = Path(__file__).parent
RUNS = 2


def measure(pages, order, usage, sec):
    return {**count(pages, order["hero"]), "pages": len(pages), "sec": sec, **usage}


def one_input(order):
    rows = []
    for n in range(1, RUNS + 1):
        team = graph.run(order)
        first = [d for d in team["drafts"] if d["round"] == 0 and not d["error"]]
        rows.append({"input": order["id"], "run": n, "who": "팀", "title": team["book"]["title"],
                     "pages": team["book"]["pages"], "before": count(first, order["hero"]),
                     "again": sum(d["round"] > 0 for d in team["drafts"]),
                     "m": measure(team["book"]["pages"], order, team["usage"], team["sec"]), "state": team})
        solo = baseline.run(order, budget=team["usage"]["calls"])
        rows.append({"input": order["id"], "run": n, "who": "단일", "title": solo["title"], "pages": solo["pages"],
                     "again": solo["usage"]["calls"] - 1, "m": measure(solo["pages"], order, solo["usage"], solo["sec"])})
        print(order["id"], n, "끝", flush=True)
    return rows


def report(rows):
    out = [f"# 비교 결과 ({MODEL}, 입력마다 {RUNS}번)", "",
           "| 입력 | 회차 | 방식 | 이름 오류 | 길이 초과 | 반복 | 다시 쓴 횟수 | 호출 | 토큰 | 시간(초) | 비용(달러) |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        m = r["m"]
        out.append(f"| {r['input']} | {r['run']} | {r['who']} | {m['name']} | {m['length']} | {m['repeat']} | {r['again']} "
                   f"| {m['calls']} | {m['tokens']:,} | {m['sec']:.1f} | {m['usd']:.4f} |")
    for r in rows:
        out += ["", f"## {r['input']} {r['run']}회 {r['who']}: {r['title']}", ""]
        out += [f"{p['page']}. {p['sentence']}" for p in r["pages"]]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    orders = json.loads((HERE / "data/inputs.json").read_text(encoding="utf-8"))
    if len(sys.argv) > 1:
        orders = [o for o in orders if o["id"] in sys.argv[1:]]
    with ThreadPoolExecutor(3) as pool:
        rows = [r for part in pool.map(one_input, orders) for r in part]
    (HERE / "output/runs.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "output/compare.md").write_text(report(rows), encoding="utf-8")
    print(report(rows))
