"""Property map: camera layout, cross-camera tracking, and the sound locator.

The monitor runs as a thread in the main process. The API runs in the same
process, so it reaches the monitor through the module level accessor below.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from frigate.property_map.monitor import PropertyMapMonitor

_monitor: "PropertyMapMonitor | None" = None


def set_monitor(monitor: "PropertyMapMonitor | None") -> None:
    """Register the running monitor so the API can reach it."""
    global _monitor
    _monitor = monitor


def get_monitor() -> "PropertyMapMonitor | None":
    """The running monitor, or None before startup or in tests."""
    return _monitor
