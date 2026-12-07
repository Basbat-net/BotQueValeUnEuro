"""Where the beacon pictures come from: the simulator or a real webcam.

Both classes have the same methods, so the session uses either without knowing which (no inheritance).
"""

import numpy as np

from vision.common.configLoader import loadCameraCalibration
from vision.common.visionConfig import CameraCalibration, VisionConfig
from vision.geometry.beaconTable import loadProfile
from vision.input.latestFrameReader import LatestFrameReader, buildLatestFrameReader
from vision.simulation.beaconScenes import BeaconSimulator


class SimulatedBeaconSource:
    """The synthetic webcam of beaconScenes: one picture per scene name, always the same."""

    def __init__(self) -> None:
        self.layout: dict = loadProfile("layout")
        self.simulator: BeaconSimulator = BeaconSimulator(self.layout)
        self.calibration: CameraCalibration = self.simulator.calibration
        self.sceneNames: list[str] = list(self.simulator.scenes)
        self.isLive: bool = False

    def start(self) -> str:
        """Nothing to open. Empty text means it is ready."""
        return ""

    def takeImage(self, sceneName: str) -> tuple[bool, np.ndarray, int]:
        """The picture of that scene; the time is not used in simulation."""
        return True, self.simulator.render(sceneName), 0

    def problem(self) -> str:
        """The simulator never fails."""
        return ""

    def stop(self) -> None:
        """Nothing to close."""


class CameraBeaconSource:
    """A real camera, read as the robot mode reads it: frameSource and calibration of visionConfig.json."""

    def __init__(self, config: VisionConfig, layout: dict) -> None:
        self.config: VisionConfig = config
        self.layout: dict = layout
        # Filled by start(): until then the size of the camera request, with no lens data
        self.calibration: CameraCalibration = CameraCalibration(
            np.eye(3), np.zeros(5), config.frameSource.widthPx, config.frameSource.heightPx, 0.0)
        self.sceneNames: list[str] = []
        self.isLive: bool = True
        self.reader: LatestFrameReader = buildLatestFrameReader(config.frameSource)

    def start(self) -> str:
        """Loads the lens calibration and opens the camera. Empty text if both worked, else what to do."""
        isLoaded, calibration = loadCameraCalibration(self.config.calibrationFilePath)
        if not isLoaded:
            size: str = f"{self.config.frameSource.widthPx}x{self.config.frameSource.heightPx}"
            return (f"no lens calibration: run python3 -m vision.apps.cameraCalibrationApp at {size} first"
                    f" (it saves {self.config.calibrationFilePath})")
        self.calibration = calibration
        if not self.reader.start():
            return f"could not open the camera: {self.reader.lastError}"
        return ""

    def takeImage(self, sceneName: str) -> tuple[bool, np.ndarray, int]:
        """The newest picture not taken yet, without waiting. The scene name is not used."""
        isNew, frame = self.reader.takeLatest(0.0)
        return isNew, frame.image, frame.timestampMs

    def problem(self) -> str:
        """Why pictures stopped coming (camera unplugged, folder finished), or empty text."""
        if self.reader.hasEnded:
            return "the image source has ended"
        if self.reader.hasFailed or self.reader.lastError != "":
            return f"camera problem: {self.reader.lastError}"
        return ""

    def stop(self) -> None:
        """Stops the reading thread and frees the camera."""
        self.reader.stop()


def loadCameraLayout() -> dict:
    """The simulated table layout, with the keys measured for the real test (cameraLayout) on top."""
    return {**loadProfile("layout"), **loadProfile("cameraLayout")}
