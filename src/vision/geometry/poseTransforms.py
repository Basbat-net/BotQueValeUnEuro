"""Geometry between the camera, the robot and the stones.

Frames used everywhere in the vision module:
- Camera (OpenCV): x right, y down, z forward along the lens, in mm.
- Robot: x forward, y left, z up, origin on the floor under the robot, in mm.
- Box: x along the 320 mm side, y and z along the two 110 mm sides, origin at the centre.
A rotation matrix R "from A to B" turns a vector written in A into B: vB = R @ vA.
Arrays of N points go one point per row, so the same rotation is written points @ R.T (and its
inverse points @ R).

Parts of the file:
1. BoxProjector: from a stone in the robot frame back to the picture (its 8 corners in px), for
   the apps to draw what the black box believes (a wire box on top of the real box): if the
   drawn box sits on the real one, the pose, the calibration and the camera mount are right.
2. Camera <-> robot: the rotation of the mount, points, pixel rays and where rays meet a plane.
3. Stones: a box from the pose of its code, snapped to rest, its yaw and its level in a pile.
"""

import math

import cv2
import numpy as np

from vision.common.detectionTypes import ProjectedStone, StoneEstimate
from vision.common.visionConfig import (
    CameraCalibration,
    CameraMountConfig,
    MarkerAxis,
    StoneConfig,
    VisionConfig,
)

# ---------------------------------------------------------------------------------------------
# 1. BoxProjector
# ---------------------------------------------------------------------------------------------


# Projects stones on the picture with the calibration and the camera mount.
# Created once by the apps that draw (viewer and dashboard); the robot never uses it.
class BoxProjector:

    # Keeps the config and the calibration, and the rotation of the camera mount.
    def __init__(self, config: VisionConfig, calibration: CameraCalibration) -> None:
        self.config: VisionConfig = config
        self.calibration: CameraCalibration = calibration
        self.cameraToRobot: np.ndarray = buildCameraToRobotRotation(config.cameraMount)

    # The 8 corners of the stone in px, and whether all of them are in front of the camera
    # (a box partly behind the camera cannot be drawn: its corners would be all wrong).
    def projectStone(self, stone: StoneEstimate) -> ProjectedStone:
        # 1. The corners in the camera frame: the inverse of cameraToRobotPoints (the transpose of
        #    a rotation is its inverse)
        mount: CameraMountConfig = self.config.cameraMount
        cornersMm: np.ndarray = buildBoxCorners(stone.centerMm, stone.rotation, self.config.stone)
        mountPosition: np.ndarray = np.array([mount.xMm, mount.yMm, mount.zMm])
        cornersCamera: np.ndarray = (cornersMm - mountPosition) @ self.cameraToRobot
        # At least 1 mm in front of the lens: a point near z = 0 would project far away
        isInFront: bool = bool(np.all(cornersCamera[:, 2] > 1.0))

        # 2. On the picture, with the lens distortion. The points are already in the camera
        #    frame, so the rotation and translation given to OpenCV are zero
        cornersPx: np.ndarray = np.zeros((8, 2))
        if isInFront:
            projected, _ = cv2.projectPoints(cornersCamera.reshape(-1, 1, 3),
                                             np.zeros(3),
                                             np.zeros(3),
                                             self.calibration.cameraMatrix,
                                             self.calibration.distCoeffs)
            cornersPx = projected.reshape(-1, 2)
        return ProjectedStone(stone, cornersPx, isInFront)

    # 5 x 3 robot points for the 3D view of the dashboard: the camera, then the 4 picture
    # corners seen at depthMm.
    def buildViewCone(self, depthMm: float) -> np.ndarray:
        # 1. The picture corners as directions from the camera, without lens distortion.
        #    undistortPoints gives (x / z, y / z), so times depthMm they are at that depth
        width: int = self.calibration.widthPx
        height: int = self.calibration.heightPx
        cornersPx: np.ndarray = np.array([[0, 0],
                                          [width, 0],
                                          [width, height],
                                          [0, height]], dtype=np.float64)
        normalized: np.ndarray = cv2.undistortPoints(cornersPx.reshape(-1, 1, 2),
                                                     self.calibration.cameraMatrix,
                                                     self.calibration.distCoeffs).reshape(-1, 2)

        # 2. Those corners at depthMm, plus the camera itself, in the robot frame
        cornersCamera: np.ndarray = np.column_stack([normalized * depthMm, np.full(4, depthMm)])
        cameraPoint: np.ndarray = np.zeros((1, 3))
        return cameraToRobotPoints(np.vstack([cameraPoint, cornersCamera]),
                                   self.cameraToRobot,
                                   self.config.cameraMount)


# ---------------------------------------------------------------------------------------------
# 2. Camera <-> robot
# ---------------------------------------------------------------------------------------------


# Rotation from the camera frame to the robot frame.
# Start from a level camera looking forward: its z (lens) is the robot x, its x (right) is the
# robot -y and its y (down) is the robot -z. Then roll about the lens (positive lowers the right
# side of the picture), pitch (positive looks down) and yaw (positive turns left).
def buildCameraToRobotRotation(mount: CameraMountConfig) -> np.ndarray:
    # 1. The level camera, and the three angles in radians
    levelCamera: np.ndarray = np.array([[0.0, 0.0, 1.0],
                                        [-1.0, 0.0, 0.0],
                                        [0.0, -1.0, 0.0]])
    roll: float = math.radians(mount.rollDeg)
    pitch: float = math.radians(mount.pitchDeg)
    yaw: float = math.radians(mount.yawDeg)

    # 2. One rotation per angle. Pitch turns about the robot y axis: a positive angle takes the
    #    x axis down, which is "looking down"
    rollRotation: np.ndarray = np.array([[1.0, 0.0, 0.0],
                                         [0.0, math.cos(roll), -math.sin(roll)],
                                         [0.0, math.sin(roll), math.cos(roll)]])
    pitchRotation: np.ndarray = np.array([[math.cos(pitch), 0.0, math.sin(pitch)],
                                          [0.0, 1.0, 0.0],
                                          [-math.sin(pitch), 0.0, math.cos(pitch)]])
    yawRotation: np.ndarray = np.array([[math.cos(yaw), -math.sin(yaw), 0.0],
                                        [math.sin(yaw), math.cos(yaw), 0.0],
                                        [0.0, 0.0, 1.0]])

    # 3. Applied right to left: level camera, roll, pitch, yaw
    return yawRotation @ pitchRotation @ rollRotation @ levelCamera


# N x 3 (or 3) points from the camera frame to the robot frame.
def cameraToRobotPoints(pointsMm: np.ndarray,
                        cameraToRobot: np.ndarray,
                        mount: CameraMountConfig) -> np.ndarray:
    mountPosition: np.ndarray = np.array([mount.xMm, mount.yMm, mount.zMm])
    return pointsMm @ cameraToRobot.T + mountPosition


# N x 2 pixels to N x 3 ray directions in the robot frame (not unit length), with the lens
# distortion removed. undistortPoints gives (x / z, y / z): the ray in the camera is (x, y, 1).
def buildPixelRays(pixelsPx: np.ndarray,
                   calibration: CameraCalibration,
                   cameraToRobot: np.ndarray) -> np.ndarray:
    normalized: np.ndarray = cv2.undistortPoints(pixelsPx.reshape(-1, 1, 2).astype(np.float64),
                                                 calibration.cameraMatrix,
                                                 calibration.distCoeffs).reshape(-1, 2)
    raysCamera: np.ndarray = np.column_stack([normalized, np.ones(len(normalized))])
    return raysCamera @ cameraToRobot.T


# Where each ray from the camera crosses the horizontal plane z = heightMm (robot frame).
# Returns (isValid, points): a ray that never reaches the plane (it looks up or away) is not
# valid, and its point means nothing.
def intersectRaysWithHeight(directions: np.ndarray,
                            mount: CameraMountConfig,
                            heightMm: float) -> tuple[np.ndarray, np.ndarray]:
    # 1. A horizontal ray never reaches the plane
    origin: np.ndarray = np.array([mount.xMm, mount.yMm, mount.zMm])
    verticalSpeed: np.ndarray = directions[:, 2]
    isValid: np.ndarray = np.abs(verticalSpeed) > 1e-9

    # 2. How far along the ray the plane is: it must be in front of the camera. For the
    #    horizontal rays the 1.0 only avoids dividing by zero
    distanceAlong: np.ndarray = (heightMm - origin[2]) / np.where(isValid, verticalSpeed, 1.0)
    isValid &= distanceAlong > 0
    return isValid, origin + directions * distanceAlong[:, np.newaxis]


# ---------------------------------------------------------------------------------------------
# 3. Stones
# ---------------------------------------------------------------------------------------------


# Box rotation and centre (camera frame) from the pose of one of its codes.
# The code lies on a large face: its z axis points out of the box, so the centre is half a box
# width behind it. Returns (rotation with columns long side, short side, face normal; centre).
def buildBoxFromMarker(markerRotation: np.ndarray,
                       markerTranslationMm: np.ndarray,
                       stone: StoneConfig,
                       longAxis: MarkerAxis) -> tuple[np.ndarray, np.ndarray]:
    codeX, codeY, faceNormal = markerRotation[:, 0], markerRotation[:, 1], markerRotation[:, 2]
    # Both choices keep a right-handed frame: long side x short side = normal
    longSide, shortSide = (codeX, codeY) if longAxis == MarkerAxis.X else (codeY, -codeX)
    centerMm: np.ndarray = markerTranslationMm - faceNormal * (stone.widthMm / 2)
    return np.column_stack([longSide, shortSide, faceNormal]), centerMm


# A box resting on something has one axis exactly vertical: the nearest one is snapped to it.
# Returns (snapped rotation, tilt in degrees that was removed, index of the vertical axis).
# The tilt tells how plausible the pose is: a box on the floor is never tilted.
def snapToFloor(rotation: np.ndarray) -> tuple[np.ndarray, float, int]:
    # 1. The box axis closest to the vertical, and how far from it it was (min(1.0, ...) keeps
    #    acos inside its domain when rounding gives 1.0000001)
    upward: np.ndarray = np.array([0.0, 0.0, 1.0])
    alignment: np.ndarray = rotation.T @ upward
    verticalIndex: int = int(np.argmax(np.abs(alignment)))
    tiltDeg: float = math.degrees(math.acos(min(1.0, abs(float(alignment[verticalIndex])))))

    # 2. That axis made exactly vertical, keeping whether it pointed up or down
    snapped: np.ndarray = np.zeros((3, 3))
    snapped[:, verticalIndex] = upward * math.copysign(1.0, float(alignment[verticalIndex]))

    # 3. A second axis made horizontal; the third one comes from the cross product, so the
    #    frame stays right-handed
    secondIndex: int = (verticalIndex + 1) % 3
    horizontal: np.ndarray = rotation[:, secondIndex] - upward * float(rotation[2, secondIndex])
    snapped[:, secondIndex] = horizontal / max(float(np.linalg.norm(horizontal)), 1e-9)
    thirdIndex: int = (verticalIndex + 2) % 3
    snapped[:, thirdIndex] = np.cross(snapped[:, verticalIndex], snapped[:, secondIndex])
    return snapped, tiltDeg, verticalIndex


# Angle of the long side seen from above, from the robot x axis to the left, in [-90, 90).
# The stone looks the same turned 180 degrees, so -90 and 90 are the same stone.
# A standing stone has its long side vertical: its yaw is not defined (False), and the angle of
# a short side is given instead, so the robot still knows how to grip it (agreed with the team,
# docs/vision/howVisionWorks.md).
def computeYawDeg(snappedRotation: np.ndarray, verticalIndex: int) -> tuple[bool, float]:
    isStanding: bool = verticalIndex == 0
    horizontalAxis: np.ndarray = snappedRotation[:, 1] if isStanding else snappedRotation[:, 0]
    yawDeg: float = math.degrees(math.atan2(float(horizontalAxis[1]), float(horizontalAxis[0])))
    return not isStanding, normalizeAxisAngleDeg(yawDeg)


# An angle of a line (not an arrow) in [-90, 90): 100 degrees and -80 degrees are the same line.
def normalizeAxisAngleDeg(angleDeg: float) -> float:
    return (angleDeg + 90.0) % 180.0 - 90.0


# Which floor of a pile the stone is on (0 = on the floor) and how far its height is from it.
# Lying stones have their centre at 55, 165, 275 mm; a standing one at 160 mm.
def estimateLevel(centerZMm: float, verticalIndex: int, stone: StoneConfig) -> tuple[int, float]:
    if verticalIndex == 0:
        return 0, abs(centerZMm - stone.lengthMm / 2)
    halfWidth: float = stone.widthMm / 2
    level: int = max(0, round((centerZMm - halfWidth) / stone.widthMm))
    return level, abs(centerZMm - (halfWidth + stone.widthMm * level))


# 8 x 3 corners of a stone. Corner i takes the + side of the box axis k when bit k of i is 1.
def buildBoxCorners(centerMm: np.ndarray, rotation: np.ndarray, stone: StoneConfig) -> np.ndarray:
    halfSizes: np.ndarray = np.array([stone.lengthMm, stone.widthMm, stone.widthMm]) / 2
    signs: np.ndarray = np.array([[1 if index & (1 << axis) else -1 for axis in range(3)]
                                  for index in range(8)])
    return centerMm + (signs * halfSizes) @ rotation.T


# The 12 edges of a box: pairs of corners that differ in exactly one axis (one bit).
# index < index ^ bit keeps each edge once, not once from each end.
def listBoxEdges() -> list[tuple[int, int]]:
    return [(index, index ^ bit)
            for index in range(8)
            for bit in (1, 2, 4)
            if index < index ^ bit]
