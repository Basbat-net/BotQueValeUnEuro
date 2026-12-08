"""Where the beacon pictures come from: the simulator or a real webcam.

Both classes have the same methods, so the session uses either without knowing which (no
inheritance).
"""

import numpy as np

from vision.common.configLoader import loadCameraCalibration
from vision.common.visionConfig import CameraCalibration, VisionConfig
from vision.geometry.beaconTable import loadProfile
from vision.input.frameInput import LatestFrameReader, buildLatestFrameReader
from vision.simulation.beaconScenes import BeaconSimulator


# The synthetic webcam of beaconScenes: one picture per scene name, always the same. Created by
# DashboardModes when the beacon map opens in simulation.
class SimulatedBeaconSource:
    # The simulated table and its scenes.
    def __init__(self) -> None:
        self.layout: dict = loadProfile("layout")
        self.simulator: BeaconSimulator = BeaconSimulator(self.layout)
        self.calibration: CameraCalibration = self.simulator.calibration
        self.sceneNames: list[str] = list(self.simulator.scenes)
        self.isLive: bool = False

    # Nothing to open. Empty text means it is ready.
    def start(self) -> str:
        return ""

    # The picture of that scene, as (isNew, image, timestampMs): always new, and the time is 0
    # (not used in simulation).
    def takeImage(self, sceneName: str) -> tuple[bool, np.ndarray, int]:
        return True, self.simulator.render(sceneName), 0

    # The simulator never fails.
    def problem(self) -> str:
        return ""

    # Nothing to close.
    def stop(self) -> None:
        pass


# A real camera, read as the robot mode reads it: frameSource and calibration of visionConfig.json.
# Created by DashboardModes when the beacon map opens with --beacons camera.
class CameraBeaconSource:
    # The reader is built, not started. Until start() the calibration is only the size of the camera
    # request, with no lens data.
    def __init__(self, config: VisionConfig, layout: dict) -> None:
        self.config: VisionConfig = config
        self.layout: dict = layout
        self.calibration: CameraCalibration = CameraCalibration(np.eye(3),
                                                                np.zeros(5),
                                                                config.frameSource.widthPx,
                                                                config.frameSource.heightPx,
                                                                0.0)
        self.sceneNames: list[str] = []
        self.isLive: bool = True
        self.reader: LatestFrameReader = buildLatestFrameReader(config.frameSource)

    # Loads the lens calibration and opens the camera. Empty text if both worked, else what to do.
    def start(self) -> str:
        isLoaded, calibration = loadCameraCalibration(self.config.calibrationFilePath)
        if not isLoaded:
            size: str = f"{self.config.frameSource.widthPx}x{self.config.frameSource.heightPx}"
            return (f"no lens calibration: run python3 -m vision.apps.cameraCalibrationApp "
                    f"at {size} first (it saves {self.config.calibrationFilePath})")
        self.calibration = calibration
        if not self.reader.start():
            return f"could not open the camera: {self.reader.lastError}"
        return ""

    # The newest picture not taken yet, without waiting, as (isNew, image, timestampMs). isNew is
    # False when no new picture has arrived. The scene name is not used.
    def takeImage(self, sceneName: str) -> tuple[bool, np.ndarray, int]:
        isNew, frame = self.reader.takeLatest(0.0)
        return isNew, frame.image, frame.timestampMs

    # Why pictures stopped coming (camera unplugged, folder finished), or empty text.
    def problem(self) -> str:
        if self.reader.hasEnded:
            return "the image source has ended"
        if self.reader.lastError != "":
            return f"camera problem: {self.reader.lastError}"
        return ""

    # Stops the reading thread and frees the camera.
    def stop(self) -> None:
        self.reader.stop()


# The simulated table layout, with the keys measured for the real test (cameraLayout) on top.
def loadCameraLayout() -> dict:
    return {**loadProfile("layout"), **loadProfile("cameraLayout")}
