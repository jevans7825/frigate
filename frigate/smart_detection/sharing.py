"""Run several detection models on one device, such as a single Coral.

Upstream lets each device serve one model, so a second model needs a second
device. A Coral can hold more than one model, so a device listed under
smart_detection.shared_devices gets one detection process that loads every
model listing it. All of those models share one detection queue, and the
process runs each request through the model of the camera that sent it.
"""

import logging
import queue
import time
from multiprocessing import Queue
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import numpy as np

from frigate.comms.object_detector_signaler import ObjectDetectorPublisher
from frigate.config import FrigateConfig
from frigate.const import PROCESS_PRIORITY_HIGH
from frigate.detectors.detector_config import BaseDetectorConfig, ModelConfig
from frigate.detectors.device import DeviceSpec, build_detector_config
from frigate.object_detection.base import (
    LocalObjectDetector,
    ObjectDetectProcess,
    map_input_frame,
)
from frigate.util.builtin import InferenceSpeed
from frigate.util.image import SharedMemoryFrameManager, UntrackedSharedMemory
from frigate.util.process import FrigateProcess

logger = logging.getLogger(__name__)

# detectors whose send/receive contract the shared runner does not implement
ASYNC_DETECTORS = ("memryx", "axelera")


def is_shared_device(config: FrigateConfig, device: DeviceSpec) -> bool:
    """Whether a device runs in a shared process instead of its own."""
    return device.raw in config.smart_detection.shared_devices


def shared_device_groups(config: FrigateConfig) -> dict[str, list[ModelConfig]]:
    """Map each shared device in use to the models that list it, in config order."""
    groups: dict[str, list[ModelConfig]] = {}

    for model in config.models:
        for device in config.devices_for_model(model):
            if not is_shared_device(config, device):
                continue

            models = groups.setdefault(device.raw, [])

            if all(existing.scene != model.scene for existing in models):
                models.append(model)

    return groups


def share_detection_queues(config: FrigateConfig, queues: dict[str, Queue]) -> None:
    """Point every model on a shared device at the same detection queue.

    Args:
        config: The Frigate config
        queues: Scene to detection queue, updated in place
    """
    for models in shared_device_groups(config).values():
        shared = queues[models[0].scene]

        for model in models[1:]:
            queues[model.scene] = shared


def start_shared_detectors(
    config: FrigateConfig,
    queues: dict[str, Queue],
    model_cameras: dict[str, list[str]],
    stop_event: MpEvent,
) -> dict[str, ObjectDetectProcess]:
    """Start one detection process per shared device.

    Args:
        config: The Frigate config
        queues: Scene to detection queue, already shared
        model_cameras: Scene to the cameras that run it
        stop_event: Set when Frigate stops

    Returns:
        Process name to the started detection process
    """
    started: dict[str, ObjectDetectProcess] = {}

    for raw, models in shared_device_groups(config).items():
        spec = next(
            device
            for device in config.devices_for_model(models[0])
            if device.raw == raw
        )

        if spec.detector in ASYNC_DETECTORS:
            logger.error(
                "The %s detector can not be shared between models, %s is not started",
                spec.detector,
                raw,
            )
            continue

        camera_scenes = {
            camera: model.scene
            for model in models
            for camera in model_cameras.get(model.scene, [])
        }
        detector_configs = {
            model.scene: build_detector_config(spec, model) for model in models
        }
        logger.info(
            "Running models %s together on %s",
            ", ".join(model.scene for model in models),
            raw,
        )
        started[raw] = SharedObjectDetectProcess(
            raw,
            queues[models[0].scene],
            camera_scenes,
            config,
            detector_configs,
            stop_event,
        )

    return started


def route_camera(
    camera: str,
    camera_scenes: dict[str, str],
    scenes: list[str],
    config: FrigateConfig | None,
) -> str:
    """Pick the scene, and so the model, for a detection request.

    Cameras added after startup are not in camera_scenes, so they fall back
    to their configured scene, then to the first model on the device.
    """
    scene = camera_scenes.get(camera)

    if scene is not None:
        return scene

    if config is not None:
        model = config.model_for_camera(camera)

        if model.scene in scenes:
            return model.scene

    return scenes[0]


class SharedModelRunner(FrigateProcess):
    """A detection process that holds several models on one device."""

    def __init__(
        self,
        name: str,
        detection_queue: Queue,
        camera_scenes: dict[str, str],
        avg_speed: Any,
        start_time: Any,
        config: FrigateConfig,
        detector_configs: dict[str, BaseDetectorConfig],
        stop_event: MpEvent,
    ) -> None:
        super().__init__(stop_event, PROCESS_PRIORITY_HIGH, name=name, daemon=True)
        self.detection_queue = detection_queue
        self.camera_scenes = camera_scenes
        self.avg_speed = InferenceSpeed(avg_speed)
        self.start_time = start_time
        self.config = config
        self.detector_configs = detector_configs
        self.outputs: dict[str, Any] = {}
        self.unrouted: set[str] = set()

    def create_output_shm(self, name: str) -> None:
        out_shm = UntrackedSharedMemory(name=f"out-{name}", create=False)
        out_np: np.ndarray = np.ndarray((20, 6), dtype=np.float32, buffer=out_shm.buf)
        self.outputs[name] = {"shm": out_shm, "np": out_np}

    def run(self) -> None:
        self.pre_run_setup(self.config.logger)

        frame_manager = SharedMemoryFrameManager()
        # one interpreter per model; an Edge TPU switches between them and
        # keeps both cached when the models are co-compiled
        detectors = {
            scene: LocalObjectDetector(detector_config=detector_config)
            for scene, detector_config in self.detector_configs.items()
        }
        scenes = list(detectors.keys())
        publisher = ObjectDetectorPublisher()

        for name in self.camera_scenes:
            self.create_output_shm(name)

        while not self.stop_event.is_set():
            try:
                connection_id = self.detection_queue.get(timeout=1)
            except queue.Empty:
                continue

            if connection_id not in self.camera_scenes and (
                connection_id not in self.unrouted
            ):
                self.unrouted.add(connection_id)
                logger.warning(
                    "Camera %s was added after startup; restart Frigate so it uses its own model on the shared device",
                    connection_id,
                )

            scene = route_camera(connection_id, self.camera_scenes, scenes, self.config)
            model = self.detector_configs[scene].model
            input_frame = map_input_frame(
                frame_manager,
                connection_id,
                model,  # type: ignore[arg-type]
            )

            if input_frame is None:
                logger.warning("Failed to get frame %s from SHM", connection_id)
                continue

            mono_start = time.monotonic()
            self.start_time.value = mono_start
            detections = detectors[scene].detect_raw(input_frame)
            duration = time.monotonic() - mono_start

            if connection_id not in self.outputs:
                self.create_output_shm(connection_id)

            self.outputs[connection_id]["np"][:] = detections[:]
            publisher.publish(connection_id)
            self.start_time.value = 0.0
            self.avg_speed.update(duration)

        publisher.stop()
        logger.info("Exited shared detection process...")


class SharedObjectDetectProcess(ObjectDetectProcess):
    """ObjectDetectProcess that starts a SharedModelRunner.

    It keeps the parent's interface, so the watchdog and stats treat it like
    any other detector.
    """

    def __init__(
        self,
        name: str,
        detection_queue: Queue,
        camera_scenes: dict[str, str],
        config: FrigateConfig,
        detector_configs: dict[str, BaseDetectorConfig],
        stop_event: MpEvent,
    ) -> None:
        self.camera_scenes = camera_scenes
        self.detector_configs = detector_configs
        super().__init__(
            name,
            detection_queue,
            list(camera_scenes.keys()),
            config,
            next(iter(detector_configs.values())),
            stop_event,
        )

    def start_or_restart(self) -> None:
        if (self.detect_process is not None) and self.detect_process.is_alive():
            logger.info("Waiting for shared detection process to exit gracefully...")
            self.detect_process.join(timeout=30)

            if self.detect_process.exitcode is None:
                if self.detection_start.value == 0.0:
                    logger.info("Shared detection process recovered before restart")
                    return

                logger.info("Shared detection process didn't exit. Force killing...")
                self.detect_process.kill()
                self.detect_process.join()

        self.detection_start.value = 0.0
        self.detect_process = SharedModelRunner(
            f"frigate.detector:{self.name}",
            self.detection_queue,
            self.camera_scenes,
            self.avg_inference_speed,
            self.detection_start,
            self.config,
            self.detector_configs,
            self.stop_event,
        )
        self.detect_process.start()
