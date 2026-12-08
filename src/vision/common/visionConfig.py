"""Parameters of the vision module, loaded once at startup.

The values live in config/visionConfig.json, never in the code.
The defaults below are only used when a key is missing in the file.
Relative paths in the file are resolved from the vision/ folder.
The camera calibration lives in its own file, written by the calibration app.

Sections, in the order of the file:
1. Input: where the images come from and the calibration board.
2. Detection: the ArUco code, the stone, where the camera is mounted, colour and fusion.
3. Output: where the result is sent and how the video is streamed.
4. The apps, the whole configuration and the camera calibration.
"""

from dataclasses import dataclass, field
from enum import Enum

import numpy as np

# ---------------------------------------------------------------------------------------------
# 1. Input
# ---------------------------------------------------------------------------------------------


# Where the images come from. The value is the text written in the JSON file.
class FrameSourceMode(Enum):
    CAMERA = "camera"
    VIDEO = "video"
    IMAGES = "images"
    # Images sent by the robot over the network (MJPEG over HTTP, RTSP...):
    # a cut is a failure, not an end
    STREAM = "stream"

    # True for the sources that give images in real time (camera and network stream).
    @property
    def isLive(self) -> bool:
        return self in (FrameSourceMode.CAMERA, FrameSourceMode.STREAM)


# Where the images come from and at which size.
@dataclass
class FrameSourceConfig:
    mode: FrameSourceMode = FrameSourceMode.CAMERA
    cameraIndex: int = 0
    videoPath: str = ""
    imagesFolder: str = ""
    # Size asked to the camera. Only a request: the driver may give another one
    widthPx: int = 1280
    heightPx: int = 720
    # Camera mode: format asked to a USB camera, 4 letters. "MJPG" lets most webcams give
    # 30 images/s at 1280 x 720 (the default raw format gave 10 on the team PC).
    # Empty keeps the driver default
    fourcc: str = "MJPG"
    # Time between two pictures when reading a folder (there is no real clock)
    imagesPeriodMs: int = 100
    # Stream mode: address of the video sender, for example http://robot.local:8080/video
    streamUrl: str = ""
    # Stream mode: opening or reading takes at most this long, so a dead stream never blocks
    streamTimeoutMs: int = 3000
    # Stream mode: after a failed reconnection, wait this long before the next try
    reconnectDelayMs: int = 1000


# Chessboard used to calibrate the camera, and how the views are collected.
@dataclass
class CalibrationBoardConfig:
    # Inner corners, not squares: a 10x7 squares board has 9x6 inner corners
    innerCornersX: int = 9
    innerCornersY: int = 6
    squareSizeMm: float = 25.0
    requiredViews: int = 20
    # With fewer views the calibration is not computed
    minimumViews: int = 5
    # Camera or video only: time between two saved views, so the board can be moved.
    # In a folder every picture is a view
    captureIntervalMs: int = 1500
    # Sub-pixel refinement of the corners: half side of the search window (11 means 23x23 px)
    subPixHalfWindowPx: int = 11
    # It stops after this many iterations or when a corner moves less than subPixEpsilonPx
    subPixMaxIterations: int = 30
    subPixEpsilonPx: float = 0.001


# ---------------------------------------------------------------------------------------------
# 2. Detection
# ---------------------------------------------------------------------------------------------


# Axis of the printed code that runs along the 320 mm side of the stone.
class MarkerAxis(Enum):
    X = "x"
    Y = "y"


# ArUco marker printed on the stones and how it is searched.
@dataclass
class ArucoConfig:
    # Name of an OpenCV predefined dictionary (cv2.aruco.DICT_...)
    dictionaryName: str = "DICT_4X4_50"
    # Every stone carries the same ID [2027 D.4]: it says "this is a stone", not which one
    stoneMarkerId: int = 13
    # Side of the black square, not of the white label. Only used for the pose.
    # 80 mm is an estimate from the picture in the rules: measure the printed marker
    markerSideMm: float = 80.0
    # Refines the corners to sub-pixel precision: a bit slower, but the pose depends on it
    useSubPixRefinement: bool = True
    # In the picture of the rules (Figure 5) the x axis of the code runs along the long side,
    # on every face
    markerLongAxis: MarkerAxis = MarkerAxis.X


# Size of a stone: a cardboard box [2027 D.4].
@dataclass
class StoneConfig:
    lengthMm: float = 320.0
    # The two short sides are equal: the box is square seen from its end
    widthMm: float = 110.0
    # White square label around the code, centred on each long face
    # (estimated from Figure 5: measure it)
    labelSideMm: float = 104.0


# Where the camera is on the robot, in the robot frame (x forward, y left, z up, origin on the
# floor). Angles are applied in this order: roll about the lens axis, then pitch, then yaw.
# Positive pitch means the camera looks down; positive yaw means it turns to the left.
@dataclass
class CameraMountConfig:
    # False until someone measures the real mount: the black box then answers NOT_CALIBRATED,
    # so made-up positions never reach the robot. The apps still draw with these values
    isMeasured: bool = False
    xMm: float = 0.0
    yMm: float = 0.0
    zMm: float = 300.0
    pitchDeg: float = 30.0
    yawDeg: float = 0.0
    rollDeg: float = 0.0


# Colour + shape detector: which pixels are cardboard and which blobs look like a box.
@dataclass
class ColorConfig:
    # OpenCV HSV ranges: hue 0-179, saturation and value 0-255. Kraft cardboard is a dark
    # orange. Tune them on the real table: the dashboard measures them with a click on a stone
    hueMin: int = 5
    hueMax: int = 25
    saturationMin: int = 60
    saturationMax: int = 255
    valueMin: int = 60
    valueMax: int = 255

    # White of the label: little colour and brighter than the cardboard around it (this many
    # times its mean brightness), so it still works in a darker room. labelValueMin is a floor
    # for very dark images
    labelSaturationMax: int = 60
    labelBrightnessRatio: float = 1.15
    labelValueMin: int = 80

    # Odd sizes in px: blur before the colour test, and the kernel that cleans the mask
    blurKernelPx: int = 5
    cleanKernelPx: int = 7

    # Blobs smaller than this are noise
    minAreaPx: int = 600
    # The bottom edge of a stone on the floor looks more flat than steep in the picture: the
    # ends of the blob outline steeper than this (dy / dx) are vertical edges, not the floor
    # contact
    maxBottomEdgeSlope: float = 1.0
    # Straight parts of the bottom edge are found allowing this much wobble, in mm on the floor
    edgeSimplifyMm: float = 15.0
    # Area of the blob divided by the area of its convex hull: a box is close to 1
    minSolidity: float = 0.8
    # Part of a blob that must be white label to count as "has a label":
    # a far face shows a small one
    minLabelRatio: float = 0.02
    # A flat brown patch on the floor has no height: a real stone stands at least this tall
    minHeightMm: float = 60.0
    # A blob this many stones high or more is a pile (a quarry has 3 [2027 D.4])
    maxStackLevels: int = 3

    # How far a measured side may be from 320 or 110 mm and still count, as a fraction
    sideTolerance: float = 0.35
    # Candidates with a lower score (0 to 1) are rejected
    minScore: float = 0.45

    # Dashboard "pick on image": colour measured in a square of 2 x this + 1 px round the
    # click, and the range opened round it (hue +-, saturation and value - only: brighter is
    # still cardboard)
    pickHalfSidePx: int = 4
    pickHueMargin: int = 8
    pickSaturationMargin: int = 70
    pickValueMargin: int = 80


# How the detections are merged into stones and how much each one is trusted.
@dataclass
class FusionConfig:
    # Two ArUco faces closer than this (box centres, in 3D) belong to the same stone
    sameStoneDistanceMm: float = 60.0
    # A colour blob this close to an ArUco stone, on the floor, is the same stone
    colorMatchDistanceMm: float = 150.0
    # The two pose solutions of a marker are a real doubt when the error of the best one is
    # at least this fraction of the other one, and their face directions differ by this
    # angle. Then the physics decides (a resting stone is not tilted). Measured on synthetic
    # side faces: the wrong solution can have the smaller error with a ratio of 0.5
    ambiguityErrorRatio: float = 0.25
    ambiguityMinAngleDeg: float = 10.0
    # Confidence given to each kind of detection (0 to 1)
    arucoConfidence: float = 0.9
    ambiguousConfidence: float = 0.7
    extraFaceBonus: float = 0.05
    colorAgreementBonus: float = 0.05
    colorConfidenceMax: float = 0.5
    # Two colour blobs are pieces of one stone (its middle is covered) when their yaw differs
    # less than this and they are closer than this fraction of the stone length along it
    # (and half a width across)
    pieceYawToleranceDeg: float = 15.0
    pieceAlongFraction: float = 0.8


# ---------------------------------------------------------------------------------------------
# 3. Output
# ---------------------------------------------------------------------------------------------


# How the result leaves the program. The value is the text written in the JSON file.
class OutputTransport(Enum):
    # Nothing is sent: for tests and for the dashboard
    NONE = "none"
    # A UDP datagram per result, over Wi-Fi (the proposal of 2026-11-23)
    UDP = "udp"
    # A serial port: UART, USB, a Bluetooth serial port or an ESP-NOW bridge plugged by USB
    SERIAL = "serial"


# Where the black box result goes. Changing the radio only changes this section.
@dataclass
class OutputConfig:
    transport: OutputTransport = OutputTransport.NONE
    # Address of the robot (its Raspberry) on the Wi-Fi network
    udpHost: str = "127.0.0.1"
    udpPort: int = 5005
    # A port name (/dev/ttyUSB0, COM3) or a pyserial URL (loop:// for tests)
    serialPort: str = "/dev/ttyUSB0"
    serialBaudRate: int = 115200
    # A serial write waits at most this long (a USB port whose reader stopped could block
    # forever); a message that does not fit in time is dropped and counted
    serialWriteTimeoutMs: int = 50
    # Stones per message: more are cut (the nearest ones are kept). The format allows 255
    maxStones: int = 32
    # visionApp writes a summary to the log every this many ms
    statsIntervalMs: int = 2000


# Video sender of the robot: serves the camera images as MJPEG over HTTP.
@dataclass
class SenderConfig:
    port: int = 8080
    # 0 to 100: lower is a smaller frame but blurs the marker edges
    jpegQuality: int = 80
    # The sender never goes faster than this, even if the camera does
    maxFramesPerSecond: float = 30.0


# ---------------------------------------------------------------------------------------------
# 4. Apps, the whole configuration and the camera calibration
# ---------------------------------------------------------------------------------------------


# Options of the dashboard (section "viewer" of the JSON). Never used on the robot.
@dataclass
class ViewerConfig:
    # Where the apps save videos and pictures. Empty means recording is turned off.
    # Keep it outside the repo: videos are heavy and are not committed
    recordingsFolder: str = ""
    # Dashboard: a recorded video plays at this rate (0 = as fast as it can be processed)
    playbackFramesPerSecond: float = 30.0
    # Dashboard 3D twin, only for drawing (the robot gets the raw stones): how much of the old
    # position stays each image (0 = raw), how far a stone may jump and still be the same,
    # how long a lost one stays
    twinSmoothing: float = 0.5
    twinMatchDistanceMm: float = 150.0
    twinGhostSeconds: float = 1.0
    # Length of the camera cone drawn in the 3D twin
    twinViewConeDepthMm: float = 400.0


# Full configuration, loaded once at startup.
@dataclass
class VisionConfig:
    frameSource: FrameSourceConfig = field(default_factory=FrameSourceConfig)
    calibrationBoard: CalibrationBoardConfig = field(default_factory=CalibrationBoardConfig)
    aruco: ArucoConfig = field(default_factory=ArucoConfig)
    viewer: ViewerConfig = field(default_factory=ViewerConfig)
    stone: StoneConfig = field(default_factory=StoneConfig)
    cameraMount: CameraMountConfig = field(default_factory=CameraMountConfig)
    color: ColorConfig = field(default_factory=ColorConfig)
    fusion: FusionConfig = field(default_factory=FusionConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    sender: SenderConfig = field(default_factory=SenderConfig)
    calibrationFilePath: str = "config/cameraCalibration.json"
    # Debug windows are only used by the test apps, never on the robot
    showWindow: bool = True
    # The test apps stop after this many frames
    testMaxFrames: int = 300


# Intrinsic parameters of one camera, only valid at one resolution.
# Read from calibrationFilePath, not from visionConfig.json. No defaults: without a real
# calibration the distances cannot be measured.
@dataclass
class CameraCalibration:
    # 3x3 matrix: focal lengths fx, fy and optical center cx, cy, in px
    cameraMatrix: np.ndarray
    # Lens distortion, a flat array of 5 values: k1, k2, p1, p2, k3
    distCoeffs: np.ndarray
    # 0 means an empty calibration (nothing could be loaded)
    widthPx: int
    heightPx: int
    reprojectionErrorPx: float


# True if there is a calibration and it was made at this image size: a calibration is only
# valid at the resolution it was made at.
def calibrationFitsImage(calibration: CameraCalibration | None,
                         widthPx: int,
                         heightPx: int) -> bool:
    if calibration is None:
        return False
    return (calibration.widthPx, calibration.heightPx) == (widthPx, heightPx)
