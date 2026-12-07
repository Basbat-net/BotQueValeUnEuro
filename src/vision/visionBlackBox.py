"""The vision black box: one image in, one result out (the contract of common/visionTypes.py).

Inside: the ArUco detector, the colour + shape detector and the fusion, one after the other.
It never opens the camera and never sends anything: input/ and output/ do that.
buildVisionBlackBox, at the end of this file, is the only place that builds it from the config.

Status of the result:
- NO_FRAME: the image is empty or not a colour picture.
- CONFIG_ERROR: the ArUco config is wrong (unknown dictionary or ID).
- NOT_CALIBRATED: no camera calibration at this image size, or the camera mount is not measured.
  The detections are still in the details (for the apps), but the result carries no stones.
- OK: the stones are in the result, nearest first (it may be empty).
"""

import time

from vision.aruco.arucoStoneDetector import ArucoStoneDetector
from vision.color.colorShapeDetector import ColorShapeDetector
from vision.common.configLoader import loadCameraCalibration
from vision.common.detectionTypes import PipelineOptions, VisionDetails
from vision.common.visionConfig import CameraCalibration, VisionConfig
from vision.common.visionTypes import FrameInput, VisionResult, VisionStatus
from vision.fusion.stoneFusion import StoneFusion, toStoneDetection


# Processes one image at a time. Created once at startup, by buildVisionBlackBox.
# It only knows its parts, already built: it never reads the config files.
class VisionBlackBox:

    # Keeps the parts. isMountMeasured: whether the camera mount on the robot has been measured
    # (without it the positions would be wrong, so no stones are given).
    def __init__(self,
                 arucoDetector: ArucoStoneDetector,
                 colorDetector: ColorShapeDetector,
                 fusion: StoneFusion,
                 isMountMeasured: bool) -> None:
        self.arucoDetector: ArucoStoneDetector = arucoDetector
        self.colorDetector: ColorShapeDetector = colorDetector
        self.fusion: StoneFusion = fusion
        self.isMountMeasured: bool = isMountMeasured
        # Why the box cannot work (wrong detector config), for the apps to print. Empty if it can
        self.lastError: str = arucoDetector.lastError

    # The contract: runs both detectors and the fusion on one frame and returns its
    # VisionResult. It always returns one, never raises and never waits.
    def process(self, frame: FrameInput) -> VisionResult:
        return self.processWithDetails(frame, PipelineOptions()).result

    # The result plus what each detector found, for the apps that draw it.
    # options turns each detector on or off (the viewer shows them one at a time).
    def processWithDetails(self, frame: FrameInput, options: PipelineOptions) -> VisionDetails:
        # 1. Preconditions: an 8-bit colour picture, as cameras and OpenCV give them (other
        #    types would make OpenCV raise), and a detector config that works
        startTime: float = time.perf_counter()
        details: VisionDetails = VisionDetails()
        image = frame.image
        isColourPicture: bool = (image.ndim == 3
                                 and image.shape[2] == 3
                                 and image.size > 0
                                 and image.dtype == "uint8")
        if not isColourPicture:
            details.result = VisionResult(frame.timestampMs,
                                          elapsedMs(startTime),
                                          VisionStatus.NO_FRAME)
            return details
        if not self.arucoDetector.isReady:
            details.result = VisionResult(frame.timestampMs,
                                          elapsedMs(startTime),
                                          VisionStatus.CONFIG_ERROR)
            return details

        # 2. The two detectors
        if options.useAruco:
            details.aruco = self.arucoDetector.detect(image)
        if options.useColor:
            details.color = self.colorDetector.detect(image)

        # 3. Whether the calibration fits this image size, and a text for the apps. Both
        #    detectors got the same calibration in buildVisionBlackBox, so the one of the ArUco
        #    detector is used even when ArUco is off
        calibration: CameraCalibration | None = self.arucoDetector.calibration
        details.isCalibrationUsable = False
        if calibration is None:
            details.calibrationText = "NOT CALIBRATED: run cameraCalibrationApp (distances need it)"
        else:
            calibrationSize: str = f"{calibration.widthPx}x{calibration.heightPx}"
            if not self.arucoDetector.canEstimatePose(image):
                imageHeight, imageWidth = image.shape[:2]
                details.calibrationText = (f"calibration made at {calibrationSize},"
                                           f" image is {imageWidth}x{imageHeight}: not usable")
            else:
                details.isCalibrationUsable = True
                details.calibrationText = (f"calibrated at {calibrationSize} (reprojection error"
                                           f" {calibration.reprojectionErrorPx:.2f} px)")
        details.isMountMeasured = self.isMountMeasured

        # 4. The fusion needs the poses, so only with a usable calibration
        if details.isCalibrationUsable:
            fusionStart: float = time.perf_counter()
            details.stones = self.fusion.merge(details.aruco, details.color)
            details.fusionTimeMs = elapsedMs(fusionStart)

        # 5. The result of the contract: stones only when the calibration and the mount are both
        #    right
        isOk: bool = details.isCalibrationUsable and self.isMountMeasured
        status: VisionStatus = VisionStatus.OK if isOk else VisionStatus.NOT_CALIBRATED
        stones = [toStoneDetection(stone) for stone in details.stones] if isOk else []
        details.result = VisionResult(frame.timestampMs, elapsedMs(startTime), status, stones)
        return details


# The black box ready to use. Without a calibration given, it reads calibrationFilePath.
# A missing or broken calibration file is not an error here: the box then answers
# NOT_CALIBRATED.
def buildVisionBlackBox(config: VisionConfig,
                        calibration: CameraCalibration | None = None) -> VisionBlackBox:
    if calibration is None:
        isLoaded, loadedCalibration = loadCameraCalibration(config.calibrationFilePath)
        calibration = loadedCalibration if isLoaded else None
    return VisionBlackBox(ArucoStoneDetector(config.aruco, calibration),
                          ColorShapeDetector(config, calibration),
                          StoneFusion(config),
                          config.cameraMount.isMeasured)


# Milliseconds since startTime (taken with time.perf_counter).
def elapsedMs(startTime: float) -> float:
    return (time.perf_counter() - startTime) * 1000
