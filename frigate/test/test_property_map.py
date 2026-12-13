"""Tests for the property map: geometry, cross-camera tracking, sounds, journeys."""

import math
import unittest

from frigate.config.property_map import CrossCameraConfig, SoundLocatorConfig
from frigate.property_map.cross_camera import RELINK_S, CrossCameraTracker
from frigate.property_map.geometry import box_foot, frame_to_map, heading
from frigate.property_map.journeys import build_journeys, map_path
from frigate.property_map.layout import CalibrationPair, CameraPlacement, Layout
from frigate.property_map.sound import SoundLocator, locate

START = 1_000_000.0


def _layout(**kwargs) -> Layout:
    """Two cameras 400 units apart, both looking up the map."""
    return Layout(
        width=1000,
        height=700,
        cameras={
            "front": CameraPlacement(x=300, y=600, direction=0, fov=90, range=300),
            "side": CameraPlacement(x=700, y=600, direction=0, fov=90, range=300),
        },
        **kwargs,
    )


def _person(object_id: str, box=None, sub_label=None, label="person") -> dict:
    return {
        "id": object_id,
        "label": label,
        "sub_label": sub_label,
        "box": box or [900, 300, 1000, 600],
        "false_positive": False,
        "stationary": False,
    }


class TestGeometry(unittest.TestCase):
    def test_heading_is_clockwise_from_up(self):
        x, y = heading(90)
        self.assertAlmostEqual(x, 1)
        self.assertAlmostEqual(y, 0)

    def test_frame_point_lands_in_the_view_cone(self):
        placement = CameraPlacement(x=500, y=500, direction=0, fov=90, range=200)
        x, y = frame_to_map(placement, (0.5, 0.0))
        self.assertAlmostEqual(x, 500)
        self.assertAlmostEqual(y, 300)

        # lower in the frame is closer to the camera
        _, near_y = frame_to_map(placement, (0.5, 0.9))
        self.assertGreater(near_y, 300)
        self.assertLess(near_y, 500)

        # the left edge turns half the field of view to the left
        left_x, left_y = frame_to_map(placement, (0.0, 0.0))
        angle = math.degrees(math.atan2(left_x - 500, -(left_y - 500)))
        self.assertAlmostEqual(angle, -45, places=3)

    def test_calibration_maps_exactly(self):
        placement = CameraPlacement(
            x=0,
            y=0,
            calibration=[
                CalibrationPair(frame=(0, 0), map=(100, 100)),
                CalibrationPair(frame=(1, 0), map=(300, 100)),
                CalibrationPair(frame=(1, 1), map=(300, 200)),
                CalibrationPair(frame=(0, 1), map=(100, 200)),
            ],
        )
        x, y = frame_to_map(placement, (0.5, 0.5))
        self.assertAlmostEqual(x, 200, places=3)
        self.assertAlmostEqual(y, 150, places=3)

    def test_box_foot(self):
        self.assertEqual(box_foot([100, 0, 300, 500], 1000, 500), (0.2, 1.0))


class TestLayout(unittest.TestCase):
    def test_direction_wraps(self):
        self.assertEqual(CameraPlacement(x=0, y=0, direction=-90).direction, 270)

    def test_links_limit_pairs(self):
        layout = _layout(links=[("front", "side")])
        self.assertTrue(layout.linked("side", "front"))
        self.assertFalse(layout.linked("front", "back"))
        self.assertTrue(_layout().linked("front", "back"))

    def test_without_cameras(self):
        layout = _layout(links=[("front", "side")]).without_cameras({"side"})
        self.assertEqual(list(layout.cameras), ["front"])
        self.assertEqual(layout.links, [])


class TestCrossCamera(unittest.TestCase):
    def setUp(self):
        self.tracker = CrossCameraTracker(CrossCameraConfig(max_gap=30), _layout())

    def walk(self, camera, objects, now):
        self.tracker.update(camera, objects, 1000, 600, now)

    def test_links_a_person_walking_between_cameras(self):
        # leaves the front camera on its right edge
        self.walk("front", [_person("a")], START)
        self.walk("front", [], START + 2)
        self.assertEqual(self.tracker.link(START + 2), [])

        # shows up on the side camera's left edge a few seconds later
        self.walk("side", [_person("b", box=[0, 300, 100, 600])], START + 5)
        links = self.tracker.link(START + 5)

        self.assertEqual(len(links), 1)
        link = links[0]
        self.assertEqual((link.from_object, link.to_object), ("a", "b"))
        self.assertEqual(link.from_camera, "front")
        # last seen at the start, the front tracker let go two seconds later
        self.assertEqual(link.gap, 5)
        self.assertIn("only_candidate", link.reasons)
        self.assertEqual(self.tracker.identity_of("b"), self.tracker.identity_of("a"))

    def test_hand_off_finds_the_new_camera(self):
        self.walk("front", [_person("a")], START)
        self.walk("front", [], START + 1)
        self.walk("side", [_person("b", box=[0, 300, 100, 600])], START + 2)
        self.tracker.link(START + 2)

        found = self.tracker.handoff("a")
        assert found is not None
        self.assertEqual((found.camera, found.object_id), ("side", "b"))
        self.assertIsNone(self.tracker.handoff("unknown"))

    def test_too_long_a_gap_is_not_linked(self):
        self.walk("front", [_person("a")], START)
        self.walk("front", [], START + 1)
        self.walk("side", [_person("b")], START + 40)
        self.assertEqual(self.tracker.link(START + 40), [])

    def test_different_names_are_not_linked(self):
        self.walk("front", [_person("a", sub_label="Sam")], START)
        self.walk("front", [], START + 1)
        self.walk("side", [_person("b", sub_label="Alex")], START + 2)
        self.assertEqual(self.tracker.link(START + 2), [])

    def test_same_name_links_even_when_far(self):
        tracker = CrossCameraTracker(
            CrossCameraConfig(max_gap=30), _layout(links=[("front", "back")])
        )
        tracker.update("front", [_person("a", sub_label="Sam")], 1000, 600, START)
        tracker.update("front", [], 1000, 600, START + 1)
        tracker.update("side", [_person("b", sub_label="Sam")], 1000, 600, START + 20)
        links = tracker.link(START + 20)
        self.assertEqual(len(links), 1)
        self.assertIn("name", links[0].reasons)

    def test_unlinked_cameras_are_not_linked(self):
        tracker = CrossCameraTracker(
            CrossCameraConfig(), _layout(links=[("front", "back")])
        )
        tracker.update("front", [_person("a")], 1000, 600, START)
        tracker.update("front", [], 1000, 600, START + 1)
        tracker.update("side", [_person("b")], 1000, 600, START + 2)
        self.assertEqual(tracker.link(START + 2), [])

    def test_other_labels_are_ignored(self):
        self.walk("front", [_person("a", label="car")], START)
        self.walk("front", [], START + 1)
        self.walk("side", [_person("b", label="car")], START + 2)
        self.assertEqual(self.tracker.link(START + 2), [])

    def test_speed_limit_with_a_scale(self):
        # 400 units apart at 0.1 m per unit is 40 m; 2 s is too quick to walk
        tracker = CrossCameraTracker(
            CrossCameraConfig(max_speed=4), _layout(meters_per_unit=0.1)
        )
        tracker.update(
            "front", [_person("a", box=[0, 300, 100, 600])], 1000, 600, START
        )
        tracker.update("front", [], 1000, 600, START + 1)
        tracker.update(
            "side", [_person("b", box=[900, 300, 1000, 600])], 1000, 600, START + 3
        )
        self.assertEqual(tracker.link(START + 3), [])

    def test_waits_for_the_other_camera_to_let_go(self):
        # the front tracker still holds the person when the side sees them
        self.walk("front", [_person("a")], START)
        self.walk("side", [_person("b", box=[0, 300, 100, 600])], START + 1)
        self.walk("front", [_person("a")], START + 1)
        self.assertEqual(self.tracker.link(START + 1), [])

        self.walk("front", [], START + 4)
        self.walk("side", [_person("b", box=[0, 300, 100, 600])], START + 4)
        links = self.tracker.link(START + 4)
        self.assertEqual([(k.from_object, k.to_object) for k in links], [("a", "b")])

    def test_links_when_the_other_camera_lets_go_late(self):
        # overlapping views: the front camera keeps the person for much longer
        # than RELINK_S after the side camera first sees them
        self.walk("front", [_person("a")], START)
        side = [_person("b", box=[0, 300, 100, 600])]

        for step in range(1, RELINK_S + 6):
            self.walk("side", side, START + step)
            self.walk("front", [_person("a")], START + step)
            self.assertEqual(self.tracker.link(START + step), [])

        later = START + RELINK_S + 7
        self.walk("front", [], later)
        self.walk("side", side, later)
        links = self.tracker.link(later)
        self.assertEqual([(k.from_object, k.to_object) for k in links], [("a", "b")])
        found = self.tracker.handoff("a")
        assert found is not None
        self.assertEqual(found.object_id, "b")

    def test_joins_a_track_picked_up_again_on_the_same_camera(self):
        # lost behind a bush for two seconds, then a new track in the same spot
        self.walk("front", [_person("a", box=[400, 300, 500, 600])], START)
        self.walk("front", [], START + 1)
        self.walk("front", [_person("a2", box=[410, 300, 510, 600])], START + 3)
        links = self.tracker.link(START + 3)
        self.assertEqual([(k.from_object, k.to_object) for k in links], [("a", "a2")])
        self.assertEqual(links[0].reasons, ["same_camera"])
        self.assertEqual(self.tracker.identity_of("a2"), self.tracker.identity_of("a"))

        # then on to the side camera: one journey, not two
        self.walk("front", [], START + 5)
        self.walk("side", [_person("b", box=[0, 300, 100, 600])], START + 7)
        links = self.tracker.link(START + 7)
        self.assertEqual([(k.from_object, k.to_object) for k in links], [("a2", "b")])
        self.assertEqual(self.tracker.identity_of("b"), self.tracker.identity_of("a"))

    def test_joins_when_the_lost_track_is_still_listed(self):
        # Frigate keeps listing a lost object, without detecting it, for a while
        lost = _person("a", box=[400, 300, 500, 600])
        lost["frame_time"] = START
        self.walk("front", [lost], START)
        self.walk("front", [lost, _person("a2", box=[405, 300, 505, 600])], START + 2)
        links = self.tracker.link(START + 2)
        self.assertEqual([(k.from_object, k.to_object) for k in links], [("a", "a2")])

    def test_two_people_together_stay_apart(self):
        # both still detected: two people, not one picked up again
        first = _person("a", box=[400, 300, 500, 600])
        second = _person("c", box=[420, 300, 520, 600])
        first["frame_time"] = START
        self.walk("front", [first], START)
        first["frame_time"] = START + 2
        second["frame_time"] = START + 2
        self.walk("front", [first, second], START + 2)
        self.assertEqual(self.tracker.link(START + 2), [])

    def test_far_apart_tracks_are_not_joined(self):
        self.walk("front", [_person("a", box=[0, 300, 100, 600])], START)
        self.walk("front", [], START + 1)
        self.walk("front", [_person("a2", box=[900, 300, 1000, 600])], START + 2)
        self.assertEqual(self.tracker.link(START + 2), [])

    def test_late_pick_up_is_a_new_object(self):
        self.walk("front", [_person("a", box=[400, 300, 500, 600])], START)
        self.walk("front", [], START + 1)
        self.walk("front", [_person("a2", box=[400, 300, 500, 600])], START + 20)
        self.assertEqual(self.tracker.link(START + 20), [])

    def test_stops_looking_after_a_while(self):
        self.walk("side", [_person("b")], START)
        self.walk("front", [_person("a")], START - 5)
        self.walk("front", [], START + RELINK_S + 2)
        self.walk("side", [_person("b")], START + RELINK_S + 2)
        self.assertEqual(self.tracker.link(START + RELINK_S + 2), [])

    def test_a_source_is_used_once_per_camera(self):
        self.walk("front", [_person("a")], START)
        self.walk("front", [], START + 1)
        self.walk("side", [_person("b", box=[0, 300, 100, 600])], START + 2)
        self.assertEqual(len(self.tracker.link(START + 2)), 1)
        self.walk(
            "side",
            [
                _person("b", box=[0, 300, 100, 600]),
                _person("c", box=[0, 300, 100, 600]),
            ],
            START + 3,
        )
        self.assertEqual(self.tracker.link(START + 3), [])

    def test_disabled(self):
        tracker = CrossCameraTracker(CrossCameraConfig(enabled=False), _layout())
        tracker.update("front", [_person("a")], 1000, 600, START)
        tracker.update("front", [], 1000, 600, START + 1)
        tracker.update("side", [_person("b")], 1000, 600, START + 2)
        self.assertEqual(tracker.link(START + 2), [])


class TestSoundLocator(unittest.TestCase):
    def test_one_camera_places_the_sound_in_front_of_it(self):
        x, y, radius = locate({"front": -20}, _layout())
        self.assertAlmostEqual(x, 300)
        self.assertAlmostEqual(y, 510)
        self.assertEqual(radius, 180)

    def test_no_placed_camera(self):
        self.assertIsNone(locate({"garage": -20}, _layout()))

    def test_loudest_camera_is_nearest(self):
        layout = Layout(
            width=1000,
            height=1000,
            cameras={
                "a": CameraPlacement(x=100, y=100, range=900),
                "b": CameraPlacement(x=900, y=100, range=900),
                "c": CameraPlacement(x=500, y=900, range=900),
            },
        )
        # a source at (300, 300): distances to a, b, c
        source = (300, 300)
        levels = {
            name: -10 - 20 * math.log10(math.hypot(p.x - source[0], p.y - source[1]))
            for name, p in layout.cameras.items()
        }
        x, y, radius = locate(levels, layout)
        self.assertLess(math.hypot(x - source[0], y - source[1]), 40)
        self.assertGreater(radius, 0)

    def test_repeats_merge_into_one_sound(self):
        locator = SoundLocator(SoundLocatorConfig(merge_gap=10), _layout())
        locator.hear("front", START, -30, ["bark"])
        locator.hear("side", START + 0.5, -45, [])
        locator.hear("front", START + 4, -25, ["bark"])
        locator.hear("front", START + 30, -25, ["speech"])

        sounds = locator.active()
        self.assertEqual([s.label for s in sounds], ["bark", "speech"])
        bark = sounds[0]
        self.assertEqual(bark.levels, {"front": -25, "side": -45})
        self.assertEqual(bark.loudest, "front")
        self.assertIsNotNone(bark.x)

        done = locator.finish(START + 20)
        self.assertEqual([s.label for s in done], ["bark"])
        self.assertEqual([s.label for s in locator.active()], ["speech"])

    def test_offset_evens_out_microphones(self):
        layout = _layout()
        layout.cameras["side"].audio_offset = 20
        locator = SoundLocator(SoundLocatorConfig(), layout)
        locator.hear("front", START, -30, ["bark"])
        locator.hear("side", START, -40, ["bark"])
        self.assertEqual(locator.active()[0].loudest, "side")

    def test_disabled(self):
        locator = SoundLocator(SoundLocatorConfig(enabled=False), _layout())
        locator.hear("front", START, -30, ["bark"])
        self.assertEqual(locator.active(), [])


class TestJourneys(unittest.TestCase):
    def _event(self, camera, start, end, sub_label=None):
        return {
            "camera": camera,
            "label": "person",
            "sub_label": sub_label,
            "start_time": start,
            "end_time": end,
            "has_snapshot": True,
            "path_data": [[[0.5, 0.5], start + 1]],
        }

    def test_builds_ordered_journeys(self):
        links = [
            {
                "id": "l1",
                "identity": "p1",
                "from_object": "a",
                "to_object": "b",
                "gap": 3,
                "score": 0.8,
                "reasons": ["quick"],
            },
            {
                "id": "l2",
                "identity": "p1",
                "from_object": "b",
                "to_object": "c",
                "gap": 5,
                "score": 0.6,
                "reasons": [],
            },
        ]
        events = {
            "a": self._event("front", START, START + 10, "Sam"),
            "b": self._event("side", START + 13, START + 20),
            "c": self._event("front", START + 25, START + 30),
        }
        journeys = build_journeys(links, events, _layout(), {"front", "side"})

        self.assertEqual(len(journeys), 1)
        journey = journeys[0]
        self.assertEqual(journey["cameras"], ["front", "side", "front"])
        self.assertEqual([s["event_id"] for s in journey["segments"]], ["a", "b", "c"])
        self.assertEqual(journey["names"], ["Sam"])
        self.assertEqual(journey["score"], 0.6)
        self.assertEqual(journey["end_time"], START + 30)
        self.assertIsNone(journey["segments"][0]["link_id"])
        self.assertEqual(journey["segments"][1]["link_id"], "l1")
        self.assertEqual(len(journey["segments"][0]["path"]), 1)

    def test_hidden_cameras_are_left_out(self):
        links = [
            {
                "id": "l1",
                "identity": "p1",
                "from_object": "a",
                "to_object": "b",
                "gap": 3,
                "score": 0.8,
            }
        ]
        events = {
            "a": self._event("front", START, START + 10),
            "b": self._event("side", START + 13, None),
        }
        self.assertEqual(build_journeys(links, events, _layout(), {"front"}), [])

    def test_path_of_unplaced_camera_is_empty(self):
        self.assertEqual(map_path("garage", [[[0.5, 0.5], START]], _layout()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
