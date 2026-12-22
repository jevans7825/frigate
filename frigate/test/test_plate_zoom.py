"""Tests for plate zoom: stop detection, rate limits, zoom planning, and the controller."""

import asyncio
import multiprocessing as mp
import os
import tempfile
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
from peewee import SqliteDatabase
from peewee_migrate import Router

import frigate.plate_zoom as plate_zoom_module
import frigate.plate_zoom.controller as controller_module
from frigate.config import FrigateConfig
from frigate.config.plate_zoom import PlateZoomCameraConfig, PlateZoomModeEnum
from frigate.models import PlateZoom
from frigate.plate_zoom.capture import crop_share, stream_url
from frigate.plate_zoom.controller import PlateZoomController, Position
from frigate.plate_zoom.planner import (
    RateLimiter,
    StopWatcher,
    ZoomPlan,
    estimated_plate_width,
    plan_zoom,
)
from frigate.video_tools.plate_reader import Candidate

START = 1_000_000.0
WIDTH = 1280
HEIGHT = 720


def _car(
    object_id: str = "car1",
    box: list[int] | None = None,
    label: str = "car",
    zones: list[str] | None = None,
    stationary: bool = True,
) -> dict[str, Any]:
    return {
        "id": object_id,
        "label": label,
        "box": box or [600, 340, 680, 380],
        "current_zones": zones or [],
        "false_positive": False,
        "stationary": stationary,
        "plate": None,
    }


class TestStopWatcher(unittest.TestCase):
    def test_car_counts_as_stopped_after_holding_still(self):
        watcher = StopWatcher(WIDTH)

        self.assertEqual(watcher.update([_car()], START, 5), [])
        self.assertEqual(watcher.update([_car()], START + 3, 5), [])
        stopped = watcher.update([_car(box=[601, 341, 681, 381])], START + 5, 5)

        self.assertEqual([o["id"] for o in stopped], ["car1"])

    def test_moving_car_restarts_the_wait(self):
        watcher = StopWatcher(WIDTH)

        watcher.update([_car()], START, 5)
        # drove 100 px along the street
        watcher.update([_car(box=[700, 340, 780, 380])], START + 4, 5)

        self.assertEqual(
            watcher.update([_car(box=[700, 340, 780, 380])], START + 6, 5), []
        )
        self.assertEqual(
            len(watcher.update([_car(box=[700, 340, 780, 380])], START + 9, 5)), 1
        )

    def test_forgets_cars_that_leave(self):
        watcher = StopWatcher(WIDTH)
        watcher.update([_car()], START, 5)
        watcher.update([], START + 1, 5)

        self.assertEqual(watcher.still, {})


class TestRateLimiter(unittest.TestCase):
    def setUp(self):
        self.limiter = RateLimiter(cooldown=120, max_per_hour=3, repeat_seconds=3600)

    def test_jittery_small_boxes_are_the_same_spot(self):
        # a far-off parked car, tracked again with a slightly different box
        self.limiter.record(START, "a", (850, 60, 888, 100))
        self.assertEqual(
            self.limiter.blocked(START + 600, "b", (862, 68, 896, 106)), "same_spot"
        )
        # a car one space along is not
        self.assertIsNone(self.limiter.blocked(START + 600, "c", (780, 60, 818, 100)))

    def test_spot_with_no_plate_is_left_longer(self):
        self.limiter.record(START, "a", (100, 100, 200, 160))
        self.limiter.hold((100, 100, 200, 160), START + 6 * 3600)
        self.assertEqual(
            self.limiter.blocked(START + 2 * 3600, "b", (102, 100, 202, 160)),
            "same_spot",
        )
        self.assertIsNone(
            self.limiter.blocked(START + 7 * 3600, "c", (102, 100, 202, 160))
        )

    def test_cooldown_between_closeups(self):
        self.limiter.record(START, "a", (0, 0, 10, 10))

        self.assertEqual(
            self.limiter.blocked(START + 60, "b", (500, 0, 510, 10)), "cooldown"
        )
        self.assertIsNone(self.limiter.blocked(START + 121, "b", (500, 0, 510, 10)))

    def test_same_object_only_once(self):
        self.limiter.record(START, "a", (0, 0, 10, 10))

        self.assertEqual(
            self.limiter.blocked(START + 500, "a", (200, 0, 210, 10)), "already_zoomed"
        )

    def test_same_spot_waits(self):
        # a parked car tracked again gets a new id but sits in the same spot
        self.limiter.record(START, "a", (100, 100, 200, 150))

        self.assertEqual(
            self.limiter.blocked(START + 600, "b", (102, 101, 201, 151)), "same_spot"
        )
        self.assertIsNone(self.limiter.blocked(START + 3601, "b", (102, 101, 201, 151)))

    def test_hourly_limit(self):
        for i in range(3):
            self.limiter.record(
                START + i * 200, f"o{i}", (i * 100, 0, i * 100 + 10, 10)
            )

        self.assertEqual(
            self.limiter.blocked(START + 800, "x", (900, 0, 910, 10)), "hourly_limit"
        )
        self.assertIsNone(self.limiter.blocked(START + 3700, "x", (900, 0, 910, 10)))


class TestPlanZoom(unittest.TestCase):
    def setUp(self):
        self.camera = PlateZoomCameraConfig(optical_zoom=4.0, target_width=0.5)

    def test_centers_and_zooms_on_a_far_car(self):
        # 128 px wide car, right of center and a bit high
        plan = plan_zoom((896, 252, 1024, 324), WIDTH, HEIGHT, self.camera, True)

        assert isinstance(plan, ZoomPlan)
        self.assertAlmostEqual(plan.pan, 0.5, places=3)
        self.assertAlmostEqual(plan.tilt, 0.2, places=3)
        # wants 5x, the lens only has 4x
        self.assertEqual(plan.magnification, 4.0)
        self.assertEqual(plan.zoom, 1.0)
        # the car is expected in the middle of the close-up
        self.assertAlmostEqual((plan.crop[0] + plan.crop[2]) / 2, 0.5, places=3)
        self.assertTrue(plan.centers)

    def test_zoom_level_scales_with_the_lens(self):
        # 256 px wide: needs 2.5x of a 4x lens
        plan = plan_zoom((512, 340, 768, 400), WIDTH, HEIGHT, self.camera, True)

        assert isinstance(plan, ZoomPlan)
        self.assertEqual(plan.magnification, 2.5)
        self.assertAlmostEqual(plan.zoom, 0.5, places=3)

    def test_max_zoom_caps_the_level(self):
        camera = PlateZoomCameraConfig(optical_zoom=4.0, max_zoom=0.5)
        plan = plan_zoom((600, 340, 680, 380), WIDTH, HEIGHT, camera, True)

        assert isinstance(plan, ZoomPlan)
        self.assertEqual(plan.zoom, 0.5)
        self.assertEqual(plan.magnification, 2.5)

    def test_big_car_needs_no_zoom(self):
        self.assertEqual(
            plan_zoom((200, 200, 900, 600), WIDTH, HEIGHT, self.camera, True),
            "close_enough",
        )

    def test_tiny_car_is_too_far(self):
        self.assertEqual(
            plan_zoom((600, 340, 610, 345), WIDTH, HEIGHT, self.camera, True), "too_far"
        )

    def test_without_centering_zoom_keeps_the_car_in_view(self):
        # car near the right edge: zooming on the center would push it out
        plan = plan_zoom((1100, 340, 1180, 380), WIDTH, HEIGHT, self.camera, False)
        self.assertEqual(plan, "cannot_center")

        # a car near the middle can still be zoomed on
        plan = plan_zoom((660, 340, 740, 380), WIDTH, HEIGHT, self.camera, False)
        assert isinstance(plan, ZoomPlan)
        self.assertFalse(plan.centers)
        self.assertEqual((plan.pan, plan.tilt), (0.0, 0.0))
        # all of the car stays inside the close-up
        self.assertLessEqual(
            0.5 + (700 / WIDTH - 0.5 + 40 / WIDTH) * plan.magnification, 1.0
        )

    def test_plate_width_estimate(self):
        # car 128 of 1280 px, 4x, 2560 px close-up: car 1024 px, plate ~256
        self.assertEqual(estimated_plate_width((0, 0, 128, 10), WIDTH, 4.0, 2560), 256)


class TestPlanZoomOneAxis(unittest.TestCase):
    def test_tilts_but_does_not_pan_when_only_tilt_is_learned(self):
        settings = PlateZoomCameraConfig(optical_zoom=4)
        # a small car up near the top, left of center
        box = (380, 20, 460, 60)
        plan = plan_zoom(box, WIDTH, HEIGHT, settings, (False, True))

        self.assertEqual(plan.pan, 0.0)
        self.assertGreater(plan.tilt, 0.5)
        # kept small enough that the car stays in the picture sideways
        offset_x = (420 / WIDTH) - 0.5
        self.assertLessEqual(
            plan.magnification, 0.5 / (abs(offset_x) + 80 / WIDTH / 2) + 0.01
        )
        self.assertTrue(plan.centers)


class TestMinCarWidth(unittest.TestCase):
    def test_far_off_cars_are_left_alone_when_only_close_ones_are_wanted(self):
        settings = PlateZoomCameraConfig(optical_zoom=4, min_car_width=0.1)
        far = (1180, 50, 1240, 90)
        near = (500, 200, 700, 330)
        self.assertEqual(plan_zoom(far, WIDTH, HEIGHT, settings, True), "too_far")
        self.assertIsInstance(plan_zoom(near, WIDTH, HEIGHT, settings, True), ZoomPlan)


class TestCapture(unittest.TestCase):
    def test_crop_share(self):
        image = np.zeros((100, 200, 3), np.uint8)
        self.assertEqual(crop_share(image, (0.25, 0.5, 0.75, 1.0)).shape, (50, 100, 3))

    def test_prefers_go2rtc_restream(self):
        config = _config(go2rtc={"streams": {"front": ["rtsp://cam/main"]}})
        camera = config.cameras["front"]

        self.assertEqual(
            stream_url(config, camera, None), "rtsp://127.0.0.1:8554/front"
        )
        self.assertEqual(
            stream_url(config, camera, "front_main"), "rtsp://127.0.0.1:8554/front_main"
        )

    def test_falls_back_to_record_input(self):
        config = _config()
        self.assertEqual(
            stream_url(config, config.cameras["front"], None), "rtsp://10.0.0.1/main"
        )


def _config(**extra: Any) -> FrigateConfig:
    return FrigateConfig(
        mqtt={"host": "mqtt"},
        cameras={
            "front": {
                "ffmpeg": {
                    "inputs": [
                        {"path": "rtsp://10.0.0.1/sub", "roles": ["detect"]},
                        {"path": "rtsp://10.0.0.1/main", "roles": ["record"]},
                    ]
                },
                "detect": {"width": WIDTH, "height": HEIGHT, "fps": 5},
                "onvif": {"host": "10.0.0.1"},
                "zones": {"street": {"coordinates": "0,0,1280,0,1280,720,0,720"}},
            }
        },
        **extra,
    )


class FakeDriver:
    """A PTZ camera that records what it was told to do."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.features_list = ["pt", "zoom", "pt-r-fov", "zoom-a", "zoom-r"]
        self.preset_list = ["home"]
        self.home = Position(0.0, 0.0, 0.0, False)
        self.here = Position(0.0, 0.0, 0.0, False)
        # where preset moves end up; None means the real home
        self.preset_lands: list[Position | None] = []

    def ready(self, camera):
        return True

    def features(self, camera):
        return self.features_list

    def presets(self, camera):
        return self.preset_list

    def position(self, camera):
        return self.here

    def wait_stopped(self, camera, stop_event):
        return self.here

    def move_relative(self, camera, pan, tilt, zoom):
        self.calls.append(("relative", pan, tilt, zoom))
        self.here = Position(pan, tilt, self.here.zoom, False)

    def zoom_absolute(self, camera, zoom):
        self.calls.append(("absolute", zoom))
        self.here = Position(self.here.pan, self.here.tilt, zoom, False)

    def goto_preset(self, camera, preset):
        self.calls.append(("preset", preset))
        land = self.preset_lands.pop(0) if self.preset_lands else None
        self.here = land or self.home

    def mark_stopped(self, camera):
        self.calls.append(("stopped",))


class FakeFrames:
    def __init__(self) -> None:
        self.objects: list[dict[str, Any]] = []
        self.frame_time = START

    def get_current_frame(self, camera, draw_options={}):
        return np.full((HEIGHT, WIDTH, 3), 128, np.uint8)

    def get_current_frame_time(self, camera):
        return self.frame_time

    def get_tracked_objects(self, camera):
        return [dict(o) for o in self.objects]


class TestController(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        snapshot_dir = os.path.join(self.tmp.name, "plate_zoom")
        dir_patch = patch.object(controller_module, "SNAPSHOT_DIR", snapshot_dir)
        dir_patch.start()
        self.addCleanup(dir_patch.stop)

        self.db = SqliteDatabase(":memory:")
        PlateZoom.bind(self.db)
        router = Router(self.db, migrate_dir="migrations", ignore=["basemodel"])
        router.run_one("044_fork_plate_zoom", router.migrator, fake=False)

        # time.time() drives the stop wait, so pin it to the fake frame time
        self.now = START
        time_patch = patch.object(
            controller_module.time, "time", side_effect=lambda: self.now
        )
        time_patch.start()
        self.addCleanup(time_patch.stop)

        grab_patch = patch.object(
            controller_module,
            "grab_frames",
            lambda path, url, count: [
                np.full((1440, 2560, 3), i * 20, np.uint8) for i in range(count)
            ],
        )
        grab_patch.start()
        self.addCleanup(grab_patch.stop)

        self.config = _config(
            lpr={"enabled": True},
            plate_zoom={
                "enabled": True,
                "cameras": {"front": {"zones": ["street"], "settle_seconds": 0}},
            },
        )
        self.frames = FakeFrames()
        self.driver = FakeDriver()
        self.autotracker = SimpleNamespace(tracked_object={}, tracked_object_history={})
        self.controller = PlateZoomController(
            self.config,
            self.frames,
            None,
            {},
            self.autotracker,
            mp.Event(),
            driver=self.driver,  # type: ignore[arg-type]
        )
        self.reads: list[Any] = [Candidate("AB12CDE", 0.8, 3)]
        self.controller._read = lambda camera, crops: self.reads  # type: ignore[method-assign]
        self.plates: list[tuple] = []
        self.controller._set_plate = lambda *args: self.plates.append(args)  # type: ignore[method-assign]

        plate_zoom_module._manual_moves.clear()
        plate_zoom_module._follows.clear()

    def step(self, seconds: float) -> None:
        self.now += seconds
        self.frames.frame_time = self.now
        self.controller.check_camera("front", self.now)

    def park(self) -> None:
        self.frames.objects = [_car(zones=["street"])]
        self.step(0)
        self.step(6)

    def test_zooms_on_parked_car_reads_plate_and_returns_home(self):
        self.park()

        self.assertEqual(
            [c[0] for c in self.driver.calls],
            ["relative", "absolute", "preset", "stopped"],
        )
        self.assertEqual(self.driver.calls[2], ("preset", "home"))
        self.assertEqual(self.plates, [("car1", "AB12CDE", 0.8)])

        row = PlateZoom.get()
        self.assertEqual(
            (row.event_id, row.status, row.plate), ("car1", "read", "AB12CDE")
        )
        self.assertTrue(os.path.isfile(row.snapshot))
        self.assertTrue(os.path.isfile(row.snapshot.replace(".jpg", "-car.jpg")))
        self.assertGreater(row.plate_width, 100)
        self.assertEqual(self.controller.states["front"].state, "idle")
        self.assertFalse(os.path.exists(self.controller._marker("front")))

    def test_waits_until_the_car_has_stopped(self):
        self.frames.objects = [_car(zones=["street"])]
        self.step(0)
        self.step(3)

        self.assertEqual(self.driver.calls, [])

    def test_ignores_cars_outside_the_zones(self):
        self.frames.objects = [_car(zones=["driveway"])]
        self.step(0)
        self.step(6)

        self.assertEqual(self.driver.calls, [])

    def test_skips_cars_with_a_plate_already(self):
        car = _car(zones=["street"])
        car["plate"] = "XY99ZZZ"
        self.frames.objects = [car]
        self.step(0)
        self.step(6)

        self.assertEqual(self.driver.calls, [])

    def test_low_confidence_read_is_kept_but_not_set(self):
        self.reads = [Candidate("AB12CDE", 0.3, 1)]
        self.park()

        self.assertEqual(self.plates, [])
        self.assertEqual(PlateZoom.get().plate, "AB12CDE")

    def test_holds_while_a_person_walks_by(self):
        self.frames.objects = [
            _car(zones=["street"]),
            _car("p1", label="person", stationary=False, box=[10, 10, 40, 90]),
        ]
        self.step(0)
        self.step(6)

        self.assertEqual(self.driver.calls, [])
        self.assertEqual(self.controller.states["front"].last_skip, "activity")

    def test_holds_while_autotracking_an_object(self):
        self.config.cameras["front"].onvif.autotracking.enabled = True
        self.autotracker.tracked_object["front"] = object()
        self.park()

        self.assertEqual(self.driver.calls, [])
        self.assertEqual(self.controller.states["front"].last_skip, "autotracking")

    def test_pauses_and_restores_idle_autotracking(self):
        autotracking = self.config.cameras["front"].onvif.autotracking
        autotracking.enabled = True
        seen = []
        original = self.driver.zoom_absolute

        def zoom(camera, level):
            seen.append(autotracking.enabled)
            original(camera, level)

        self.driver.zoom_absolute = zoom  # type: ignore[method-assign]
        self.park()

        self.assertEqual(seen, [False])
        self.assertTrue(autotracking.enabled)

    def test_holds_after_a_manual_move_and_while_following(self):
        plate_zoom_module.note_manual_move("front")
        self.park()
        self.assertEqual(self.controller.states["front"].last_skip, "manual_move")

        plate_zoom_module._manual_moves.clear()
        plate_zoom_module.note_follow("front")
        self.step(1)
        self.assertEqual(self.controller.states["front"].last_skip, "follow")
        self.assertEqual(self.driver.calls, [])

    def test_rate_limit_stops_a_second_closeup(self):
        self.park()
        calls = len(self.driver.calls)

        self.frames.objects = [_car("car2", box=[100, 340, 180, 380], zones=["street"])]
        self.step(1)
        self.step(6)

        self.assertEqual(len(self.driver.calls), calls)
        self.assertEqual(self.controller.states["front"].last_skip, "cooldown")

    def test_missing_preset_skips(self):
        self.driver.preset_list = ["street"]
        self.park()

        self.assertEqual(self.driver.calls, [])
        self.assertEqual(self.controller.states["front"].last_skip, "no_preset")

    def test_relative_mode_zooms_with_the_pan(self):
        self.config.plate_zoom.cameras["front"].zoom_mode = PlateZoomModeEnum.relative
        self.park()

        self.assertEqual([c[0] for c in self.driver.calls][:2], ["relative", "preset"])
        self.assertGreater(self.driver.calls[0][3], 0)

    def test_absolute_without_centering(self):
        self.driver.features_list = ["zoom", "zoom-a"]
        self.frames.objects = [_car(box=[620, 340, 700, 380], zones=["street"])]
        self.step(0)
        self.step(6)

        self.assertEqual([c[0] for c in self.driver.calls][:2], ["absolute", "preset"])

    def test_retries_when_it_does_not_get_home(self):
        # learn home first
        self.park()
        self.driver.calls.clear()
        self.now += 7200

        # the first preset move stops short
        self.driver.preset_lands = [Position(0.3, 0.1, 0.5, False)]
        self.frames.objects = [_car("car2", box=[100, 340, 180, 380], zones=["street"])]
        self.step(0)
        self.step(6)

        presets = [c for c in self.driver.calls if c[0] == "preset"]
        self.assertEqual(len(presets), 2)
        self.assertFalse(self.controller.states["front"].needs_return)

    def test_keeps_trying_home_on_later_loops(self):
        self.park()
        self.driver.calls.clear()
        self.now += 7200
        far = [Position(0.3, 0.1, 0.5 + i / 10, False) for i in range(3)]
        self.driver.preset_lands = list(far)
        self.frames.objects = [_car("car2", box=[100, 340, 180, 380], zones=["street"])]
        self.step(0)
        self.step(6)

        self.assertTrue(self.controller.states["front"].needs_return)
        self.assertTrue(os.path.exists(self.controller._marker("front")))

        # the next look sends it home again before anything else
        self.driver.calls.clear()
        self.step(1)
        self.assertEqual(self.driver.calls[0], ("preset", "home"))
        self.assertFalse(self.controller.states["front"].needs_return)
        self.assertFalse(os.path.exists(self.controller._marker("front")))

    def test_not_home_skips(self):
        self.park()
        self.now += 7200
        self.driver.here = Position(0.4, 0.0, 0.0, False)
        self.frames.objects = [_car("car2", box=[100, 340, 180, 380], zones=["street"])]
        self.step(0)
        self.step(6)

        self.assertEqual(self.controller.states["front"].last_skip, "not_home")

    def test_restart_after_crash_sends_camera_home(self):
        os.makedirs(controller_module.SNAPSHOT_DIR, exist_ok=True)
        with open(self.controller._marker("front"), "w") as f:
            f.write("1")

        controller = PlateZoomController(
            self.config,
            self.frames,
            None,
            {},
            self.autotracker,
            mp.Event(),
            driver=self.driver,  # type: ignore[arg-type]
        )
        self.assertTrue(controller.states["front"].needs_return)
        controller.check_camera("front", self.now)
        self.assertEqual(self.driver.calls[0], ("preset", "home"))

    def test_test_request_zooms_without_waiting(self):
        self.frames.objects = [_car(zones=["street"])]
        self.assertIsNone(self.controller.request("front"))
        self.step(0)

        self.assertIn(("preset", "home"), self.driver.calls)

    def test_request_reports_its_closeup(self):
        self.frames.objects = [_car(zones=["street"])]
        self.controller.request("front", "car1")
        self.assertIsNone(self.controller.outcome("front"))
        self.step(0)

        self.assertEqual(self.controller.outcome("front"), ("done", PlateZoom.get().id))

    def test_request_reports_why_it_was_skipped(self):
        self.frames.objects = [_car(zones=["street"])]
        self.controller.request("front", "someone_else")
        self.step(0)

        self.assertEqual(self.controller.outcome("front"), ("skipped", "no_car"))

        # a new request forgets the old answer
        self.controller.request("front", "car1")
        self.assertIsNone(self.controller.outcome("front"))

    def test_cleanup_deletes_old_closeups(self):
        self.park()
        row = PlateZoom.get()
        self.controller.cleanup(self.now + 31 * 86400)

        self.assertEqual(PlateZoom.select().count(), 0)
        self.assertFalse(os.path.exists(row.snapshot))

    def test_learns_aim_first_on_a_camera_that_needs_it(self):
        learned: list[str] = []

        def calibrate(camera, preset, grab, stop_event):
            learned.append(preset)
            self.driver.calls.append(("calibrate",))
            return True

        self.driver.needs_calibration = (  # type: ignore[attr-defined]
            lambda camera, aim=True: not learned
        )
        self.driver.calibrate = calibrate  # type: ignore[attr-defined]
        self.park()

        # calibration, then home, and no close-up on that look
        self.assertEqual(learned, ["home"])
        self.assertEqual(
            [c[0] for c in self.driver.calls], ["calibrate", "preset", "stopped"]
        )
        self.assertEqual(self.controller.states["front"].last_skip, "calibrating")
        self.assertEqual(self.controller.states["front"].state, "idle")

        # the car is still there on the next look, so it gets its close-up
        self.step(1)
        self.assertIn("relative", [c[0] for c in self.driver.calls])

    def test_checked_aim_that_loses_the_car_goes_home_without_zooming(self):
        aimed: list[tuple] = []
        self.driver.aim_at = (  # type: ignore[attr-defined]
            lambda camera, point, grab, stop_event: aimed.append(point)
        )
        self.frames.objects = [_car(zones=["street"], box=[100, 60, 180, 100])]
        self.step(0)
        self.step(6)

        self.assertEqual(len(aimed), 1)
        self.assertLess(aimed[0][0], 0.5)
        self.assertNotIn("absolute", [c[0] for c in self.driver.calls])
        self.assertIn(("preset", "home"), self.driver.calls)
        self.assertEqual(PlateZoom.get().status, "failed")

    def test_calibration_request_needs_a_driver_that_calibrates(self):
        self.assertEqual(self.controller.request_calibration("front"), "not_needed")
        self.assertEqual(
            self.controller.request_calibration("nowhere"), "not_configured"
        )


class TestPtzDriver(unittest.TestCase):
    def test_failed_onvif_setup_is_not_retried_every_loop(self):
        calls = []

        async def init(camera):
            calls.append(camera)
            return False

        onvif = SimpleNamespace(cams={"front": {"init": False}}, _init_onvif=init)
        driver = controller_module.PtzDriver(onvif, {})
        driver._run = lambda coroutine, timeout=15: asyncio.run(coroutine)  # type: ignore[method-assign]

        self.assertFalse(driver.ready("front"))
        self.assertFalse(driver.ready("front"))
        self.assertEqual(calls, ["front"])

        with patch.object(
            controller_module.time,
            "monotonic",
            return_value=controller_module.time.monotonic() + 601,
        ):
            self.assertFalse(driver.ready("front"))

        self.assertEqual(calls, ["front", "front"])


class FakeReolinkClient:
    """Answers like an RLC-423: no pan position, zoom 0 to 32."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.zoom = 0

    def call(self, cmd, param, action=0):
        from frigate.plate_zoom.reolink import ReolinkError

        self.sent.append((cmd, param))

        if cmd == "GetZoomFocus" and action == 1:
            return {"range": {"ZoomFocus": {"zoom": {"pos": {"min": 0, "max": 32}}}}}
        if cmd == "GetZoomFocus":
            return {"ZoomFocus": {"zoom": {"pos": self.zoom}, "focus": {"pos": 28}}}
        if cmd == "GetPtzPreset":
            return {
                "PtzPreset": [
                    {"id": 1, "name": "Driveway", "enable": 1},
                    {"id": 2, "name": "Front", "enable": 1},
                    {"id": 9, "name": "", "enable": 0},
                ]
            }
        if cmd == "GetPtzCurPos":
            raise ReolinkError("not supported")
        if cmd == "StartZoomFocus":
            self.zoom = param["ZoomFocus"]["pos"]
            return {}
        if cmd == "PtzCtrl":
            self.zoom = 0
            return {}
        raise ReolinkError(cmd)


class TestReolinkDriver(unittest.TestCase):
    def setUp(self):
        from frigate.plate_zoom.reolink import ReolinkDriver

        self.client = FakeReolinkClient()
        self.driver = ReolinkDriver(self.client)  # type: ignore[arg-type]

    def test_reads_zoom_range_and_presets(self):
        self.assertTrue(self.driver.ready("Driveway"))
        self.assertEqual(self.driver.zoom_max, 32)
        self.assertEqual(self.driver.presets("Driveway"), ["driveway", "front"])
        self.assertEqual(self.driver.features("Driveway"), ["zoom", "zoom-a"])

    def test_zoom_and_return_home(self):
        self.driver.ready("Driveway")
        self.driver.zoom_absolute("Driveway", 0.5)
        self.assertEqual(self.client.zoom, 16)
        self.assertEqual(self.driver.position("Driveway").zoom, 0.5)

        self.driver.goto_preset("Driveway", "Driveway")
        self.assertEqual(
            self.client.sent[-1],
            ("PtzCtrl", {"channel": 0, "op": "ToPos", "id": 1, "speed": 64}),
        )
        self.assertEqual(self.driver.position("Driveway").zoom, 0.0)

    def test_without_pan_position_only_zoom_is_compared(self):
        self.driver.ready("Driveway")
        where = self.driver.position("Driveway")
        self.assertIsNone(where.pan)
        # asked once, then not again
        self.driver.position("Driveway")
        self.assertEqual(
            len([c for c, _ in self.client.sent if c == "GetPtzCurPos"]), 1
        )

    def test_controller_uses_reolink_for_that_camera(self):
        config = _config(
            plate_zoom={
                "enabled": True,
                "cameras": {
                    "front": {
                        "return_preset": "Driveway",
                        "reolink": {"host": "192.168.2.228", "password": "x"},
                    }
                },
            }
        )
        controller = PlateZoomController(
            config, FakeFrames(), None, {}, None, mp.Event()
        )
        from frigate.plate_zoom.reolink import ReolinkDriver

        self.assertIsInstance(controller._driver("front"), ReolinkDriver)
        self.assertEqual(controller._preset("front"), "driveway")


def _scene() -> np.ndarray:
    """A textured street to point a pretend camera at."""
    rng = np.random.default_rng(7)
    noise = rng.integers(0, 255, (300, 500), dtype=np.uint8)
    big = np.kron(noise, np.ones((4, 4), dtype=np.uint8))
    import cv2

    return cv2.GaussianBlur(big, (0, 0), 2)


class SimulatedReolink(FakeReolinkClient):
    """A camera that pans and tilts over a scene, with no position reports.

    Moves are timed with the patched sleep: each one shifts the view by its
    speed for the sleep's length, less a start lag.
    """

    VIEW_W = 640
    VIEW_H = 360
    # view offset change in scene pixels per second; the pan also tilts a
    # little, like a camera mounted at an angle
    SPEEDS = {
        "Left": (-90.0, 6.0),
        "Right": (90.0, -6.0),
        "Up": (0.0, -60.0),
        "Down": (0.0, 60.0),
    }
    LAG = 0.15

    def __init__(self, home: tuple[float, float] = (680.0, 420.0)) -> None:
        super().__init__()
        self.scene = _scene()
        self.home = home
        self.view = list(home)
        self.moving: str | None = None

    def call(self, cmd, param, action=0):
        if cmd == "PtzCtrl":
            self.sent.append((cmd, param))
            op = param["op"]

            if op == "ToPos":
                self.view = list(self.home)
            elif op == "Stop":
                self.moving = None
            else:
                self.moving = op

            return {}

        return super().call(cmd, param, action)

    def sleep(self, seconds: float) -> None:
        if self.moving is None:
            return

        dx, dy = self.SPEEDS[self.moving]
        run = max(seconds - self.LAG, 0.0)
        height, width = self.scene.shape
        self.view[0] = min(max(self.view[0] + dx * run, 0), width - self.VIEW_W)
        self.view[1] = min(max(self.view[1] + dy * run, 0), height - self.VIEW_H)

    def frame(self) -> np.ndarray:
        x, y = (int(round(v)) for v in self.view)
        return self.scene[y : y + self.VIEW_H, x : x + self.VIEW_W].copy()


class TestAim(unittest.TestCase):
    def test_gains_follow_what_a_step_really_did(self):
        from frigate.plate_zoom.aim import AxisRate, Calibration, corrected_gains

        calibration = Calibration(
            pan=AxisRate(rate=(0.5, 0.1), lag=0.1),
            tilt=AxisRate(rate=(0.0, 1.0), lag=0.1),
            speed=8,
        )
        # Left 0.3 s and Up 0.2 s: expected (0.1, 0.02) + (0, 0.1)
        moves = [("Left", 0.3), ("Up", 0.2)]
        # the pan really slid the picture four times as far
        gains = corrected_gains(calibration, (1.0, 1.0), moves, (0.4, 0.18))

        self.assertAlmostEqual(gains[0], 4.0, places=2)
        self.assertAlmostEqual(gains[1], 1.0, places=2)

    def test_a_backwards_reading_keeps_the_gain(self):
        from frigate.plate_zoom.aim import AxisRate, Calibration, corrected_gains

        calibration = Calibration(
            pan=AxisRate(rate=(0.5, 0.0), lag=0.0), tilt=None, speed=8
        )
        gains = corrected_gains(calibration, (2.0, 1.0), [("Left", 0.2)], (-0.1, 0))

        self.assertEqual(gains, (2.0, 1.0))

    def test_measures_a_shift(self):
        from frigate.plate_zoom.aim import measure_shift

        scene = _scene()
        before = scene[400:760, 600:1240]
        # the view moved left and up, so the picture moved right and down
        after = scene[380:740, 568:1208]
        dx, dy = measure_shift(before, after)
        self.assertAlmostEqual(dx, 32 / 640, places=2)
        self.assertAlmostEqual(dy, 20 / 360, places=2)

    def test_measures_a_turn_from_panning_down_at_the_street(self):
        import cv2

        from frigate.plate_zoom.aim import measure_shift

        scene = _scene()
        before = scene[400:760, 600:1240]
        # panning a camera that looks steeply down turns the picture about a
        # point below the frame instead of sliding it
        pivot = (320.0, 900.0)
        turn = cv2.getRotationMatrix2D(pivot, 6.0, 1.0)
        after = cv2.warpAffine(before, turn, (640, 360))
        center = turn @ np.array([320.0, 180.0, 1.0])
        dx, dy = measure_shift(before, after)
        self.assertAlmostEqual(dx, (center[0] - 320) / 640, places=2)
        self.assertAlmostEqual(dy, (center[1] - 180) / 360, places=2)

    def test_fits_rate_and_lag(self):
        from frigate.plate_zoom.aim import fit_rate

        rate = fit_rate([(0.4, (0.025, 0.0)), (0.8, (0.075, 0.0))])
        self.assertAlmostEqual(rate.rate[0], 0.125)
        self.assertAlmostEqual(rate.lag, 0.2)

    def test_plans_moves_both_ways(self):
        from frigate.plate_zoom.aim import AxisRate, Calibration, plan_moves

        calibration = Calibration(
            pan=AxisRate((0.1, 0.0), 0.1), tilt=AxisRate((0.0, 0.2), 0.0), speed=8
        )
        self.assertEqual(
            plan_moves(calibration, (-0.2, 0.3)), [("Right", 2.1), ("Up", 1.5)]
        )
        self.assertEqual(plan_moves(calibration, (0.0, 0.0)), [])

    def test_plans_with_only_tilt_learned(self):
        from frigate.plate_zoom.aim import AxisRate, Calibration, plan_moves

        calibration = Calibration(pan=None, tilt=AxisRate((0.0, 0.2), 0.0), speed=8)
        self.assertEqual(plan_moves(calibration, (-0.2, -0.1)), [("Down", 0.5)])

    def test_calibration_round_trip(self):
        from frigate.plate_zoom.aim import (
            AxisRate,
            Calibration,
            load_calibration,
            save_calibration,
        )

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cal", "Driveway.json")
            self.assertIsNone(load_calibration(path))
            calibration = Calibration(
                pan=AxisRate((0.1, 0.01), 0.1), tilt=None, speed=8
            )
            save_calibration(path, calibration)
            self.assertEqual(load_calibration(path), calibration)

            with open(path, "w") as f:
                f.write("{")
            self.assertIsNone(load_calibration(path))


class TestReolinkAim(unittest.TestCase):
    def make(self, camera: SimulatedReolink, path: str | None = None):
        import frigate.plate_zoom.reolink as reolink_module

        for name, value in (("PRESET_WAIT_S", 0), ("SETTLE_S", 0)):
            constant = patch.object(reolink_module, name, value)
            constant.start()
            self.addCleanup(constant.stop)

        sleep = patch.object(reolink_module.time, "sleep", camera.sleep)
        sleep.start()
        self.addCleanup(sleep.stop)

        driver = reolink_module.ReolinkDriver(
            camera,  # type: ignore[arg-type]
            calibration_path=path,
        )
        driver.ready("Driveway")
        return driver

    def test_learns_then_aims_at_a_car_near_the_top(self):
        camera = SimulatedReolink()

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "Driveway.json")
            driver = self.make(camera, path)
            self.assertTrue(driver.needs_calibration("Driveway"))
            self.assertTrue(
                driver.calibrate("Driveway", "driveway", camera.frame, mp.Event())
            )
            self.assertIn("pt-r-fov", driver.features("Driveway"))
            self.assertTrue(os.path.isfile(path))

            # learned once, kept for the next start
            from frigate.plate_zoom.reolink import ReolinkDriver

            again = ReolinkDriver(camera, calibration_path=path)  # type: ignore[arg-type]
            self.assertFalse(again.needs_calibration("Driveway"))

        # a car at the top edge, a little right of center
        driver.goto_preset("Driveway", "driveway")
        share_x, share_y = 0.6, 0.08
        target = (
            camera.view[0] + share_x * camera.VIEW_W,
            camera.view[1] + share_y * camera.VIEW_H,
        )
        driver.move_relative("Driveway", (share_x - 0.5) * 2, (0.5 - share_y) * 2, 0)

        center = (
            camera.view[0] + camera.VIEW_W / 2,
            camera.view[1] + camera.VIEW_H / 2,
        )
        self.assertLess(abs(center[0] - target[0]) / camera.VIEW_W, 0.03)
        self.assertLess(abs(center[1] - target[1]) / camera.VIEW_H, 0.03)
        self.assertEqual(camera.sent[-1][1]["op"], "Stop")

    def test_checked_aim_lands_even_when_the_camera_is_faster_than_learned(self):
        camera = SimulatedReolink()
        driver = self.make(camera)
        self.assertTrue(
            driver.calibrate("Driveway", "driveway", camera.frame, mp.Event())
        )
        # the camera now moves twice as fast as it did while calibrating
        camera.SPEEDS = {op: (x * 2, y * 2) for op, (x, y) in camera.SPEEDS.items()}
        driver.goto_preset("Driveway", "driveway")
        share = (0.15, 0.1)
        target = (
            camera.view[0] + share[0] * camera.VIEW_W,
            camera.view[1] + share[1] * camera.VIEW_H,
        )
        where = driver.aim_at("Driveway", share, camera.frame, mp.Event())

        self.assertIsNotNone(where)
        center = (
            camera.view[0] + camera.VIEW_W / 2,
            camera.view[1] + camera.VIEW_H / 2,
        )
        self.assertLess(abs(center[0] - target[0]) / camera.VIEW_W, 0.08)
        self.assertLess(abs(center[1] - target[1]) / camera.VIEW_H, 0.08)
        # and it knows where the car is to within a little
        self.assertAlmostEqual(
            where[0], 0.5 + (target[0] - center[0]) / camera.VIEW_W, places=2
        )

    def test_checked_aim_learns_a_pan_much_faster_than_at_home(self):
        # the Driveway camera looks steeply down at home, where panning mostly
        # turns the picture; tilted up at the street the same pan slides it
        # several times as far
        camera = SimulatedReolink()
        driver = self.make(camera)
        self.assertTrue(
            driver.calibrate("Driveway", "driveway", camera.frame, mp.Event())
        )
        camera.SPEEDS = {
            op: (x * 4, y) if op in ("Left", "Right") else (x, y)
            for op, (x, y) in camera.SPEEDS.items()
        }
        driver.goto_preset("Driveway", "driveway")
        share = (0.25, 0.2)
        target = (
            camera.view[0] + share[0] * camera.VIEW_W,
            camera.view[1] + share[1] * camera.VIEW_H,
        )
        where = driver.aim_at("Driveway", share, camera.frame, mp.Event())

        self.assertIsNotNone(where)
        center = (
            camera.view[0] + camera.VIEW_W / 2,
            camera.view[1] + camera.VIEW_H / 2,
        )
        self.assertLess(abs(center[0] - target[0]) / camera.VIEW_W, 0.08)
        self.assertLess(abs(center[1] - target[1]) / camera.VIEW_H, 0.08)

    def test_checked_aim_gives_up_when_the_picture_is_lost(self):
        camera = SimulatedReolink()
        driver = self.make(camera)
        driver.calibrate("Driveway", "driveway", camera.frame, mp.Event())
        frames = iter([camera.frame()])
        blank = np.zeros((camera.VIEW_H, camera.VIEW_W), np.uint8)
        where = driver.aim_at(
            "Driveway", (0.1, 0.1), lambda: next(frames, blank), mp.Event()
        )
        self.assertIsNone(where)

    def test_tilt_at_its_limit_learns_the_other_way(self):
        # home is already tilted all the way up
        camera = SimulatedReolink(home=(680.0, 0.0))
        driver = self.make(camera)
        self.assertTrue(
            driver.calibrate("Driveway", "driveway", camera.frame, mp.Event())
        )
        tilt = driver.calibration.tilt
        # kept as if measured moving up: the picture moves down
        self.assertGreater(tilt.rate[1], 0.1)

    def test_a_camera_that_never_moves_gives_up_until_later(self):
        camera = SimulatedReolink()
        camera.SPEEDS = {op: (0.0, 0.0) for op in camera.SPEEDS}
        driver = self.make(camera)
        self.assertFalse(
            driver.calibrate("Driveway", "driveway", camera.frame, mp.Event())
        )
        self.assertFalse(driver.needs_calibration("Driveway"))
        self.assertEqual(driver.features("Driveway"), ["zoom", "zoom-a"])


class TestConfig(unittest.TestCase):
    def test_off_by_default(self):
        config = _config()
        self.assertFalse(config.plate_zoom.enabled)
        self.assertEqual(config.plate_zoom.cameras, {})

    def test_camera_settings(self):
        config = _config(
            plate_zoom={"enabled": True, "cameras": {"front": {"optical_zoom": 12}}}
        )
        camera = config.plate_zoom.cameras["front"]
        self.assertEqual(camera.optical_zoom, 12)
        self.assertEqual(camera.labels, ["car"])


if __name__ == "__main__":
    unittest.main()


class TestCloseupImages(unittest.TestCase):
    def test_big_car_keeps_its_detail_without_growing_past_the_limit(self):
        frames = [np.full((1920, 2560, 3), 128, np.uint8) for _ in range(3)]
        images = controller_module.closeup_images(frames, (0.0, 0.0, 0.6, 0.6))

        self.assertGreaterEqual(len(images), 1)
        self.assertLessEqual(max(images[0].shape[:2]), 2048)
        # never shrunk below the camera's own pixels
        self.assertGreaterEqual(images[0].shape[1], int(0.6 * 2560))

    def test_small_car_is_upscaled(self):
        frames = [np.full((1920, 2560, 3), 128, np.uint8) for _ in range(2)]
        images = controller_module.closeup_images(frames, (0.4, 0.4, 0.5, 0.5))

        self.assertEqual(images[0].shape[1], 2 * 256)
