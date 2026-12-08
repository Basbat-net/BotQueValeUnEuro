"""The synthetic set-up shared by the tests and the demo, the script of the demo and its files.

- SceneSetup: camera on a robot, stone textures, and the config and calibration that match.
  The camera is built with sceneRenderer (its own maths); the config only repeats the same
  numbers, so the black box measures with poseTransforms what sceneRenderer drew.
- The demo script, what is on the table at each moment:
  a stone moves along a curve and turns (ArUco and colour see it: BOTH);
  from 6 s to 9 s something covers its code (only the colour sees it: COLOR);
  a second stone stays still, and a quarry of 2 stones stands at the back;
  a brown stripe painted on the floor must never become a stone (it is flat).
- DemoWriter: the video, its calibration, a config ready to use and the truth. The config points to
  the video and the calibration with absolute paths, so the apps open the demo from any folder:
  python3 -m vision.apps.dashboard.dashboardApp <folder>/demoConfig.json
"""

import math
import os
from dataclasses import dataclass

import cv2
import numpy as np

from vision.common.configLoader import saveCameraCalibration, saveVisionConfig
from vision.common.visionConfig import (
    CameraCalibration,
    CameraMountConfig,
    FrameSourceMode,
    VisionConfig,
)
from vision.simulation.boxTexture import SceneBox, StoneTextures, buildLyingBox, buildStoneTextures
from vision.simulation.sceneRenderer import (
    SceneCamera,
    SceneOptions,
    buildCameraMatrix,
    buildMountedCamera,
)

# 1. Set-up


# Numbers of the synthetic camera: like the robot camera of the proposal, 300 mm high and 30
# degrees down.
# Created by the tests and by syntheticVideoApp, once per set-up.
@dataclass
class SceneSetupConfig:
    widthPx: int = 640
    heightPx: int = 480
    horizontalFovDeg: float = 70.0
    mountHeightMm: float = 300.0
    pitchDeg: float = 30.0
    yawDeg: float = 0.0
    # The printed code and its white label (the real ones are still to be measured)
    markerSideMm: float = 80.0
    labelSideMm: float = 104.0
    texturePxPerMm: float = 3.0
    # Lens distortion k1, k2, p1, p2, k3 of the synthetic camera (all zero: a perfect lens)
    distortion: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)


# Everything needed to draw a scene and to measure it with the black box.
# Created by buildSceneSetup, once per test or demo.
@dataclass
class SceneSetup:
    camera: SceneCamera
    textures: StoneTextures
    config: VisionConfig
    calibration: CameraCalibration


# 2. Demo


# Times of the demo, in seconds. Class attributes, not globals (team rule). Never created.
class DemoTimeline:
    durationSeconds: float = 15.0
    framesPerSecond: float = 30.0
    coverStartSeconds: float = 6.0
    coverEndSeconds: float = 9.0


# Owns the files of one demo folder. Created once by syntheticVideoApp.
class DemoWriter:
    # Nothing is opened here: open() creates the folder and the video.
    def __init__(self, folder: str, setup: SceneSetup, framesPerSecond: float) -> None:
        self.folder: str = os.path.abspath(os.path.expanduser(folder))
        self.setup: SceneSetup = setup
        self.framesPerSecond: float = framesPerSecond
        self.videoWriter: cv2.VideoWriter = cv2.VideoWriter()
        self.truthRows: list[list[object]] = []
        self.lastError: str = ""

    # Creates the folder and the video file. False if it cannot (see lastError).
    def open(self) -> bool:
        # 1. The folder (recovery only: a folder without permission is reported, not propagated)
        try:
            os.makedirs(self.folder, exist_ok=True)
        except OSError as error:
            self.lastError = f"cannot create {self.folder}: {error.strerror}"
            return False

        # 2. The video, in MJPG so any OpenCV build can read it back
        videoSize: tuple[int, int] = (self.setup.camera.widthPx, self.setup.camera.heightPx)
        isOpen: bool = self.videoWriter.open(self.path("demo.avi"),
                                             cv2.VideoWriter.fourcc(*"MJPG"),
                                             self.framesPerSecond,
                                             videoSize)
        self.lastError = "" if isOpen else f"cannot create {self.path('demo.avi')}"
        return isOpen

    # Absolute path of a file of the demo folder.
    def path(self, fileName: str) -> str:
        return os.path.join(self.folder, fileName)

    # Adds one picture to the video and its stones to the truth table (values to 0.1). Each row of
    # truth is [xMm, yMm, zMm, yawDeg, isCovered], as describeTruth gives it.
    def addFrame(self,
                 image: cv2.typing.MatLike,
                 frameIndex: int,
                 truth: list[list[float]]) -> None:
        self.videoWriter.write(image)
        timeMs: int = round(frameIndex * 1000 / self.framesPerSecond)
        for stoneIndex, row in enumerate(truth):
            roundedRow: list[float] = [round(value, 1) for value in row]
            self.truthRows.append([frameIndex, timeMs, stoneIndex, *roundedRow])

    # Closes the video and writes the calibration, the config and the truth.
    # False if a file failed (see lastError).
    def close(self) -> bool:
        # 1. The video and the calibration
        self.videoWriter.release()
        if not saveCameraCalibration(self.path("calibration.json"), self.setup.calibration):
            return False

        # 2. A config that opens this video with this calibration, on a screen
        config = self.setup.config
        config.frameSource.mode = FrameSourceMode.VIDEO
        config.frameSource.videoPath = self.path("demo.avi")
        config.calibrationFilePath = self.path("calibration.json")
        config.viewer.recordingsFolder = self.path("recordings")
        config.showWindow = True
        if not saveVisionConfig(self.path("demoConfig.json"), config):
            self.lastError = "cannot write demoConfig.json"
            return False

        # 3. The truth (recovery only: a full disk or a read-only folder is reported, not
        #    propagated)
        try:
            with open(self.path("truth.csv"), "w", encoding="utf-8") as truthFile:
                truthFile.write("frame,timeMs,stone,xMm,yMm,zMm,yawDeg,isCovered\n")
                truthFile.writelines(",".join(str(value) for value in row) + "\n"
                                     for row in self.truthRows)
        except OSError as error:
            self.lastError = f"cannot write the demo files: {error.strerror}"
            return False
        return True


# 3. Free functions


# The synthetic camera and a VisionConfig whose mount and calibration describe that same camera.
def buildSceneSetup(setupConfig: SceneSetupConfig,
                    randomGenerator: np.random.Generator) -> SceneSetup:
    # 1. The camera, drawn with the simulation maths
    imageSize: tuple[int, int] = (setupConfig.widthPx, setupConfig.heightPx)
    cameraMatrix: np.ndarray = buildCameraMatrix(setupConfig.widthPx,
                                                 setupConfig.heightPx,
                                                 setupConfig.horizontalFovDeg)
    camera: SceneCamera = buildMountedCamera((0.0, 0.0, setupConfig.mountHeightMm),
                                             setupConfig.pitchDeg,
                                             setupConfig.yawDeg,
                                             cameraMatrix,
                                             imageSize)
    camera.distCoeffs = np.array(setupConfig.distortion, dtype=np.float64)
    # 13 is the ArUco ID printed on every stone
    textures: StoneTextures = buildStoneTextures(setupConfig.markerSideMm,
                                                 setupConfig.labelSideMm,
                                                 13,
                                                 setupConfig.texturePxPerMm,
                                                 randomGenerator)

    # 2. The same numbers written as the config and calibration the black box reads
    config: VisionConfig = VisionConfig()
    config.showWindow = False
    config.aruco.markerSideMm = setupConfig.markerSideMm
    config.cameraMount = CameraMountConfig(isMeasured=True,
                                           xMm=0.0,
                                           yMm=0.0,
                                           zMm=setupConfig.mountHeightMm,
                                           pitchDeg=setupConfig.pitchDeg,
                                           yawDeg=setupConfig.yawDeg,
                                           rollDeg=0.0)
    calibration: CameraCalibration = CameraCalibration(cameraMatrix.copy(),
                                                       camera.distCoeffs.copy(),
                                                       setupConfig.widthPx,
                                                       setupConfig.heightPx,
                                                       0.0)
    return SceneSetup(camera, textures, config, calibration)


# The stones on the table at that moment. The moving one is always the first of the list.
def buildDemoBoxes(timeSeconds: float) -> list[SceneBox]:
    # 1. The moving stone: a curve from the left to near right, turning 150 degrees on the way.
    #    At 640 x 480 the code is lost beyond about 1 m when seen at an angle (measured with these
    #    scenes), so the path stays closer. progress goes from 0 to 1 along the demo
    progress: float = timeSeconds / DemoTimeline.durationSeconds
    movingX: float = 900.0 - 400.0 * progress
    movingY: float = 250.0 - 400.0 * progress + 100.0 * math.sin(2.0 * math.pi * progress)
    movingYawDeg: float = 10.0 + 150.0 * progress
    isCovered: bool = DemoTimeline.coverStartSeconds <= timeSeconds < DemoTimeline.coverEndSeconds

    # 2. The still stone and the quarry of 2 at the back
    return [buildLyingBox(movingX, movingY, movingYawDeg, isMarkerCovered=isCovered),
            buildLyingBox(750.0, 420.0, 80.0),
            buildLyingBox(1050.0, -380.0, 0.0, level=0),
            buildLyingBox(1050.0, -380.0, 0.0, level=1)]


# A slightly imperfect camera (JPEG and noise) and the brown stripe on the floor.
def buildDemoOptions() -> SceneOptions:
    return SceneOptions(brownPatchesMm=[(600.0, -750.0, 1400.0, -690.0)],
                        jpegQuality=85,
                        noiseSigma=2.0)


# One row per stone: x, y, z (mm), yaw (degrees, -90 to 90) and 1 if its code is covered.
# A stone looks the same turned 180 degrees, so the yaw is folded into -90 to 90.
def describeTruth(boxes: list[SceneBox]) -> list[list[float]]:
    rows: list[list[float]] = []
    for box in boxes:
        # 1. Yaw of the long side
        longSide: np.ndarray = box.rotation[:, 0]
        yawDeg: float = math.degrees(math.atan2(float(longSide[1]), float(longSide[0])))
        yawDeg = (yawDeg + 90.0) % 180.0 - 90.0

        # 2. The row of the stone
        rows.append([float(box.centerMm[0]),
                     float(box.centerMm[1]),
                     float(box.centerMm[2]),
                     yawDeg,
                     1.0 if box.isMarkerCovered else 0.0])
    return rows
