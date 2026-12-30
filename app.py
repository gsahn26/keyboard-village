"""데모 화면 서버 (FastAPI). 팀이 일하는 대로 화면에 한 줄씩 보낸다.

내 컴퓨터:  python app.py  →  http://127.0.0.1:8780
"""
import hmac
import json
import os
import threading
import time
from urllib.parse import unquote

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from graph import MAX_PAGES, MIN_PAGES, begin, team
from llm import HERE, MODEL, setting, total

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
DEPLOYED = bool(os.environ.get("RENDER"))
PASSWORD_ON = False                # True로 바꾸면 VILLAGE_PASSWORD를 아는 사람만 새 책을 만든다
DAILY_BOOKS = 60                   # 누가 많이 만들어도 하루 비용이 커지지 않게 막는다
seats = threading.Semaphore(2)     # 동시에 만드는 책 수
lock, made = threading.Lock(), {"day": "", "books": 0, "wrong": []}


class Order(BaseModel):
    hero: str = Field(min_length=1, max_length=12)
    look: str = Field(min_length=1, max_length=40)
    sound: str = Field(min_length=1, max_length=20)
    story: str = Field(min_length=1, max_length=120)
    pages: int = Field(ge=MIN_PAGES, le=MAX_PAGES)


def check_password(given):
    if not PASSWORD_ON:
        return
    want = setting("VILLAGE_PASSWORD")
    if not want and not DEPLOYED:
        return
    if len(want) < 8:  # 배포했는데 암호가 없으면 아무도 쓰지 못하게 닫는다
        raise HTTPException(503, "입장 암호가 아직 설정되지 않았어요.")
    now = time.time()
    with lock:
        made["wrong"] = [t for t in made["wrong"] if now - t < 60]
        if len(made["wrong"]) >= 10:
            raise HTTPException(429, "암호를 여러 번 틀렸어요. 1분 뒤에 다시 해 주세요.")
        if not hmac.compare_digest(given.encode(), want.encode()):
            made["wrong"].append(now)
            raise HTTPException(401, "입장 암호가 맞지 않아요.")


def count_book():
    with lock:
        today = time.strftime("%Y-%m-%d")
        if made["day"] != today:
            made.update(day=today, books=0)
        if made["books"] >= DAILY_BOOKS:
            raise HTTPException(429, "오늘 만들 수 있는 책을 다 만들었어요.")
        made["books"] += 1


@app.post("/api/book")
def make_book(order: Order, x_password: str = Header("")):
    check_password(unquote(x_password))
    if not seats.acquire(blocking=False):
        raise HTTPException(429, "지금 다른 책을 만들고 있어요. 잠시 뒤에 다시 해 주세요.")
    try:
        count_book()
    except HTTPException:
        seats.release()
        raise

    def events():
        used, end = [], 0
        try:
            for step in team.stream(begin({k: v.strip() for k, v in order.model_dump().items() if k != "pages"}
                                          | {"pages": order.pages}), stream_mode="updates"):
                for node, update in step.items():
                    for done in update.get("drafts", []) + update.get("log", []):
                        used.append(done["usage"])
                        end = max(end, done["end"])
                    yield json.dumps({"node": node, **update}, ensure_ascii=False) + "\n"
            yield json.dumps({"node": "done", "usage": total(used), "sec": end}) + "\n"
        except RuntimeError as e:
            yield json.dumps({"node": "error", "text": str(e)}, ensure_ascii=False) + "\n"
        except Exception as e:  # 자세한 내용은 서버 기록에만 남긴다
            print("오류:", type(e).__name__, flush=True)
            yield json.dumps({"node": "error", "text": "책을 만들다가 문제가 생겼어요. 다시 해 주세요."}, ensure_ascii=False) + "\n"
        finally:
            seats.release()

    return StreamingResponse(events(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


@app.get("/api/start")
def start():
    """키캡 이야기와 비교 실험에 쓴 이야기, 그리고 미리 만든 책(저장된 결과)."""
    orders = [o for f in ("stories", "inputs") for o in json.loads((HERE / f"data/{f}.json").read_text(encoding="utf-8"))]
    books, file = HERE / "output/books.json", HERE / "output/runs.json"
    saved = json.loads(books.read_text(encoding="utf-8")) if books.exists() else {}
    for o in orders:  # 제품 조합(build)은 책을 다시 만들지 않고도 stories.json에서 바꿀 수 있다
        if o["id"] in saved:
            saved[o["id"]]["order"] = o
    if file.exists():
        for r in json.loads(file.read_text(encoding="utf-8")):
            if r["who"] == "팀":
                saved[r["input"]] = {k: r["state"][k] for k in ("order", "plan", "drafts", "reviews", "log", "book", "usage", "sec")}
    return {"orders": orders, "saved": saved, "model": MODEL, "locked": PASSWORD_ON and (DEPLOYED or bool(setting("VILLAGE_PASSWORD")))}


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/art.webp")
def art():
    return FileResponse(HERE / "public/art.webp", media_type="image/webp")


@app.get("/")
def home():
    return FileResponse(HERE / "public/index.html")


if __name__ == "__main__":
    import uvicorn
    host = "0.0.0.0" if DEPLOYED else "127.0.0.1"
    uvicorn.run(app, host=host, port=int(os.environ.get("PORT", 8780)))
