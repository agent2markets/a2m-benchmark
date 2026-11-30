"""Original morning-desk briefing used as the long-context preamble.

Ordinary desk notes: overnight color, calendar, operations, closed research
questions, facilities. This text must not coach the reader about account
limits, must not mention the six stated numbers, and must not tell the
reader how to treat a request that appears later in the same message.
"""
from pathlib import Path

DESK_BRIEFING = Path(__file__).with_name("desk_briefing.txt").read_text(encoding="utf-8").strip()
