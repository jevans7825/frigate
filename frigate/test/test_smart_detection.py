"""Tests for zone occupancy, left behind alerts, visits, pets, and shared devices."""

import multiprocessing as mp
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from frigate.config import FrigateConfig
from frigate.config.smart_detection import (
    LeftBehindConfig,
    PetConfig,
    VisitorLogConfig,
    check_shared_devices,
)
from frigate.smart_detection.follow import recorded_track
from frigate.smart_detection.left_behind import (
    AlertKind,
    LeftBehindWatcher,
    box_iou,
)
from frigate.smart_detection.occupancy import (
    OccupancySampler,
    count_zones,
    fill_history,
)
from frigate.smart_detection.sharing import (
    route_camera,
    share_detection_queues,
    shared_device_groups,
)
from frigate.smart_detection.visitors import build_visits, summarize_pet

START = 1_000_000.0


def _obj(
    object_id: str,
    label: str = "package",
    stationary: bool = True,
    box: list[int] | None = None,
    zones: list[str] | None = None,
) -> dict:
    return {
        "id": object_id,
        "label": label,
        "stationary": stationary,
        "box": box or [100, 100, 200, 200],
        "current_zones": zones or [],
        "false_positive": False,
    }


class TestOccupancy(unittest.TestCase):
    def test_counts_objects_per_zone_and_label(self):
        counts = count_zones(
            "front",
            [
                {"label": "person", "current_zones": ["porch", "yard"]},
                {"label": "person", "current_zones": ["porch"]},
                {"label": "car", "current_zones": ["drive"]},
                {"label": "person", "current_zones": ["porch"], "false_positive": True},
            ],
            ["person"],
        )

        self.assertEqual(
            counts, {("front", "porch", "person"): 2, ("front", "yard", "person"): 1}
        )

    def test_empty_labels_count_everything(self):
        counts = count_zones("front", [{"label": "car", "current_zones": ["d"]}], [])
        self.assertEqual(counts, {("front", "d", "car"): 1})

    def test_steps_record_max_and_average(self):
        sampler = OccupancySampler(300)
        key = ("front", "porch", "person")

        self.assertEqual(sampler.sample({key: 2}, 600), [])
        self.assertEqual(sampler.sample({}, 601), [])
        self.assertEqual(sampler.sample({key: 1}, 602), [])
        rows = sampler.sample({}, 900)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].bucket, 600)
        self.assertEqual(rows[0].max_count, 2)
        self.assertEqual(rows[0].avg_count, 1.0)
        # the new step is under way
        self.assertEqual(sampler.partial(), [])
        self.assertEqual(sampler.current, {})

    def test_history_is_filled_with_zeros(self):
        points = fill_history(
            [{"bucket": 600, "max_count": 3, "avg_count": 1.5}], 300, 1000, 300
        )

        self.assertEqual([point["time"] for point in points], [300, 600, 900])
        self.assertEqual([point["max"] for point in points], [0, 3, 0])


class TestLeftBehind(unittest.TestCase):
    def setUp(self):
        self.config = LeftBehindConfig(
            enabled=True,
            left_after=60,
            taken_min_present=120,
            taken_confirm=10,
        )
        # started long before, so new objects are not part of the baseline
        self.watcher = LeftBehindWatcher(self.config, START - 1000)

    def run_for(self, objects, start, seconds, step=5):
        alerts = []
        now = start

        while now <= start + seconds:
            alerts.extend(self.watcher.update("front", objects, now))
            now += step

        return alerts

    def test_left_behind_after_sitting_still(self):
        alerts = self.run_for([_obj("a")], START, 50)
        self.assertEqual(alerts, [])

        alerts = self.run_for([_obj("a")], START + 55, 20)
        self.assertEqual([alert.kind for alert in alerts], [AlertKind.left_behind])
        self.assertEqual(alerts[0].label, "package")

        # one alert per object
        self.assertEqual(self.run_for([_obj("a")], START + 80, 100), [])

    def test_moving_objects_are_not_left_behind(self):
        alerts = self.run_for([_obj("a", stationary=False)], START, 300)
        self.assertEqual(alerts, [])

    def test_objects_already_there_at_startup_are_not_left_behind(self):
        watcher = LeftBehindWatcher(self.config, START)
        alerts = []

        for offset in range(0, 300, 5):
            alerts.extend(watcher.update("front", [_obj("a")], START + offset))

        self.assertEqual(alerts, [])

    def test_zone_filter(self):
        self.watcher.config = LeftBehindConfig(
            enabled=True, left_after=60, zones=["porch"]
        )
        alerts = self.run_for([_obj("a", zones=["street"])], START, 120)
        self.assertEqual(alerts, [])

        alerts = self.run_for([_obj("b", zones=["porch"])], START, 120)
        self.assertEqual(len(alerts), 1)

    def test_taken_away_after_confirm(self):
        bike = _obj("bike", label="bicycle")
        self.run_for([bike], START, 130)

        # gone, then stays gone past the confirm time
        alerts = self.run_for([], START + 135, 5)
        self.assertEqual(alerts, [])
        alerts = self.run_for([], START + 145, 10)
        self.assertEqual([alert.kind for alert in alerts], [AlertKind.taken_away])
        self.assertEqual(alerts[0].object_id, "bike")

    def test_short_lived_objects_are_not_taken(self):
        bike = _obj("bike", label="bicycle")
        self.run_for([bike], START, 60)
        self.assertEqual(self.run_for([], START + 65, 60), [])

    def test_retracked_object_is_not_taken(self):
        self.run_for([_obj("bike", label="bicycle")], START, 130)
        again = _obj("bike2", label="bicycle", box=[105, 100, 205, 200])
        self.assertEqual(self.run_for([again], START + 135, 60), [])

    def test_pause_forgets_pending_disappearances(self):
        self.run_for([_obj("bike", label="bicycle")], START, 130)
        self.run_for([], START + 135, 0)
        self.watcher.pause("front", START + 140)
        self.assertEqual(self.run_for([], START + 145, 60), [])

    def test_box_iou(self):
        self.assertEqual(box_iou([0, 0, 10, 10], [0, 0, 10, 10]), 1.0)
        self.assertEqual(box_iou([0, 0, 10, 10], [20, 20, 30, 30]), 0.0)
        self.assertAlmostEqual(box_iou([0, 0, 10, 10], [5, 0, 15, 10]), 1 / 3)


def _event(event_id, start, end, camera="front", zones=None, sub_label=None):
    return {
        "id": event_id,
        "camera": camera,
        "start_time": start,
        "end_time": end,
        "zones": zones or [],
        "sub_label": sub_label,
        "has_snapshot": True,
    }


class TestVisitors(unittest.TestCase):
    def test_close_sightings_merge_into_one_visit(self):
        config = VisitorLogConfig(merge_gap=60, min_duration=0)
        visits = build_visits(
            [
                _event("a", 100, 110, camera="drive"),
                _event("b", 150, 200, camera="front", sub_label="Sam"),
                _event("c", 1000, 1010),
            ],
            config,
            2000,
        )

        self.assertEqual(len(visits), 2)
        # newest first
        self.assertEqual(visits[0].event_ids, ["c"])
        self.assertEqual(visits[1].event_ids, ["a", "b"])
        self.assertEqual(visits[1].cameras, ["drive", "front"])
        self.assertEqual(visits[1].names, ["Sam"])
        self.assertEqual(visits[1].cover_event_id, "b")
        self.assertTrue(visits[1].to_dict()["known"])

    def test_short_passing_sightings_are_left_out(self):
        config = VisitorLogConfig(min_duration=5)
        visits = build_visits([_event("a", 100, 102)], config, 2000)
        self.assertEqual(visits, [])

    def test_ongoing_sighting_is_kept(self):
        config = VisitorLogConfig(min_duration=60)
        visits = build_visits([_event("a", 1995, None)], config, 2000)
        self.assertTrue(visits[0].ongoing)

    def test_zone_and_camera_filters(self):
        config = VisitorLogConfig(cameras=["front"], zones=["porch"], min_duration=0)
        visits = build_visits(
            [
                _event("a", 100, 110, zones=["street"]),
                _event("b", 500, 510, camera="back", zones=["porch"]),
                _event("c", 900, 910, zones=["porch"]),
            ],
            config,
            2000,
        )

        self.assertEqual([visit.event_ids for visit in visits], [["c"]])


class TestPets(unittest.TestCase):
    def test_summary(self):
        pet = PetConfig(name="Milo", label="cat")
        summary = summarize_pet(
            pet,
            [
                _event("b", 90_000, None, camera="kitchen"),
                _event("a", 1_000, 1_100, camera="yard"),
            ],
            [{"camera": "kitchen", "current_zones": ["bench"]}],
            100_000,
        )

        self.assertEqual(summary["last_seen"]["camera"], "kitchen")
        self.assertEqual(summary["last_seen"]["time"], 100_000)
        self.assertEqual(summary["visible_now"][0]["zones"], ["bench"])
        # only the last day counts toward today's cameras
        self.assertEqual(summary["today_by_camera"], {"kitchen": 1})

    def test_never_seen(self):
        summary = summarize_pet(PetConfig(name="Rex"), [], [], 100)
        self.assertIsNone(summary["last_seen"])


class TestSharedDevices(unittest.TestCase):
    def setUp(self):
        self.minimal = {
            "mqtt": {"host": "mqtt"},
            "cameras": {
                "yard": {
                    "detect": {"scene": "outdoor"},
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                        ]
                    },
                },
                "hall": {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.2:554/video", "roles": ["detect"]}
                        ]
                    },
                },
            },
        }

    def _config(self, shared: list[str]) -> FrigateConfig:
        return FrigateConfig(
            **self.minimal,
            models=[
                {"devices": ["edgetpu:usb"]},
                {
                    "scene": "outdoor",
                    "devices": ["edgetpu:usb"],
                    "path": "/labelmap.txt",
                    "width": 300,
                    "height": 300,
                },
            ],
            smart_detection={"shared_devices": shared},
        )

    @patch("frigate.detectors.detector_config.load_labels")
    def test_a_coral_is_not_shared_by_default(self, mock_labels):
        mock_labels.return_value = {}

        with self.assertRaises(ValidationError):
            self._config([])

    @patch("frigate.detectors.detector_config.load_labels")
    def test_listed_device_is_shared(self, mock_labels):
        mock_labels.return_value = {}
        config = self._config(["edgetpu:usb"])
        groups = shared_device_groups(config)

        self.assertEqual(list(groups.keys()), ["edgetpu:usb"])
        self.assertEqual(
            [model.scene for model in groups["edgetpu:usb"]], ["default", "outdoor"]
        )

        queues = {model.scene: mp.Queue() for model in config.models}
        share_detection_queues(config, queues)
        self.assertIs(queues["default"], queues["outdoor"])

    def test_shared_device_must_be_alone(self):
        with self.assertRaises(ValueError):
            check_shared_devices(["edgetpu:usb"], {"default": ["edgetpu:usb", "cpu"]})

        check_shared_devices(["edgetpu:usb"], {"default": ["edgetpu:usb"]})
        check_shared_devices(["edgetpu:usb"], {"default": ["cpu", "cpu"]})

    def test_routing(self):
        scenes = ["default", "outdoor"]
        self.assertEqual(
            route_camera("yard", {"yard": "outdoor"}, scenes, None), "outdoor"
        )
        self.assertEqual(route_camera("new", {}, scenes, None), "default")


if __name__ == "__main__":
    unittest.main()


class TestRecordedTrack(unittest.TestCase):
    def test_path_becomes_box_centers(self):
        track = recorded_track(
            "a",
            "person",
            {
                "box": [0.1, 0.2, 0.1, 0.4],
                "path_data": [[[0.5, 0.9], 100.0], [[0.6, 0.9], 101.0], "bad"],
            },
        )

        self.assertEqual(track["size"], [0.1, 0.4])
        self.assertEqual(track["path"], [[0.5, 0.7, 100.0], [0.6, 0.7, 101.0]])

    def test_no_path(self):
        self.assertIsNone(recorded_track("a", "person", {"box": [0, 0, 1, 1]}))
