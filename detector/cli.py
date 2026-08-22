"""Command-line entrypoint: run the detector over a JSONL trace file.

Usage:
    python -m detector.cli data/session_traces.jsonl
    python -m detector.cli data/session_traces.jsonl --output results.jsonl
    python -m detector.cli data/session_traces.jsonl --flagged-only --pretty
"""

from __future__ import annotations

import argparse
import json
import sys

from .models import iter_sessions
from .scoring import score_session


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Flag broken UX sessions from PostHog-style session event traces."
    )
    parser.add_argument("input", help="Path to a session_traces.jsonl file")
    parser.add_argument(
        "--output",
        "-o",
        default=None,
        help="Write results as JSONL to this path (default: stdout)",
    )
    parser.add_argument(
        "--flagged-only",
        action="store_true",
        help="Only include sessions where flagged is true",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Print a human-readable summary table to stderr in addition to JSONL output",
    )
    return parser


def run(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    try:
        sessions = list(iter_sessions(args.input))
    except FileNotFoundError:
        print(f"error: input file not found: {args.input}", file=sys.stderr)
        return 1
    except IsADirectoryError:
        print(f"error: input path is a directory, not a file: {args.input}", file=sys.stderr)
        return 1
    except PermissionError:
        print(f"error: permission denied reading input file: {args.input}", file=sys.stderr)
        return 1
    except UnicodeDecodeError as exc:
        print(f"error: input file is not valid UTF-8 text: {exc}", file=sys.stderr)
        return 1

    verdicts = []
    for session in sessions:
        # A session that parsed successfully (Session.from_dict validated
        # its shape) can still trip an unexpected edge case inside a
        # signal function on production data we haven't seen. That
        # shouldn't take down every other session in the same batch --
        # skip it, report it, keep scoring the rest.
        try:
            verdicts.append(score_session(session))
        except Exception as exc:  # noqa: BLE001 -- intentionally broad, see above
            print(
                f"warning: skipping session {session.session_id!r} -- scoring failed: "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )

    if args.flagged_only:
        verdicts = [v for v in verdicts if v.flagged]

    try:
        out_fh = open(args.output, "w", encoding="utf-8") if args.output else sys.stdout
    except (FileNotFoundError, PermissionError, IsADirectoryError) as exc:
        print(f"error: cannot open output path {args.output!r}: {exc}", file=sys.stderr)
        return 1

    try:
        for v in verdicts:
            out_fh.write(json.dumps(v.to_dict()) + "\n")
    finally:
        if args.output:
            out_fh.close()

    if args.pretty:
        _print_table(verdicts)

    return 0


def _print_table(verdicts) -> None:
    header = f"{'session_id':<12} {'flag':<6} {'severity':<9} {'score':>6}  signals / reason"
    print(header, file=sys.stderr)
    print("-" * len(header), file=sys.stderr)
    for v in verdicts:
        flag = "YES" if v.flagged else "no"
        print(
            f"{v.session_id:<12} {flag:<6} {v.severity:<9} {v.score:>6.1f}  "
            f"[{', '.join(v.signals) or '-'}] {v.reason}",
            file=sys.stderr,
        )


if __name__ == "__main__":
    raise SystemExit(run())
