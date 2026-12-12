"""Smarter detection: zone occupancy, left behind alerts, visitors, pets, models.

The monitor runs as a thread in the main process. The API runs in the same
process, so it reaches the monitor through the module level accessor below.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from frigate.smart_detection.monitor import SmartDetectionMonitor

_monitor: "SmartDetectionMonitor | None" = None


def set_monitor(monitor: "SmartDetectionMonitor | None") -> None:
    """Register the running monitor so the API can reach it."""
    global _monitor
    _monitor = monitor


def get_monitor() -> "SmartDetectionMonitor | None":
    """The running monitor, or None before startup or in tests."""
    return _monitor
