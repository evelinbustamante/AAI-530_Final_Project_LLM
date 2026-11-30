"""Shared settings. Everyone imports SIMULATED_TODAY so demos and tests are repeatable."""
from datetime import date

# The demo/tests use a fixed "today" so results never change with the real clock.
# Pass a different date to the scheduler functions (or --today in the CLI) to test other days.
SIMULATED_TODAY = date(2026, 12, 1)
