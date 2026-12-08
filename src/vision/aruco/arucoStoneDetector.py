"""Finds the ArUco markers of the stones in one image and, with a calibrated camera, their pose.

Without a calibration (or with one made at another image size) everything stays in pixels.
With it, solvePnP gives the position and rotation of each code in the camera frame, in mm.
It only returns data: drawing belongs to the apps, because the robot has no screen.
"""

import time

import cv2
import numpy as np

from vision.common.detectionTypes import ArucoDetection, ArucoMarker
from vision.common.visionConfig import ArucoConfig, CameraCalibration, calibrationFitsImage


# Detects ArUco markers and separates the ones of the stones from the rest.
# Created once at startup, by buildVisionBlackBox (visionBlackBox.py), and by BeaconMap
# for the floor markers.
class ArucoStoneDetector:

    # Prepares the OpenCV detector. A wrong dictionary name or stone ID does not raise:
    # isReady stays False and lastError says why.
    def __init__(self, config: ArucoConfig, calibration: CameraCalibration | None = None) -> None:
        # 1. Config and calibration. None or an empty calibration (widthPx 0): pixels only
        self.config: ArucoConfig = config
        self.calibration: CameraCalibration | None = calibration
        # Why the detector cannot work (wrong config), for the apps to print. Empty if it can
        self.lastError: str = ""

        # 2. Corners of the code in its own frame (x right, y up, z out of the face), in the order
        #    detectMarkers gives them and SOLVEPNP_IPPE_SQUARE requires:
        #    top-left, top-right, bottom-right, bottom-left
        halfSide: float = config.markerSideMm / 2
        self.markerCornersMm: np.ndarray = np.array([[-halfSide, halfSide, 0.0],
                                                     [halfSide, halfSide, 0.0],
                                                     [halfSide, -halfSide, 0.0],
                                                     [-halfSide, -halfSide, 0.0]])

        # 3. The dictionary named in the config. If the name or the stone ID are wrong, any
        #    valid dictionary is used so the detector exists, but isReady is False.
        #    bytesList holds one row per marker of the dictionary: DICT_4X4_50 has IDs 0 to 49.
        #    cv2.aruco also has other int constants that are not dictionaries: hence "DICT_"
        dictionary: cv2.aruco.Dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        dictionaryCode: object = getattr(cv2.aruco, config.dictionaryName, None)
        isLoaded: bool = False
        if not config.dictionaryName.startswith("DICT_") or not isinstance(dictionaryCode, int):
            self.lastError = f"unknown ArUco dictionary '{config.dictionaryName}'"
        else:
            namedDictionary: cv2.aruco.Dictionary = (
                cv2.aruco.getPredefinedDictionary(dictionaryCode))
            markerCount: int = namedDictionary.bytesList.shape[0]
            if not 0 <= config.stoneMarkerId < markerCount:
                self.lastError = f"ID {config.stoneMarkerId} is not in {config.dictionaryName}"
            else:
                dictionary = namedDictionary
                isLoaded = True

        # 4. The OpenCV detector. Sub-pixel corners are a bit slower, but the pose depends on them
        parameters: cv2.aruco.DetectorParameters = cv2.aruco.DetectorParameters()
        if config.useSubPixRefinement:
            parameters.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        self.detector: cv2.aruco.ArucoDetector = cv2.aruco.ArucoDetector(dictionary, parameters)
        self.isReady: bool = isLoaded

    # Every marker found in one image, the ones of the stones apart from the others.
    # Empty lists if there is none or the detector is not ready.
    def detect(self, image: np.ndarray) -> ArucoDetection:
        # 1. Search. It works on brightness only; a picture that is already gray is used as it is.
        #    markerIds is None when nothing was found, and an N x 1 array otherwise
        startTime: float = time.perf_counter()
        result: ArucoDetection = ArucoDetection()
        if not self.isReady or image.size == 0:
            return result
        grayImage: np.ndarray = (cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3
                                 else image)
        cornersList, markerIds, rejectedList = self.detector.detectMarkers(grayImage)
        foundIds: list[int] = ([] if markerIds is None
                               else [int(markerId) for markerId in markerIds.flatten()])
        canEstimatePose: bool = self.canEstimatePose(image)

        for markerId, corners in zip(foundIds, cornersList):
            # 2. The marker in px: centre and mean side. OpenCV gives each marker as 1 x 4 x 2.
            #    Each corner minus the one before it (np.roll moves the list one place) gives
            #    the 4 sides
            cornersPx: np.ndarray = corners.reshape(4, 2)
            center: np.ndarray = cornersPx.mean(axis=0)
            sideLengths: np.ndarray = np.linalg.norm(cornersPx - np.roll(cornersPx, 1, axis=0),
                                                     axis=1)
            marker: ArucoMarker = ArucoMarker(markerId,
                                              cornersPx,
                                              (float(center[0]), float(center[1])),
                                              float(sideLengths.mean()))

            # 3. Its pose, with a calibration of this image size. IPPE_SQUARE is the method made
            #    for a square of known side: it gives both solutions, sorted by reprojection
            #    error. The second one is kept for the fusion, which decides with the physics
            # canEstimatePose already needs a calibration; the second check is for the type checker
            if canEstimatePose and self.calibration is not None:
                solutionCount, rotationVectors, translationVectors, errors = cv2.solvePnPGeneric(
                    self.markerCornersMm,
                    marker.cornersPx.astype(np.float64),
                    self.calibration.cameraMatrix,
                    self.calibration.distCoeffs,
                    flags=cv2.SOLVEPNP_IPPE_SQUARE)
                if solutionCount > 0:
                    errorList: list[float] = [float(error)
                                              for error in np.asarray(errors).flatten()]
                    marker.hasPose = True
                    marker.rotationVector = toTriple(rotationVectors[0])
                    marker.translationMm = toTriple(translationVectors[0])
                    marker.reprojectionErrorPx = errorList[0]
                    if solutionCount > 1:
                        marker.hasAlternativePose = True
                        marker.alternativeRotationVector = toTriple(rotationVectors[1])
                        marker.alternativeTranslationMm = toTriple(translationVectors[1])
                        marker.alternativeErrorPx = errorList[1]

            # 4. A stone face, or another marker (for example the ones of the table)
            if markerId == self.config.stoneMarkerId:
                result.stoneFaces.append(marker)
            else:
                result.otherMarkers.append(marker)

        # 5. Squares that could not be read (also 1 x 4 x 2 each), kept for the apps to draw
        result.rejectedCornersPx = [corners.reshape(4, 2) for corners in rejectedList]
        result.processingTimeMs = (time.perf_counter() - startTime) * 1000
        return result

    # True if there is a calibration made at the size of this image: only then is there a pose.
    def canEstimatePose(self, image: np.ndarray) -> bool:
        return calibrationFitsImage(self.calibration, image.shape[1], image.shape[0])


# A 3 x 1 OpenCV vector as a plain tuple of 3 floats.
def toTriple(vector: np.ndarray) -> tuple[float, float, float]:
    flat: np.ndarray = vector.flatten()
    return (float(flat[0]), float(flat[1]), float(flat[2]))
