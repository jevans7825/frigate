"""Tests for the video and clip tools that don't need the HTTP API."""

import base64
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
    combine,
    crop_relative,
    enhance,
    enhance_frames,
    output_scale,
    track_subject,
)
from frigate.video_tools.highlights import ReelRequest, plan_windows
from frigate.video_tools.plate_reader import (
    Candidate,
    encode_images,
    handle_read_text,
    match_known,
    vote,
)
from frigate.video_tools.share import is_valid_token, new_token
from frigate.video_tools.straighten import find_outline, straighten, tilt_angle
from frigate.video_tools.upscaler import ai_available, ai_upscale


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


class TestMovingSubjects(unittest.TestCase):
    """Stacking that follows a subject across the frame."""

    def _subject(self) -> np.ndarray:
        rng = np.random.default_rng(3)
        texture = rng.integers(0, 255, (8, 12, 3)).astype(np.uint8)
        return cv2.resize(texture, (48, 32), interpolation=cv2.INTER_CUBIC)

    def _scene(self, x: int, noise_seed: int) -> np.ndarray:
        frame = np.full((120, 240, 3), 90, dtype=np.uint8)
        frame[40:72, x : x + 48] = self._subject()
        rng = np.random.default_rng(noise_seed)
        noisy = frame.astype(np.int16) + rng.integers(-25, 25, frame.shape)
        return np.clip(noisy, 0, 255).astype(np.uint8)

    def _frames(self) -> list[np.ndarray]:
        # the reference at x=100, then eight frames moving right 6 px each
        others = [self._scene(76 + 6 * i, 10 + i) for i in range(8)]
        return [self._scene(100, 1)] + others

    def test_follows_a_moving_subject(self):
        opts = EnhanceOptions(x=100 / 240, y=40 / 120, w=48 / 240, h=32 / 120)
        crops = track_subject(self._frames(), opts)
        self.assertEqual(len(crops), 9)
        clean = self._subject().astype(int)

        for crop in crops:
            self.assertLess(np.abs(crop.astype(int) - clean).mean(), 20)

    def test_stacking_a_moving_subject_removes_noise(self):
        opts = EnhanceOptions(
            x=100 / 240,
            y=40 / 120,
            w=48 / 240,
            h=32 / 120,
            scale=1,
            denoise=False,
            sharpen=0,
            contrast=False,
            stack=9,
        )
        frames = self._frames()
        clean = self._subject().astype(int)
        single = enhance(frames[:1], opts).astype(int)
        result = enhance_frames(frames, opts)
        self.assertGreaterEqual(result.used, 6)
        self.assertEqual(result.total, 9)
        inner = (slice(3, -3), slice(3, -3))
        self.assertLess(
            np.abs(result.image.astype(int) - clean)[inner].mean(),
            np.abs(single - clean)[inner].mean() * 0.6,
        )

    def test_stops_following_when_the_subject_leaves(self):
        frames = self._frames()
        # the last four frames show only the empty road
        empty = np.full((120, 240, 3), 90, dtype=np.uint8)
        frames = frames[:5] + [empty] * 4
        opts = EnhanceOptions(x=100 / 240, y=40 / 120, w=48 / 240, h=32 / 120)
        self.assertEqual(len(track_subject(frames, opts)), 5)

    def test_whole_frame_stays_put(self):
        frames = self._frames()
        crops = track_subject(frames, EnhanceOptions())
        self.assertEqual(len(crops), len(frames))
        self.assertTrue(all(c.shape == frames[0].shape for c in crops))

    def test_blurry_frames_are_left_out(self):
        rng = np.random.default_rng(4)
        texture = rng.integers(0, 255, (30, 40, 3)).astype(np.uint8)
        sharp = cv2.resize(texture, (160, 120), interpolation=cv2.INTER_NEAREST)
        blurred = cv2.GaussianBlur(sharp, (0, 0), 4)
        frames = [sharp, sharp, sharp, sharp, blurred, blurred]
        result = enhance_frames(
            frames,
            EnhanceOptions(scale=1, denoise=False, sharpen=0, contrast=False),
        )
        self.assertEqual(result.used, 4)

    def test_combine_ignores_a_one_frame_outlier(self):
        base = np.full((10, 10, 3), 100, dtype=np.uint8)
        flare = np.full((10, 10, 3), 255, dtype=np.uint8)
        result = combine([base, base, base, base, flare])
        self.assertTrue(np.all(np.abs(result.astype(int) - 100) <= 1))

    def test_align_handles_a_small_zoom(self):
        rng = np.random.default_rng(6)
        texture = rng.integers(0, 255, (20, 26, 3)).astype(np.uint8)
        clean = cv2.resize(texture, (104, 80), interpolation=cv2.INTER_CUBIC)
        matrix = cv2.getRotationMatrix2D((52, 40), 0, 1.05)
        zoomed = cv2.warpAffine(clean, matrix, (104, 80), borderMode=cv2.BORDER_REFLECT)
        aligned = align_to(clean, zoomed)
        self.assertIsNotNone(aligned)
        inner = (slice(10, -10), slice(10, -10))
        self.assertLess(
            np.abs(aligned[inner].astype(int) - clean[inner].astype(int)).mean(),
            np.abs(zoomed[inner].astype(int) - clean[inner].astype(int)).mean() / 3,
        )


class TestStraighten(unittest.TestCase):
    def _plate(self) -> np.ndarray:
        plate = np.full((60, 200, 3), 240, dtype=np.uint8)
        cv2.putText(
            plate, "ABC123", (12, 45), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (20, 20, 20), 4
        )
        return plate

    def test_warps_a_slanted_outline_flat(self):
        plate = self._plate()
        canvas = np.full((200, 320, 3), 60, dtype=np.uint8)
        corners = np.float32([[0, 0], [199, 0], [199, 59], [0, 59]])
        slanted = np.float32([[60, 50], [250, 80], [250, 150], [60, 130]])
        matrix = cv2.getPerspectiveTransform(corners, slanted)
        cv2.warpPerspective(
            plate, matrix, (320, 200), canvas, borderMode=cv2.BORDER_TRANSPARENT
        )
        self.assertIsNotNone(find_outline(canvas))
        flat = straighten(canvas)
        # a flat plate is wide and short, and no longer the canvas size
        self.assertGreater(flat.shape[1] / flat.shape[0], 2.0)

    def test_measures_and_undoes_a_tilt(self):
        canvas = np.full((200, 400, 3), 240, dtype=np.uint8)
        cv2.line(canvas, (20, 60), (380, 60), (0, 0, 0), 3)
        cv2.line(canvas, (20, 140), (380, 140), (0, 0, 0), 3)
        turn = cv2.getRotationMatrix2D((200, 100), 8, 1.0)
        tilted = cv2.warpAffine(
            canvas, turn, (400, 200), borderMode=cv2.BORDER_REPLICATE
        )
        angle = tilt_angle(tilted)
        self.assertIsNotNone(angle)
        self.assertAlmostEqual(abs(angle), 8, delta=1.5)
        self.assertLess(abs(tilt_angle(straighten(tilted)) or 0.0), 1.5)

    def test_level_picture_is_left_alone(self):
        canvas = np.full((100, 300, 3), 200, dtype=np.uint8)
        cv2.line(canvas, (10, 50), (290, 50), (0, 0, 0), 3)
        self.assertIs(straighten(canvas), canvas)


class TestPlateVote(unittest.TestCase):
    def test_majority_wins(self):
        candidates = vote([("ABC123", 0.9), ("abc 123", 0.8), ("A8C123", 0.7)])
        self.assertEqual(candidates[0].text, "ABC123")
        self.assertEqual(candidates[0].votes, 2)
        self.assertAlmostEqual(candidates[0].confidence, 1.7 / 2.4, places=3)

    def test_letter_by_letter_finds_a_text_no_frame_read_whole(self):
        reads = [("A8C123", 0.8), ("ABC1Z3", 0.8), ("ABG123", 0.8)]
        self.assertEqual(vote(reads)[0].text, "ABC123")

    def test_reader_keeps_the_biggest_text_of_each_image(self):
        processor = unittest.mock.MagicMock()
        processor.config.cameras = {"front": object()}
        processor._process_license_plate.side_effect = [
            (["XY", "ABC123"], [[0.5, 0.5], [0.9, 0.7]], [10, 400]),
            # nothing in the second image, nor with a margin added
            ([], [], []),
            ([], [], []),
        ]
        image = np.full((40, 120, 3), 200, dtype=np.uint8)
        response = handle_read_text(
            processor, {"camera": "front", "images": encode_images([image, image])}
        )
        self.assertEqual(response["reads"], [("ABC123", 0.8)])

    def test_reader_reads_the_found_plate_with_a_lower_threshold(self):
        processor = unittest.mock.MagicMock()
        processor.config.cameras = {"front": object()}
        processor._detect_license_plate.return_value = (100, 60, 200, 90)
        processor._process_license_plate.return_value = (
            ["1BM1T94"],
            [[0.7, 0.8]],
            [300],
        )
        image = np.full((200, 400, 3), 200, dtype=np.uint8)
        response = handle_read_text(
            processor, {"camera": "front", "images": encode_images([image])}
        )
        self.assertEqual(response["reads"], [("1BM1T94", 0.75)])
        args, kwargs = processor._process_license_plate.call_args
        # the plate plus margin, grown to reading height
        self.assertEqual(args[2].shape[0], 96)
        self.assertLess(kwargs["recognition_threshold"], 0.9)

    def test_reader_falls_back_to_the_whole_area(self):
        processor = unittest.mock.MagicMock()
        processor.config.cameras = {"front": object()}
        processor._detect_license_plate.return_value = (100, 60, 200, 90)
        processor._process_license_plate.side_effect = [
            ([], [], []),
            (["ABC123"], [[0.8]], [50]),
        ]
        image = np.full((200, 400, 3), 200, dtype=np.uint8)
        response = handle_read_text(
            processor, {"camera": "front", "images": encode_images([image])}
        )
        self.assertEqual(response["reads"], [("ABC123", 0.8)])
        whole = processor._process_license_plate.call_args_list[1].args[2]
        self.assertEqual(whole.shape[:2], (200, 400))

    def test_big_areas_are_not_shrunk_to_plate_height(self):
        image = np.full((480, 640, 3), 200, dtype=np.uint8)
        data = base64.b64decode(encode_images([image])[0])
        decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape[:2], (480, 640))

    def test_reader_pads_a_tight_box_when_nothing_is_found(self):
        processor = unittest.mock.MagicMock()
        processor.config.cameras = {"front": object()}
        processor._detect_license_plate.return_value = None
        processor._process_license_plate.side_effect = [
            ([], [], []),
            (["BM194M"], [[0.8, 0.8]], [400]),
        ]
        image = np.full((40, 120, 3), 200, dtype=np.uint8)
        response = handle_read_text(
            processor, {"camera": "front", "images": encode_images([image])}
        )
        self.assertEqual(response["reads"], [("BM194M", 0.8)])
        padded = processor._process_license_plate.call_args_list[1].args[2]
        self.assertGreater(padded.shape[0], 40)
        self.assertGreater(padded.shape[1], 120)

    def test_known_plate_matches_lookalike_letters(self):
        known = {"Captiva": ["BMI94M"], "Hilux": ["CA41FN"]}
        candidates = match_known(
            [Candidate("8M194M", 0.9, 3), Candidate("XYZ999", 0.1, 1)], known
        )
        self.assertEqual(candidates[0].known_name, "Captiva")
        self.assertEqual(candidates[0].known_plate, "BMI94M")
        self.assertIsNone(candidates[1].known_name)

    def test_known_plate_allows_the_match_distance(self):
        known = {"Hilux": ["CA41FN"]}
        self.assertEqual(
            match_known([Candidate("CA4IEN", 1.0, 1)], known, 1)[0].known_name,
            "Hilux",
        )
        self.assertIsNone(
            match_known([Candidate("CA4XEX", 1.0, 1)], known, 1)[0].known_name
        )

    def test_reader_rejects_unknown_cameras(self):
        processor = unittest.mock.MagicMock()
        processor.config.cameras = {}
        self.assertFalse(handle_read_text(processor, {"camera": "x"})["success"])

    def test_no_reads(self):
        self.assertEqual(vote([]), [])
        self.assertEqual(vote([("--", 0.5)]), [])


@unittest.skipUnless(ai_available(), "the AI model is not installed")
class TestAiUpscale(unittest.TestCase):
    def test_upscales_four_times(self):
        image = np.full((20, 30, 3), 128, dtype=np.uint8)
        result = ai_upscale(image)
        self.assertIsNotNone(result)
        self.assertEqual(result.shape, (80, 120, 3))

    def test_enhance_marks_ai_results(self):
        frame = np.full((60, 80, 3), 128, dtype=np.uint8)
        result = enhance_frames([frame], EnhanceOptions(scale=2, ai=True))
        self.assertTrue(result.ai)
        self.assertEqual(result.image.shape, (120, 160, 3))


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
