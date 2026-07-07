"""
Thin LLM wrapper. Kept separate so the context manager never touches the
provider directly. Swap this file to use OpenAI / Gemini; nothing else changes.

Uses the Anthropic SDK. Reads ANTHROPIC_API_KEY from the environment.
    pip install anthropic
    export ANTHROPIC_API_KEY=sk-ant-...
"""

from __future__ import annotations
import json
import os


class MockLLM:
    """Deterministic stub so you can watch the context logic work without
    spending tokens. DO NOT submit a mock run as your real log."""

    def chat(self, system: str, messages: list[dict], max_tokens: int = 400) -> str:
        last = messages[-1]["content"] if messages else ""
        return f"[mock reply] you said: {last[:80]}"

    def summarize(self, prior_summary: str, aged_turns: list[dict]) -> dict:
        text = " | ".join(f'{t["role"]}: {t["content"][:40]}' for t in aged_turns)
        return {
            "summary": (prior_summary + " " + text).strip()[:600],
            "facts": [],
        }


class AnthropicLLM:
    def __init__(self, model: str = "claude-haiku-4-5-20251001",
                 summary_model: str = "claude-haiku-4-5-20251001"):
        import anthropic  # local import so mock mode needs no dependency
        self.client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        self.model = model
        self.summary_model = summary_model

    def chat(self, system: str, messages: list[dict], max_tokens: int = 400) -> str:
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
        )
        return "".join(b.text for b in resp.content if b.type == "text")

    def summarize(self, prior_summary: str, aged_turns: list[dict]) -> dict:
        """One call that does double duty: fold aged turns into the running
        summary AND pull out any durable facts worth pinning. Returns
        {"summary": str, "facts": [str, ...]}."""
        convo = "\n".join(f'{t["role"]}: {t["content"]}' for t in aged_turns)
        instruction = (
            "You compress old chat turns into a running memory.\n\n"
            f"EXISTING SUMMARY (may be empty):\n{prior_summary or '(none)'}\n\n"
            f"OLD TURNS TO FOLD IN:\n{convo}\n\n"
            "Return ONLY JSON, no prose, no markdown fences, with exactly:\n"
            '{"summary": "<updated running summary, <=150 words>", '
            '"facts": ["<durable fact about the user worth remembering '
            'long term>", ...]}\n'
            "Only list a fact if it is stable (name, preferences, goals, "
            "constraints). Empty list if none."
        )
        resp = self.client.messages.create(
            model=self.summary_model,
            max_tokens=500,
            messages=[{"role": "user", "content": instruction}],
        )
        raw = "".join(b.text for b in resp.content if b.type == "text").strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            data = json.loads(raw)
            return {"summary": data.get("summary", prior_summary),
                    "facts": data.get("facts", [])}
        except json.JSONDecodeError:
            # if the model misbehaves, keep the old summary rather than crash
            return {"summary": prior_summary, "facts": []}
