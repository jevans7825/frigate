"""Tests for the property map APIs."""

import copy
import os
import tempfile
import time
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
from fastapi import Request

from frigate.api.auth import get_allowed_cameras_for_filter
from frigate.models import CrossCameraLink, Event, PropertyMap, SoundLocation
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

LAYOUT = {
    "width": 1000,
    "height": 500,
    "cameras": {
        "front_door": {"x": 100, "y": 400, "direction": 0, "range": 200},
        "back_yard": {"x": 800, "y": 400, "direction": 0, "range": 200},
        "not_a_camera": {"x": 1, "y": 1},
    },
    "walls": [[[0, 250], [500, 250]]],
    "links": [["front_door", "back_yard"]],
}


class TestHttpPropertyMap(BaseTestHttp):
    def setUp(self):
        super().setUp([Event, PropertyMap, CrossCameraLink, SoundLocation])
        self.minimal_config["cameras"]["back_yard"] = copy.deepcopy(
            self.minimal_config["cameras"]["front_door"]
        )
        self.app = self.create_app()
        self.image_dir = tempfile.mkdtemp()

    def allow_only(self, cameras):
        async def allowed(request: Request):
            return cameras

        self.app.dependency_overrides[get_allowed_cameras_for_filter] = allowed

    def insert_event(self, event_id, camera, start, end, sub_label=None):
        Event.insert(
            id=event_id,
            label="person",
            sub_label=sub_label,
            camera=camera,
            start_time=start,
            end_time=end,
            top_score=100,
            score=0,
            false_positive=False,
            zones=[],
            thumbnail="",
            region=[],
            box=[],
            area=0,
            has_clip=True,
            has_snapshot=True,
            data={"path_data": [[[0.5, 0.9], start + 1]]},
        ).execute()

    def insert_link(self, link_id, from_object, to_object, when, identity="p1"):
        CrossCameraLink.insert(
            id=link_id,
            identity=identity,
            label="person",
            from_camera="front_door" if from_object in ("a", "c") else "back_yard",
            from_object=from_object,
            to_camera="back_yard" if to_object == "b" else "front_door",
            to_object=to_object,
            gap=3,
            score=0.8,
            reasons=["quick"],
            time=when,
        ).execute()

    def test_empty_map(self):
        with AuthTestClient(self.app) as client:
            body = client.get("/property-map").json()

        self.assertEqual(body["layout"]["cameras"], {})
        self.assertEqual(body["layout"]["width"], 1000)
        self.assertFalse(body["has_image"])
        self.assertEqual(set(body["cameras"]), {"front_door", "back_yard"})
        self.assertTrue(body["cross_camera"]["enabled"])

    def test_save_and_read_layout(self):
        with AuthTestClient(self.app) as client:
            response = client.put("/property-map", json=LAYOUT)
            self.assertEqual(response.status_code, 200)
            body = client.get("/property-map").json()

        self.assertEqual(set(body["layout"]["cameras"]), {"front_door", "back_yard"})
        self.assertEqual(body["layout"]["links"], [["front_door", "back_yard"]])

        # a user who can't see a camera doesn't see where it is
        self.allow_only(["front_door"])

        with AuthTestClient(self.app) as client:
            body = client.get(
                "/property-map",
                headers={"remote-user": "viewer", "remote-role": "viewer"},
            ).json()

        self.assertEqual(list(body["layout"]["cameras"]), ["front_door"])
        self.assertEqual(body["layout"]["links"], [])

    def test_viewer_cannot_save(self):
        with AuthTestClient(self.app) as client:
            response = client.put(
                "/property-map",
                json=LAYOUT,
                headers={"remote-user": "viewer", "remote-role": "viewer"},
            )

        self.assertEqual(response.status_code, 403)

    def test_upload_image_scales_layout(self):
        image = np.zeros((1000, 2000, 3), dtype=np.uint8)
        _, png = cv2.imencode(".png", image)

        with (
            patch("frigate.api.property_map.IMAGE_DIR", self.image_dir),
            AuthTestClient(self.app) as client,
        ):
            client.put("/property-map", json=LAYOUT)
            response = client.post(
                "/property-map/image",
                files={"file": ("plan.png", png.tobytes(), "image/png")},
            )
            self.assertEqual(response.status_code, 200)
            layout = response.json()["layout"]
            self.assertEqual((layout["width"], layout["height"]), (2000, 1000))
            self.assertEqual(layout["cameras"]["front_door"]["x"], 200)
            self.assertEqual(layout["cameras"]["front_door"]["y"], 800)
            self.assertEqual(layout["walls"], [[[0, 500], [1000, 500]]])
            self.assertTrue(os.path.exists(os.path.join(self.image_dir, "map.png")))

            served = client.get("/property-map/image")
            self.assertEqual(served.status_code, 200)
            self.assertTrue(client.get("/property-map").json()["has_image"])

            bad = client.post(
                "/property-map/image",
                files={"file": ("plan.png", b"not an image", "image/png")},
            )
            self.assertEqual(bad.status_code, 400)

            client.delete("/property-map/image")
            self.assertEqual(client.get("/property-map/image").status_code, 404)

    def test_journeys(self):
        now = time.time()
        self.insert_event("a", "front_door", now - 100, now - 90, sub_label="Sam")
        self.insert_event("b", "back_yard", now - 87, now - 80)
        self.insert_event("c", "front_door", now - 70, now - 60)
        self.insert_link("l1", "a", "b", now - 87)
        self.insert_link("l2", "b", "c", now - 70)

        with AuthTestClient(self.app) as client:
            client.put("/property-map", json=LAYOUT)
            journeys = client.get("/property-map/journeys").json()["journeys"]
            single = client.get("/property-map/journeys/b").json()
            missing = client.get("/property-map/journeys/zzz")

        self.assertEqual(len(journeys), 1)
        self.assertEqual(
            journeys[0]["cameras"], ["front_door", "back_yard", "front_door"]
        )
        self.assertEqual(journeys[0]["names"], ["Sam"])
        self.assertEqual(len(journeys[0]["segments"][0]["path"]), 1)
        self.assertEqual(single["identity"], "p1")
        self.assertEqual(missing.status_code, 404)

    def test_journeys_hide_cameras_the_user_cannot_see(self):
        now = time.time()
        self.insert_event("a", "front_door", now - 100, now - 90)
        self.insert_event("b", "back_yard", now - 87, now - 80)
        self.insert_link("l1", "a", "b", now - 87)
        self.allow_only(["front_door"])

        with AuthTestClient(self.app) as client:
            journeys = client.get(
                "/property-map/journeys",
                headers={"remote-user": "viewer", "remote-role": "viewer"},
            ).json()["journeys"]

        self.assertEqual(journeys, [])

    def test_deleting_a_link_splits_the_journey(self):
        now = time.time()
        self.insert_event("a", "front_door", now - 100, now - 90)
        self.insert_event("b", "back_yard", now - 87, now - 80)
        self.insert_event("c", "front_door", now - 70, now - 60)
        self.insert_link("l1", "a", "b", now - 87)
        self.insert_link("l2", "b", "c", now - 70)

        with AuthTestClient(self.app) as client:
            self.assertEqual(client.delete("/property-map/links/l1").status_code, 200)
            journeys = client.get("/property-map/journeys").json()["journeys"]
            self.assertEqual(client.delete("/property-map/links/l1").status_code, 404)

        self.assertEqual(len(journeys), 1)
        self.assertEqual([s["event_id"] for s in journeys[0]["segments"]], ["b", "c"])
        self.assertNotEqual(journeys[0]["identity"], "p1")

    def test_handoff(self):
        monitor = MagicMock()
        monitor.handoff.return_value = {"camera": "back_yard", "object_id": "b"}

        with (
            patch("frigate.api.property_map.get_monitor", return_value=monitor),
            AuthTestClient(self.app) as client,
        ):
            body = client.get("/property-map/handoff/a").json()
            self.allow_only(["front_door"])
            hidden = client.get("/property-map/handoff/a").json()

        self.assertEqual(body, {"found": True, "camera": "back_yard", "object_id": "b"})
        self.assertEqual(hidden, {"found": False})

    def test_live_without_monitor(self):
        with AuthTestClient(self.app) as client:
            body = client.get("/property-map/live").json()

        self.assertEqual(body["objects"], [])

    def test_sounds(self):
        now = time.time()
        SoundLocation.insert(
            id="s1",
            label="bark",
            start_time=now - 60,
            end_time=now - 55,
            levels={"front_door": -20, "back_yard": -35},
            loudest_camera="front_door",
            x=10,
            y=20,
            radius=30,
        ).execute()
        SoundLocation.insert(
            id="s2",
            label="speech",
            start_time=now - 30,
            end_time=now - 25,
            levels={"back_yard": -20},
            loudest_camera="back_yard",
        ).execute()
        self.allow_only(["front_door"])

        with AuthTestClient(self.app) as client:
            body = client.get(
                "/property-map/sounds",
                headers={"remote-user": "viewer", "remote-role": "viewer"},
            ).json()

        self.assertEqual([s["id"] for s in body["sounds"]], ["s1"])
        self.assertEqual(body["sounds"][0]["levels"], {"front_door": -20})
