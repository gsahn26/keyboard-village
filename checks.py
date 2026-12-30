"""코드로 셀 수 있는 점검. 팀의 점검 노드와 비교 실험이 같은 함수를 쓴다."""
import re

MAX_LEN = 40  # 동화 문장 한 줄의 글자 수


def words(text):
    return re.sub(r"[^\w\s]", " ", text).split()


def find_problems(pages, hero):
    """페이지마다 걸린 문제를 {페이지 번호: [(종류, 설명), ...]}로 돌려준다."""
    found, starts, phrases = {}, {}, {}
    for p in sorted(pages, key=lambda p: p["page"]):
        n, w, bad = p["page"], words(p["sentence"]), []
        # 이름: 그림 설명과 등장인물 목록에 정해 준 이름이 그대로 있어야 한다
        if hero not in p["picture"] or hero not in p["characters"]:
            bad.append(("name", f"그림 설명과 등장인물 목록에 '{hero}'라는 이름을 그대로 쓴다"))
        if len(p["sentence"]) > MAX_LEN:
            bad.append(("length", f"문장이 {len(p['sentence'])}자다. {MAX_LEN}자 이내로 줄인다"))
        # 반복: 첫 두 어절이 같거나, 이어진 세 어절이 앞 페이지와 같다
        start, runs = tuple(w[:2]), {tuple(w[i:i + 3]) for i in range(len(w) - 2)}
        same = next((r for r in runs if r in phrases), None)
        if start in starts:
            bad.append(("repeat", f"{starts[start]}쪽과 똑같이 '{' '.join(start)}'로 시작한다. 다르게 시작한다"))
        elif same:
            bad.append(("repeat", f"{phrases[same]}쪽과 '{' '.join(same)}' 표현이 겹친다. 바꾼다"))
        starts.setdefault(start, n)
        for r in runs:
            phrases.setdefault(r, n)
        if bad:
            found[n] = bad
    return found


def count(pages, hero):
    kinds = [k for bad in find_problems(pages, hero).values() for k, _ in bad]
    return {k: kinds.count(k) for k in ("name", "length", "repeat")}
