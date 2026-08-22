import unittest

from detector.models import Session
from detector.surfaces import classify, DEBTOR, CLIENT, MARKETING, OTHER, UNKNOWN


def make_session(events, persona=None):
    return Session.from_dict(
        {
            "session_id": "s",
            "persona": persona,
            "start": "2026-01-01T00:00:00Z",
            "duration_s": 10,
            "events": events,
        }
    )


class TestClassify(unittest.TestCase):
    def test_persona_field_wins(self):
        s = make_session([{"t": 0, "type": "$pageview", "pathname": "/dashboard"}], persona="debtor")
        self.assertEqual(classify(s), DEBTOR)

    def test_pathname_fallback_debtor(self):
        s = make_session([{"t": 0, "type": "$pageview", "pathname": "/pay/INV-1"}])
        self.assertEqual(classify(s), DEBTOR)

    def test_pathname_fallback_client(self):
        s = make_session([{"t": 0, "type": "$pageview", "pathname": "/reports"}])
        self.assertEqual(classify(s), CLIENT)

    def test_unmatched_pathname_falls_back_to_unknown(self):
        s = make_session([{"t": 0, "type": "$pageview", "pathname": "/xyz-not-a-real-route"}])
        self.assertEqual(classify(s), UNKNOWN)
        self.assertEqual(classify(s), OTHER)  # legacy alias still resolves

    def test_no_events_falls_back_to_unknown(self):
        s = make_session([])
        self.assertEqual(classify(s), UNKNOWN)

    def test_pathname_fallback_marketing(self):
        s = make_session([{"t": 0, "type": "$pageview", "pathname": "/pricing"}])
        self.assertEqual(classify(s), MARKETING)

    def test_persona_marketing_wins(self):
        s = make_session([{"t": 0, "type": "$pageview", "pathname": "/dashboard"}], persona="visitor")
        self.assertEqual(classify(s), MARKETING)

    def test_marketing_multiplier_below_unknown(self):
        # A page we can't classify at all should not be scored as *less*
        # critical than a page we've confidently identified as marketing.
        self.assertLess(MARKETING.criticality_multiplier, UNKNOWN.criticality_multiplier)


if __name__ == "__main__":
    unittest.main()
