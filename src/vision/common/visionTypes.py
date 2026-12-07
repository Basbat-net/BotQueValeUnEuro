"""Data contract of the vision black box.

Everything that enters or leaves the vision module is defined here.
VisionResult, StoneDetection and the two enums reach the rest of the robot as the binary
message of output/messageFormat.py (docs/vision/visionMessage.md). FrameInput never leaves the
Python program.
"""

from dataclasses import dataclass, field
from enum import Enum

import numpy as np


# Result state of one processing cycle.
class VisionStatus(Enum):
    # These numbers will be the codes sent to the robot: never renumber, only add at the end
    OK = 0
    NO_FRAME = 1
    NOT_CALIBRATED = 2
    CONFIG_ERROR = 3


# Which detector found the stone.
class DetectionSource(Enum):
    # Codes sent to the robot too: never renumber, only add at the end
    ARUCO = 0
    COLOR = 1
    BOTH = 2


# Input of the black box: one image and when it was captured.
@dataclass
class FrameInput:
    # BGR color image as given by OpenCV: height x width x 3, uint8
    image: np.ndarray
    # Capture time in ms. input/ uses the system clock for live sources and the position in
    # the file for recorded ones; the message also carries ageMs, because the clocks of the
    # computers differ
    timestampMs: int


# One stone, expressed in the robot frame (x forward, y left).
@dataclass
class StoneDetection:
    xMm: float
    yMm: float
    # Angle of the long side seen from above, from the robot x axis towards y (to the left),
    # in [-90, 90): the stone looks the same turned 180 degrees. A standing stone has its long
    # side vertical, so it gives the angle of a short side instead
    yawDeg: float
    # From 0 (pure guess) to 1 (certain)
    confidence: float
    source: DetectionSource


# Output of the black box for one frame.
# timestampMs is copied from the FrameInput, so the robot knows how old the data is.
# stones is always empty when status is not OK, and may be empty when it is.
@dataclass
class VisionResult:
    timestampMs: int
    processingTimeMs: float
    status: VisionStatus
    stones: list[StoneDetection] = field(default_factory=list)
