"""Tests for the video and clip tools that don't need the HTTP API."""

import datetime
import unittest
import unittest.mock

import cv2
import numpy as np
from pydantic import ValidationError

from frigate.config.video_tools import HighlightReelConfig, VideoToolsConfig
from frigate.video_tools.clips import (
    PlaylistEntry,
    Window,
    merge_windows,
    playlist_entries,
)
from frigate.video_tools.enhance import (
    EnhanceOptions,
    align_to,
    crop_relative,
    enhance,
    output_scale,
)
from frigate.video_tools.highlights import ReelRequest, plan_windows
from frigate.video_tools.share import is_valid_token, new_token


class Segment:
    """Stands in for a Recordings row."""

    def __init__(self, path: str, start: float, end: float) -> None:
        self.path = path
        self.start_time = start
        self.end_time = end


class Review:
    def __init__(self, start: float, end: float | None) -> None:
        self.start_time = start
        self.end_time = end


class TestPlaylist(unittest.TestCase):
    def test_trims_first_and_last_segment(self):
        segments = [
            Segment("a.mp4", 100, 110),
            Segment("b.mp4", 110, 120),
            Segment("c.mp4", 120, 130),
        ]

        self.assertEqual(
            playlist_entries(segments, 105, 125),
            [
                PlaylistEntry("a.mp4", 5.0, None),
                PlaylistEntry("b.mp4", None, None),
                PlaylistEntry("c.mp4", None, 5.0),
            ],
        )

    def test_range_inside_one_segment(self):
        entries = playlist_entries([Segment("a.mp4", 100, 110)], 102, 104.5)
        self.assertEqual(entries, [PlaylistEntry("a.mp4", 2.0, 4.5)])

    def test_skips_segments_outside_range(self):
        segments = [Segment("a.mp4", 90, 100), Segment("b.mp4", 130, 140)]
        self.assertEqual(playlist_entries(segments, 100, 130), [])


class TestWindows(unittest.TestCase):
    def test_merges_overlapping_windows_on_same_camera(self):
        merged = merge_windows(
            [
                Window("cam", 10, 20),
                Window("cam", 19, 30),
                Window("cam", 40, 50),
                Window("cam", 0, 0),
            ]
        )
        self.assertEqual(merged, [Window("cam", 10, 30), Window("cam", 40, 50)])

    def test_keeps_cameras_apart(self):
        merged = merge_windows([Window("a", 10, 20), Window("b", 15, 25)])
        self.assertEqual(len(merged), 2)

    def test_reel_windows_follow_review_items(self):
        request = ReelRequest(
            camera="cam",
            start=0,
            end=1000,
            severity=["alert"],
            seconds_per_item=8,
            pre_roll=2,
            max_items=2,
            name="reel",
        )
        windows = plan_windows(
            [Review(100, 200), Review(300, 302), Review(500, 600)], "cam", request
        )

        # long item: 2s before plus 8s; short item stops a second after its
        # end; the third item is past max_items
        self.assertEqual(windows, [Window("cam", 98, 108), Window("cam", 298, 303)])


class TestConfig(unittest.TestCase):
    def test_defaults(self):
        config = VideoToolsConfig()
        self.assertTrue(config.share_links.enabled)
        self.assertFalse(config.highlights.auto)
        self.assertEqual(config.highlights.severity, ["alert"])

    def test_time_is_normalized(self):
        self.assertEqual(HighlightReelConfig(time="7:05").time, "07:05")

    def test_rejects_bad_time_and_severity(self):
        with self.assertRaises(ValidationError):
            HighlightReelConfig(time="25:00")

        with self.assertRaises(ValidationError):
            HighlightReelConfig(severity=["motion"])


class TestEnhance(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        self.frame = rng.integers(0, 255, (120, 160, 3), dtype=np.uint8)

    def test_crop_is_relative(self):
        crop = crop_relative(self.frame, EnhanceOptions(x=0.5, y=0.5, w=0.25, h=0.5))
        self.assertEqual(crop.shape, (60, 40, 3))

    def test_crop_has_a_minimum_size(self):
        crop = crop_relative(
            self.frame, EnhanceOptions(x=0.99, y=0.99, w=0.001, h=0.001)
        )
        self.assertGreater(crop.size, 0)

    def test_upscales_crop(self):
        image = enhance(
            [self.frame],
            EnhanceOptions(x=0, y=0, w=0.5, h=0.5, scale=3, denoise=False),
        )
        self.assertEqual(image.shape, (180, 240, 3))

    def test_output_is_capped(self):
        self.assertAlmostEqual(output_scale((2000, 3000, 3), 4), 4096 / 3000)
        self.assertEqual(output_scale((100, 100, 3), 0.5), 1.0)

    def _textured(self) -> np.ndarray:
        rng = np.random.default_rng(1)
        texture = rng.integers(0, 255, (15, 20, 3)).astype(np.uint8)
        return cv2.resize(texture, (80, 60), interpolation=cv2.INTER_CUBIC)

    def test_stack_removes_noise(self):
        clean = self._textured()
        rng = np.random.default_rng(2)
        frames = [
            np.clip(
                clean.astype(np.int16) + rng.integers(-30, 30, clean.shape), 0, 255
            ).astype(np.uint8)
            for _ in range(9)
        ]
        opts = EnhanceOptions(
            scale=1, denoise=False, sharpen=0, contrast=False, stack=9
        )
        single = enhance(frames[:1], opts)
        stacked = enhance(frames, opts)
        self.assertLess(
            np.abs(stacked.astype(int) - clean.astype(int)).mean(),
            np.abs(single.astype(int) - clean.astype(int)).mean() / 2,
        )

    def test_align_undoes_a_small_shift(self):
        clean = self._textured()
        shifted = np.roll(clean, (2, 3), axis=(0, 1))
        aligned = align_to(clean, shifted)
        self.assertIsNotNone(aligned)
        inner = (slice(6, -6), slice(6, -6))
        self.assertLess(
            np.abs(aligned[inner].astype(int) - clean[inner].astype(int)).mean(),
            np.abs(shifted[inner].astype(int) - clean[inner].astype(int)).mean() / 4,
        )

    def test_align_rejects_a_different_scene(self):
        rng = np.random.default_rng(5)
        other = rng.integers(0, 255, (60, 80, 3)).astype(np.uint8)
        self.assertIsNone(align_to(self._textured(), other))


class TestTokens(unittest.TestCase):
    def test_new_tokens_are_valid_and_unique(self):
        tokens = {new_token() for _ in range(50)}
        self.assertEqual(len(tokens), 50)
        self.assertTrue(all(is_valid_token(t) for t in tokens))

    def test_rejects_junk(self):
        self.assertFalse(is_valid_token("short"))
        self.assertFalse(is_valid_token("../../etc/passwd/aaaaaaaaaaaaaa"))
        self.assertFalse(is_valid_token("a" * 65))


class TestSchedulerTiming(unittest.TestCase):
    def test_due_day(self):
        from frigate.video_tools.highlights import VideoToolsScheduler

        config = unittest.mock.MagicMock()
        config.video_tools.highlights = HighlightReelConfig(auto=True, time="00:30")
        scheduler = VideoToolsScheduler(config, unittest.mock.MagicMock())

        before = datetime.datetime(2026, 12, 12, 0, 10)
        after = datetime.datetime(2026, 12, 12, 0, 45)
        self.assertIsNone(scheduler.due_day(before))
        self.assertEqual(scheduler.due_day(after), datetime.date(2026, 12, 11))

        scheduler.last_reel_day = datetime.date(2026, 12, 11)
        self.assertIsNone(scheduler.due_day(after))

        config.video_tools.highlights = HighlightReelConfig(auto=False)
        scheduler.last_reel_day = None
        self.assertIsNone(scheduler.due_day(after))


if __name__ == "__main__":
    unittest.main()
