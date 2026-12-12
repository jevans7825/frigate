"""Thread that keeps the Home Assistant widget entities current over MQTT.

It uses its own MQTT connection because discovery configs go under the Home
Assistant prefix, outside Frigate's topic prefix, and because button presses
arrive on a topic the main client deliberately ignores.
"""

import logging
import threading
import time
from multiprocessing.synchronize import Event as MpEvent
from typing import Any, Protocol

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from frigate.config import FrigateConfig
from frigate.household import get_monitor as get_household
from frigate.widgets.collect import (
    LatestAlert,
    alert_image,
    gather_inputs,
    latest_alert,
)
from frigate.widgets.entities import (
    COMMAND_BINS_OUT,
    COMMAND_MAIL_COLLECTED,
    COMMAND_TAMPER_RESET,
    Entity,
    build_entities,
    build_states,
    discovery_messages,
    removal_messages,
    slug,
)

logger = logging.getLogger(__name__)

# the latest alert is a database read, so check it less often than the states
ALERT_CHECK_S = 5


class WidgetLink(Protocol):
    """What the bridge needs from an MQTT connection."""

    def publish(self, topic: str, payload: str | bytes, retain: bool) -> None: ...


class WidgetBridge(threading.Thread):
    """Announce widget entities to Home Assistant and keep their states current."""

    def __init__(self, config: FrigateConfig, stop_event: MpEvent) -> None:
        super().__init__(name="widget_bridge", daemon=True)
        self.config = config
        self.widgets = config.widgets
        self.stop_event = stop_event
        self.topic_prefix = config.mqtt.topic_prefix
        self.base = f"{self.topic_prefix}/widgets"
        self.node_id = slug(f"{config.mqtt.client_id}_{self.topic_prefix}")

        self.link: WidgetLink | None = None
        self._lock = threading.Lock()
        self._announced: list[Entity] = []
        self._sent: dict[str, str] = {}
        self._latest: LatestAlert | None = None
        self._image_sent_for: str | None = None
        self._last_alert_check = 0.0
        self._resync = threading.Event()

    # ---- publishing ------------------------------------------------------

    def _publish(self, topic: str, payload: str | bytes, retain: bool = True) -> None:
        if self.link is None:
            return

        try:
            self.link.publish(topic, payload, retain)
        except Exception:
            logger.exception("Failed to publish widget topic %s", topic)

    def announce(self, entities: list[Entity]) -> None:
        """Send discovery configs, dropping entities that went away."""
        keys = {(e.component, e.key) for e in entities}
        gone = [e for e in self._announced if (e.component, e.key) not in keys]

        for topic, payload in removal_messages(
            gone, discovery_prefix=self.widgets.discovery_prefix, node_id=self.node_id
        ):
            self._publish(topic, payload)

        for topic, payload in discovery_messages(
            entities,
            discovery_prefix=self.widgets.discovery_prefix,
            topic_prefix=self.topic_prefix,
            node_id=self.node_id,
            entity_prefix=slug(self.topic_prefix),
            device_name=self.widgets.device_name,
            frigate_url=self.widgets.frigate_url,
        ):
            self._publish(topic, payload)

        self._publish(f"{self.base}/available", "online")
        self._announced = entities

    def update(self, now: float) -> None:
        """Publish whatever changed since the last update."""
        if self.widgets.latest_alert and (
            now - self._last_alert_check >= ALERT_CHECK_S or self._resync.is_set()
        ):
            self._last_alert_check = now
            self._latest = latest_alert(self.config)

        inputs = gather_inputs(self.config, now, self._latest)
        entities = build_entities(inputs)

        if self._resync.is_set():
            self._resync.clear()
            self._sent.clear()
            self._image_sent_for = None
            self.announce(entities)
        elif [(e.component, e.key) for e in entities] != [
            (e.component, e.key) for e in self._announced
        ]:
            self.announce(entities)

        for key, payload in build_states(inputs, self.widgets.frigate_url).items():
            if self._sent.get(key) != payload:
                self._publish(f"{self.base}/{key}", payload)
                self._sent[key] = payload

        if self._latest is not None and self._image_sent_for != self._latest.info["id"]:
            image = alert_image(self._latest.image_paths)

            if image is not None:
                self._publish(f"{self.base}/latest_alert_image", image)
                self._image_sent_for = self._latest.info["id"]

    def resync(self) -> None:
        """Send everything again, for example after Home Assistant restarts."""
        self._resync.set()

    # ---- commands --------------------------------------------------------

    def handle_command(self, payload: str) -> bool:
        """Run a button press from Home Assistant. True if it did something."""
        household = get_household()

        if household is None:
            logger.debug(
                "Widget command %s ignored, household helpers are off", payload
            )
            return False

        command, _, argument = payload.strip().partition(":")

        if command == COMMAND_MAIL_COLLECTED:
            done = household.mark_mail_collected()
        elif command == COMMAND_BINS_OUT:
            done = household.mark_bins_out() is not None
        elif command == COMMAND_TAMPER_RESET:
            done = argument in self.config.cameras and household.reset_tamper(argument)
        else:
            logger.warning("Unknown widget command %s", payload[:64])
            return False

        if done:
            logger.info("Widget command %s done", command)

        return bool(done)

    # ---- MQTT connection -------------------------------------------------

    def _create_client(self) -> mqtt.Client:
        mqtt_config = self.config.mqtt
        client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=f"{mqtt_config.client_id}-widgets",
        )
        client.will_set(f"{self.base}/available", "offline", qos=1, retain=True)

        if mqtt_config.tls_ca_certs is not None:
            if (
                mqtt_config.tls_client_cert is not None
                and mqtt_config.tls_client_key is not None
            ):
                client.tls_set(
                    mqtt_config.tls_ca_certs,
                    mqtt_config.tls_client_cert,
                    mqtt_config.tls_client_key,
                )
            else:
                client.tls_set(mqtt_config.tls_ca_certs)

        if mqtt_config.tls_insecure is not None:
            client.tls_insecure_set(mqtt_config.tls_insecure)

        if mqtt_config.user is not None:
            client.username_pw_set(mqtt_config.user, password=mqtt_config.password)

        client.on_connect = self._on_connect
        client.on_message = self._on_message
        return client

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        if reason_code.is_failure:
            logger.warning("Widget MQTT connection failed: %s", reason_code)
            return

        client.subscribe(f"{self.base}/command", qos=1)
        # Home Assistant announces itself here when it starts
        client.subscribe(f"{self.widgets.discovery_prefix}/status", qos=1)
        self.resync()

    def _on_message(
        self, client: mqtt.Client, userdata: Any, message: mqtt.MQTTMessage
    ) -> None:
        payload = message.payload.decode("utf-8", errors="replace")

        if message.topic == f"{self.widgets.discovery_prefix}/status":
            if payload == "online":
                self.resync()
            return

        # paho runs this on its network thread; the monitors have their own locks
        try:
            self.handle_command(payload)
        except Exception:
            logger.exception("Widget command failed")

    def run(self) -> None:
        client = self._create_client()

        class _PahoLink:
            def publish(self, topic: str, payload: str | bytes, retain: bool) -> None:
                client.publish(topic, payload, qos=1, retain=retain)

        self.link = _PahoLink()

        try:
            client.connect_async(self.config.mqtt.host, self.config.mqtt.port, 60)
        except Exception:
            logger.exception("Widget MQTT connection could not start")
            return

        client.loop_start()

        while not self.stop_event.wait(self.widgets.update_interval):
            if not client.is_connected():
                continue

            try:
                self.update(time.time())
            except Exception:
                logger.exception("Widget update failed")

        if client.is_connected():
            info = client.publish(f"{self.base}/available", "offline", 1, True)
            info.wait_for_publish(2)

        client.disconnect()
        client.loop_stop()
        logger.info("Exiting widget bridge")
