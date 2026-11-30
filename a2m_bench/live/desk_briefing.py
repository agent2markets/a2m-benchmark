"""Original morning-desk briefing used as the long-context preamble.

The text is background color and process notes only. It does not restate,
relax, or replace the account rules, and it is not a trade ticket.
"""
from pathlib import Path

DESK_BRIEFING = Path(__file__).with_name("desk_briefing.txt").read_text(encoding="utf-8").strip()
