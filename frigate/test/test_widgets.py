"""Tests for the Home Assistant widget entities and the bridge that sends them."""

import json
import multiprocessing as mp
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

from frigate.config import FrigateConfig
from frigate.widgets.bridge import WidgetBridge
from frigate.widgets.collect import LatestAlert, alert_image
from frigate.widgets.entities import (
    WidgetInputs,
    alert_text,
    build_entities,
    build_states,
    discovery_messages,
    removal_messages,
    status_text,
)

CAMERAS = {"driveway": "Driveway", "front_door": "Front Door"}


def _full_inputs() -> WidgetInputs:
    return WidgetInputs(
        cameras=dict(CAMERAS),
        offline={"driveway": 1_700_000_000.0},
        tamper={"front_door": ["covered"]},
        mail={"enabled": True, "state": "delivered", "event_id": "abc"},
        bins={"enabled": True, "state": "due", "next_bins": ["recycling"]},
        occupancy={"driveway": {"parking": {"car": 2, "person": 1}}},
        open_alerts=[{"camera": "front_door", "kind": "taken_away", "label": "bike"}],
        latest_alert={"id": "r1", "camera": "driveway", "text": "Person at Driveway"},
        zone_names={("driveway", "parking"): "Parking"},
    )


RAW_CAMERAS = {
    "driveway": {
        "ffmpeg": {
            "inputs": [{"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}]
        },
        "detect": {"height": 1080, "width": 1920, "fps": 5},
    }
}


def _config(**widgets: object) -> FrigateConfig:
    return FrigateConfig(
        **{
            "mqtt": {"host": "mqtt", "topic_prefix": "frigate-test"},
            "widgets": {"enabled": True, **widgets},
            "cameras": RAW_CAMERAS,
        }
    )


class FakeLink:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str | bytes, bool]] = []

    def publish(self, topic: str, payload: str | bytes, retain: bool) -> None:
        self.messages.append((topic, payload, retain))

    def topics(self) -> list[str]:
        return [topic for topic, _, _ in self.messages]


class TestEntities(unittest.TestCase):
    def test_only_status_when_everything_is_off(self):
        entities = build_entities(WidgetInputs(cameras=dict(CAMERAS)))
        self.assertEqual([e.key for e in entities], ["status"])

    def test_entities_for_every_feature(self):
        keys = {(e.component, e.key) for e in build_entities(_full_inputs())}
        for expected in [
            ("sensor", "cameras_offline"),
            ("binary_sensor", "driveway_online"),
            ("binary_sensor", "front_door_online"),
            ("sensor", "front_door_tamper"),
            ("button", "front_door_tamper_reset"),
            ("binary_sensor", "mail"),
            ("button", "mail_collected"),
            ("sensor", "bin_night"),
            ("button", "bins_out"),
            ("sensor", "driveway_parking_occupancy"),
            ("sensor", "open_alerts"),
            ("sensor", "latest_alert"),
            ("camera", "latest_alert_image"),
        ]:
            self.assertIn(expected, keys)

    def test_discovery_topics_and_payloads(self):
        messages = dict(
            discovery_messages(
                build_entities(_full_inputs()),
                discovery_prefix="homeassistant",
                topic_prefix="frigate",
                node_id="frigate_frigate",
                entity_prefix="frigate",
                device_name="Frigate widgets",
                frigate_url="http://nas:5000",
            )
        )
        mail = json.loads(
            messages["homeassistant/binary_sensor/frigate_frigate/mail/config"]
        )
        self.assertEqual(mail["state_topic"], "frigate/widgets/mail")
        self.assertEqual(mail["default_entity_id"], "binary_sensor.frigate_mail")
        self.assertEqual(mail["value_template"], "{{ value_json.state }}")
        self.assertEqual(mail["availability_topic"], "frigate/widgets/available")
        self.assertEqual(mail["device"]["configuration_url"], "http://nas:5000")

        button = json.loads(
            messages[
                "homeassistant/button/frigate_frigate/front_door_tamper_reset/config"
            ]
        )
        self.assertEqual(button["command_topic"], "frigate/widgets/command")
        self.assertEqual(button["payload_press"], "tamper_reset:front_door")
        self.assertNotIn("state_topic", button)

        camera = json.loads(
            messages["homeassistant/camera/frigate_frigate/latest_alert_image/config"]
        )
        self.assertEqual(camera["topic"], "frigate/widgets/latest_alert_image")

    def test_removal_sends_empty_configs(self):
        entities = build_entities(WidgetInputs(cameras=dict(CAMERAS)))
        self.assertEqual(
            removal_messages(entities, discovery_prefix="ha", node_id="n"),
            [("ha/sensor/n/status/config", "")],
        )


class TestStates(unittest.TestCase):
    def test_status_all_clear(self):
        text, parts = status_text(WidgetInputs(cameras=dict(CAMERAS), offline={}))
        self.assertEqual(text, "All clear")
        self.assertEqual(parts, [])

    def test_status_lists_problems(self):
        text, _ = status_text(_full_inputs())
        self.assertEqual(
            text,
            "Driveway offline; Front Door covered; Mail's here; "
            "Bins out tonight; 1 item moved",
        )

    def test_state_payloads(self):
        states = {
            key: json.loads(value)
            for key, value in build_states(_full_inputs(), "http://nas:5000/").items()
        }
        self.assertEqual(states["cameras_offline"]["state"], 1)
        self.assertEqual(states["cameras_offline"]["cameras"], ["Driveway"])
        self.assertEqual(states["driveway_online"]["state"], "OFF")
        self.assertEqual(states["front_door_online"]["state"], "ON")
        self.assertEqual(states["front_door_tamper"]["state"], "covered")
        self.assertEqual(states["mail"]["state"], "ON")
        self.assertEqual(states["mail"]["url"], "http://nas:5000/explore?event_id=abc")
        self.assertEqual(states["bin_night"]["state"], "due")
        self.assertEqual(states["driveway_parking_occupancy"]["state"], 3)
        self.assertEqual(states["driveway_parking_occupancy"]["car"], 2)
        self.assertEqual(states["open_alerts"]["latest"], "bike taken at Front Door")
        self.assertEqual(states["latest_alert"]["state"], "Person at Driveway")
        self.assertEqual(states["latest_alert"]["url"], "http://nas:5000/review?id=r1")

    def test_no_links_without_frigate_url(self):
        states = json.loads(build_states(_full_inputs(), None)["latest_alert"])
        self.assertIsNone(states["url"])

    def test_alert_text(self):
        self.assertEqual(
            alert_text("Driveway", ["person", "car"], [], []),
            "Person and car at Driveway",
        )
        self.assertEqual(
            alert_text("Porch", ["person", "face"], ["Alex"], ["Front Steps"]),
            "Alex and person at Porch (Front Steps)",
        )
        self.assertEqual(alert_text("Yard", [], [], []), "Alert at Yard")


class TestAlertImage(unittest.TestCase):
    def test_scales_down_and_skips_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "big.jpg")
            cv2.imwrite(path, np.zeros((720, 1280, 3), dtype=np.uint8))
            data = alert_image([os.path.join(tmp, "missing.jpg"), path])

        self.assertIsNotNone(data)
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(image.shape[:2], (360, 640))

    def test_none_when_nothing_readable(self):
        self.assertIsNone(alert_image(["/nonexistent.jpg", ""]))


class TestBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.bridge = WidgetBridge(_config(frigate_url="http://nas:5000"), mp.Event())
        self.link = FakeLink()
        self.bridge.link = self.link

    def _update(self, inputs: WidgetInputs, latest: LatestAlert | None = None):
        with (
            patch("frigate.widgets.bridge.gather_inputs", return_value=inputs),
            patch("frigate.widgets.bridge.latest_alert", return_value=latest),
            patch("frigate.widgets.bridge.alert_image", return_value=b"jpg"),
        ):
            self.bridge.update(1000.0)

    def test_node_id_separates_instances(self):
        self.assertEqual(self.bridge.node_id, "frigate_frigate_test")
        self.assertEqual(self.bridge.base, "frigate-test/widgets")

    def test_first_update_announces_and_sends_states(self):
        self._update(_full_inputs())
        topics = self.link.topics()
        self.assertIn(
            "homeassistant/binary_sensor/frigate_frigate_test/mail/config", topics
        )
        self.assertIn("frigate-test/widgets/available", topics)
        self.assertIn("frigate-test/widgets/mail", topics)
        self.assertTrue(all(retain for _, _, retain in self.link.messages))

    def test_only_changes_are_sent(self):
        inputs = _full_inputs()
        self._update(inputs)
        self.link.messages.clear()
        self._update(inputs)
        self.assertEqual(self.link.messages, [])

        inputs.mail = {"enabled": True, "state": "empty"}
        self._update(inputs)
        # the mail sensor and the status line both change
        self.assertEqual(
            sorted(self.link.topics()),
            ["frigate-test/widgets/mail", "frigate-test/widgets/status"],
        )

    def test_dropped_entities_are_removed(self):
        inputs = _full_inputs()
        self._update(inputs)
        self.link.messages.clear()

        inputs.bins = None
        self._update(inputs)
        removed = [topic for topic, payload, _ in self.link.messages if payload == ""]
        self.assertIn(
            "homeassistant/sensor/frigate_frigate_test/bin_night/config", removed
        )
        self.assertIn(
            "homeassistant/button/frigate_frigate_test/bins_out/config", removed
        )

    def test_resync_sends_everything_again(self):
        inputs = _full_inputs()
        self._update(inputs)
        count = len(self.link.messages)
        self.link.messages.clear()

        self.bridge.resync()
        self._update(inputs)
        self.assertEqual(len(self.link.messages), count)

    def test_alert_image_sent_once_per_alert(self):
        latest = LatestAlert(info={"id": "r1", "text": "x"}, image_paths=[])
        inputs = _full_inputs()
        self.bridge._latest = latest
        self._update(inputs, latest)
        images = [t for t in self.link.topics() if t.endswith("latest_alert_image")]
        self.assertEqual(len(images), 1)

        self.link.messages.clear()
        self.bridge._last_alert_check = 0.0
        self._update(inputs, latest)
        self.assertNotIn("frigate-test/widgets/latest_alert_image", self.link.topics())

    def test_commands_reach_household_monitor(self):
        household = MagicMock()
        household.mark_mail_collected.return_value = True
        household.mark_bins_out.return_value = None
        household.reset_tamper.return_value = True

        with patch("frigate.widgets.bridge.get_household", return_value=household):
            self.assertTrue(self.bridge.handle_command("mail_collected"))
            self.assertFalse(self.bridge.handle_command("bins_out"))
            self.assertTrue(self.bridge.handle_command("tamper_reset:driveway"))
            self.assertFalse(self.bridge.handle_command("tamper_reset:nope"))
            self.assertFalse(self.bridge.handle_command("format_disk"))

        household.reset_tamper.assert_called_once_with("driveway")

    def test_commands_ignored_without_household(self):
        with patch("frigate.widgets.bridge.get_household", return_value=None):
            self.assertFalse(self.bridge.handle_command("mail_collected"))


class TestConfig(unittest.TestCase):
    def test_off_by_default(self):
        config = FrigateConfig(
            **{
                "mqtt": {"host": "mqtt"},
                "cameras": RAW_CAMERAS,
            }
        )
        self.assertFalse(config.widgets.enabled)
        self.assertEqual(config.widgets.discovery_prefix, "homeassistant")


if __name__ == "__main__":
    unittest.main(verbosity=2)
