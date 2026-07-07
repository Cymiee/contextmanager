"""
Tiered context / memory manager.

This is the whole point of the project: the object that decides, every turn,
exactly what gets sent to the model. It knows nothing about chat UIs or the
specific LLM provider (that lives in llm.py). You feed it turns, it hands you
back the exact message list to send.

Three tiers:
  1. pinned_facts  -> durable facts, never dropped        (long-term store)
  2. summary       -> rolling summary of aged-out turns    (compression)
  3. window        -> last N raw turns, verbatim           (recent recall)

Assembled prompt each turn:
  [system + pinned facts + running summary] + [raw window] + [current message]
"""

from __future__ import annotations
from dataclasses import dataclass, field
import math


def estimate_tokens(text: str) -> int:
    """Rough token estimate. ~4 chars per token is a decent heuristic for
    English and avoids pulling in a tokenizer dependency. It's an ESTIMATE,
    used only to decide when to compress, not for billing."""
    return math.ceil(len(text) / 4)


@dataclass
class ContextManager:
    # --- config / thresholds ---
    max_window_turns: int = 6      # trigger: compress once the raw window
    max_window_tokens: int = 1200  #          exceeds either of these
    keep_recent_turns: int = 4     # how many raw turns survive a compression

    base_system: str = (
        "You are a helpful assistant in a terminal chat. "
        "Be concise and remember what the user tells you."
    )

    # --- state ---
    pinned_facts: list[str] = field(default_factory=list)
    summary: str = ""
    window: list[dict] = field(default_factory=list)  # {"role","content"}

    # counters for logging
    turn_no: int = 0

    # ------------------------------------------------------------------ #
    # prompt assembly
    # ------------------------------------------------------------------ #
    def build_system_prompt(self) -> str:
        parts = [self.base_system]
        if self.pinned_facts:
            facts = "\n".join(f"- {f}" for f in self.pinned_facts)
            parts.append("Known facts about the user:\n" + facts)
        if self.summary:
            parts.append("Summary of earlier conversation:\n" + self.summary)
        return "\n\n".join(parts)

    def build_messages_before_reply(self) -> list[dict]:
        """The exact message array sent to the model this turn. The current
        user message is already the last entry in the window (added via
        add_user_turn), so we just return the window."""
        return list(self.window)

    # ------------------------------------------------------------------ #
    # trigger logic
    # ------------------------------------------------------------------ #
    def window_tokens(self) -> int:
        return sum(estimate_tokens(m["content"]) for m in self.window)

    def should_compress(self) -> bool:
        return (
            len(self.window) > self.max_window_turns
            or self.window_tokens() > self.max_window_tokens
        )

    # ------------------------------------------------------------------ #
    # turn bookkeeping
    # ------------------------------------------------------------------ #
    def add_user_turn(self, content: str) -> None:
        self.turn_no += 1
        self.window.append({"role": "user", "content": content})

    def add_assistant_turn(self, content: str) -> None:
        self.window.append({"role": "assistant", "content": content})

    def turns_to_age_out(self) -> list[dict]:
        """Oldest turns that will be compressed out, keeping the most recent
        `keep_recent_turns` verbatim."""
        if len(self.window) <= self.keep_recent_turns:
            return []
        return self.window[: len(self.window) - self.keep_recent_turns]

    def apply_compression(self, new_summary: str, new_facts: list[str]) -> None:
        """Called after the LLM has produced an updated summary + facts for the
        aged-out turns. Drops those turns from the raw window."""
        self.summary = new_summary.strip()
        for f in new_facts:
            f = f.strip()
            if f and f not in self.pinned_facts:
                self.pinned_facts.append(f)
        self.window = self.window[-self.keep_recent_turns:]

    # ------------------------------------------------------------------ #
    # naive-baseline comparison (for the writeup)
    # ------------------------------------------------------------------ #
    def naive_tokens_if_full_history(self, full_history: list[dict]) -> int:
        return sum(estimate_tokens(m["content"]) for m in full_history)

    def managed_tokens(self) -> int:
        return (
            estimate_tokens(self.build_system_prompt())
            + self.window_tokens()
        )
