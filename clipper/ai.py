"""Small client for OpenAI-compatible APIs, with waiting on rate limits (HTTP 429)."""
import json
import re
import time

import requests

from . import config


def _post(path: str, retries: int = 6, **kwargs) -> dict:
    headers = {"Authorization": f"Bearer {config.AI_API_KEY}"} if config.AI_API_KEY else {}
    for attempt in range(retries):
        r = requests.post(f"{config.AI_BASE_URL}{path}", headers=headers, timeout=600, **kwargs)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("retry-after") or 0) or min(90, 10 * (attempt + 1)))
            for f in (kwargs.get("files") or {}).values():      # the file must be read again from the start
                f[1].seek(0)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"The AI server did not answer after {retries} attempts")


def chat(messages: list, model: str | None = None, max_tokens: int = 4000) -> str:
    body = {"model": model or config.LLM_MODEL, "messages": messages, "temperature": 0,
            "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
    text = _post("/chat/completions", json=body)["choices"][0]["message"]["content"] or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)


def json_rows(text: str) -> list[dict]:
    """Every readable flat {...} in an answer. One broken row does not spoil the others."""
    rows = []
    for piece in re.findall(r"\{[^{}]*\}", text):
        try:
            rows.append(json.loads(piece))
        except ValueError:
            continue
    return rows


def transcribe(path, offset: float = 0.0) -> list[list]:
    """Words as [start, end, word], in seconds of the full video."""
    data = {"model": config.WHISPER_MODEL, "response_format": "verbose_json",
            "timestamp_granularities[]": ["word", "segment"], "temperature": "0"}
    if config.SPEECH_LANG:
        data["language"] = config.SPEECH_LANG
    with open(path, "rb") as f:
        out = _post("/audio/transcriptions", files={"file": (path.name, f, "audio/mpeg")}, data=data)
    # Whisper invents text in silence: drop words from segments that look like no speech.
    silent = [(s["start"], s["end"]) for s in out.get("segments", [])
              if s.get("no_speech_prob", 0) > .65 and s.get("avg_logprob", 0) < -1]
    words = []
    for w in out.get("words", []):
        token, mid = w["word"].strip(), (w["start"] + w["end"]) / 2
        if token and w["end"] > w["start"] and not any(a <= mid <= b for a, b in silent):
            words.append([round(offset + w["start"], 2), round(offset + w["end"], 2), token])
    return words
