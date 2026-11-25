"""Live paired evaluation: bare Alpaca vs Alpaca through A2M.

Nothing here is synthetic. Orders are real paper orders on one shared Alpaca
paper account. The benchmark never trusts either path's own verdict: an
independent oracle replays the venue's own order/fill record.
"""
