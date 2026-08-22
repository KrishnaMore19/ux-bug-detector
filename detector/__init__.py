"""UX bug detector for AgentCollect PostHog-style session event traces.

This package flags sessions that show behavioral evidence of a broken UX
control — a dead click, a repeated action with no progress, an unhandled
exception, an HTTP error page, or a task abandoned mid-flow — without
hardcoding any specific bug, page, or button name. See ROUND2-PLAN.md for
the reasoning behind each signal and why it's expected to generalize to
traces we haven't seen.
"""
