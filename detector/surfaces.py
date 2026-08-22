"""Classifies a session's surface (debtor / client / other).

Surface matters because "broken" means something different on each: a
debtor is a stressed, usually one-time visitor on a page tied directly to
revenue (payment) or a regulated interaction (dispute); a client-dashboard
user is a repeat, internal-ish user where friction is a productivity cost,
not a lost payment. We use this to weight severity, per PLAN.md Section 1
and Section 4.

Classification here is a *structural default*, not a claim of certainty —
it falls out of PostHog's own pathname, with `persona` (when present) used
as a stronger override. In production we'd confirm the real URL prefixes
and any marketing/public surface with the team (see ROUND2-PLAN.md, open
questions) rather than assume this mapping is complete.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SurfaceProfile:
    name: str
    criticality_multiplier: float


DEBTOR = SurfaceProfile(name="debtor", criticality_multiplier=1.3)
CLIENT = SurfaceProfile(name="client", criticality_multiplier=1.0)
# Marketing/public pages (pricing, landing, blog, help center) are lower
# criticality than a paying/disputing debtor or a working client, but they
# are NOT the same bucket as "we don't know what this is" — collapsing a
# known-low-stakes marketing page into the same multiplier as an
# unclassified route hides real severity information. Kept distinct even
# though no marketing traces appear in this dataset (see open question 2).
MARKETING = SurfaceProfile(name="marketing", criticality_multiplier=0.7)
# Reserved for paths we can't confidently place in any bucket above. This
# should shrink over time as _DEBTOR/_CLIENT/_MARKETING prefixes are
# confirmed against real routes -- an unmatched session is a signal that
# the prefix list is incomplete, not a claim that the page is low-stakes.
UNKNOWN = SurfaceProfile(name="unknown", criticality_multiplier=0.85)

# Structural, not content-based: prefixes, not specific page names, so a new
# debtor or client route added later still classifies correctly.
_DEBTOR_PATH_PREFIXES = ("/pay", "/dispute")
_CLIENT_PATH_PREFIXES = ("/dashboard", "/reports", "/cases", "/imports")
# Best-guess marketing prefixes -- unconfirmed against real routes (open
# question 2 in ROUND2-PLAN.md). Kept narrow on purpose: a false marketing
# match that's actually a debtor/client page would under-weight a real bug,
# which is worse than leaving a page in UNKNOWN.
_MARKETING_PATH_PREFIXES = ("/pricing", "/blog", "/help", "/about", "/marketing", "/landing")

# Backwards-compatible alias: earlier revisions called the catch-all
# bucket "other". Keep the name importable so external callers/tests
# written against it don't break.
OTHER = UNKNOWN


def classify(session) -> SurfaceProfile:  # Session, kept untyped to avoid a cycle
    """Best-effort surface classification for severity weighting.

    Order of trust: explicit `persona` field first (it's the strongest
    signal we're given), then the pathnames actually visited during the
    session, then a neutral default. A session can visit multiple surfaces
    in principle; we classify by the *first* matching signal encountered
    in trust order above, not by majority-of-pageviews, since a single
    debtor-page visit inside an otherwise marketing session is still a
    debtor-stakes interaction.
    """
    persona = (session.persona or "").lower()
    if persona == "debtor":
        return DEBTOR
    if persona in ("client", "user"):
        return CLIENT
    if persona in ("marketing", "visitor", "anonymous"):
        return MARKETING

    pathnames = [
        str(e.get("pathname", ""))
        for e in session.events
        if e.type == "$pageview" and e.get("pathname")
    ]
    if any(p.startswith(_DEBTOR_PATH_PREFIXES) for p in pathnames):
        return DEBTOR
    if any(p.startswith(_CLIENT_PATH_PREFIXES) for p in pathnames):
        return CLIENT
    if any(p.startswith(_MARKETING_PATH_PREFIXES) for p in pathnames):
        return MARKETING
    return UNKNOWN
