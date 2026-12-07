"""Tests of the camera to robot geometry, against numbers worked out by hand.

Run from the src/ folder:
    python3 -m pytest ../tests/vision
"""

import math

import numpy as np

from vision.common.visionConfig import CameraMountConfig
from vision.geometry.poseTransforms import (
    buildCameraToRobotRotation,
    cameraToRobotPoints,
    intersectRaysWithHeight,
)


def testOpticalAxisHitsFloorAtHeightOverTanPitch() -> None:
    # 300 mm high, 30 degrees down: the centre of the picture is 300 / tan(30) = 519.6 mm ahead
    mount: CameraMountConfig = CameraMountConfig(zMm=300.0, pitchDeg=30.0)
    lens: np.ndarray = buildCameraToRobotRotation(mount) @ np.array([0.0, 0.0, 1.0])
    isValid, points = intersectRaysWithHeight(lens.reshape(1, 3), mount, 0.0)
    assert isValid[0]
    assert np.allclose(points[0], [300.0 / math.tan(math.radians(30.0)), 0.0, 0.0], atol=1e-6)


def testRobotAndCameraPointsGoBackAndForth() -> None:
    mount: CameraMountConfig = CameraMountConfig(xMm=40.0, yMm=-20.0, zMm=250.0, pitchDeg=25.0, yawDeg=10.0,
                                                 rollDeg=3.0)
    rotation: np.ndarray = buildCameraToRobotRotation(mount)
    points: np.ndarray = np.array([[500.0, 100.0, 0.0], [800.0, -300.0, 55.0]])
    # The inverse, written by hand: the transpose of a rotation is its inverse
    cameraPoints: np.ndarray = (points - np.array([mount.xMm, mount.yMm, mount.zMm])) @ rotation
    assert np.allclose(cameraToRobotPoints(cameraPoints, rotation, mount), points)


