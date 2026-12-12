"""Tests for the smart detection APIs."""

import time
from unittest.mock import MagicMock, patch

from frigate.models import Event, SmartAlert, ZoneOccupancy
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp


class TestHttpSmartDetection(BaseTestHttp):
    def setUp(self):
        super().setUp([Event, SmartAlert, ZoneOccupancy])
        self.minimal_config["cameras"]["front_door"]["zones"] = {
            "porch": {"coordinates": "0,0,1,0,1,1,0,1"}
        }
        self.app = self.create_app()

    def insert_person(self, event_id, start, end, sub_label=None, label="person"):
        Event.insert(
            id=event_id,
            label=label,
            sub_label=sub_label,
            camera="front_door",
            start_time=start,
            end_time=end,
            top_score=100,
            score=0,
            false_positive=False,
            zones=["porch"],
            thumbnail="",
            region=[],
            box=[],
            area=0,
            has_clip=True,
            has_snapshot=True,
            data={},
        ).execute()

    def test_visitors_are_grouped(self):
        now = time.time()
        self.insert_person("a", now - 600, now - 590, sub_label="Sam")
        self.insert_person("b", now - 560, now - 550)
        self.insert_person("c", now - 100, now - 90)
        self.insert_person("d", now - 50, now - 40, label="car")

        with AuthTestClient(self.app) as client:
            response = client.get("/smart/visitors")

        self.assertEqual(response.status_code, 200)
        visits = response.json()["visits"]
        self.assertEqual([visit["event_ids"] for visit in visits], [["c"], ["a", "b"]])
        self.assertEqual(visits[1]["names"], ["Sam"])
        self.assertTrue(visits[1]["known"])

    def test_pets_default_to_cats_and_dogs(self):
        now = time.time()
        self.insert_person("cat1", now - 30, now - 20, label="cat")

        with AuthTestClient(self.app) as client:
            response = client.get("/smart/pets")

        body = response.json()
        self.assertFalse(body["configured"])
        by_name = {pet["name"]: pet for pet in body["pets"]}
        self.assertEqual(by_name["Cat"]["last_seen"]["event_id"], "cat1")
        self.assertIsNone(by_name["Dog"]["last_seen"])

    def test_occupancy_history(self):
        now = time.time()
        bucket = now - (now % 300) - 300
        ZoneOccupancy.insert(
            camera="front_door",
            zone="porch",
            label="person",
            bucket=bucket,
            max_count=2,
            avg_count=1.2,
        ).execute()

        with AuthTestClient(self.app) as client:
            response = client.get(
                "/smart/occupancy/history?camera=front_door&zone=porch&hours=1"
            )
            missing = client.get(
                "/smart/occupancy/history?camera=nope&zone=porch&hours=1"
            )

        points = response.json()["points"]
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(max(point["max"] for point in points), 2)
        self.assertTrue(len(points) >= 12)

    def test_live_occupancy_lists_zones(self):
        monitor = MagicMock()
        monitor.live_occupancy.return_value = {"front_door": {"porch": {"person": 1}}}

        with patch("frigate.api.smart_detection.get_monitor", return_value=monitor):
            with AuthTestClient(self.app) as client:
                response = client.get("/smart/occupancy")

        self.assertEqual(
            response.json()["cameras"], {"front_door": {"porch": {"person": 1}}}
        )

    def test_alerts_list_and_acknowledge(self):
        SmartAlert.create(
            id="1-abc",
            camera="front_door",
            kind="left_behind",
            label="package",
            object_id="x",
            zones=["porch"],
            box=[1, 2, 3, 4],
            time=time.time(),
        )

        with AuthTestClient(self.app) as client:
            listed = client.get("/smart/alerts").json()
            self.assertEqual(listed[0]["kind"], "left_behind")
            self.assertFalse(listed[0]["acknowledged"])

            response = client.post("/smart/alerts/1-abc/acknowledge")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                client.post("/smart/alerts/nope/acknowledge").status_code, 404
            )
            self.assertTrue(client.get("/smart/alerts").json()[0]["acknowledged"])

    def test_follow_filters_labels(self):
        monitor = MagicMock()
        monitor.tracked_objects.return_value = [
            {
                "id": "1",
                "label": "person",
                "box": [1, 2, 3, 4],
                "stationary": False,
                "score": 0.8,
                "false_positive": False,
            },
            {
                "id": "2",
                "label": "car",
                "box": [1, 2, 3, 4],
                "stationary": True,
                "score": 0.8,
                "false_positive": False,
            },
        ]

        with patch("frigate.api.smart_detection.get_monitor", return_value=monitor):
            with AuthTestClient(self.app) as client:
                response = client.get("/smart/follow/front_door")
                missing = client.get("/smart/follow/nope")

        body = response.json()
        self.assertEqual(body["width"], 1920)
        self.assertEqual([obj["id"] for obj in body["objects"]], ["1"])
        self.assertEqual(missing.status_code, 404)

    def test_models(self):
        with AuthTestClient(self.app) as client:
            body = client.get("/smart/models").json()

        self.assertEqual(body["models"][0]["scene"], "default")
        self.assertEqual(body["models"][0]["cameras"], ["front_door"])
        self.assertFalse(body["models"][0]["devices"][0]["shared"])

    def test_follow_recorded(self):
        Event.insert(
            id="p1",
            label="person",
            camera="front_door",
            start_time=100,
            end_time=200,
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
            data={"box": [0.1, 0.1, 0.1, 0.2], "path_data": [[[0.5, 0.5], 150]]},
        ).execute()

        with AuthTestClient(self.app) as client:
            body = client.get(
                "/smart/follow/front_door/recorded?after=0&before=300"
            ).json()
            none = client.get(
                "/smart/follow/front_door/recorded?after=300&before=400"
            ).json()

        self.assertEqual(body["tracks"][0]["path"], [[0.5, 0.4, 150.0]])
        self.assertEqual(none["tracks"], [])
