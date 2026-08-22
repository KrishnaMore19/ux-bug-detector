# UX Bug Detector — AgentCollect Round 2

Flags broken UX from PostHog-style session event traces before a user
reports it. See `ROUND2-PLAN.md` for the reasoning behind the approach.

## Requirements

Python 3.9+. No external dependencies — standard library only.

## Run it

```bash
python3 -m detector.cli data/session_traces.jsonl --pretty
```

Write JSONL output to a file instead of stdout:

```bash
python3 -m detector.cli data/session_traces.jsonl --output results.jsonl
```

Only print flagged sessions:

```bash
python3 -m detector.cli data/session_traces.jsonl --flagged-only --pretty
```

## Output shape

One JSON object per session, one per line:

```json
{
  "session_id": "s-1002",
  "persona": "debtor",
  "surface": "debtor",
  "flagged": true,
  "severity": "critical",
  "score": 84.5,
  "signals": ["rageclick", "disabled_control_interaction", "terminal_abandonment"],
  "reason": "rageclick x5 on button:Reply / Submit dispute; clicked disabled control button:Reply / Submit dispute",
  "confidence": "direct",
  "borderline": false
}
```

`confidence` is `"direct"` when at least one fired signal is a native
PostHog verdict (exception, dead click, rageclick, HTTP status) rather
than something this detector inferred from timing/shape; `"inferred"`
when only heuristic signals fired; `"none"` when nothing fired.
`borderline` is `true` when the score lands within 8 points of the flag
threshold — a hint to route the session for human review rather than
trust the boolean at face value. See `ROUND2-PLAN.md` for why these exist.

`surface` is one of `debtor`, `client`, `marketing`, or `unknown` — see
`ROUND2-PLAN.md` for the criticality multiplier each carries.

## Tests

```bash
python3 -m unittest discover tests -v
```

41 tests covering each signal in isolation (with synthetic sessions, not
the 8 example traces) plus the scoring/combination layer, surface
classification (including the marketing/unknown split), and the
confidence/borderline fields on the verdict.

## Project layout

```
detector/
  models.py    — parses a JSONL line into a Session/Event
  surfaces.py  — classifies debtor / client / marketing / unknown, for severity weighting
  signals.py   — one function per generalizable friction signal
  scoring.py   — combines signals into flagged / severity / score / reason
  cli.py       — command-line entrypoint
tests/
  test_signals.py
  test_scoring.py
  test_surfaces.py
data/
  session_traces.jsonl  — the 8 example traces from the challenge
ROUND2-PLAN.md — detection approach, reasoning, unknowns, privacy, questions
```
