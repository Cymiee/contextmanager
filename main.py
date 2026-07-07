"""
Terminal REPL. Type messages turn by turn; each turn calls the LLM through the
context manager. Prints exactly what the context logic decides so you can lift
the log straight into your submission.

    python main.py            # real Anthropic API
    python main.py --mock     # dry run, no API key, no tokens spent

Type /quit to exit, /state to dump current memory.
"""

from __future__ import annotations
import sys

from memory import ContextManager, estimate_tokens
from llm import AnthropicLLM, MockLLM


def banner(text: str) -> None:
    print(f"\n{'=' * 60}\n{text}\n{'=' * 60}")


def main() -> None:
    mock = "--mock" in sys.argv
    llm = MockLLM() if mock else AnthropicLLM()
    cm = ContextManager()

    # full history kept ONLY to compute the naive-baseline comparison.
    full_history: list[dict] = []

    print(f"Context manager REPL ({'MOCK' if mock else 'LIVE'}). "
          f"/quit to exit, /state to inspect memory.\n"
          f"thresholds: >{cm.max_window_turns} turns OR "
          f">{cm.max_window_tokens} tok -> compress, keep last "
          f"{cm.keep_recent_turns}.\n")

    while True:
        try:
            user_msg = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not user_msg:
            continue
        if user_msg == "/quit":
            break
        if user_msg == "/state":
            banner("MEMORY STATE")
            print("pinned facts:", cm.pinned_facts or "(none)")
            print("summary:", cm.summary or "(none)")
            print(f"window ({len(cm.window)} turns):")
            for m in cm.window:
                print(f"  {m['role']}: {m['content'][:70]}")
            continue

        cm.add_user_turn(user_msg)
        full_history.append({"role": "user", "content": user_msg})

        banner(f"TURN {cm.turn_no}")

        # what actually goes to the model this turn
        system = cm.build_system_prompt()
        messages = cm.build_messages_before_reply()
        naive = cm.naive_tokens_if_full_history(full_history)
        managed = cm.managed_tokens()
        print(f"[sending] pinned={len(cm.pinned_facts)} facts | "
              f"summary~{estimate_tokens(cm.summary)} tok | "
              f"window={len(cm.window)} turns (~{cm.window_tokens()} tok)")
        print(f"[cost]    managed ~{managed} tok  vs  naive full-history "
              f"~{naive} tok")

        reply = llm.chat(system=system, messages=messages)
        print(f"\nbot> {reply}\n")

        cm.add_assistant_turn(reply)
        full_history.append({"role": "assistant", "content": reply})

        # --- context management decision ---
        if cm.should_compress():
            aged = cm.turns_to_age_out()
            print(f"[compress] window={len(cm.window)} turns / "
                  f"~{cm.window_tokens()} tok exceeded threshold -> "
                  f"folding {len(aged)} oldest turns into summary")
            result = llm.summarize(cm.summary, aged)
            before_facts = set(cm.pinned_facts)
            cm.apply_compression(result["summary"], result["facts"])
            new_facts = [f for f in cm.pinned_facts if f not in before_facts]
            if new_facts:
                print(f"[pinned]   +{len(new_facts)} fact(s): {new_facts}")
            print(f"[summary]  now ~{estimate_tokens(cm.summary)} tok; "
                  f"window shrunk to {len(cm.window)} turns")

    banner("FINAL STATE")
    print("pinned facts:", cm.pinned_facts or "(none)")
    print("summary:", cm.summary or "(none)")
    print(f"turns run: {cm.turn_no}")


if __name__ == "__main__":
    main()
