"""단일 에이전트: 같은 모델 하나가 동화 전체를 한 번에 쓴다.

팀과 똑같이 코드 점검 결과를 받아 고쳐 쓸 수 있고, 호출은 팀이 실제로 쓴 횟수까지 할 수 있다.
"""
import time

from pydantic import BaseModel, Field

from checks import MAX_LEN, find_problems
from graph import Page, order_text
from llm import ask, total


class Story(BaseModel):
    title: str = Field(description="동화 제목")
    pages: list[Page]


PROMPT = f"""너는 어린이 그림동화 작가다. 주문을 읽고 동화 한 권을 처음부터 끝까지 쓴다.
- pages의 개수는 주문한 페이지 수와 정확히 같아야 한다.
- 문장은 페이지마다 한 줄, {MAX_LEN}자 이내. 5~7세 아이에게 소리 내어 읽어 주는 말투(~어요, ~했어요)로 쓴다.
- 처음에는 문제가 생기고, 가운데에서 애쓰고, 마지막에는 풀린다. 사건이 이어지고 페이지마다 역할이 다르다.
- 주인공 이름을 바꾸거나 줄이지 않는다. 그림 설명과 등장인물 목록에 이름을 그대로 넣는다.
- 무섭거나 폭력적인 내용은 넣지 않는다. 모두 한국어로 쓴다."""


def run(order, budget):
    t0, used, text = time.time(), [], order_text(order)
    while True:
        story, usage = ask(PROMPT, text, Story)
        used.append(usage)
        pages = [{"page": i, **p.model_dump()} for i, p in enumerate(story.pages, 1)]
        fixes = [f"{n}쪽: {t}" for n, bad in find_problems(pages, order["hero"]).items() for _, t in bad]
        if len(pages) != order["pages"]:
            fixes.insert(0, f"페이지가 {len(pages)}쪽이다. {order['pages']}쪽으로 맞춘다")
        if not fixes or len(used) >= budget:
            break
        draft = "\n".join(f"{p['page']}쪽: {p['sentence']} | {p['picture']}" for p in pages)
        text = f"{order_text(order)}\n\n[지난번 원고] {story.title}\n{draft}\n\n[고칠 점]\n" + "\n".join(fixes)
    return {"title": story.title, "pages": pages, "usage": total(used), "sec": round(time.time() - t0, 2)}
