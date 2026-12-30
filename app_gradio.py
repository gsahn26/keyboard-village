"""Gradio로 만든 데모 화면. 에이전트 팀, 암호, 하루 상한은 app.py와 같은 것을 쓴다.

내 컴퓨터:  python app_gradio.py  →  http://127.0.0.1:8790
"""
import base64
import json
import os
from html import escape

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import gradio as gr
from fastapi import HTTPException
from pydantic import ValidationError

from app import DEPLOYED, Order, check_password, count_book, seats, start
from graph import MAX_PAGES, MIN_PAGES, begin, team
from llm import HERE, total

HOME = (HERE / "public/index.html").read_text(encoding="utf-8")


def between(first, last):
    return HOME.split(first, 1)[1].split(last, 1)[0]


# 그림을 그리는 코드는 하나만 둔다: index.html의 그림 부분을 그대로 가져온다
DRAW_JS = between("/* ---------- 그림 ---------- */", "/* ---------- 화면 ---------- */")
DRAW_CSS = between(":root{", "}") , between("/* 책 */", "/* 과정 */")

ART = "data:image/webp;base64," + base64.b64encode((HERE / "public/art.webp").read_bytes()).decode()

BOOK = """<!doctype html><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Jua&family=Gowun+Dodum&display=swap" rel="stylesheet">
<style>:root{%s}*{box-sizing:border-box}body{margin:0;color:var(--ink);font:17px/1.6 "Gowun Dodum",sans-serif;word-break:keep-all}
button{font:18px "Jua",sans-serif;color:var(--ink);border:0;border-radius:11px;padding:10px 18px 12px;box-shadow:0 4px 0 var(--line);cursor:pointer}
button:disabled{opacity:.45;cursor:default}%s #book{margin:0;box-shadow:none}
@media(max-width:560px){#pic{aspect-ratio:4/3}.under{grid-template-columns:1fr 1fr;padding:14px}#line{grid-column:span 2;order:-1}}</style>
<div id="book"><div id="pic"></div><div class="under"><button id="prev">앞 쪽</button><p id="line"></p><button id="next">다음 쪽</button></div><div class="readrow"><button id="read">읽어 주기</button></div><p id="cap"></p></div>
<script>
const $=s=>document.querySelector(s), esc=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const ART='%s', S=%s; let at=S.order.build?-1:0
%s
function draw(){const p=S.pages[at],n=S.pages.length,card=S.order.build?1:0;$('#prev').disabled=at===-card;$('#next').disabled=at===n-1+card
if(at<0){$('#pic').innerHTML=coverPic();$('#line').textContent=S.title;$('#cap').textContent='표지';return}
if(at===n){$('#pic').innerHTML=buildCard(S.order);$('#line').textContent=cardLine(S.order);$('#cap').textContent=CARD_NOTE;return}
$('#pic').innerHTML=scene(p,S.order);$('#line').textContent=p.sentence
$('#cap').textContent=`${S.title}, ${at+1}쪽 / ${n}쪽`}
$('#prev').onclick=()=>{stopReading();at--;draw();enter()};$('#next').onclick=()=>{stopReading();at++;draw();enter()}
$('#read').onclick=()=>readBook(draw,()=>S.pages);$('#read').parentNode.hidden=!S.pages[0].page;draw();enter()
</script>"""


def book_view(s):
    if s.get("book"):
        data = {"order": s["order"], **s["book"]}
    else:  # 아직 쓰는 중이면 밤 마을에서 기다리는 주인공을 보여 준다
        data = {"order": s["order"], "title": "만드는 중", "pages": [
            {"page": 0, "sentence": "작가들이 이야기를 쓰고 있어요.", "picture": "", "characters": [],
             "place": "마을", "time": "밤", "mood": "슬픔"}]}
    data = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    page = BOOK % (DRAW_CSS[0], DRAW_CSS[1], ART, data, DRAW_JS)
    # sandbox: 그림 상자 안의 코드는 바깥 화면(암호 칸)에 손댈 수 없다
    return f'<div class="bookbox"><iframe class="storybook" title="그림동화" sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" srcdoc="{escape(page)}"></iframe></div>'


def time_view(s):
    bars = [(x["who"], x["start"], x["end"], "lead") for x in s["log"] if x["who"] == "기획"]
    bars += [(f"작가 {d['page']}쪽", d["start"], d["end"], "again" if d["round"] else "first")
             for d in sorted(s["drafts"], key=lambda d: (d["page"], d["round"]))]
    bars += [(x["who"], x["start"], x["end"], "lead") for x in s["log"] if x["who"] != "기획" and x["end"] - x["start"] > .05]
    if not bars:
        return "<p>코디네이터가 이야기를 나누고 있어요.</p>"
    longest = max(b[2] for b in bars) * 1.12
    rows = "".join(f'<div class="row"><span>{who}{" (다시)" if kind == "again" else ""}</span><div class="track">'
                   f'<i class="{kind}" style="left:{a / longest:.2%};width:{(b - a) / longest:.2%}"></i>'
                   f'<em style="left:{b / longest:.2%}">{b - a:.1f}초</em></div></div>' for who, a, b, kind in bars)
    return f'<div class="bars">{rows}</div>'


def work_table(s):
    rows, reasons = [], s["reviews"][0]["found"] if s["reviews"] else {}
    for n, scene in enumerate((s["plan"] or {"scenes": []})["scenes"], 1):
        mine = sorted((d for d in s["drafts"] if d["page"] == n), key=lambda d: d["round"])
        said = [d.get("sentence") or d["error"] for d in mine] + ["", ""]
        why = " / ".join(r["text"] for r in reasons.get(str(n), []))
        rows.append([n, scene["role"], said[0] or "쓰는 중", why, said[1],
                     sum(d["usage"]["tokens"] for d in mine), round(sum(d["end"] - d["start"] for d in mine), 1)])
    return rows


def briefs(s):
    text = ""
    for d in sorted(s["drafts"], key=lambda d: (d["page"], d["round"])):
        text += f"<details><summary>{d['page']}쪽 작가{'가 다시 맡은 일' if d['round'] else '가 받은 과제'}</summary><pre>{escape(d['brief'])}</pre></details>"
    return text


def plan_view(s):
    p = s["plan"]
    if not p:
        return ""
    return (f"<h3>{escape(p['title'])}</h3><p>{escape(p['plot'])}</p>"
            f"<p><b>{escape(s['order']['hero'])}</b>: {escape(p['hero_look'].rstrip('.'))}. {escape(p['hero_nature'])}</p>")


def everything(s, note):
    if s.get("usage"):
        note += f" {s['sec']:.1f}초 동안 AI를 {s['usage']['calls']}번 불렀고 토큰 {s['usage']['tokens']:,}개를 썼어요."
    return note, book_view(s), time_view(s), plan_view(s), work_table(s), briefs(s)


def make(hero, look, sound, story, pages, password):
    try:
        order = Order(hero=hero.strip(), look=look.strip(), sound=sound.strip(), story=story.strip(), pages=pages)
    except ValidationError:
        raise gr.Error("빈칸을 모두 채우고, 너무 긴 글은 줄여 주세요.") from None
    try:
        check_password(password or "")
        if not seats.acquire(blocking=False):
            raise HTTPException(429, "지금 다른 책을 만들고 있어요. 잠시 뒤에 다시 해 주세요.")
    except HTTPException as e:
        raise gr.Error(e.detail) from None
    s = {"order": order.model_dump(), "plan": None, "drafts": [], "reviews": [], "log": []}
    try:
        count_book()
        yield everything(s, "코디네이터가 이야기를 나누고 있어요.")
        for step in team.stream(begin(s["order"]), stream_mode="updates"):
            for node, update in step.items():
                for k in ("drafts", "reviews", "log"):
                    s[k] = s[k] + update.get(k, [])
                for k in ("plan", "book"):
                    s[k] = update.get(k) or s.get(k)
                if node == "plan":
                    note = f"작가 {len(update['todo'])}명이 동시에 쓰고 있어요."
                elif node == "review" and update["todo"]:
                    note = ", ".join(f"{t['page']}쪽" for t in update["todo"]) + "을 한 번 더 맡겼어요."
            if not s.get("book"):  # 책 그림은 다 됐을 때만 바꿔서 깜빡이지 않게 한다
                _, _, *rest = everything(s, "")
                yield note, gr.skip(), *rest
        s["usage"] = total([d["usage"] for d in s["drafts"]] + [x["usage"] for x in s["log"]])
        s["sec"] = s["log"][-1]["end"]
        yield everything(s, "책이 완성됐어요. '읽어 주기'를 누르면 이야기를 들려줘요.")
    except HTTPException as e:
        raise gr.Error(e.detail) from None
    except RuntimeError as e:
        raise gr.Error(str(e)) from None
    except Exception as e:  # 자세한 내용은 서버 기록에만 남긴다
        print("오류:", type(e).__name__, flush=True)
        raise gr.Error("책을 만들다가 문제가 생겼어요. 다시 해 주세요.") from None
    finally:
        seats.release()


CSS = """
.bookbox{container-type:inline-size}
.storybook{width:100%;height:calc(50cqw + 230px);border:0;border-radius:16px;background:#fff;display:block}
.bars .row{display:grid;grid-template-columns:120px 1fr;gap:12px;align-items:center;height:30px}
.bars .track{position:relative;height:16px;border-radius:5px;background:#eaf2f7}
.bars i{position:absolute;top:0;height:16px;min-width:4px;border-radius:5px;background:#6a57c8}
.bars i.lead{background:#1d2a4d}.bars i.again{background:#e5533d}
.bars em{position:absolute;top:-4px;margin-left:7px;font-style:normal;font-size:14px;white-space:nowrap;color:#5b688c}
pre{white-space:pre-wrap;font-family:inherit}summary{cursor:pointer;padding:4px 0}
footer{display:none!important}
@media(max-width:560px){.storybook{height:calc(75cqw + 290px)}.bars .row{grid-template-columns:84px 1fr}}
"""
THEME = gr.themes.Soft(primary_hue="indigo", secondary_hue="amber", neutral_hue="slate",
                       font=[gr.themes.GoogleFont("Gowun Dodum"), "sans-serif"],
                       font_mono=[gr.themes.GoogleFont("Gowun Dodum"), "sans-serif"])
info = start()
ORDERS, SAVED = info["orders"], info["saved"]
FIELDS = ("hero", "look", "sound", "story", "pages")


def show_saved(book_id):
    o = next(o for o in ORDERS if o["id"] == book_id)
    return *(o[k] for k in FIELDS), *everything(SAVED[o["id"]], "미리 만들어 둔 책이에요.")


with gr.Blocks(title="소리를 잃어버린 키보드 마을") as demo:
    gr.Markdown("# 소리를 잃어버린 키보드 마을\n주인공과 이야기를 적으면 코디네이터가 장면을 나누고, 작가들이 한 쪽씩 동시에 써서 그림동화 한 권을 만들어요. 키캡 이야기 세 권의 끝에는 실제 제품으로 맞춰 본 조합 카드가 있어요.")
    with gr.Row():
        with gr.Column(scale=1, min_width=300):
            pick = gr.Radio([(o.get("label") or f"{o['hero']}의 {o['pages']}쪽 동화", o["id"]) for o in ORDERS if o["id"] in SAVED],
                            value=next(o["id"] for o in ORDERS if o["id"] in SAVED), label="주인공 고르기 (미리 만든 책)")
            hero = gr.Textbox(label="주인공 이름", max_length=12)
            look = gr.Textbox(label="생김새", max_length=40)
            sound = gr.Textbox(label="잃어버린 소리", max_length=20)
            story = gr.Textbox(label="어떤 이야기인가요?", max_length=120, lines=2)
            pages = gr.Slider(MIN_PAGES, MAX_PAGES, step=1, label="쪽 수")
            password = gr.Textbox(label="입장 암호", type="password", visible=info["locked"])
            go = gr.Button("동화 만들기", variant="primary")
        with gr.Column(scale=2, min_width=320):
            note = gr.Markdown()
            book = gr.HTML()
    with gr.Tabs():
        with gr.Tab("작가마다 받은 과제와 원고"):
            table = gr.Dataframe(headers=["쪽", "맡은 장면", "처음 원고", "점검에서 걸린 점", "다시 쓴 원고", "토큰", "초"],
                                 datatype=["number", "str", "str", "str", "str", "number", "number"], wrap=True, interactive=False,
                                 show_label=False, column_widths=["50px", "180px", "240px", "270px", "220px", "80px", "60px"])
            given = gr.HTML()
        with gr.Tab("팀이 일한 시간"):
            gr.Markdown("막대가 나란히 겹치면 동시에 일한 거예요. 빨간 막대는 다시 맡긴 일이에요.")
            bars = gr.HTML()
        with gr.Tab("코디네이터가 나눈 이야기"):
            plan = gr.HTML()
    inputs, outputs = [hero, look, sound, story, pages], [note, book, bars, plan, table, given]
    demo.load(show_saved, pick, inputs + outputs, api_visibility="private")
    pick.input(show_saved, pick, inputs + outputs, api_visibility="private")
    go.click(lambda: None, None, pick, api_visibility="private")  # 새 책을 만들면 '미리 만든 책' 선택을 푼다
    go.click(make, inputs + [password], outputs, concurrency_limit=2, api_visibility="private")

if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0" if DEPLOYED else "127.0.0.1", server_port=int(os.environ.get("PORT", 8790)),
                theme=THEME, css=CSS, share=False, ssr_mode=False)
