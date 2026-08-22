"""Combines individual signals into a single per-session verdict.

Design choices worth being explicit about (also covered in ROUND2-PLAN.md):

* The "repetition" family (`rageclick` and `repeated_target_without_progress`)
  is combined with MAX, not SUM. Both are evidence of the same underlying
  behavior — someone retrying a control that isn't responding — observed
  through two different windows (PostHog's native rapid-click detector vs.
  our own spaced-out-click detector). Summing them would double-count one
  behavior as two, inflating the score for sessions that happen to trigger
  both.
* Surface criticality is a multiplier applied to the summed *raw* evidence
  score, not an additive bonus — so it scales proportionally with how much
  evidence exists, rather than pushing borderline debtor sessions over the
  flagged threshold on thin evidence alone.
* Thresholds below are starting points calibrated by hand-checking the 8
  example traces, not a statistically fit cutoff — flagged explicitly as an
  open question in ROUND2-PLAN.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import signals
from .models import Session
from .surfaces import classify

FLAG_THRESHOLD = 30.0
SEVERITY_BUCKETS = (
    (80.0, "critical"),
    (55.0, "high"),
    (30.0, "medium"),
    (1.0, "low"),
    (0.0, "none"),
)

# The threshold above is hand-checked against 8 traces, not statistically
# fit (see ROUND2-PLAN.md, "What I don't know yet"). Rather than silently
# presenting a session at score 31 with the same false confidence as one at
# score 95, verdicts within this band of the threshold are marked
# `borderline=True` so a downstream review queue can route them for human
# confirmation instead of auto-actioning on a number that's really a
# rough cut. This width is itself a starting point, not tuned.
BORDERLINE_BAND = 8.0


@dataclass
class Verdict:
    session_id: str
    persona: str | None
    surface: str
    flagged: bool
    severity: str
    score: float
    signals: list[str]
    reason: str
    confidence: str = "direct"
    borderline: bool = False
    signal_details: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "persona": self.persona,
            "surface": self.surface,
            "flagged": self.flagged,
            "severity": self.severity,
            "score": round(self.score, 1),
            "signals": self.signals,
            "reason": self.reason,
            "confidence": self.confidence,
            "borderline": self.borderline,
        }


def _severity_for(score: float) -> str:
    for threshold, label in SEVERITY_BUCKETS:
        if score >= threshold:
            return label
    return "none"


def score_session(session: Session) -> Verdict:
    surface = classify(session)

    unhandled = signals.unhandled_exception(session)
    http_error = signals.http_error_page(session)
    dead = signals.dead_clicks(session)
    rage = signals.rageclick(session)
    repeated = signals.repeated_target_without_progress(session)
    disabled = signals.disabled_control_interaction(session)
    oscillation = signals.navigation_oscillation(session)

    repetition_weight = max(rage.weight, repeated.weight)
    repetition_fired = rage.fired or repeated.fired
    # Prefer the more specific/human-readable detail available.
    repetition_detail = rage.detail if rage.weight >= repeated.weight else repeated.detail
    repetition_name = "rageclick" if rage.weight >= repeated.weight else "repeated_target_without_progress"

    pre_abandonment_fired = any(
        r.fired for r in (unhandled, http_error, dead, disabled, oscillation)
    ) or repetition_fired
    abandonment = signals.terminal_abandonment(session, other_signals_fired=pre_abandonment_fired)

    raw_score = (
        unhandled.weight
        + http_error.weight
        + dead.weight
        + repetition_weight
        + disabled.weight
        + oscillation.weight
        + abandonment.weight
    )
    final_score = min(raw_score * surface.criticality_multiplier, 100.0)

    # repetition_name resolves to whichever of rageclick/repeated_target won;
    # rageclick is a native PostHog verdict (DIRECT), repeated_target is our
    # own heuristic (INFERRED) — carry the confidence of whichever one is
    # actually being reported, not a hardcoded assumption.
    repetition_confidence = rage.confidence if rage.weight >= repeated.weight else repeated.confidence

    fired_signals: list[tuple[str, float, str, str]] = []
    for name, result, detail, confidence in (
        ("unhandled_exception", unhandled, unhandled.detail, unhandled.confidence),
        ("http_error_page", http_error, http_error.detail, http_error.confidence),
        ("dead_clicks", dead, dead.detail, dead.confidence),
        (repetition_name, None, repetition_detail, repetition_confidence),
        ("disabled_control_interaction", disabled, disabled.detail, disabled.confidence),
        ("navigation_oscillation", oscillation, oscillation.detail, oscillation.confidence),
        ("terminal_abandonment", abandonment, abandonment.detail, abandonment.confidence),
    ):
        if result is None:  # the repetition pseudo-signal
            if repetition_fired:
                fired_signals.append((name, repetition_weight, detail, confidence))
            continue
        if result.fired:
            fired_signals.append((name, result.weight, detail, confidence))

    fired_signals.sort(key=lambda x: x[1], reverse=True)
    signal_names = [n for n, _, _, _ in fired_signals]
    signal_details = {n: d for n, _, d, _ in fired_signals}

    flagged = final_score >= FLAG_THRESHOLD
    severity = _severity_for(final_score) if flagged else "none"
    reason = _build_reason([(n, w, d) for n, w, d, _ in fired_signals])

    # Verdict-level confidence: "direct" if any firing signal is a native
    # PostHog verdict we're just reading (exception/status/dead_click/
    # rageclick); "inferred" if the flag rests only on our own heuristics
    # (repeated clicks, disabled-click, oscillation, abandonment); "none"
    # if nothing fired. This tells a reviewer how much independent
    # judgment the number is compressing, since flagged/score alone can't.
    if any(c == signals.DIRECT for _, _, _, c in fired_signals):
        confidence = signals.DIRECT
    elif fired_signals:
        confidence = signals.INFERRED
    else:
        confidence = "none"

    borderline = abs(final_score - FLAG_THRESHOLD) <= BORDERLINE_BAND

    return Verdict(
        session_id=session.session_id,
        persona=session.persona,
        surface=surface.name,
        flagged=flagged,
        severity=severity,
        score=final_score,
        signals=signal_names,
        reason=reason,
        confidence=confidence,
        borderline=borderline,
        signal_details=signal_details,
    )


def _build_reason(fired_signals: list[tuple[str, float, str]]) -> str:
    if not fired_signals:
        return "no friction signals detected"
    top_two = fired_signals[:2]
    parts = [detail for _, _, detail in top_two if detail]
    if not parts:
        parts = [name for name, _, _ in top_two]
    return "; ".join(parts)
