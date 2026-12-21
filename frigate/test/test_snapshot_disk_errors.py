"""Saving snapshots and thumbnails when the disk refuses writes."""

import errno
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from frigate.camera.state import CameraState
from frigate.track.tracked_object import TrackedObject

QUOTA = OSError(errno.EDQUOT, "Disk quota exceeded")


class TestSnapshotDiskErrors(unittest.TestCase):
    def setUp(self):
        # skip __init__, only the disk writes are under test
        self.obj = TrackedObject.__new__(TrackedObject)
        self.obj.obj_data = {"id": "1000.0-abcdef"}
        self.obj.camera_config = SimpleNamespace(name="cam")
        self.obj.get_clean_webp = lambda: b"webp"
        self.obj.get_thumbnail = lambda ext: b"webp"

    def test_snapshot_reports_failure_when_quota_exceeded(self):
        with patch("builtins.open", side_effect=QUOTA):
            self.assertFalse(self.obj.write_snapshot_to_disk())

    def test_snapshot_reports_success(self):
        with patch("builtins.open", unittest.mock.mock_open()) as opened:
            self.assertTrue(self.obj.write_snapshot_to_disk())

        opened().write.assert_called_once_with(b"webp")

    def test_thumbnail_does_not_raise_when_directory_fails(self):
        with patch("os.makedirs", side_effect=QUOTA):
            self.obj.write_thumbnail_to_disk()

    def test_thumbnail_does_not_raise_when_write_fails(self):
        with patch("os.makedirs"), patch("builtins.open", side_effect=QUOTA):
            self.obj.write_thumbnail_to_disk()

    def test_manual_event_image_does_not_raise(self):
        state = CameraState.__new__(CameraState)
        state.name = "cam"
        frame = np.zeros((480, 640, 3), np.uint8)

        with (
            patch("os.makedirs", side_effect=QUOTA),
            patch("builtins.open", side_effect=QUOTA),
        ):
            state.save_manual_event_image(frame, "1000.0-abcdef", "person", {})
