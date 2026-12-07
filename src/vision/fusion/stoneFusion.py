"""Turns what the two detectors found into one list of stones, in the robot frame.

1. Each stone code (ArUco face) with a pose gives a box: centre and rotation in the robot frame.
   When its two pose solutions are a real doubt, the physics decides: a stone rests on
   something, so it is not tilted and its centre is at 55, 165, 275 mm (lying) or 160 mm
   (standing).
2. Faces whose box centres are close (in 3D) are the same stone. Stacked stones stay apart.
3. A brown blob that holds a code (or is next to its stone on the floor) confirms it: BOTH.
   A blob alone is a stone found only by colour, with a low confidence: COLOR.
Only this module knows that there are two detectors.
"""

import cv2
import numpy as np

from vision.common.detectionTypes import ArucoDetection, ColorDetection, StoneEstimate
from vision.common.visionConfig import VisionConfig
from vision.common.visionTypes import DetectionSource, StoneDetection
from vision.geometry.poseTransforms import (
    buildBoxFromMarker,
    buildCameraToRobotRotation,
    cameraToRobotPoints,
    computeYawDeg,
    estimateLevel,
    snapToFloor,
)


# Merges the detections of one image into stones.
# Created once at startup, by buildVisionBlackBox (visionBlackBox.py).
class StoneFusion:

    # Keeps the config and the rotation of the camera mount.
    def __init__(self, config: VisionConfig) -> None:
        self.config: VisionConfig = config
        self.cameraToRobot: np.ndarray = buildCameraToRobotRotation(config.cameraMount)

    # All the stones of one image, nearest first. The ArUco stones need their pose: without a
    # calibration only the colour stones are left (and those need it too, for their position).
    def merge(self, aruco: ArucoDetection, color: ColorDetection) -> list[StoneEstimate]:
        fusionConfig = self.config.fusion
        faceStones: list[StoneEstimate] = []

        # 1-3. For each code with a pose: one stone per face
        for faceIndex, marker in enumerate(aruco.stoneFaces):
            if not marker.hasPose:
                continue

            # 1. The box behind the code, for its best pose: (centre, rotation, cost)
            bestBox: tuple[np.ndarray, np.ndarray, float] = self._evaluatePose(
                marker.rotationVector,
                marker.translationMm)
            _, bestRotation, bestCost = bestBox

            # 2. The other pose wins only when both are a real doubt and it is more plausible.
            #    The error ratio is near 0 when the best pose is clearly better and near 1 when
            #    both fit the corners; the angle between the face normals says whether the two
            #    poses really differ (the max(..., 1e-12) only avoids dividing by zero)
            isAmbiguous: bool = False
            if marker.hasAlternativePose:
                alternativeBox = self._evaluatePose(marker.alternativeRotationVector,
                                                    marker.alternativeTranslationMm)
                _, alternativeRotation, alternativeCost = alternativeBox
                errorRatio: float = (marker.reprojectionErrorPx
                                     / max(marker.alternativeErrorPx, 1e-9))
                bestNormal: np.ndarray = bestRotation[:, 2]
                otherNormal: np.ndarray = alternativeRotation[:, 2]
                normalsLength: float = float(np.linalg.norm(bestNormal)
                                             * np.linalg.norm(otherNormal))
                cosine: float = float(np.dot(bestNormal, otherNormal) / max(normalsLength, 1e-12))
                normalAngleDeg: float = float(np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0))))
                isAmbiguous = (errorRatio > fusionConfig.ambiguityErrorRatio
                               and normalAngleDeg > fusionConfig.ambiguityMinAngleDeg)
                if isAmbiguous and alternativeCost < bestCost:
                    bestBox = alternativeBox

            # 3. The stone of this face: yaw and level from the rotation snapped to rest
            centerMm, rotation, _ = bestBox
            snapped, _, verticalIndex = snapToFloor(rotation)
            isYawDefined, yawDeg = computeYawDeg(snapped, verticalIndex)
            level, _ = estimateLevel(float(centerMm[2]), verticalIndex, self.config.stone)
            confidence: float = (fusionConfig.ambiguousConfidence if isAmbiguous
                                 else fusionConfig.arucoConfidence)
            faceStones.append(StoneEstimate(centerMm,
                                            rotation,
                                            yawDeg,
                                            isYawDefined,
                                            level,
                                            DetectionSource.ARUCO,
                                            confidence,
                                            faceIndexes=[faceIndex],
                                            colorIndex=-1,
                                            wasAmbiguous=isAmbiguous))

        # 4. All the faces: those of the same stone are grouped, closer than sameStoneDistanceMm to
        #    the first face of a group. The faces go biggest first (area of the code in the
        #    picture), so each group is led by its nearest or most frontal code
        bySize: list[StoneEstimate] = sorted(
            faceStones,
            key=lambda stone: -float(cv2.contourArea(
                aruco.stoneFaces[stone.faceIndexes[0]].cornersPx.astype(np.float32))))
        groups: list[list[StoneEstimate]] = []
        for faceStone in bySize:
            matchingGroup: list[StoneEstimate] | None = None
            for group in groups:
                distanceMm: float = float(np.linalg.norm(group[0].centerMm - faceStone.centerMm))
                if distanceMm < fusionConfig.sameStoneDistanceMm:
                    matchingGroup = group
                    break
            if matchingGroup is None:
                groups.append([faceStone])
            else:
                matchingGroup.append(faceStone)

        # 5. One stone per group, with the position and rotation of its leading code. Averaging
        #    with a code seen from the side made the position worse (synthetic scenes: median
        #    error 8.6 mm with the mean, 5.0 mm with the largest code). Each extra face adds
        #    confidence
        stones: list[StoneEstimate] = []
        for group in groups:
            stone: StoneEstimate = group[0]
            stone.faceIndexes = [faceStone.faceIndexes[0] for faceStone in group]
            stone.wasAmbiguous = all(faceStone.wasAmbiguous for faceStone in group)
            bonus: float = fusionConfig.extraFaceBonus * (len(group) - 1)
            stone.confidence = min(1.0, max(faceStone.confidence for faceStone in group) + bonus)
            _, _, verticalIndex = snapToFloor(stone.rotation)
            stone.level, _ = estimateLevel(float(stone.centerMm[2]),
                                           verticalIndex,
                                           self.config.stone)
            stones.append(stone)

        # 6. The colour blobs, then the nearest stones first (distance seen from above)
        stones = self._attachColor(stones, aruco, color)
        stones.sort(key=lambda stone: float(np.hypot(stone.centerMm[0], stone.centerMm[1])))
        return stones

    # Box centre and rotation in the robot frame for one pose of a code, and how implausible
    # they are (0 = a perfect resting stone). The centre is half a stone width behind the code,
    # along the face normal snapped to vertical or horizontal: a code seen from the side has a
    # poor normal, and 55 mm times that error adds up. The cost adds the tilt (degrees) and the
    # height error (mm, divided by 10 to weigh about the same).
    def _evaluatePose(self,
                      rotationVector: tuple[float, float, float],
                      translationMm: tuple[float, float, float]
                      ) -> tuple[np.ndarray, np.ndarray, float]:
        # 1. The rotation of the box, in the robot frame
        markerRotation, _ = cv2.Rodrigues(np.array(rotationVector, dtype=np.float64))
        boxRotation, _ = buildBoxFromMarker(markerRotation,
                                            np.array(translationMm),
                                            self.config.stone,
                                            self.config.aruco.markerLongAxis)
        rotation: np.ndarray = self.cameraToRobot @ boxRotation
        snapped, tiltDeg, verticalIndex = snapToFloor(rotation)

        # 2. Its centre, behind the code, and how far it is from a resting height
        markerCenterMm: np.ndarray = cameraToRobotPoints(np.array(translationMm),
                                                         self.cameraToRobot,
                                                         self.config.cameraMount)
        centerMm: np.ndarray = markerCenterMm - snapped[:, 2] * (self.config.stone.widthMm / 2)
        _, heightErrorMm = estimateLevel(float(centerMm[2]), verticalIndex, self.config.stone)
        return centerMm, rotation, tiltDeg + heightErrorMm / 10.0

    # Confirms the ArUco stones with the blobs (it changes them in place to BOTH), and returns
    # them plus the blobs that have no code, as COLOR stones.
    # Kept apart from merge: written inside it, merge would go over 150 lines.
    def _attachColor(self,
                     stones: list[StoneEstimate],
                     aruco: ArucoDetection,
                     color: ColorDetection) -> list[StoneEstimate]:
        stone = self.config.stone
        fusionConfig = self.config.fusion
        colorStones: list[StoneEstimate] = []

        # 1-4. For each blob: the stones it confirms, or the stones it makes alone
        for colorIndex, candidate in enumerate(color.candidates):
            # 1. The stones whose code is inside the blob. pointPolygonTest with False only says
            #    where the point is (+1 inside, 0 on the edge, -1 outside), without the distance
            contour: np.ndarray = candidate.contourPx.reshape(-1, 1, 2).astype(np.float32)
            matchedStones: list[StoneEstimate] = []
            for arucoStone in stones:
                codeCenters: list = [aruco.stoneFaces[faceIndex].centerPx
                                     for faceIndex in arucoStone.faceIndexes]
                if any(cv2.pointPolygonTest(contour,
                                            (float(centerPx[0]), float(centerPx[1])),
                                            False) >= 0
                       for centerPx in codeCenters):
                    matchedStones.append(arucoStone)

            # 2. If none, the first stone close to the blob on the floor (seen from above)
            if not matchedStones and candidate.hasPosition:
                for arucoStone in stones:
                    floorDistanceMm: float = float(np.hypot(
                        arucoStone.centerMm[0] - candidate.centerMm[0],
                        arucoStone.centerMm[1] - candidate.centerMm[1]))
                    if floorDistanceMm < fusionConfig.colorMatchDistanceMm:
                        matchedStones = [arucoStone]
                        break

            # 3. A matched stone is confirmed by both detectors
            for arucoStone in matchedStones:
                if arucoStone.source == DetectionSource.ARUCO:
                    arucoStone.source = DetectionSource.BOTH
                    arucoStone.colorIndex = colorIndex
                    arucoStone.confidence = min(1.0, (arucoStone.confidence
                                                      + fusionConfig.colorAgreementBonus))

            # 4. A blob alone: stones lying with the position and yaw of its bottom edge, one per
            #    level of the pile (centres at 55, 165, 275 mm)
            if not matchedStones and candidate.hasPosition:
                yaw: float = float(np.radians(candidate.yawDeg))
                rotation: np.ndarray = np.array([[np.cos(yaw), -np.sin(yaw), 0.0],
                                                 [np.sin(yaw), np.cos(yaw), 0.0],
                                                 [0.0, 0.0, 1.0]])
                confidence: float = candidate.score * fusionConfig.colorConfidenceMax
                for level in range(candidate.stackLevels):
                    centerMm: np.ndarray = np.array([candidate.centerMm[0],
                                                     candidate.centerMm[1],
                                                     stone.widthMm / 2 + stone.widthMm * level])
                    colorStones.append(StoneEstimate(centerMm,
                                                     rotation.copy(),
                                                     candidate.yawDeg,
                                                     isYawDefined=True,
                                                     level=level,
                                                     source=DetectionSource.COLOR,
                                                     confidence=confidence,
                                                     faceIndexes=[],
                                                     colorIndex=colorIndex,
                                                     wasAmbiguous=False))

        # 5. All the colour stones: two that fit inside one stone are two pieces of it (something
        #    covers its middle): same yaw and level, closer than pieceAlongFraction of the length
        #    along the stone and than half a width across it. Two real stones end to end are 320 mm
        #    apart, side by side 110 mm, so they are never joined. The joined stone is in the middle
        #    of both pieces. The yaw gap is taken as a line: 89 and -89 are 2 apart
        joined: list[StoneEstimate] = []
        for piece in colorStones:
            partner: StoneEstimate | None = None
            for other in joined:
                yawGapDeg: float = abs((piece.yawDeg - other.yawDeg + 90.0) % 180.0 - 90.0)
                gap: np.ndarray = piece.centerMm[:2] - other.centerMm[:2]
                alongMm: float = abs(float(np.dot(gap, other.rotation[:2, 0])))
                acrossMm: float = abs(float(np.dot(gap, other.rotation[:2, 1])))
                isSameYaw: bool = (yawGapDeg < fusionConfig.pieceYawToleranceDeg
                                   and piece.level == other.level)
                if (isSameYaw
                        and alongMm < fusionConfig.pieceAlongFraction * stone.lengthMm
                        and acrossMm < stone.widthMm / 2):
                    partner = other
                    break
            if partner is None:
                joined.append(piece)
            else:
                partner.centerMm = (partner.centerMm + piece.centerMm) / 2
                partner.confidence = max(partner.confidence, piece.confidence)
        return stones + joined


# The contract view of a stone: what the robot receives (x, y, yaw, confidence, source).
def toStoneDetection(stone: StoneEstimate) -> StoneDetection:
    return StoneDetection(float(stone.centerMm[0]),
                          float(stone.centerMm[1]),
                          stone.yawDeg,
                          stone.confidence,
                          stone.source)
