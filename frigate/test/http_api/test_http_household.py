"""Tests for the event notes and household APIs."""

from unittest.mock import MagicMock, patch

from frigate.models import Event, EventNote
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp


class TestHttpEventNotes(BaseTestHttp):
    def setUp(self):
        super().setUp([Event, EventNote])
        self.app = self.create_app()

    def test_empty_notes_for_new_event(self):
        self.insert_mock_event("123.456-abc")

        with AuthTestClient(self.app) as client:
            response = client.get("/events/123.456-abc/notes")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["notes"], "")
        self.assertEqual(response.json()["tags"], [])

    def test_set_notes_and_tags(self):
        self.insert_mock_event("123.456-abc")

        with AuthTestClient(self.app) as client:
            response = client.put(
                "/events/123.456-abc/notes",
                json={
                    "notes": " Courier left a parcel ",
                    "tags": ["Parcel", "parcel", " Courier  van "],
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["notes"], "Courier left a parcel")
            self.assertEqual(response.json()["tags"], ["parcel", "courier van"])
            self.assertEqual(response.json()["updated_by"], "admin")

            # tags alone leave the notes as they are
            response = client.put(
                "/events/123.456-abc/notes", json={"tags": ["evidence"]}
            )
            self.assertEqual(response.json()["notes"], "Courier left a parcel")
            self.assertEqual(response.json()["tags"], ["evidence"])

            response = client.get("/events/123.456-abc/notes")
            self.assertEqual(response.json()["tags"], ["evidence"])

    def test_clearing_both_removes_the_record(self):
        self.insert_mock_event("123.456-abc")

        with AuthTestClient(self.app) as client:
            client.put("/events/123.456-abc/notes", json={"notes": "hi"})
            client.put("/events/123.456-abc/notes", json={"notes": "", "tags": []})

        self.assertEqual(EventNote.select().count(), 0)

    def test_missing_event(self):
        with AuthTestClient(self.app) as client:
            self.assertEqual(client.get("/events/nope/notes").status_code, 404)
            self.assertEqual(
                client.put("/events/nope/notes", json={"notes": "x"}).status_code, 404
            )

    def test_list_and_filter_by_tag(self):
        self.insert_mock_event("1.0-a", start_time=100)
        self.insert_mock_event("2.0-b", start_time=200)

        with AuthTestClient(self.app) as client:
            client.put("/events/1.0-a/notes", json={"tags": ["parcel"], "notes": "box"})
            client.put("/events/2.0-b/notes", json={"tags": ["parcel", "fox"]})

            listed = client.get("/events/notes").json()
            self.assertEqual(
                {entry["event_id"] for entry in listed}, {"1.0-a", "2.0-b"}
            )
            self.assertEqual(listed[0]["camera"], "front_door")
            self.assertEqual(listed[0]["label"], "Mock")

            fox = client.get("/events/notes", params={"tag": "Fox"}).json()
            self.assertEqual([entry["event_id"] for entry in fox], ["2.0-b"])

            search = client.get("/events/notes", params={"search": "box"}).json()
            self.assertEqual([entry["event_id"] for entry in search], ["1.0-a"])

            tags = client.get("/events/notes/tags").json()
            self.assertEqual(
                tags, [{"tag": "parcel", "count": 2}, {"tag": "fox", "count": 1}]
            )

    def test_event_detail_route_still_works(self):
        self.insert_mock_event("123.456-abc")

        with AuthTestClient(self.app) as client:
            response = client.get("/events/123.456-abc")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], "123.456-abc")


class TestHttpHousehold(BaseTestHttp):
    def setUp(self):
        super().setUp([Event])
        self.app = self.create_app()

    def test_status_without_monitor(self):
        with AuthTestClient(self.app) as client:
            response = client.get("/household/status")

        self.assertEqual(response.status_code, 503)

    def test_status_and_actions_with_monitor(self):
        monitor = MagicMock()
        monitor.status.return_value = {"mail": {"enabled": True}}
        monitor.mark_mail_collected.return_value = True
        monitor.reset_tamper.return_value = True

        with (
            patch("frigate.api.household.get_monitor", return_value=monitor),
            AuthTestClient(self.app) as client,
        ):
            self.assertEqual(
                client.get("/household/status").json(), {"mail": {"enabled": True}}
            )
            self.assertEqual(client.post("/household/mail/collected").status_code, 200)
            self.assertEqual(
                client.post("/household/tamper/front_door/reset").status_code, 200
            )
            self.assertEqual(
                client.post("/household/tamper/garage/reset").status_code, 404
            )

    def test_viewer_cannot_use_household_api(self):
        with AuthTestClient(self.app) as client:
            response = client.get(
                "/household/status",
                headers={"remote-user": "viewer", "remote-role": "viewer"},
            )

        self.assertEqual(response.status_code, 403)
