"""Tests for the household helpers: offline, tamper, mail, and bin night."""

import datetime
import json
import tempfile
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import cv2
import numpy as np

from frigate.config import FrigateConfig
from frigate.config.household import BinNightConfig, MailAlertConfig
from frigate.household import monitor as monitor_module
from frigate.household.bins import BinNightScheduler, is_collection_day, next_collection
from frigate.household.health import (
    CameraTamperState,
    OfflineTracker,
    TamperReason,
    TamperThresholds,
    check_tamper,
    edge_similarity,
    frame_signature,
)
from frigate.household.mail import MailWatcher
from frigate.household.monitor import STARTUP_GRACE_S, HouseholdMonitor

THRESHOLDS = TamperThresholds(covered_std=8.0, moved_similarity=0.45, blur_ratio=0.35)


def scene(seed: int = 1, width: int = 640, height: int = 360) -> np.ndarray:
    """A synthetic color scene with plenty of edges, like a yard or a street."""
    rng = np.random.default_rng(seed)
    frame = np.full((height, width, 3), 90, np.uint8)

    for _ in range(25):
        x, y = int(rng.integers(0, width - 60)), int(rng.integers(0, height - 60))
        w, h = int(rng.integers(20, 120)), int(rng.integers(20, 120))
        color = tuple(int(c) for c in rng.integers(0, 255, 3))
        cv2.rectangle(frame, (x, y), (x + w, y + h), color, -1)

    return frame


class TestOfflineTracker(unittest.TestCase):
    def test_reports_offline_after_timeout_and_back_online(self):
        tracker = OfflineTracker(timeout=60)

        self.assertIsNone(tracker.update("front", 5.0, 0))
        self.assertIsNone(tracker.update("front", 0.0, 10))
        self.assertIsNone(tracker.update("front", 0.0, 69))

        change = tracker.update("front", 0.0, 70)
        assert change is not None
        self.assertTrue(change.offline)
        self.assertEqual(change.duration, 60)

        # still offline, nothing new to report
        self.assertIsNone(tracker.update("front", 0.0, 200))

        change = tracker.update("front", 5.0, 310)
        assert change is not None
        self.assertFalse(change.offline)
        self.assertEqual(change.duration, 300)

    def test_short_dropout_is_not_offline(self):
        tracker = OfflineTracker(timeout=60)
        tracker.update("front", 0.0, 0)
        self.assertIsNone(tracker.update("front", 3.0, 30))
        self.assertIsNone(tracker.update("front", 0.0, 40))
        self.assertIsNone(tracker.update("front", 0.0, 90))


class TestTamper(unittest.TestCase):
    def setUp(self):
        self.reference = frame_signature(scene(1))

    def test_same_view_is_healthy(self):
        current = frame_signature(scene(1))
        result = check_tamper(current, self.reference, 60.0, THRESHOLDS, False)
        self.assertEqual(result.reasons, [])
        self.assertGreater(result.similarity or 0, 0.9)

    def test_small_shift_is_not_a_move(self):
        shifted = np.roll(scene(1), 2, axis=1)
        result = check_tamper(
            frame_signature(shifted), self.reference, 60.0, THRESHOLDS, False
        )
        self.assertNotIn(TamperReason.moved, result.reasons)

    def test_different_view_is_moved(self):
        result = check_tamper(
            frame_signature(scene(7)), self.reference, 60.0, THRESHOLDS, False
        )
        self.assertEqual(result.reasons, [TamperReason.moved])

    def test_blurred_view_is_out_of_focus(self):
        blurred = cv2.GaussianBlur(scene(1), (31, 31), 12)
        result = check_tamper(
            frame_signature(blurred), self.reference, 60.0, THRESHOLDS, False
        )
        self.assertIn(TamperReason.blurred, result.reasons)

    def test_sudden_black_frame_is_covered(self):
        black = np.full((360, 640, 3), 3, np.uint8)
        result = check_tamper(
            frame_signature(black), self.reference, 60.0, THRESHOLDS, False
        )
        self.assertEqual(result.reasons, [TamperReason.covered])

    def test_gradual_darkness_is_not_covered(self):
        # dusk: the previous check was already nearly flat
        dark = np.full((360, 640, 3), 3, np.uint8)
        result = check_tamper(
            frame_signature(dark), self.reference, 10.0, THRESHOLDS, False
        )
        self.assertEqual(result.reasons, [])

    def test_covered_stays_covered_while_dark(self):
        dark = np.full((360, 640, 3), 3, np.uint8)
        result = check_tamper(
            frame_signature(dark), self.reference, 2.0, THRESHOLDS, True
        )
        self.assertEqual(result.reasons, [TamperReason.covered])

    def test_infrared_frames_are_detected(self):
        gray = cv2.cvtColor(scene(1), cv2.COLOR_BGR2GRAY)
        self.assertTrue(
            frame_signature(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)).infrared
        )
        self.assertFalse(self.reference.infrared)

    def test_featureless_reference_gives_no_move_signal(self):
        flat = np.zeros((180, 320), np.uint8)
        self.assertIsNone(edge_similarity(flat, flat))

    def test_alert_needs_consecutive_checks(self):
        state = CameraTamperState()
        moved = check_tamper(
            frame_signature(scene(7)), self.reference, 60.0, THRESHOLDS, False
        )
        healthy = check_tamper(
            frame_signature(scene(1)), self.reference, 60.0, THRESHOLDS, False
        )

        self.assertEqual(state.record(moved, 3), (set(), set()))
        self.assertEqual(state.record(healthy, 3), (set(), set()))
        state.record(moved, 3)
        state.record(moved, 3)
        raised, cleared = state.record(moved, 3)
        self.assertEqual(raised, {TamperReason.moved})
        self.assertEqual(cleared, set())

        raised, cleared = state.record(healthy, 3)
        self.assertEqual((raised, cleared), (set(), {TamperReason.moved}))


def tracked(
    object_id: str,
    zones: list[str],
    label: str = "person",
    sub_label: Any = None,
    false_positive: bool = False,
) -> dict[str, Any]:
    return {
        "id": object_id,
        "label": label,
        "sub_label": sub_label,
        "current_zones": zones,
        "false_positive": false_positive,
    }


class TestMailWatcher(unittest.TestCase):
    def setUp(self):
        self.config = MailAlertConfig(
            enabled=True,
            camera="front",
            zone="letterbox",
            min_time=2,
            cooldown=600,
            ignore_labels_with_sub_label=["alex"],
        )
        self.watcher = MailWatcher(self.config)

    def test_delivery_after_min_time(self):
        self.assertIsNone(self.watcher.update([tracked("a", ["letterbox"])], 100))
        self.assertIsNone(self.watcher.update([tracked("a", ["letterbox"])], 101))
        delivery = self.watcher.update([tracked("a", ["letterbox"])], 102)
        assert delivery is not None
        self.assertEqual(delivery.event_id, "a")
        self.assertTrue(self.watcher.waiting)

        # the same visit is reported once
        self.assertIsNone(self.watcher.update([tracked("a", ["letterbox"])], 110))

    def test_passing_by_is_not_a_delivery(self):
        self.watcher.update([tracked("a", ["letterbox"])], 100)
        self.watcher.update([tracked("a", ["driveway"])], 101)
        self.assertIsNone(self.watcher.update([tracked("a", ["letterbox"])], 102))

    def test_ignores_household_members_and_other_labels(self):
        objects = [
            tracked("a", ["letterbox"], sub_label=["alex", 0.9]),
            tracked("b", ["letterbox"], label="cat"),
            tracked("c", ["letterbox"], false_positive=True),
        ]
        self.watcher.update(objects, 100)
        self.assertIsNone(self.watcher.update(objects, 105))

    def test_cooldown_and_collection(self):
        self.watcher.update([tracked("a", ["letterbox"])], 100)
        self.assertIsNotNone(self.watcher.update([tracked("a", ["letterbox"])], 103))

        self.watcher.update([tracked("b", ["letterbox"])], 200)
        self.assertIsNone(self.watcher.update([tracked("b", ["letterbox"])], 203))

        self.watcher.mark_collected(300)
        self.assertFalse(self.watcher.waiting)

        self.watcher.update([tracked("c", ["letterbox"])], 800)
        self.assertIsNotNone(self.watcher.update([tracked("c", ["letterbox"])], 803))
        self.assertTrue(self.watcher.waiting)


class TestBinNight(unittest.TestCase):
    def setUp(self):
        # 2026-12-15 is a Tuesday
        self.config = BinNightConfig(
            enabled=True,
            camera="front",
            reminder_time="19:00",
            repeat_minutes=60,
            repeat_until="21:30",
            bins=[
                {"name": "Rubbish", "weekday": "tuesday"},
                {
                    "name": "Recycling",
                    "weekday": "tuesday",
                    "every_weeks": 2,
                    "start_date": "2026-12-15",
                },
            ],
        )

    def test_fortnightly_schedule(self):
        recycling = self.config.bins[1]
        self.assertTrue(is_collection_day(recycling, datetime.date(2026, 12, 15)))
        self.assertFalse(is_collection_day(recycling, datetime.date(2026, 12, 22)))
        self.assertTrue(is_collection_day(recycling, datetime.date(2026, 12, 29)))
        self.assertTrue(is_collection_day(recycling, datetime.date(2026, 12, 1)))

        upcoming = next_collection(self.config, datetime.date(2026, 12, 16))
        self.assertEqual(upcoming, (datetime.date(2026, 12, 22), ["Rubbish"]))

    def test_rejects_start_date_on_wrong_weekday(self):
        with self.assertRaises(ValueError):
            BinNightConfig(
                enabled=True,
                camera="front",
                bins=[
                    {
                        "name": "Garden",
                        "weekday": "monday",
                        "every_weeks": 2,
                        "start_date": "2026-12-15",
                    }
                ],
            )

    def test_reminders_repeat_until_marked_out(self):
        scheduler = BinNightScheduler(self.config)
        monday = datetime.datetime(2026, 12, 14, 18, 59)

        self.assertIsNone(scheduler.check(monday))

        first = scheduler.check(monday.replace(hour=19, minute=0))
        assert first is not None
        self.assertEqual(first.bins, ["Rubbish", "Recycling"])
        self.assertFalse(first.repeat)

        self.assertIsNone(scheduler.check(monday.replace(hour=19, minute=30)))

        repeat = scheduler.check(monday.replace(hour=20, minute=0))
        assert repeat is not None
        self.assertTrue(repeat.repeat)

        scheduler.mark_done(monday.replace(hour=20, minute=10))
        self.assertIsNone(scheduler.check(monday.replace(hour=21, minute=0)))

    def test_no_reminder_on_other_nights_or_late_start(self):
        scheduler = BinNightScheduler(self.config)
        self.assertIsNone(scheduler.check(datetime.datetime(2026, 12, 15, 19, 0)))
        # Frigate started after the window closed
        self.assertIsNone(scheduler.check(datetime.datetime(2026, 12, 14, 22, 0)))


class FakePublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, Any, bool]] = []

    def publish(self, topic: str, payload: Any, retain: bool = False) -> None:
        self.messages.append((topic, payload, retain))

    def notifications(self) -> list[dict[str, Any]]:
        return [
            json.loads(payload)
            for topic, payload, _ in self.messages
            if topic == "camera_monitoring"
        ]

    def state(self, topic: str) -> Any:
        values = [payload for t, payload, _ in self.messages if t == topic]
        return values[-1] if values else None


class FakeFrames:
    def __init__(self) -> None:
        self.frame: np.ndarray | None = scene(1)
        self.frame_time = 0.0
        self.objects: list[dict[str, Any]] = []

    def get_current_frame(self, camera: str, draw_options: dict[str, Any] = {}):
        return self.frame

    def get_current_frame_time(self, camera: str) -> float:
        return self.frame_time

    def get_tracked_objects(self, camera: str) -> list[dict[str, Any]]:
        return self.objects


class TestHouseholdMonitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        for name, value in (
            ("HOUSEHOLD_DIR", self.tmp.name),
            ("TAMPER_DIR", f"{self.tmp.name}/tamper"),
        ):
            dir_patch = patch.object(monitor_module, name, value)
            dir_patch.start()
            self.addCleanup(dir_patch.stop)

        self.raised: list[tuple] = []
        self.resolved: list[tuple] = []
        raise_patch = patch.object(
            monitor_module,
            "raise_notice",
            lambda kind, scope=None, params=None: self.raised.append((kind, scope)),
        )
        resolve_patch = patch.object(
            monitor_module,
            "resolve_notice",
            lambda kind, scope=None: self.resolved.append((kind, scope)),
        )
        raise_patch.start()
        resolve_patch.start()
        self.addCleanup(raise_patch.stop)
        self.addCleanup(resolve_patch.stop)

        self.config = FrigateConfig(
            mqtt={"host": "mqtt"},
            cameras={
                "front": {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"width": 640, "height": 360, "fps": 5},
                    "zones": {"letterbox": {"coordinates": "0,0,100,0,100,100,0,100"}},
                }
            },
            household={
                "camera_offline": {"timeout": 30},
                "tamper": {"enabled": True, "check_interval": 10, "confirm_checks": 2},
                "mail": {"enabled": True, "camera": "front", "zone": "letterbox"},
            },
        )
        self.fps = SimpleNamespace(value=5.0)
        self.publisher = FakePublisher()
        self.frames = FakeFrames()
        self.monitor = HouseholdMonitor(
            self.config,
            {"front": SimpleNamespace(camera_fps=self.fps)},
            self.frames,
            self.publisher,
            stop_event=SimpleNamespace(),
        )
        self.start = self.monitor.started_at + STARTUP_GRACE_S

    def tick(self, offset: float) -> None:
        self.frames.frame_time = self.start + offset
        self.monitor.tick(self.start + offset)

    def test_offline_and_back_online(self):
        self.tick(0)
        self.assertEqual(self.publisher.state("front/connection"), "online")

        self.fps.value = 0.0
        self.tick(5)
        self.tick(36)
        self.assertEqual(self.publisher.state("front/connection"), "offline")
        self.assertIn(("camera_offline", "front"), self.raised)
        self.assertEqual(self.publisher.notifications()[-1]["kind"], "camera_offline")

        self.fps.value = 5.0
        self.tick(100)
        self.assertEqual(self.publisher.state("front/connection"), "online")
        self.assertIn(("camera_offline", "front"), self.resolved)
        self.assertEqual(self.publisher.notifications()[-1]["kind"], "camera_online")

    def test_tamper_alert_after_confirm_checks(self):
        # the first healthy check stores the reference
        self.tick(0)
        self.assertTrue(self.monitor.tamper_states["front"].references)

        self.frames.frame = scene(7)
        self.tick(10)
        self.assertEqual(self.raised, [])
        self.tick(20)
        self.assertIn(("camera_tamper", "front"), self.raised)
        self.assertEqual(self.publisher.state("front/tamper"), "moved")
        notification = self.publisher.notifications()[-1]
        self.assertEqual(notification["kind"], "camera_tamper")
        self.assertTrue(notification["image"].startswith("clips/household/tamper-"))

        self.frames.frame = scene(1)
        self.tick(30)
        self.assertEqual(self.publisher.state("front/tamper"), "ok")
        self.assertIn(("camera_tamper", "front"), self.resolved)

    def test_reset_tamper_forgets_reference(self):
        self.tick(0)
        self.assertTrue(self.monitor.reset_tamper("front"))
        self.assertFalse(self.monitor.tamper_states["front"].references)
        self.assertFalse(self.monitor.reset_tamper("missing"))

    def test_mail_delivery_notifies_and_collects(self):
        self.frames.objects = [tracked("abc", ["letterbox"])]
        self.tick(0)
        self.tick(3)

        notification = self.publisher.notifications()[-1]
        self.assertEqual(notification["kind"], "mail")
        self.assertEqual(notification["direct_url"], "/explore?event_id=abc")
        self.assertEqual(
            json.loads(self.publisher.state("front/mail"))["state"], "delivered"
        )

        self.monitor.mark_mail_collected(self.start + 10)
        self.assertEqual(
            json.loads(self.publisher.state("front/mail"))["state"], "empty"
        )

    def test_status_reports_every_helper(self):
        self.tick(0)
        status = self.monitor.status()
        self.assertEqual(status["camera_offline"]["offline"], {})
        self.assertIn("front", status["tamper"]["cameras"])
        self.assertTrue(status["mail"]["enabled"])
        self.assertFalse(status["bin_night"]["enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
