"""Claude를 부르고, 부를 때마다 토큰과 비용을 센다."""
import os
from functools import lru_cache
from pathlib import Path

import anthropic
from pydantic import ValidationError

HERE = Path(__file__).parent
# 코디네이터, 워커, 단일 에이전트가 모두 같은 모델과 같은 effort를 쓴다 (비교를 공정하게)
MODEL = os.environ.get("MODEL", "claude-haiku-5-5")
EFFORT = "medium"
PRICE = {"claude-opus-5-6": (4.0, 20.0), "claude-haiku-5-5": (0.1, 0.5)}  # 100만 토큰당 달러


def setting(name):
    """배포에서는 환경변수, 내 컴퓨터에서는 .env에서 읽는다."""
    if os.environ.get(name):
        return os.environ[name].strip()
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip("\"'")
    return ""


@lru_cache(maxsize=1)
def client():
    key = setting("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Claude 키가 설정되지 않았어요.")
    return anthropic.Anthropic(api_key=key, timeout=90, max_retries=1)


def ask(system, text, shape, max_tokens=8000):
    """(구조화된 답, 사용량)을 돌려준다. 오류는 화면에 보여 줄 수 있는 말로 바꾼다."""
    extra = {}
    if "haiku" not in MODEL:  # 안전 분류기가 잘못 막으면 다른 모델이 이어서 답한다
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        r = client().beta.messages.parse(
            model=MODEL, max_tokens=max_tokens, system=system, output_format=shape,
            output_config={"effort": EFFORT}, messages=[{"role": "user", "content": text}], **extra)
    except anthropic.AuthenticationError:
        raise RuntimeError("Claude 키가 맞지 않거나 기간이 끝났어요. 미리 만든 책은 볼 수 있어요.") from None
    except anthropic.RateLimitError:
        raise RuntimeError("잠깐 사이에 Claude를 너무 많이 불렀어요. 조금 뒤에 다시 해 주세요.") from None
    except anthropic.APIStatusError as e:
        low = "credit" in str(e).lower()
        raise RuntimeError("Claude 크레딧이 부족해요." if low else f"Claude가 오류 {e.status_code}를 돌려줬어요.") from None
    except anthropic.APIConnectionError:
        raise RuntimeError("Claude에 연결하지 못했어요.") from None
    except (ValidationError, ValueError):
        raise RuntimeError("Claude의 답을 읽지 못했어요.") from None
    if r.stop_reason != "end_turn" or r.parsed_output is None:
        raise RuntimeError("Claude가 이 이야기는 쓰지 못했어요." if r.stop_reason == "refusal" else "Claude의 답이 중간에 끊겼어요.")
    price_in, price_out = PRICE.get(MODEL, (0, 0))
    u = r.usage
    return r.parsed_output, {"calls": 1, "tokens": u.input_tokens + u.output_tokens,
                             "usd": (u.input_tokens * price_in + u.output_tokens * price_out) / 1e6}


def total(usages):
    usages = list(usages)
    return {"calls": sum(u["calls"] for u in usages), "tokens": sum(u["tokens"] for u in usages),
            "usd": round(sum(u["usd"] for u in usages), 5)}
