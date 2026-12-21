"""Tests for the Plates page API."""

import datetime

from frigate.models import Event, PlateZoom
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp


class TestHttpPlates(BaseTestHttp):
    def setUp(self):
        super().setUp([Event, PlateZoom])
        self.app = self.create_app()
        self.now = datetime.datetime.now().timestamp()

    def car(self, event_id: str, minutes_ago: float, plate: str | None, **data):
        if plate is not None:
            data["recognized_license_plate"] = plate
            data["recognized_license_plate_score"] = 0.9

        self.insert_mock_event(
            event_id, start_time=self.now - minutes_ago * 60, data=data
        )

    def test_lists_sightings_and_a_summary_per_plate(self):
        self.car("1.0-a", 120, "cl58 gx")
        self.car("2.0-b", 60, "XYZ123")
        self.car("3.0-c", 5, "CL58GX")
        self.car("4.0-d", 1, None)
        PlateZoom.insert(
            id="9.0-z",
            camera="front_door",
            event_id="3.0-c",
            label="car",
            time=datetime.datetime.now(),
            status="read",
            snapshot="/media/frigate/clips/plate_zoom/front_door/9.0-z.jpg",
        ).execute()

        with AuthTestClient(self.app) as client:
            body = client.get("/plate-zoom/plates").json()

        self.assertEqual(
            [s["id"] for s in body["sightings"]], ["3.0-c", "2.0-b", "1.0-a"]
        )
        self.assertEqual(body["sightings"][0]["closeup"], "9.0-z")
        self.assertIsNone(body["sightings"][1]["closeup"])
        # spaces and case don't split a plate in two
        self.assertEqual(
            [(p["plate"], p["count"]) for p in body["plates"]],
            [("CL58GX", 2), ("XYZ123", 1)],
        )
        self.assertEqual(body["plates"][0]["last_event"], "3.0-c")

    def test_search_and_age_limit(self):
        self.car("1.0-a", 60, "CL58GX")
        self.car("2.0-b", 30, "XYZ123")
        self.car("3.0-c", 60 * 24 * 40, "CL58GX")

        with AuthTestClient(self.app) as client:
            body = client.get("/plate-zoom/plates", params={"query": "cl 58"}).json()
            self.assertEqual([s["id"] for s in body["sightings"]], ["1.0-a"])

            body = client.get("/plate-zoom/plates", params={"days": 60}).json()
            self.assertEqual(body["plates"][-1]["count"], 2)
