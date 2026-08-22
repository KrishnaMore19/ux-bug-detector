"""Generalizable UX-friction signals.

Every function here answers a structural question about the *shape* of a
session's events — never "did this specific button/page appear" — so the
same logic that catches the two illustrative replays in ROUND2-PROBLEM.md
also catches bug types this challenge never showed us. See ROUND2-PLAN.md
for the reasoning behind each one and its known false-positive risks.

Each signal returns a `SignalResult`. A result with `fired=False` still
carries a `weight` of 0 and an empty detail, so callers can log every
signal that was *evaluated*, not just the ones that fired, which is useful
for debugging why a session did or didn't get flagged.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Session

# --------------------------------------------------------------------------
# Weights. These are starting points, not tuned constants — see
# ROUND2-PLAN.md "What I don't know yet" for how I'd actually calibrate
# these against a larger labeled sample instead of guessing from 8 traces.
# --------------------------------------------------------------------------
WEIGHT_UNHANDLED_EXCEPTION = 45.0
WEIGHT_HTTP_ERROR_PAGE = 40.0
WEIGHT_DEAD_CLICK = 25.0
MAX_DEAD_CLICK_EVENTS_COUNTED = 2  # avoid one chatty session dominating the score

RAGECLICK_BASE = 15.0
RAGECLICK_PER_CLICK = 3.0
RAGECLICK_CAP = 45.0

REPEATED_TARGET_BASE = 12.0
REPEATED_TARGET_PER_EXTRA_CLICK = 8.0
REPEATED_TARGET_CAP = 40.0

WEIGHT_DISABLED_INTERACTION = 20.0
ABANDONMENT_BONUS = 15.0
WEIGHT_NAV_OSCILLATION = 18.0

HTTP_ERROR_STATUS_THRESHOLD = 400


DIRECT = "direct"      # PostHog already judged this itself (native $rageclick,
                        # $dead_click, $exception, HTTP status) — we're reading
                        # a verdict, not inferring one.
INFERRED = "inferred"  # we derived this from event shape/timing ourselves
                        # (repeated clicks, disabled-click, oscillation,
                        # abandonment) — real evidence, but one step further
                        # from ground truth than DIRECT signals.


@dataclass(frozen=True)
class SignalResult:
    name: str
    fired: bool
    weight: float
    detail: str = ""
    confidence: str = DIRECT


def unhandled_exception(session: Session) -> SignalResult:
    """A frontend error the app itself did not catch.

    This is the strongest single piece of evidence something is actually
    broken (as opposed to merely unexpected) — nothing about "intent" can
    explain an uncaught exception away.
    """
    hits = [e for e in session.events_of_type("$exception") if e.get("handled") is False]
    if not hits:
        return SignalResult("unhandled_exception", False, 0.0)
    msg = hits[0].get("message", "unknown error")
    return SignalResult(
        "unhandled_exception",
        True,
        WEIGHT_UNHANDLED_EXCEPTION,
        f"unhandled exception: {msg}",
    )


def http_error_page(session: Session) -> SignalResult:
    """A pageview that resolved to an HTTP error status (404, 500, ...).

    Deliberately excludes handled exceptions (e.g. a caught payment
    decline) — those are the app behaving as designed, not a UX bug. Only a
    navigation that dead-ends on an error status counts here.
    """
    hits = [
        e
        for e in session.events_of_type("$pageview")
        if isinstance(e.get("status"), (int, float)) and e.get("status") >= HTTP_ERROR_STATUS_THRESHOLD
    ]
    if not hits:
        return SignalResult("http_error_page", False, 0.0)
    e = hits[0]
    return SignalResult(
        "http_error_page",
        True,
        WEIGHT_HTTP_ERROR_PAGE,
        f"pageview returned status {int(e.get('status'))} on {e.get('pathname', '?')}",
    )


def dead_clicks(session: Session) -> SignalResult:
    """Native PostHog `$dead_click` events: a click PostHog itself judged
    produced no observable effect. Treated as direct machine evidence, not
    inferred — so it's weighted highly but capped so one spammy element
    can't single-handedly saturate the score.
    """
    hits = session.events_of_type("$dead_click")
    if not hits:
        return SignalResult("dead_clicks", False, 0.0)
    counted = min(len(hits), MAX_DEAD_CLICK_EVENTS_COUNTED)
    targets = sorted({f"{e.get('element','?')}:{e.get('text','')}" for e in hits})
    return SignalResult(
        "dead_clicks",
        True,
        WEIGHT_DEAD_CLICK * counted,
        f"{len(hits)} dead click(s) on {', '.join(targets[:3])}",
    )


def rageclick(session: Session) -> SignalResult:
    """Native PostHog `$rageclick` events, scaled by reported click count."""
    hits = session.events_of_type("$rageclick")
    if not hits:
        return SignalResult("rageclick", False, 0.0)
    top = max(hits, key=lambda e: e.get("count", 0) or 0)
    count = int(top.get("count", 0) or 0)
    weight = min(RAGECLICK_BASE + RAGECLICK_PER_CLICK * count, RAGECLICK_CAP)
    return SignalResult(
        "rageclick",
        True,
        weight,
        f"rageclick x{count} on {top.get('element','?')}:{top.get('text','')}",
    )


def repeated_target_without_progress(session: Session) -> SignalResult:
    """The same element clicked 2+ times with no page navigation between
    the clicks — evidence someone kept trying the same control because
    nothing visibly happened the first time.

    This exists *independently* of native `$rageclick`, which typically
    only fires for rapid clicks within a short window. A user who clicks,
    waits, reads, and clicks again — spaced well outside a rage-click
    window — shows the same underlying "this isn't working" behavior and
    would otherwise go undetected.
    """
    autocaptures = [
        e
        for e in session.events
        if e.type == "$autocapture" and e.get("event") == "click" and e.element_key
    ]
    pageviews = session.events_of_type("$pageview")

    best_repeat = 0
    best_target = ""
    by_target: dict[tuple[str, str], list] = {}
    for e in autocaptures:
        by_target.setdefault(e.element_key, []).append(e)

    for target, clicks in by_target.items():
        if len(clicks) < 2:
            continue
        first_t, last_t = clicks[0].t, clicks[-1].t
        navigated_between = any(first_t < pv.t < last_t for pv in pageviews)
        if navigated_between:
            continue  # a navigation happened, so a later click is a new context
        if len(clicks) > best_repeat:
            best_repeat = len(clicks)
            best_target = f"{target[0]}:{target[1]}"

    if best_repeat < 2:
        return SignalResult("repeated_target_without_progress", False, 0.0)

    weight = min(
        REPEATED_TARGET_BASE + REPEATED_TARGET_PER_EXTRA_CLICK * (best_repeat - 1),
        REPEATED_TARGET_CAP,
    )
    return SignalResult(
        "repeated_target_without_progress",
        True,
        weight,
        f"clicked {best_target} {best_repeat}x with no navigation in between",
        confidence=INFERRED,
    )


def disabled_control_interaction(session: Session) -> SignalResult:
    """A user clicked a control the DOM reports as `disabled`.

    A disabled control that gets clicked anyway is either (a) intentional
    gating the user hasn't satisfied yet — not a bug — or (b) a control
    stuck disabled when it should have become active. We can't tell those
    apart from this event alone, which is why this signal is moderate
    weight on its own and relies on `repeated_target_without_progress` /
    `rageclick` co-firing (captured by the caller's scoring, not here) to
    push a session toward "flagged" — see ROUND2-PLAN.md for this exact
    reasoning trade-off.
    """
    hits = [
        e
        for e in session.events
        if e.type == "$autocapture"
        and e.get("event") == "click"
        and isinstance(e.get("attrs"), dict)
        and e.get("attrs", {}).get("disabled") is True
    ]
    if not hits:
        return SignalResult("disabled_control_interaction", False, 0.0)
    e = hits[0]
    return SignalResult(
        "disabled_control_interaction",
        True,
        WEIGHT_DISABLED_INTERACTION,
        f"clicked disabled control {e.get('element','?')}:{e.get('text','')}",
        confidence=INFERRED,
    )


def terminal_abandonment(session: Session, other_signals_fired: bool) -> SignalResult:
    """Session ended with an explicit `converted: false` on its final
    pageleave.

    Deliberately only contributes when at least one other signal already
    fired. Non-conversion alone is extremely common and mostly benign (a
    debtor comparing amounts, a client just browsing) — it becomes
    meaningful evidence only in combination with independent friction
    evidence, not on its own. This directly encodes the challenge's
    "is this actually broken, or intended?" reasoning requirement.
    """
    last = session.last_event
    if last is None or last.type != "$pageleave":
        return SignalResult("terminal_abandonment", False, 0.0)
    if last.get("converted") is not False:
        return SignalResult("terminal_abandonment", False, 0.0)
    if not other_signals_fired:
        return SignalResult(
            "terminal_abandonment", False, 0.0, "non-conversion with no other evidence; not counted"
        )
    return SignalResult(
        "terminal_abandonment",
        True,
        ABANDONMENT_BONUS,
        "session ended without converting, alongside other friction evidence",
        confidence=INFERRED,
    )


def navigation_oscillation(session: Session) -> SignalResult:
    """Repeated back-and-forth between the same two pages within a
    session — evidence someone was searching for something they expected
    to find and couldn't, rather than deliberately comparing two records.

    Requires at least two full round trips (A->B->A->B) to avoid flagging
    an entirely normal "went somewhere, came back once" pattern.
    """
    pathnames = [
        str(e.get("pathname"))
        for e in session.events_of_type("$pageview")
        if e.get("pathname")
    ]
    if len(pathnames) < 4:
        return SignalResult("navigation_oscillation", False, 0.0)

    pair_counts: dict[tuple[str, str], int] = {}
    for a, b in zip(pathnames, pathnames[1:]):
        if a == b:
            continue
        key = tuple(sorted((a, b)))
        pair_counts[key] = pair_counts.get(key, 0) + 1

    for pair, count in pair_counts.items():
        if count >= 3:  # A->B, B->A, A->B counts as 3 consecutive transitions
            return SignalResult(
                "navigation_oscillation",
                True,
                WEIGHT_NAV_OSCILLATION,
                f"oscillated between {pair[0]} and {pair[1]}",
                confidence=INFERRED,
            )
    return SignalResult("navigation_oscillation", False, 0.0)
