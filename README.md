# Tiered Context / Memory Manager

A module that sits between an application and an LLM API and decides, every
turn, exactly what gets sent to the model. No chat UI, no product wrapper —
just the context logic and a terminal REPL to drive it.

## Architecture

```
                          ┌─────────────────────────────┐
   user types a turn ───► │        ContextManager       │
                          │                             │
                          │  ┌───────────────────────┐  │
                          │  │ pinned_facts (durable)│  │ ← never dropped
                          │  ├───────────────────────┤  │
                          │  │ summary (rolling)     │  │ ← aged turns compressed here
                          │  ├───────────────────────┤  │
                          │  │ window (last N raw)   │  │ ← verbatim recent turns
                          │  └───────────────────────┘  │
                          └──────────────┬──────────────┘
                                         │ assembles
                                         ▼
      system = base + pinned_facts + summary
      messages = raw window (incl. current message)
                                         │
                                         ▼
                                 ┌───────────────┐
                                 │   LLM API     │  (Gemini free tier; swap llm.py
                                 └───────┬───────┘   for Anthropic/OpenAI)
                                         │ reply
                                         ▼
                         append reply to window
                                         │
                        should_compress()? ── no ──► next turn
                                         │ yes
                                         ▼
        summarize() folds oldest turns into summary + extracts pinned facts,
        window shrinks to the last `keep_recent_turns`.
```

## Files
- `memory.py` — the deliverable. `ContextManager`: trigger logic, prompt
  assembly, tiered state. Provider-agnostic.
- `llm.py` — thin Gemini REST wrapper (stdlib only, no pip installs) + a `MockLLM` for dry runs. Reads `GEMINI_API_KEY` from the environment; never hardcode keys.
- `main.py` — terminal REPL that logs every context decision.

## Run
```bash
# no install needed — stdlib only
export GEMINI_API_KEY=AIza...   # key from aistudio.google.com
python main.py            # live
python main.py --mock     # dry run, no key, no tokens (DON'T submit as real log)
```
Commands: `/state` dumps memory, `/quit` exits.

## Thresholds (defaults)
Compress when the raw window exceeds **6 turns OR ~1200 estimated tokens**,
keeping the last **4** turns verbatim.

- Token estimate is the *principled* trigger — cost, latency, and context-limit
  pressure are all functions of tokens, not turn count.
- Turn count is a cheap safety net so a few very long messages can't blow the
  window before the token check catches it.
- Keeping 4 recent turns preserves immediate conversational coherence (the
  model still sees the last two exchanges verbatim) while everything older is
  available in compressed form.

## Naive vs. managed
- **Naive** (resend full history every turn): token cost grows linearly. By
  turn 20 you resend all 20 turns every single call — O(n) per turn, O(n²)
  cumulative.
- **Managed**: cost is bounded — `pinned facts (small) + summary (capped ~150
  words) + last 4 raw turns`. Roughly O(1) per turn regardless of length.
- **Honest caveat:** there's a crossover. Early on (short history) the summary
  + system overhead makes managed *more* expensive than naive. Managed only
  wins once the conversation is long enough that the naive history exceeds the
  bounded managed footprint. The whole point is long conversations.

## Q3c writeup — TEMPLATE, fill in with YOUR real run
> Replace the bracketed weak-point moment with what actually happened when you
> ran it. Do not ship the placeholder.

The system uses tiered memory: durable **pinned facts** (never dropped), a
**rolling summary** of aged-out turns, and a **raw sliding window** of the most
recent turns. Each turn the prompt is assembled as
`[system + pinned facts + summary] + [raw window incl. current message]`.

The compression **trigger** is token-based with a turn-count fallback:
once the raw window passes ~1200 estimated tokens or 6 turns, the oldest turns
beyond the most recent 4 are folded into the summary in a single LLM call that
also extracts any stable facts worth pinning. I chose a token threshold because
tokens are what actually drive cost, latency, and context-limit pressure; turn
count alone is a poor proxy when message lengths vary.

**Preserved long-term:** stable facts (name, goals, preferences) as pinned
facts, plus a lossy summary of everything else. **Eventually lost:** the exact
wording and minor specifics of old turns. That tradeoff is acceptable because
recall of *facts* matters more than verbatim history for coherence, and
verbatim history is exactly what makes naive context blow up.

**Weak point from my run:** [e.g. "On turn 14 I asked the bot to recall the
specific MNIST accuracy I mentioned on turn 5. The summarizer had compressed it
to 'discussed an ML project' and dropped the number, so the bot guessed wrong.
Single specific numbers mentioned once are the failure mode — they're not
'stable facts' the extractor pins, and they get smoothed away in summarization."]