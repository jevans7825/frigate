"""Household helpers: camera health, tamper checks, mail alerts, and bin night.

The monitor runs as a thread in the main process. The API runs in the same
process, so it reaches the monitor through the module level accessor below
instead of a new argument threaded through the FastAPI app factory.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from frigate.household.monitor import HouseholdMonitor

_monitor: "HouseholdMonitor | None" = None


def set_monitor(monitor: "HouseholdMonitor | None") -> None:
    """Register the running monitor so the API can reach it."""
    global _monitor
    _monitor = monitor


def get_monitor() -> "HouseholdMonitor | None":
    """The running monitor, or None before startup or in tests."""
    return _monitor
