"""Tests for the scoring layer: signal combination, thresholds, surfaces."""

import unittest

from detector.models import Session
from detector.scoring import score_session


def make_session(events, persona="client", session_id="test-session"):
    return Session.from_dict(
        {
            "session_id": session_id,
            "persona": persona,
            "start": "2026-01-01T00:00:00Z",
            "duration_s": 60,
            "events": events,
        }
    )


class TestScoreSession(unittest.TestCase):
    def test_healthy_session_not_flagged(self):
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/dashboard"},
                {"t": 5, "type": "$autocapture", "event": "click", "element": "a", "text": "Cases"},
                {"t": 6, "type": "$pageview", "pathname": "/cases"},
                {"t": 20, "type": "$pageleave", "pathname": "/cases", "converted": True},
            ]
        )
        v = score_session(s)
        self.assertFalse(v.flagged)
        self.assertEqual(v.severity, "none")
        self.assertEqual(v.score, 0.0)

    def test_unhandled_exception_alone_flags(self):
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/imports"},
                {"t": 5, "type": "$exception", "message": "boom", "handled": False},
            ]
        )
        v = score_session(s)
        self.assertTrue(v.flagged)
        self.assertIn("unhandled_exception", v.signals)

    def test_debtor_surface_weighted_higher_than_client(self):
        events = [
            {"t": 0, "type": "$pageview", "pathname": "/x"},
            {"t": 1, "type": "$rageclick", "element": "button", "text": "Go", "count": 4},
        ]
        debtor_session = make_session(
            [{"t": 0, "type": "$pageview", "pathname": "/pay/INV-1"}] + events[1:],
            persona=None,
        )
        client_session = make_session(
            [{"t": 0, "type": "$pageview", "pathname": "/dashboard"}] + events[1:],
            persona=None,
        )
        debtor_v = score_session(debtor_session)
        client_v = score_session(client_session)
        self.assertGreater(debtor_v.score, client_v.score)

    def test_repetition_signals_do_not_double_count(self):
        # A session that would trigger BOTH rageclick and repeated_target
        # should only count the stronger of the two once, not both summed.
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/x"},
                {"t": 1, "type": "$autocapture", "event": "click", "element": "button", "text": "Go"},
                {"t": 2, "type": "$autocapture", "event": "click", "element": "button", "text": "Go"},
                {"t": 3, "type": "$rageclick", "element": "button", "text": "Go", "count": 5},
            ]
        )
        v = score_session(s)
        repetition_signals = [n for n in v.signals if n in ("rageclick", "repeated_target_without_progress")]
        self.assertEqual(len(repetition_signals), 1)

    def test_reason_is_populated_when_flagged(self):
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/x", "status": 404},
            ]
        )
        v = score_session(s)
        self.assertTrue(v.flagged)
        self.assertNotEqual(v.reason, "")
        self.assertNotIn("no friction signals", v.reason)

    def test_empty_session_does_not_crash(self):
        s = make_session([])
        v = score_session(s)
        self.assertFalse(v.flagged)

    def test_confidence_direct_when_native_signal_fires(self):
        # unhandled_exception is a native PostHog verdict, not our heuristic.
        s = make_session(
            [{"t": 0, "type": "$exception", "message": "boom", "handled": False}]
        )
        v = score_session(s)
        self.assertEqual(v.confidence, "direct")

    def test_confidence_inferred_when_only_heuristic_signals_fire(self):
        # repeated_target_without_progress + terminal_abandonment are both
        # our own inference, not a native PostHog verdict.
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/form"},
                {"t": 5, "type": "$autocapture", "event": "click", "element": "button", "text": "Save"},
                {"t": 40, "type": "$autocapture", "event": "click", "element": "button", "text": "Save"},
                {"t": 45, "type": "$pageleave", "pathname": "/form", "converted": False},
            ]
        )
        v = score_session(s)
        self.assertEqual(v.confidence, "inferred")

    def test_confidence_none_when_nothing_fires(self):
        s = make_session(
            [{"t": 0, "type": "$pageview", "pathname": "/dashboard", "status": 200}]
        )
        v = score_session(s)
        self.assertEqual(v.confidence, "none")

    def test_borderline_flag_near_threshold(self):
        # A score just above FLAG_THRESHOLD (30) should be marked borderline
        # rather than presented with the same confidence as a high score.
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/x"},
                {
                    "t": 1,
                    "type": "$autocapture",
                    "event": "click",
                    "element": "button",
                    "text": "Go",
                    "attrs": {"disabled": True},
                },
            ]
        )
        v = score_session(s)
        # WEIGHT_DISABLED_INTERACTION (20.0) * client multiplier (1.0) = 20.0,
        # which is not flagged/borderline; use a debtor surface instead so
        # the multiplier (1.3x) pushes it near the 30.0 threshold.
        s2 = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/pay/INV-1"},
                {
                    "t": 1,
                    "type": "$autocapture",
                    "event": "click",
                    "element": "button",
                    "text": "Go",
                    "attrs": {"disabled": True},
                },
            ],
            persona=None,
        )
        v2 = score_session(s2)
        self.assertTrue(v2.borderline)


if __name__ == "__main__":
    unittest.main()
