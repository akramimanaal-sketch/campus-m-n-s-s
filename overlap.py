def overlaps(a_start, a_end, b_start, b_end):
    """Two ranges overlap iff each one starts before the other ends.
    Back-to-back slots (10:00-11:00 and 11:00-12:00) are allowed because the comparisons are strict.
    'HH:MM' strings compare correctly as text."""
    return a_start < b_end and a_end > b_start
