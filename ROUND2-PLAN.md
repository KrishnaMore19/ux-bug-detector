# ROUND2-PLAN.md — UX Bug Detector

## What this is

A runnable detector (`detector/`) that reads `session_traces.jsonl` and
outputs, per session: `flagged`, `severity`, `confidence`, `borderline`,
the `signals` that fired, and a one-line `reason`. Run it with:

```
python3 -m detector.cli data/session_traces.jsonl --pretty
```

Tests: `python3 -m unittest discover tests -v` (41 tests, no external
dependencies — pure standard library, so it runs anywhere).

## Approach

Every signal is defined by the **shape** of the events, never by a specific
page, button, or bug name. Nothing in `detector/signals.py` checks for
"Recovery report" or "Submit dispute" — those strings only appear in the
tests, as *examples*, not as detection logic. The two illustrative replays
(A: 404 page, B: disabled submit button) are caught because they happen to
produce the generic shapes below, not because I special-cased them.

The brief also flags that `$exception` / `$dead_click` aren't always
captured in real data. The signal set is built so that losing those two
entirely still leaves five independent signals (`http_error_page`,
`rageclick`, `repeated_target_without_progress`,
`disabled_control_interaction`, `navigation_oscillation`) that don't
depend on them at all — the detector degrades, it doesn't collapse.

### Signals, and why each generalizes

- **`unhandled_exception`** — an `$exception` the app didn't catch. Strong,
  direct evidence of breakage; no ambiguity about intent.
- **`http_error_page`** — a pageview resolving to a 4xx/5xx status.
  Deliberately excludes *handled* exceptions (e.g. a caught Stripe decline)
  — the app handling an error gracefully is expected behavior, not a bug.
  This distinction is the core of "is this actually broken, or intended?":
  a declined card is normal; a route that 404s is not.
- **`dead_clicks`** — native `$dead_click` events. Treated as direct machine
  evidence (PostHog already judged the click had no effect), capped so one
  chatty element can't dominate a session's score.
- **`rageclick`** — native `$rageclick` events, scaled by reported count.
- **`repeated_target_without_progress`** — the same element clicked 2+
  times with no page navigation between the clicks. This exists
  *independently* of `$rageclick`, which typically only fires on rapid
  clicks in a tight window. A user who clicks, reads, waits, and clicks
  again — spaced well outside a rage-click window — shows the same
  underlying "this isn't working" behavior and would otherwise go
  undetected. `rageclick` and this signal are combined with **max, not
  sum**, since they're two windows onto the same underlying behavior;
  summing them would double-count one incident as two.
- **`disabled_control_interaction`** — a click on a DOM element reporting
  `disabled: true`. Weighted moderately on its own, because a disabled
  control being clicked is ambiguous by itself (intentional gating vs.
  stuck-disabled-when-it-shouldn't-be) — it becomes strong evidence mainly
  in combination with repeated attempts or abandonment.
- **`navigation_oscillation`** — 2+ full round trips between the same pair
  of pages. Evidence of someone searching for something they expected to
  find and not finding it, as opposed to a single legitimate comparison
  (visiting A, then B, then back to A once is completely normal and does
  not fire this).
- **`terminal_abandonment`** — session ends with an explicit
  `converted: false`, **but only counted as evidence when at least one
  other signal already fired.** Non-conversion alone is common and mostly
  benign (someone browsing, someone still deciding); it becomes meaningful
  only alongside independent friction evidence. This is the single
  clearest place the "reasoning" requirement shows up in the code, not just
  the prose.

### Combining signals into a score

Each fired signal has a weight; weights sum into a raw score, then get
multiplied by a **surface criticality multiplier**:

| surface     | multiplier | how it's detected |
|---|---|---|
| debtor      | 1.3x | `persona == "debtor"`, or a pageview under `/pay`, `/dispute` |
| client      | 1.0x | `persona` in `{"client","user"}`, or a pageview under `/dashboard`, `/reports`, `/cases`, `/imports` |
| marketing   | 0.7x | `persona` in `{"marketing","visitor","anonymous"}`, or a pageview under `/pricing`, `/blog`, `/help`, `/about`, `/landing` |
| unknown     | 0.85x | nothing above matched |

This reflects that the same friction on a debtor's one-shot payment flow
is more costly than the same friction on a client's internal reporting
page, which in turn matters more than friction on a public marketing page
someone can just leave without any account or money on the line.

**Marketing is a distinct bucket, not folded into "unknown."** An earlier
version of this detector only had `debtor` / `client` / `other`, which
meant a confidently-identified low-stakes marketing session and a
genuinely unclassifiable session got the same multiplier — collapsing
"we know this is low-stakes" and "we don't know what this is" into one
number loses information a reviewer would want. They're now scored
separately (0.7x vs 0.85x); `unknown` stays *above* `marketing` on purpose,
because an unmatched path is a gap in the prefix list, not evidence the
page is safe to under-weight. No marketing traces appear in this 8-trace
dataset, so the marketing prefixes are an unconfirmed best guess — see
open question 2.

The final score buckets into `none` / `low` / `medium` / `high` /
`critical`, and `flagged = score >= 30`.

### Confidence and borderline — not overclaiming precision

The weights and the 30.0 threshold are hand-checked against 8 traces, not
statistically fit (see "What I don't know yet" below). Rather than have
the output imply more precision than that process actually supports, two
fields carry that uncertainty forward into the verdict itself instead of
leaving it only in this document:

- **`confidence`** is `"direct"` if the flag rests on at least one native
  PostHog verdict we're just reading (`$exception`, `$dead_click`,
  `$rageclick`, an HTTP status) — `"inferred"` if it rests only on our own
  heuristics (repeated clicks, disabled-click, oscillation, abandonment) —
  `"none"` if nothing fired. A session flagged purely on
  `repeated_target_without_progress` + `terminal_abandonment` is real
  evidence, but it's one inferential step further from ground truth than
  a session with an uncaught exception, and a reviewer triaging a queue
  should be able to tell those apart at a glance.
- **`borderline`** is `true` when the final score falls within 8 points of
  the 30.0 flag threshold in either direction. A session at 31 shouldn't
  be presented with the same confidence as one at 95 — this flag exists so
  a downstream review queue can route borderline cases to a human instead
  of auto-actioning on what is, honestly, still a rough cut (the band
  width, 8.0, is itself a starting point, not tuned — same caveat as the
  threshold and weights below).

### Why "is this actually broken, or intended?" isn't just a prose section

Four concrete places in the code encode that judgment, not just this
document:
1. `http_error_page` explicitly excludes handled exceptions — a caught
   card decline is not scored as a bug signal at all.
2. `terminal_abandonment` requires corroborating evidence before it counts
   — non-conversion by itself proves nothing.
3. `disabled_control_interaction` is deliberately weighted below
   `unhandled_exception` / `http_error_page`, because clicking a disabled
   control has a legitimate alternative explanation (gating) that a 404 or
   uncaught exception does not.
4. The `confidence` field distinguishes "PostHog told us this happened"
   from "we inferred this happened" at the output level, so downstream
   consumers don't have to reverse-engineer that distinction from the
   signal name alone.

### Results on the 8 given traces

| session | flagged | severity | confidence | top signals |
|---|---|---|---|---|
| s-1001 (Replay A: dashboard 404) | yes | high | direct | http_error_page, rageclick |
| s-1002 (Replay B: disabled dispute button) | yes | critical | direct | rageclick, disabled_control_interaction, terminal_abandonment |
| s-1003 (healthy payment) | no | none | none | — |
| s-1004 (unhandled exception on CSV import) | yes | critical | direct | unhandled_exception, rageclick, terminal_abandonment |
| s-1005 (healthy dashboard browse) | no | none | none | — |
| s-1006 (declined card + broken "Need help?" link) | yes | high | direct | dead_clicks, repeated_target_without_progress, terminal_abandonment |
| s-1007 (Export button silently does nothing) | yes | medium | direct | rageclick, terminal_abandonment |
| s-1008 (healthy dispute submission) | no | none | none | — |

s-1004, s-1006, and s-1007 are not in the two illustrative replays — the
detector catches them purely from the general signal shapes above, which is
the actual test of whether this generalizes.

s-1006 is worth calling out specifically: the interesting bug there isn't
the declined card (that's the app working correctly), it's that the "Need
help?" link does nothing when someone actually needs it. The detector
reaches the same conclusion the reasoning is supposed to reach — via
`dead_clicks` and `repeated_target_without_progress`, not via any signal
tied to the payment decline itself.

## What I don't know yet

- **Threshold calibration.** The weights and the flag threshold (30) are
  hand-checked against 8 traces, not statistically fit. This is the
  detector's single biggest exposure against hidden traces: if the real
  friction distribution differs meaningfully from these 8, the threshold
  could over- or under-flag in either direction. I'd want either a labeled
  backlog of past confirmed bugs, or a shadow-mode run against real
  volume, before trusting these numbers in production. Until then, the
  `confidence` and `borderline` fields (above) are the concrete mitigation
  — they surface the uncertainty in the output instead of hiding it behind
  a single clean boolean.
- **Surface mapping completeness.** `surfaces.py` classifies by path prefix
  as a structural default, with `persona` as an override when present.
  Debtor and client prefixes are grounded in the 8 sample traces; the
  marketing prefixes (`/pricing`, `/blog`, `/help`, `/about`, `/landing`)
  are an unconfirmed best guess, since no marketing traces appear in this
  dataset even though the brief's scoring criteria mentions marketing
  explicitly. Anything unmatched falls to a neutral `unknown` multiplier
  (0.85x — above marketing's 0.7x, below client's 1.0x) rather than being
  assumed to be any particular surface.
- **What "disabled" looks like on real elements.** I keyed off
  `attrs.disabled === true` because that's what the sample traces show. A
  real DOM might express this via `aria-disabled`, a CSS class, or
  `pointer-events: none` with no `disabled` attribute at all — a gap this
  detector's structural approach doesn't currently close, and I'd want to
  confirm actual instrumentation before relying on this signal in
  production.
- **Session identity across devices.** `terminal_abandonment` treats
  each trace as a closed session. A debtor who abandons on mobile and pays
  later on desktop would still register as an abandonment here unless
  sessions are stitched by a stable identifier.

## Privacy & PII handling

The traces provided are synthetic and approved for AI use, per the brief.
In production, debtor payment/dispute session replays are real PII, and
this detector is designed around three constraints:

- **Masking at capture, not processing.** Payment/dispute form field
  values (card numbers, amounts, names, dispute text) should never leave
  the browser unmasked in the first place — masking belongs in the
  PostHog capture/ingestion layer, not bolted on afterward. This detector
  never needs field contents to do its job: every signal here operates on
  structural event metadata only — element identifiers, event types,
  timestamps, HTTP status codes, click counts, boolean flags like
  `disabled`/`converted`/`handled`. Masking upstream costs this detector
  nothing, because it was never reading the masked fields to begin with.
- **No raw replay or raw event payloads to a third-party LLM.** This
  detector doesn't use an LLM at all — it's pure rule-based scoring over
  structured events, entirely deterministic and auditable — which
  sidesteps that risk entirely for this implementation. If a future
  version added LLM-based triage (e.g. to summarize *why* a session was
  flagged in plainer language for a non-technical reviewer), the boundary
  I'd enforce is: only the already-computed signal names, weights, and
  structural details (the `Verdict` object) cross into the LLM prompt —
  never free-text field values, names, dollar amounts, or anything that
  could have come from a form field, even indirectly via a "reason" string
  built from raw event text.
- **Retention.** Raw session traces used for detection should be retained
  for weeks, not months, and stored separately from AgentCollect's core
  data retention policy so a detector bug or backfill can't accidentally
  extend how long raw replay data lives. The derived, PII-free `Verdict`
  output (session_id, flagged, severity, confidence, signal names, score)
  can be retained much longer than the raw traces, since it's needed for
  baseline/threshold comparison over time and contains nothing that
  identifies a person or their financial situation on its own.

## Open questions for the team

1. **Do we have a labeled backlog of past confirmed UX bugs** I could
   replay this detector against to sanity-check the weights and threshold?
   Default without one: ship in shadow mode (log, don't alert), route
   everything `borderline=True` to a human-review sample first, and only
   widen to auto-action once a few weeks of shadow output has been spot
   checked.
2. **What are the real URL prefixes for debtor, client, and marketing
   surfaces**, and does a marketing surface exist in the same PostHog
   project as debtor/client traffic, or is it tracked separately (e.g. a
   different PostHog project or a totally separate analytics tool)? If
   it's tracked separately, the `marketing` surface in this detector is
   dead code against real data and should be dropped rather than left
   silently unreachable. Default: unmatched paths fall to a neutral
   `unknown` multiplier rather than being assumed to be any one surface.
3. **How is `disabled` actually expressed in the DOM/autocapture payload**
   in production — an attribute, an ARIA property, a CSS class? Default: I
   only match `attrs.disabled === true` as shown in the sample data, and
   would treat this signal as incomplete until confirmed.
4. **What false-positive rate is acceptable**, and does that answer differ
   between an async review queue and anything closer to real-time paging?
   Default: everything from this detector surfaces asynchronously; nothing
   here is wired to page anyone.
5. **Is there a case in the backlog where two *different* underlying bugs
   produced the exact same signal combination** — e.g. two unrelated
   causes both surfacing as `rageclick` + `terminal_abandonment` on
   different pages? If so, that's evidence the current per-signal weights
   are under-specified relative to what actually distinguishes "annoying
   but survivable" from "revenue-blocking," and the fix isn't a bigger
   weight table, it's asking what *context* (which surface, which step in
   a known critical flow, how close to a payment) separates them — which
   is a question about the product, not about tuning constants further.
   Default without an answer: treat same-signal-combination sessions as
   equally severe regardless of which page they're on beyond the existing
   surface multiplier, and flag this as the sharpest remaining blind spot
   in the scoring model.
