"""Tests of the ArUco detector with pictures drawn by the computer: no camera needed.

Run from the src/ folder:
    python3 -m pytest ../tests/vision
"""

import cv2
import numpy as np

from vision.aruco.arucoStoneDetector import ArucoStoneDetector
from vision.common.visionConfig import ArucoConfig


def buildImageWithMarker(markerId: int, sidePx: int, topLeft: tuple[int, int], quarterTurns: int = 0) -> np.ndarray:
    """Gray 640 x 480 picture with one marker on a white label, like the ones of the stones."""
    labelMarginPx: int = sidePx // 6
    dictionary: cv2.aruco.Dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    marker: np.ndarray = np.rot90(cv2.aruco.generateImageMarker(dictionary, markerId, sidePx), quarterTurns)
    image: np.ndarray = np.full((480, 640, 3), 128, dtype=np.uint8)
    x, y = topLeft
    image[y - labelMarginPx : y + sidePx + labelMarginPx, x - labelMarginPx : x + sidePx + labelMarginPx] = 255
    image[y : y + sidePx, x : x + sidePx] = marker[:, :, np.newaxis]
    return image


def testOtherIdIsNotAStone() -> None:
    image: np.ndarray = buildImageWithMarker(7, 120, (100, 100))
    result = ArucoStoneDetector(ArucoConfig()).detect(image)
    assert result.stoneFaces == []
    assert [marker.markerId for marker in result.otherMarkers] == [7]


def testWrongConfigIsReportedNotRaised() -> None:
    image: np.ndarray = buildImageWithMarker(13, 120, (100, 100))
    # An unknown dictionary, a name that is not a dictionary, and an ID out of DICT_4X4_50 (0 to 49)
    wrongConfigs: list[ArucoConfig] = [
        ArucoConfig(dictionaryName="DICT_9X9_50"),
        ArucoConfig(dictionaryName="getPredefinedDictionary"),
        ArucoConfig(stoneMarkerId=50),
    ]
    for config in wrongConfigs:
        detector: ArucoStoneDetector = ArucoStoneDetector(config)
        assert not detector.isReady
        assert detector.lastError != ""
        assert detector.detect(image).stoneFaces == []
