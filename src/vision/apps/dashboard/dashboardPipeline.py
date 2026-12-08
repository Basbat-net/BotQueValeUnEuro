"""What the dashboard does with each image, without a window: take the newest one, process it and
smooth it.

No Qt here, so it can be tested without a screen. The window only shows what this class has.
It is the only file of the dashboard that knows the black box. With a calibrated camera it also
projects the stones back on the picture (wire boxes), so the dashboard shows what the robot would
receive.
"""

import time
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from vision.apps.dashboard.twinSmoother import TwinSmoother, TwinStone
from vision.common.detectionTypes import PipelineOptions, ProjectedStone, VisionDetails
from vision.common.visionConfig import VisionConfig
from vision.common.visionTypes import FrameInput
from vision.geometry.poseTransforms import BoxProjector
from vision.input.frameInput import LatestFrameReader, buildLatestFrameReader
from vision.visionBlackBox import VisionBlackBox, buildVisionBlackBox


# Which detectors run. The value is the text shown to the user. Never created: its members are used.
class ViewerMode(Enum):
    ARUCO = "ArUco"
    COLOR = "color"
    BOTH = "ArUco + color"


# Results of one image, ready to be drawn. Created by DashboardPipeline.update, once per image.
@dataclass
class ViewerFrame:
    # Everything the black box found in this image (detections, stones, calibration state)
    details: VisionDetails = field(default_factory=VisionDetails)
    # The stones projected back on the picture, when the camera is calibrated
    projectedStones: list[ProjectedStone] = field(default_factory=list)


# What the user chose with the buttons and keys. Created once, by DashboardPipeline.
@dataclass
class ViewerState:
    mode: ViewerMode = ViewerMode.BOTH
    isPaused: bool = False
    showRejected: bool = False
    # Debug views of the picture: what ArUco looks at, or what colour takes as cardboard
    showThreshold: bool = False
    showMask: bool = False


# Reader thread + black box + twin smoothing. Created once by the dashboard session (and the tests).
class DashboardPipeline:
    # Builds the reader, the black box and the projector from the config; nothing is opened yet.
    def __init__(self, config: VisionConfig) -> None:
        # 1. The black box and, with a calibration, the projector of the wire boxes
        self.blackBox: VisionBlackBox = buildVisionBlackBox(config)
        calibration = self.blackBox.arucoDetector.calibration
        self.projector: BoxProjector | None = None
        if calibration is not None:
            self.projector = BoxProjector(config, calibration)

        # 2. The reader and the twin
        playbackRate: float = config.viewer.playbackFramesPerSecond
        self.reader: LatestFrameReader = buildLatestFrameReader(config.frameSource, playbackRate)
        self.smoother: TwinSmoother = TwinSmoother(config.viewer.twinSmoothing,
                                                   config.viewer.twinMatchDistanceMm,
                                                   config.viewer.twinGhostSeconds)

        # 3. What is shown now
        self.state: ViewerState = ViewerState()
        self.image: np.ndarray = np.zeros((0, 0, 3), dtype=np.uint8)
        # Capture time of the current image, in s: the twin ages its ghosts with it (frozen while
        # paused)
        self.imageTimeSeconds: float = 0.0
        self.frame: ViewerFrame = ViewerFrame()
        self.tracks: list[TwinStone] = []
        self.isRefreshRequested: bool = False
        # While paused, only a step lets one new image in (the reader may already hold the next one)
        self.isStepPending: bool = False
        self.processedCount: int = 0
        # Rate of new images, smoothed; perf_counter time of the last one (0 before the first)
        self.framesPerSecond: float = 0.0
        self.lastFrameTime: float = 0.0

    # Starts reading. Returns why it cannot, or empty.
    def start(self) -> str:
        if not self.blackBox.arucoDetector.isReady:
            return f"wrong detector config: {self.blackBox.lastError}"
        if not self.reader.start():
            return f"could not open the frame source: {self.reader.lastError}"
        return ""

    # Processes a new image, or the same one again after a change of settings. True if there is
    # news.
    def update(self) -> bool:
        # 1. Take a new image, unless paused (then only after a step); or keep the same one on a
        #    refresh. takeLatest(0.0) never waits, so the window does not freeze
        canTakeNewFrame: bool = not self.state.isPaused or self.isStepPending
        isNewFrame, frame = self.reader.takeLatest(0.0) if canTakeNewFrame else (False, None)
        if isNewFrame and frame is not None:
            self.image = frame.image
            self.imageTimeSeconds = frame.timestampMs / 1000
            self.isStepPending = False
        elif not (self.isRefreshRequested and self.image.size > 0):
            return False
        self.isRefreshRequested = False

        # 2. Run the detectors of the current mode and project the stones back on the picture. The
        #    capture time is 0: the dashboard never reads the time of the result
        mode: ViewerMode = self.state.mode
        isArucoOn: bool = mode in (ViewerMode.ARUCO, ViewerMode.BOTH)
        isColorOn: bool = mode in (ViewerMode.COLOR, ViewerMode.BOTH)
        options: PipelineOptions = PipelineOptions(useAruco=isArucoOn, useColor=isColorOn)
        details: VisionDetails = self.blackBox.processWithDetails(FrameInput(self.image, 0),
                                                                  options)
        self.frame = ViewerFrame(details)
        if self.projector is not None and details.isCalibrationUsable:
            self.frame.projectedStones = [self.projector.projectStone(stone)
                                          for stone in details.stones]

        # 3. Update the twin. Also on a refresh: a change of mode or colour range changes the
        #    stones of the same image
        self.tracks = self.smoother.update(details.stones, self.imageTimeSeconds)

        # 4. Count the image and update the images per second. A paused image is processed again
        #    (so a change of settings is seen at once), but counted once. The rate is smoothed
        #    (10 % of the newest measure) so the number does not jump
        if isNewFrame:
            self.processedCount += 1
            smoothingWeight: float = 0.1
            now: float = time.perf_counter()
            elapsedSeconds: float = now - self.lastFrameTime
            if self.lastFrameTime > 0.0 and elapsedSeconds > 0.0:
                newRate: float = 1.0 / elapsedSeconds
                isFirstMeasure: bool = self.framesPerSecond == 0.0
                self.framesPerSecond = newRate if isFirstMeasure else (
                    (1 - smoothingWeight) * self.framesPerSecond + smoothingWeight * newRate
                )
            self.lastFrameTime = now
        return True

    # Sets which detectors run ("aruco", "color" or "both"), clears the twin and asks for a
    # refresh.
    def setMode(self, modeName: str) -> None:
        modes: dict[str, ViewerMode] = {"aruco": ViewerMode.ARUCO,
                                        "color": ViewerMode.COLOR,
                                        "both": ViewerMode.BOTH}
        self.state.mode = modes[modeName]
        # Other detectors, other stones: the twin starts again instead of showing ghosts of the old
        # mode
        self.smoother.clear()
        self.requestRefresh()

    # Pauses or resumes the reading too, so a recording does not run on while paused.
    def setPaused(self, isPaused: bool) -> None:
        self.state.isPaused = isPaused
        self.reader.setPaused(isPaused)

    # While paused: process exactly one more image.
    def requestStep(self) -> None:
        self.isStepPending = True
        self.reader.requestStep()

    # Process the current image again (a setting changed while paused).
    def requestRefresh(self) -> None:
        self.isRefreshRequested = True

    # Why no new images arrive, or empty while all is well.
    def describeSource(self) -> str:
        if self.reader.hasEnded:
            return "end of the video or folder"
        if self.reader.lastError != "":
            return f"source problem: {self.reader.lastError}"
        return ""

    # Stops the reader thread.
    def stop(self) -> None:
        self.reader.stop()
