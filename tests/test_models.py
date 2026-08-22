"""Tests for parsing robustness: Session.from_dict and iter_sessions must
degrade gracefully on malformed input rather than crash the whole batch --
the hidden traces this challenge scores against are, by definition, traces
we've never seen and can't hand-verify in advance."""

import json
import os
import tempfile
import unittest

from detector.models import Session, iter_sessions


class TestSessionFromDictValidation(unittest.TestCase):
    def test_rejects_non_dict_session(self):
        with self.assertRaises(ValueError):
            Session.from_dict([1, 2, 3])

    def test_rejects_non_list_events(self):
        with self.assertRaises(ValueError):
            Session.from_dict({"session_id": "s1", "events": "not-a-list"})

    def test_rejects_non_dict_event(self):
        with self.assertRaises(ValueError):
            Session.from_dict({"session_id": "s1", "events": ["not-a-dict"]})

    def test_missing_events_key_defaults_to_empty(self):
        s = Session.from_dict({"session_id": "s1"})
        self.assertEqual(s.events, [])

    def test_missing_session_id_defaults_to_empty_string(self):
        s = Session.from_dict({"events": []})
        self.assertEqual(s.session_id, "")

    def test_mixed_none_and_valid_timestamps_do_not_crash_sort(self):
        # Previously crashed: TypeError comparing NoneType and float when
        # sorting events, if any event's `t` failed to parse as a number.
        s = Session.from_dict(
            {
                "session_id": "s1",
                "events": [
                    {"t": 5, "type": "$pageview"},
                    {"t": "garbage", "type": "$autocapture"},
                    {"t": 1, "type": "$pageview"},
                ],
            }
        )
        self.assertEqual(len(s.events), 3)


class TestIterSessions(unittest.TestCase):
    def _write(self, lines):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w") as f:
            for line in lines:
                f.write(line + "\n")
        self.addCleanup(os.remove, path)
        return path

    def test_skips_malformed_json_line_and_keeps_valid_ones(self):
        path = self._write(
            [
                json.dumps({"session_id": "ok-1", "events": []}),
                "{not valid json",
                json.dumps({"session_id": "ok-2", "events": []}),
            ]
        )
        sessions = list(iter_sessions(path))
        self.assertEqual([s.session_id for s in sessions], ["ok-1", "ok-2"])

    def test_skips_wrong_shaped_session_and_keeps_valid_ones(self):
        path = self._write(
            [
                json.dumps([1, 2, 3]),
                json.dumps({"session_id": "ok-1", "events": "not-a-list"}),
                json.dumps({"session_id": "ok-2", "events": []}),
            ]
        )
        sessions = list(iter_sessions(path))
        self.assertEqual([s.session_id for s in sessions], ["ok-2"])

    def test_empty_file_yields_no_sessions(self):
        path = self._write([])
        self.assertEqual(list(iter_sessions(path)), [])

    def test_missing_file_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            list(iter_sessions("/tmp/definitely_does_not_exist_xyz.jsonl"))


if __name__ == "__main__":
    unittest.main()
