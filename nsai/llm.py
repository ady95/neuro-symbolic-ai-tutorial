"""LLM 호출 래퍼 — 실제 호출(live)과 재생(replay) 모드를 지원한다.

환경변수(.env):
    OPENAI_API_KEY   API 키
    OPENAI_BASE_URL  (선택) OpenAI 호환 서버 주소. 생략하면 OpenAI 공식 API
    OPENAI_MODEL     사용할 모델 이름
    NSAI_REPLAY      1이면 replay/ 폴더에 기록된 응답만 사용(네트워크 호출 없음)
    NSAI_RECORD      1이면 실제 호출 결과를 replay/ 폴더에 기록
                     (NSAI_REPLAY=1과 함께 켜면 기록이 없는 호출만 실제로 호출해 채운다)

재생 모드에서는 후속 판단(정책·검증) 코드를 똑같이 실행할 수 있지만,
LLM 성능 측정은 반드시 live 모드로 따로 해야 한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

REPLAY_DIR = Path(__file__).resolve().parent.parent / "replay"

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv 없이도 환경변수로 동작
    pass


def _key(messages: list[dict], kwargs: dict) -> str:
    raw = json.dumps({"m": messages, "k": kwargs}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def chat(messages: list[dict], **kwargs) -> str:
    """메시지를 보내고 응답 텍스트를 돌려준다."""
    key = _key(messages, kwargs)
    path = REPLAY_DIR / f"{key}.json"
    if os.getenv("NSAI_REPLAY") == "1":
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["content"]
        if os.getenv("NSAI_RECORD") != "1":
            raise FileNotFoundError(f"재생 기록이 없습니다: {path.name}")

    from openai import OpenAI

    client = OpenAI()
    resp = client.chat.completions.create(
        model=os.environ["OPENAI_MODEL"], messages=messages, **kwargs
    )
    content = resp.choices[0].message.content or ""
    if os.getenv("NSAI_RECORD") == "1":
        REPLAY_DIR.mkdir(exist_ok=True)
        path.write_text(
            json.dumps({"messages": messages, "content": content}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return content


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json(text: str) -> dict:
    """모델이 JSON을 ```json 펜스로 감싸 돌려주는 경우까지 처리한다."""
    return json.loads(_FENCE.sub("", text.strip()))


def chat_json(messages: list[dict]) -> dict:
    return parse_json(chat(messages, response_format={"type": "json_object"}))
