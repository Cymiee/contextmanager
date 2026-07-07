"""
Thin LLM wrapper — Google Gemini edition (free tier).

Uses Gemini's REST API directly via the standard library, so there is
NOTHING to pip install. Get a key at https://aistudio.google.com (it should
start with "AIza"), then:

    export GEMINI_API_KEY=AIza...        # mac/linux
    $env:GEMINI_API_KEY="AIza..."        # windows powershell

The key is read from the environment. NEVER hardcode it in this file and
never commit it — this file is designed to be safe to push to GitHub.

The context manager (memory.py) doesn't know or care which provider this is.
That separation is the point: swapping Anthropic -> Gemini touched only
this file.
"""

from __future__ import annotations
import json
import os
import urllib.request
import urllib.error

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class MockLLM:
    """Deterministic stub to watch the context logic without any API.
    DO NOT submit a mock run as your real log."""

    def chat(self, system: str, messages: list[dict], max_tokens: int = 400) -> str:
        last = messages[-1]["content"] if messages else ""
        return f"[mock reply] you said: {last[:80]}"

    def summarize(self, prior_summary: str, aged_turns: list[dict]) -> dict:
        text = " | ".join(f'{t["role"]}: {t["content"][:40]}' for t in aged_turns)
        return {"summary": (prior_summary + " " + text).strip()[:600], "facts": []}


class GeminiLLM:
    def __init__(self, model: str = "gemini-2.5-flash",
                 summary_model: str = "gemini-2.5-flash"):
        self.api_key = os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key:
            raise SystemExit(
                "GEMINI_API_KEY is not set. Get one at https://aistudio.google.com "
                "and export it as an environment variable."
            )
        self.model = model
        self.summary_model = summary_model

    # ------------------------------------------------------------------ #
    # low-level request
    # ------------------------------------------------------------------ #
    def _post(self, model: str, payload: dict) -> dict:
        url = f"{API_BASE}/{model}:generateContent?key={self.api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Gemini API error {e.code}: {body[:300]}") from e

    @staticmethod
    def _extract_text(data: dict) -> str:
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError):
            return ""

    @staticmethod
    def _to_gemini_contents(messages: list[dict]) -> list[dict]:
        """Our window uses roles 'user'/'assistant'; Gemini wants
        'user'/'model'."""
        role_map = {"user": "user", "assistant": "model"}
        return [
            {"role": role_map[m["role"]], "parts": [{"text": m["content"]}]}
            for m in messages
        ]

    # ------------------------------------------------------------------ #
    # public interface (same shape as the Anthropic wrapper had)
    # ------------------------------------------------------------------ #
    def chat(self, system: str, messages: list[dict], max_tokens: int = 400) -> str:
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": self._to_gemini_contents(messages),
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        return self._extract_text(self._post(self.model, payload))

    def summarize(self, prior_summary: str, aged_turns: list[dict]) -> dict:
        """Fold aged turns into the running summary and extract durable
        facts. Returns {"summary": str, "facts": [str, ...]}."""
        convo = "\n".join(f'{t["role"]}: {t["content"]}' for t in aged_turns)
        instruction = (
            "You compress old chat turns into a running memory.\n\n"
            f"EXISTING SUMMARY (may be empty):\n{prior_summary or '(none)'}\n\n"
            f"OLD TURNS TO FOLD IN:\n{convo}\n\n"
            "Respond with JSON containing exactly these keys:\n"
            '{"summary": "<updated running summary, <=150 words>", '
            '"facts": ["<durable fact about the user worth remembering '
            'long term>", ...]}\n'
            "Only list a fact if it is stable (name, preferences, goals, "
            "constraints). Use an empty list if none."
        )
        payload = {
            "contents": [{"role": "user",
                          "parts": [{"text": instruction}]}],
            "generationConfig": {
                "maxOutputTokens": 500,
                "responseMimeType": "application/json",
            },
        }
        raw = self._extract_text(self._post(self.summary_model, payload)).strip()
        try:
            data = json.loads(raw)
            return {"summary": data.get("summary", prior_summary),
                    "facts": data.get("facts", []) or []}
        except json.JSONDecodeError:
            # if the model misbehaves, keep the old summary rather than crash
            return {"summary": prior_summary, "facts": []}