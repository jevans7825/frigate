"""Tests for plate reads without a zoom: from recordings and by tapping."""

import unittest
import unittest.mock
from types import SimpleNamespace

import numpy as np

from frigate.plate_zoom.recording_read import (
    RecordingPlateReader,
    read_area,
    read_frames_area,
    store_read,
)
from frigate.plate_zoom.tap import pick_tapped, tap_area
from frigate.video_tools.plate_reader import Candidate, best_plate, plausible_plate


class TestPlausiblePlate(unittest.TestCase):
    def test_plates_pass(self):
        self.assertTrue(plausible_plate("BMI94M"))
        self.assertTrue(plausible_plate("CA41FN"))

    def test_overlay_text_fails(self):
        # date and time from the camera's overlay
        self.assertFalse(plausible_plate("1512202623TZ"))
        self.assertFalse(plausible_plate("14122026125"))
        self.assertFalse(plausible_plate("1"))
        self.assertFalse(plausible_plate("HEXED"))

    def test_format_wins(self):
        self.assertTrue(plausible_plate("ABCDEF", plate_format=r"[A-Z]{6}"))
        self.assertFalse(plausible_plate("BMI94M", plate_format=r"[A-Z]{6}"))


class TestBestPlate(unittest.TestCase):
    def test_skips_overlay_reads(self):
        candidates = [Candidate("1512202623", 0.6, 3), Candidate("BM194M", 0.4, 2)]
        self.assertEqual(best_plate(candidates, 0.3).text, "BM194M")

    def test_known_plate_counts_even_if_odd(self):
        known = Candidate("BMI94", 0.9, 4, known_name="Captiva", known_plate="BMI94M")
        self.assertIs(best_plate([known], 0.5, min_length=6), known)

    def test_needs_enough_votes(self):
        self.assertIsNone(best_plate([Candidate("BM194M", 0.2, 1)], 0.4))


class TestReadArea(unittest.TestCase):
    def test_uses_the_plate_box_with_margin(self):
        data = {
            "box": [0.3, 0.3, 0.2, 0.5],
            "attributes": [
                {"label": "license_plate", "box": [0.4, 0.8, 0.05, 0.03], "score": 0.8}
            ],
        }
        x, y, w, h = read_area(data)
        self.assertAlmostEqual(x, 0.35)
        self.assertAlmostEqual(w, 0.15)
        self.assertAlmostEqual(h, 0.09)

    def test_falls_back_to_the_car(self):
        x, y, w, h = read_area({"box": [0.0, 0.5, 0.2, 0.6]})
        self.assertEqual(x, 0.0)
        self.assertAlmostEqual(y + h, 1.0)

    def test_nothing_to_read(self):
        self.assertIsNone(read_area({}))


class TestTap(unittest.TestCase):
    objects = [
        {"id": "far", "label": "car", "box": [100, 100, 400, 300]},
        {"id": "front", "label": "car", "box": [200, 150, 300, 250]},
        {"id": "dog", "label": "dog", "box": [600, 400, 700, 500]},
    ]

    def test_smallest_car_under_the_tap(self):
        obj = pick_tapped(self.objects, 250 / 1280, 200 / 720, 1280, 720, ["car"])
        self.assertEqual(obj["id"], "front")

    def test_nearby_tap_picks_the_car(self):
        obj = pick_tapped(self.objects, 420 / 1280, 120 / 720, 1280, 720, ["car"])
        self.assertEqual(obj["id"], "far")

    def test_other_labels_and_empty_space(self):
        self.assertIsNone(
            pick_tapped(self.objects, 650 / 1280, 450 / 720, 1280, 720, ["car"])
        )

    def test_area_is_the_car_or_around_the_tap(self):
        x, y, w, h = tap_area(self.objects[1], 0, 0, 1000, 500)
        self.assertAlmostEqual(x, 0.19)
        self.assertAlmostEqual(w, 0.12)
        x, y, w, h = tap_area(None, 0.99, 0.5, 1000, 500)
        self.assertAlmostEqual(x + w, 1.0)
        self.assertGreater(w, 0)


class TestReadFramesArea(unittest.TestCase):
    def test_reads_and_names_known_plates(self):
        config = unittest.mock.MagicMock()
        config.lpr.known_plates = {"Captiva": ["BMI94M"]}
        config.lpr.match_distance = 1
        frames = [np.full((120, 160, 3), 128, dtype=np.uint8)] * 3

        with unittest.mock.patch(
            "frigate.plate_zoom.recording_read.request_reads",
            return_value=[("BM1-94M", 0.8), ("BM194M", 0.7)],
        ) as reads:
            candidates, image = read_frames_area(
                config, object(), "Driveway", frames, (0.25, 0.25, 0.5, 0.5)
            )

        self.assertEqual(candidates[0].known_name, "Captiva")
        self.assertEqual(image.shape[:2], (120, 160))
        # the combined picture plus each frame
        self.assertGreaterEqual(len(reads.call_args.args[2]), 2)

    def test_busy_reader(self):
        config = unittest.mock.MagicMock()
        frames = [np.full((60, 80, 3), 128, dtype=np.uint8)]

        with unittest.mock.patch(
            "frigate.plate_zoom.recording_read.request_reads", return_value=None
        ):
            candidates, image = read_frames_area(
                config, object(), "x", frames, (0, 0, 1, 1), wait=lambda _: None
            )

        self.assertIsNone(candidates)
        self.assertIsNotNone(image)


class TestStoreRead(unittest.TestCase):
    def setUp(self):
        self.config = unittest.mock.MagicMock()
        self.config.lpr.min_plate_length = 4
        self.config.lpr.format = None
        patcher = unittest.mock.patch("frigate.plate_zoom.recording_read.PlateZoom")
        self.model = patcher.start()
        self.addCleanup(patcher.stop)

    def test_sets_plate_and_known_name(self):
        publisher = unittest.mock.MagicMock()
        known = Candidate("BM194M", 0.9, 4, known_name="Captiva", known_plate="BMI94M")
        best, row = store_read(
            self.config, publisher, "Driveway", "ev1", "car", None, [known], None
        )
        self.assertIs(best, known)
        self.assertIsNone(row)
        published = [c.args[0] for c in publisher.publish.call_args_list]
        self.assertIn(("ev1", "recognized_license_plate", "BM194M", 0.9), published)
        self.assertIn(("ev1", "Captiva", 0.9), published)
        self.assertEqual(self.model.insert.call_args.kwargs["status"], "read")

    def test_keeps_an_existing_name(self):
        publisher = unittest.mock.MagicMock()
        known = Candidate("BM194M", 0.9, 4, known_name="Captiva", known_plate="BMI94M")
        store_read(
            self.config, publisher, "Driveway", "ev1", "car", "Hilux", [known], None
        )
        self.assertEqual(publisher.publish.call_count, 1)

    def test_overlay_read_is_not_set(self):
        publisher = unittest.mock.MagicMock()
        best, _ = store_read(
            self.config,
            publisher,
            "Driveway",
            "ev1",
            "car",
            None,
            [Candidate("1512202623", 1.0, 5)],
            None,
        )
        self.assertIsNone(best)
        publisher.publish.assert_not_called()
        self.assertEqual(self.model.insert.call_args.kwargs["status"], "no_plate")


class TestRecordingReader(unittest.TestCase):
    def _reader(self, **settings):
        config = unittest.mock.MagicMock()
        config.plate_zoom.recording_read.zones = settings.get("zones", [])
        config.plate_zoom.recording_read.min_car_width = settings.get("width", 0.08)
        config.plate_zoom.recording_read.max_per_hour = settings.get("per_hour", 30)
        return RecordingPlateReader(config, unittest.mock.MagicMock())

    def _event(self, zones=None, width=0.2, plate=None):
        event = unittest.mock.MagicMock()
        event.zones = zones or []
        event.data = {"box": [0.1, 0.1, width, 0.3]}

        if plate:
            event.data["recognized_license_plate"] = plate

        return event

    def test_wanted(self):
        reader = self._reader(zones=["Drive_way"])
        self.assertTrue(reader.wanted(self._event(zones=["Drive_way"])))
        self.assertFalse(reader.wanted(self._event(zones=["Street"])))
        self.assertFalse(reader.wanted(self._event(zones=["Drive_way"], width=0.05)))
        self.assertFalse(
            reader.wanted(self._event(zones=["Drive_way"], plate="BMI94M"))
        )

    def test_rate_limit(self):
        reader = self._reader(per_hour=2)
        self.assertTrue(reader._allowed("Driveway", 0))
        self.assertTrue(reader._allowed("Driveway", 10))
        self.assertFalse(reader._allowed("Driveway", 20))
        self.assertTrue(reader._allowed("Driveway", 3700))


if __name__ == "__main__":
    unittest.main()


class TestWaitForCloseup(unittest.TestCase):
    def test_skipped_request_says_why(self):
        from frigate.api.plate_zoom import _wait_for_closeup

        controller = SimpleNamespace(outcome=lambda camera: ("skipped", "busy"))
        self.assertEqual(_wait_for_closeup(controller, "Driveway"), (None, "busy"))

    def test_lost_car_is_no_closeup(self):
        from frigate.api.plate_zoom import _wait_for_closeup

        controller = unittest.mock.Mock()
        controller.outcome.return_value = ("done", "row1")
        row = unittest.mock.Mock(status="failed", snapshot="")

        with unittest.mock.patch("frigate.api.plate_zoom.PlateZoom") as model:
            model.get_or_none.return_value = row
            self.assertEqual(
                _wait_for_closeup(controller, "Driveway"), (None, "aim_lost")
            )

            row.status, row.snapshot = "no_plate", "/media/x.jpg"
            self.assertEqual(_wait_for_closeup(controller, "Driveway"), (row, None))

    def test_gives_up_after_the_limit(self):
        from frigate.api.plate_zoom import _wait_for_closeup

        controller = SimpleNamespace(outcome=lambda camera: None)
        self.assertEqual(
            _wait_for_closeup(controller, "Driveway", limit=0), (None, "timeout")
        )


class TestTiles(unittest.TestCase):
    def test_tiles_cover_the_picture_with_overlap(self):
        from frigate.video_tools.plate_reader import tiles

        image = np.zeros((991, 2048, 3), np.uint8)
        found = tiles(image, 640)

        self.assertTrue(all(t.shape[:2] == (640, 640) for t in found))
        # 5 across (0, 426, 852, 1278 and the right edge) and 2 down
        self.assertEqual(len(found), 10)

    def test_small_picture_is_one_tile(self):
        from frigate.video_tools.plate_reader import tiles

        image = np.zeros((300, 500, 3), np.uint8)
        self.assertEqual(len(tiles(image, 640)), 1)
