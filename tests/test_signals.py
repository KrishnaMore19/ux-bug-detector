"""Unit tests for individual signal functions.

Each test builds a minimal synthetic session — not one of the 8 example
traces — to prove the signal logic is structural (works on any element
name, any pathname) rather than fitted to the challenge's specific
examples.
"""

import unittest

from detector import signals
from detector.models import Session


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


class TestUnhandledException(unittest.TestCase):
    def test_fires_on_unhandled(self):
        s = make_session([{"t": 1, "type": "$exception", "message": "boom", "handled": False}])
        result = signals.unhandled_exception(s)
        self.assertTrue(result.fired)
        self.assertGreater(result.weight, 0)

    def test_does_not_fire_on_handled(self):
        s = make_session([{"t": 1, "type": "$exception", "message": "card declined", "handled": True}])
        result = signals.unhandled_exception(s)
        self.assertFalse(result.fired)

    def test_no_exceptions_at_all(self):
        s = make_session([{"t": 1, "type": "$pageview", "pathname": "/anything"}])
        self.assertFalse(signals.unhandled_exception(s).fired)


class TestHttpErrorPage(unittest.TestCase):
    def test_fires_on_404(self):
        s = make_session([{"t": 1, "type": "$pageview", "pathname": "/whatever", "status": 404}])
        self.assertTrue(signals.http_error_page(s).fired)

    def test_fires_on_500(self):
        s = make_session([{"t": 1, "type": "$pageview", "pathname": "/whatever", "status": 500}])
        self.assertTrue(signals.http_error_page(s).fired)

    def test_does_not_fire_on_200(self):
        s = make_session([{"t": 1, "type": "$pageview", "pathname": "/whatever", "status": 200}])
        self.assertFalse(signals.http_error_page(s).fired)

    def test_missing_status_does_not_crash(self):
        s = make_session([{"t": 1, "type": "$pageview", "pathname": "/whatever"}])
        self.assertFalse(signals.http_error_page(s).fired)


class TestDeadClicks(unittest.TestCase):
    def test_fires_on_any_dead_click(self):
        s = make_session([{"t": 1, "type": "$dead_click", "element": "a", "text": "Help"}])
        self.assertTrue(signals.dead_clicks(s).fired)

    def test_caps_weight_regardless_of_volume(self):
        many = [{"t": i, "type": "$dead_click", "element": "a", "text": "Help"} for i in range(50)]
        s = make_session(many)
        result = signals.dead_clicks(s)
        self.assertLessEqual(result.weight, signals.WEIGHT_DEAD_CLICK * signals.MAX_DEAD_CLICK_EVENTS_COUNTED)


class TestRageclick(unittest.TestCase):
    def test_fires_and_scales_with_count(self):
        low = make_session([{"t": 1, "type": "$rageclick", "element": "button", "text": "X", "count": 2}])
        high = make_session([{"t": 1, "type": "$rageclick", "element": "button", "text": "X", "count": 10}])
        self.assertTrue(signals.rageclick(low).fired)
        self.assertGreater(signals.rageclick(high).weight, signals.rageclick(low).weight)

    def test_caps_at_max_weight(self):
        s = make_session([{"t": 1, "type": "$rageclick", "element": "button", "text": "X", "count": 1000}])
        self.assertLessEqual(signals.rageclick(s).weight, signals.RAGECLICK_CAP)


class TestRepeatedTargetWithoutProgress(unittest.TestCase):
    def test_fires_on_spaced_out_repeat_no_navigation(self):
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/form"},
                {"t": 5, "type": "$autocapture", "event": "click", "element": "button", "text": "Save"},
                {"t": 40, "type": "$autocapture", "event": "click", "element": "button", "text": "Save"},
            ]
        )
        self.assertTrue(signals.repeated_target_without_progress(s).fired)

    def test_does_not_fire_when_navigation_happens_between_clicks(self):
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/list"},
                {"t": 5, "type": "$autocapture", "event": "click", "element": "a", "text": "Item"},
                {"t": 6, "type": "$pageview", "pathname": "/list"},
                {"t": 10, "type": "$autocapture", "event": "click", "element": "a", "text": "Item"},
            ]
        )
        # A pageview occurred between the two clicks -> treated as a fresh context.
        self.assertFalse(signals.repeated_target_without_progress(s).fired)

    def test_single_click_does_not_fire(self):
        s = make_session(
            [{"t": 5, "type": "$autocapture", "event": "click", "element": "button", "text": "Save"}]
        )
        self.assertFalse(signals.repeated_target_without_progress(s).fired)


class TestDisabledControlInteraction(unittest.TestCase):
    def test_fires_on_disabled_true(self):
        s = make_session(
            [
                {
                    "t": 1,
                    "type": "$autocapture",
                    "event": "click",
                    "element": "button",
                    "text": "Submit",
                    "attrs": {"disabled": True},
                }
            ]
        )
        self.assertTrue(signals.disabled_control_interaction(s).fired)

    def test_does_not_fire_when_enabled(self):
        s = make_session(
            [
                {
                    "t": 1,
                    "type": "$autocapture",
                    "event": "click",
                    "element": "button",
                    "text": "Submit",
                    "attrs": {"disabled": False},
                }
            ]
        )
        self.assertFalse(signals.disabled_control_interaction(s).fired)

    def test_missing_attrs_does_not_crash(self):
        s = make_session(
            [{"t": 1, "type": "$autocapture", "event": "click", "element": "button", "text": "Submit"}]
        )
        self.assertFalse(signals.disabled_control_interaction(s).fired)


class TestTerminalAbandonment(unittest.TestCase):
    def test_does_not_fire_alone_even_with_converted_false(self):
        s = make_session(
            [{"t": 10, "type": "$pageleave", "pathname": "/x", "converted": False}]
        )
        result = signals.terminal_abandonment(s, other_signals_fired=False)
        self.assertFalse(result.fired)

    def test_fires_when_combined_with_other_evidence(self):
        s = make_session(
            [{"t": 10, "type": "$pageleave", "pathname": "/x", "converted": False}]
        )
        result = signals.terminal_abandonment(s, other_signals_fired=True)
        self.assertTrue(result.fired)

    def test_does_not_fire_when_no_converted_key(self):
        s = make_session([{"t": 10, "type": "$pageleave", "pathname": "/x"}])
        result = signals.terminal_abandonment(s, other_signals_fired=True)
        self.assertFalse(result.fired)

    def test_does_not_fire_when_converted_true(self):
        s = make_session([{"t": 10, "type": "$pageleave", "pathname": "/x", "converted": True}])
        result = signals.terminal_abandonment(s, other_signals_fired=True)
        self.assertFalse(result.fired)


class TestNavigationOscillation(unittest.TestCase):
    def test_fires_on_repeated_round_trips(self):
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/a"},
                {"t": 1, "type": "$pageview", "pathname": "/b"},
                {"t": 2, "type": "$pageview", "pathname": "/a"},
                {"t": 3, "type": "$pageview", "pathname": "/b"},
            ]
        )
        self.assertTrue(signals.navigation_oscillation(s).fired)

    def test_does_not_fire_on_single_round_trip(self):
        s = make_session(
            [
                {"t": 0, "type": "$pageview", "pathname": "/a"},
                {"t": 1, "type": "$pageview", "pathname": "/b"},
                {"t": 2, "type": "$pageview", "pathname": "/a"},
            ]
        )
        self.assertFalse(signals.navigation_oscillation(s).fired)


if __name__ == "__main__":
    unittest.main()
