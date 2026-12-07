"""Finds stones by their colour and shape, for when the ArUco code cannot be read.

1. Colour: pixels whose HSV is cardboard brown, plus the white label pixels that touch them
   (the label nearly splits a face in two, and it is part of the stone).
2. Cleaning: opening removes specks, closing fills small holes.
3. Shape: each blob must be big enough and convex (solidity), as the outline of a box is.
4. Floor: with a calibrated camera, the bottom edge of the blob gives its position, yaw and
   height; a blob with no height is a brown patch on the floor, not a stone.
It only returns data: drawing belongs to the apps.

How a blob is placed on the floor (step 4). A blob in the picture has no depth. But a stone
rests on the floor (z = 0), and the lowest part of its outline is the line where it touches the
floor. Each pixel of that line gives a ray from the camera; where the ray meets the floor is a
real point in mm. From that bottom edge:
- the upper part of the outline is the far top edge: where its rays cross the top of a lying
  stone (z = 110 mm) tells how deep the stone goes behind the edge, about 110 mm if we see a
  long side and 320 mm if we see an end. With the edge length, that says which side we see,
  even when part of the edge is hidden; the direction of the edge gives the yaw;
- the centre of the stone is half a stone behind the middle of the edge;
- the highest pixel of the blob, taken at the distance of the centre, gives how tall the thing
  is: a flat brown patch on the floor is not a stone, and a pile (a quarry) is about 110 mm per
  stone. For a pile, the depth is measured again on the top of the pile (220 or 330 mm high).
"""

import time

import cv2
import numpy as np

from vision.common.detectionTypes import ColorCandidate, ColorDetection
from vision.common.visionConfig import CameraCalibration, VisionConfig, calibrationFitsImage
from vision.geometry.poseTransforms import (
    buildCameraToRobotRotation,
    buildPixelRays,
    intersectRaysWithHeight,
    normalizeAxisAngleDeg,
)


# Detects box-shaped brown blobs and, with a calibrated camera, where they stand on the floor.
# Created once at startup, by buildVisionBlackBox (visionBlackBox.py).
class ColorShapeDetector:

    # Keeps the config and the calibration, and where the camera is seen from above.
    def __init__(self, config: VisionConfig, calibration: CameraCalibration | None = None) -> None:
        self.config: VisionConfig = config
        # None: the blobs are found, but they get no floor position
        self.calibration: CameraCalibration | None = calibration
        self.cameraToRobot: np.ndarray = buildCameraToRobotRotation(config.cameraMount)
        # The camera on the floor plane: "behind an edge" means away from this point
        self.cameraFloorPoint: np.ndarray = np.array([config.cameraMount.xMm,
                                                      config.cameraMount.yMm])

    # Every brown blob of one image, split into accepted candidates and rejected ones.
    # An empty or grey (one channel) image gives an empty detection.
    def detect(self, image: np.ndarray) -> ColorDetection:
        startTime: float = time.perf_counter()
        result: ColorDetection = ColorDetection()
        if image.size == 0 or image.ndim != 3:
            return result
        colorConfig = self.config.color

        # 1. Cardboard pixels: blur (odd kernel, as OpenCV needs), then the brown HSV range
        blurKernelPx: int = max(1, colorConfig.blurKernelPx) | 1
        blurred: np.ndarray = cv2.GaussianBlur(image, (blurKernelPx, blurKernelPx), 0)
        hsvImage: np.ndarray = cv2.cvtColor(blurred, cv2.COLOR_BGR2HSV)
        brownMask: np.ndarray = cv2.inRange(hsvImage,
                                            (colorConfig.hueMin,
                                             colorConfig.saturationMin,
                                             colorConfig.valueMin),
                                            (colorConfig.hueMax,
                                             colorConfig.saturationMax,
                                             colorConfig.valueMax))

        # 2. White pixels. The label is "whiter than the cardboard around it": the threshold
        #    follows the light of the room, with labelValueMin as a floor for dark images
        brownBrightness: float = float(cv2.mean(hsvImage[:, :, 2], mask=brownMask)[0])
        labelValueMin: int = int(max(colorConfig.labelValueMin,
                                     colorConfig.labelBrightnessRatio * brownBrightness))
        # OpenCV keeps the hue in 0-179 and the value in 0-255, hence those limits
        whiteMask: np.ndarray = cv2.inRange(hsvImage,
                                            (0, 0, min(labelValueMin, 255)),
                                            (179, colorConfig.labelSaturationMax, 255))

        # 3. Opening only on the brown: on the joined mask it would erase the thin white frame of
        #    the label, which is what keeps the two halves of a face in one blob
        cleanKernel: np.ndarray = cv2.getStructuringElement(cv2.MORPH_RECT,
                                                            (colorConfig.cleanKernelPx,
                                                             colorConfig.cleanKernelPx))
        brownMask = cv2.morphologyEx(brownMask, cv2.MORPH_OPEN, cleanKernel)

        # 4. Label pixels: the white areas that touch brown and are not bigger than that brown.
        #    A label is a white frame round the code that nearly splits a face; taking the whole
        #    white area (not just its edge) keeps the face in one blob. A white wall or line
        #    touching a stone is bigger than the stone, so it stays out. The brown labels are
        #    dilated by the clean kernel so a label one pixel away still touches its brown
        #    (cv2.dilate does not take int32 images, hence the trip through float32). Label 0
        #    is the background in both images, so it never counts as touched brown; the
        #    < brownCount check only guards the brownStats index after that float32 trip
        whiteCount, whiteLabels, whiteStats, _ = cv2.connectedComponentsWithStats(whiteMask)
        brownCount, brownLabels, brownStats, _ = cv2.connectedComponentsWithStats(brownMask)
        nearBrownLabels: np.ndarray = cv2.dilate(brownLabels.astype(np.float32),
                                                 cleanKernel).astype(np.int32)
        labelMask: np.ndarray = np.zeros(whiteMask.shape, dtype=np.uint8)
        for whiteIndex in range(1, whiteCount):
            left, top, width, height, areaPx = whiteStats[whiteIndex]
            area: tuple[slice, slice] = (slice(top, top + height), slice(left, left + width))
            isThisWhite: np.ndarray = whiteLabels[area] == whiteIndex
            touchedBrown: np.ndarray = np.unique(nearBrownLabels[area][isThisWhite])
            touchedBrown = touchedBrown[(touchedBrown > 0) & (touchedBrown < brownCount)]
            if (len(touchedBrown) > 0
                    and areaPx <= brownStats[touchedBrown, cv2.CC_STAT_AREA].sum()):
                labelMask[area][isThisWhite] = 255

        # 5. Stone pixels = brown + label, with the small holes closed. Then the big holes (the
        #    black code inside the white frame) are filled by drawing every outer outline full.
        #    Filling does not move an outer outline, so the same outlines are the blobs
        mask: np.ndarray = cv2.morphologyEx(cv2.bitwise_or(brownMask, labelMask),
                                            cv2.MORPH_CLOSE,
                                            cleanKernel)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(mask, contours, -1, 255, cv2.FILLED)
        result.maskPx = mask

        # 6. Each blob big enough is a candidate. The floor position needs a calibration made at
        #    the size of this image
        canMeasureFloor: bool = calibrationFitsImage(self.calibration,
                                                     image.shape[1],
                                                     image.shape[0])
        for contour in contours:
            if cv2.contourArea(contour) < colorConfig.minAreaPx:
                continue

            # 7. Area, centre (from the moments), solidity and how much of the blob is label.
            #    The max(..., 1e-9) only avoid a division by zero on a degenerate outline
            contourPx: np.ndarray = contour.reshape(-1, 2)
            areaPx: float = float(cv2.contourArea(contourPx))
            hullAreaPx: float = float(cv2.contourArea(cv2.convexHull(contourPx)))
            moments: dict = cv2.moments(contourPx)
            centerPx: tuple[float, float] = (moments["m10"] / max(moments["m00"], 1e-9),
                                             moments["m01"] / max(moments["m00"], 1e-9))
            blobMask: np.ndarray = np.zeros(labelMask.shape, dtype=np.uint8)
            cv2.drawContours(blobMask, [contourPx.reshape(-1, 1, 2)], -1, 255, cv2.FILLED)
            labelPixels: int = cv2.countNonZero(cv2.bitwise_and(labelMask, blobMask))
            candidate: ColorCandidate = ColorCandidate(contourPx,
                                                       centerPx,
                                                       areaPx,
                                                       areaPx / max(hullAreaPx, 1e-9),
                                                       labelPixels / max(areaPx, 1.0))

            # 8. Measure where it stands on the floor: position, yaw and height
            if canMeasureFloor:
                self._measureFloor(candidate, image.shape[0])

            # 9. Score from 0 to 1: 35 % shape (solidity) + 45 % size (edge and depth of the
            #    side we see) + 20 % label. Without a floor position the size is unknown and
            #    counts half
            solidityRange: float = max(1.0 - colorConfig.minSolidity, 1e-9)
            solidityRatio: float = ((candidate.solidity - colorConfig.minSolidity)
                                    / solidityRange)
            solidityScore: float = float(np.clip(solidityRatio, 0.0, 1.0))
            sizeScore: float = 0.5
            if candidate.hasPosition:
                sizeScore = 1.0 - min(1.0, candidate.sideMatchError / colorConfig.sideTolerance)
            labelScore: float = 1.0 if candidate.labelRatio > colorConfig.minLabelRatio else 0.0
            candidate.score = 0.35 * solidityScore + 0.45 * sizeScore + 0.2 * labelScore

            # 10. Accepted, or rejected with the reason (the apps show it)
            if candidate.solidity < colorConfig.minSolidity:
                candidate.rejectReason = "irregular shape"
            elif candidate.hasPosition and candidate.heightMm < colorConfig.minHeightMm:
                candidate.rejectReason = "flat: no height"
            elif candidate.score < colorConfig.minScore:
                candidate.rejectReason = "low score"
            if candidate.rejectReason == "":
                result.candidates.append(candidate)
            else:
                result.rejected.append(candidate)

        result.processingTimeMs = (time.perf_counter() - startTime) * 1000
        return result

    # Fills the floor position, yaw, bottom edge, height and stack levels of a candidate.
    # hasPosition stays False if the blob does not show where it touches the floor.
    # Kept apart from detect: written inside it, detect would go over 150 lines.
    def _measureFloor(self, candidate: ColorCandidate, imageHeightPx: int) -> None:
        if self.calibration is None:
            return

        # 1. Bottom and top parts of the convex outline, both from left to right. The convex
        #    hull goes round the blob; between its leftmost and rightmost points there are two
        #    paths, and the lower one (bigger y: the picture y goes down) is where the stone
        #    meets the floor. OpenCV takes point lists as N x 1 x 2
        outlinePoints: np.ndarray = candidate.contourPx.reshape(-1, 1, 2).astype(np.int32)
        hull: np.ndarray = cv2.convexHull(outlinePoints).reshape(-1, 2)
        leftIndex: int = int(np.argmin(hull[:, 0]))
        rightIndex: int = int(np.argmax(hull[:, 0]))
        # np.roll brings the leftmost point to index 0, so the first path runs from it to the
        # rightmost one. The second path is the rest, closed with the leftmost point again
        # (rolled[:1]) and reversed ([::-1]) so it also goes from left to right
        rolled: np.ndarray = np.roll(hull, -leftIndex, axis=0)
        splitIndex: int = (rightIndex - leftIndex) % len(hull)
        firstPath: np.ndarray = rolled[: splitIndex + 1]
        secondPath: np.ndarray = np.vstack([rolled[splitIndex:], rolled[:1]])[::-1]
        isFirstLower: bool = bool(firstPath[:, 1].mean() >= secondPath[:, 1].mean())
        lowerPath, upperPath = (firstPath, secondPath) if isFirstLower else (secondPath, firstPath)
        topChain: np.ndarray = upperPath.astype(np.float64)

        # 2. The steep ends of the bottom are vertical edges of the box, which do not touch the
        #    floor: segments steeper than maxBottomEdgeSlope are dropped at both ends
        lowerChain: np.ndarray = lowerPath.astype(np.float64)
        maximumSlope: float = self.config.color.maxBottomEdgeSlope
        firstIndex: int = 0
        lastIndex: int = len(lowerChain) - 1
        while (lastIndex - firstIndex > 1
               and isSteep(lowerChain[firstIndex], lowerChain[firstIndex + 1], maximumSlope)):
            firstIndex += 1
        while (lastIndex - firstIndex > 1
               and isSteep(lowerChain[lastIndex - 1], lowerChain[lastIndex], maximumSlope)):
            lastIndex -= 1
        bottomChain: np.ndarray = lowerChain[firstIndex : lastIndex + 1]

        # 3. A blob cut by the bottom of the picture does not show where it touches the floor
        #    (2 px of margin, rows H-2 and H-1: blur and closing round the border of the mask)
        touchesBottomBorder: bool = bool(np.any(bottomChain[:, 1] >= imageHeightPx - 2))
        if len(bottomChain) < 2 or touchesBottomBorder:
            return

        # 4. The bottom edge on the floor (z = 0); every ray must reach it
        bottomRays: np.ndarray = buildPixelRays(bottomChain, self.calibration, self.cameraToRobot)
        isOnFloor, floorPoints = intersectRaysWithHeight(bottomRays, self.config.cameraMount, 0.0)
        if not np.all(isOnFloor):
            return

        # 5. Its longest straight part, in mm: the edge of the box we see. approxPolyDP turns the
        #    open line (closed=False) into a few straight pieces (it only takes int32 or
        #    float32 points); an edge under 1 mm is noise
        floorLine: np.ndarray = floorPoints[:, :2].reshape(-1, 1, 2).astype(np.float32)
        simplified: np.ndarray = cv2.approxPolyDP(floorLine,
                                                  self.config.color.edgeSimplifyMm,
                                                  False).reshape(-1, 2)
        lengths: np.ndarray = np.linalg.norm(np.diff(simplified, axis=0), axis=1)
        longestIndex: int = int(np.argmax(lengths))
        edgeStart: np.ndarray = simplified[longestIndex].astype(np.float64)
        edgeEnd: np.ndarray = simplified[longestIndex + 1].astype(np.float64)
        edgeLengthMm: float = float(np.linalg.norm(edgeEnd - edgeStart))
        if edgeLengthMm < 1.0:
            return
        candidate.hasPosition = True
        candidate.bottomEdgeMm = edgeLengthMm
        candidate.bottomEdgeFloorMm = floorPoints[:, :2]

        # 6. Placed first as one lying stone. A blob cut by the top of the picture hides its far
        #    edge: then the depth is unknown (0) and only the length of the edge decides which
        #    side we see (2 px of margin, rows 0 and 1, as at the bottom)
        topPixel: np.ndarray = candidate.contourPx[int(np.argmin(candidate.contourPx[:, 1]))]
        touchesTopBorder: bool = bool(topChain[:, 1].min() <= 1)
        edge: tuple[np.ndarray, np.ndarray] = (edgeStart, edgeEnd)
        self._placeOnFloor(candidate, edge, topChain, topPixel, touchesTopBorder)

        # 7. If it stands much taller, placed again as a pile of that many lying stones
        #    (1 to maxStackLevels). A lying stone is as tall as it is wide (110 mm), so the
        #    height over the width gives the levels
        stackLevels: int = round(candidate.heightMm / self.config.stone.widthMm)
        stackLevels = int(min(max(stackLevels, 1), self.config.color.maxStackLevels))
        if stackLevels > 1:
            singleMatchError: float = candidate.sideMatchError
            single = (candidate.depthMm,
                      candidate.centerMm,
                      candidate.yawDeg,
                      candidate.sideMatchError,
                      candidate.heightMm)
            candidate.stackLevels = stackLevels
            self._placeOnFloor(candidate, edge, topChain, topPixel, touchesTopBorder)

            # 8. Keep the single stone if the pile fits worse. A tall-looking blob can be one
            #    stone seen end on: its far top edge is far away, so it looks high
            if candidate.sideMatchError > singleMatchError:
                candidate.stackLevels = 1
                (candidate.depthMm,
                 candidate.centerMm,
                 candidate.yawDeg,
                 candidate.sideMatchError,
                 candidate.heightMm) = single

    # Fills depth, centre, yaw, match error and height of the candidate, taking it as a pile of
    # candidate.stackLevels lying stones. edge is its bottom edge on the floor (start, end, in
    # mm); topChain and topPixel are the top of the outline and its highest point, in px. With
    # touchesTopBorder the far edge is hidden, and the depth stays 0.
    def _placeOnFloor(self,
                      candidate: ColorCandidate,
                      edge: tuple[np.ndarray, np.ndarray],
                      topChain: np.ndarray,
                      topPixel: np.ndarray,
                      touchesTopBorder: bool) -> None:
        if self.calibration is None:
            return
        edgeStart, edgeEnd = edge
        stone = self.config.stone

        # 1. Depth: the rays of the top of the outline cross the top plane (z = top of the
        #    pile) on the far top edge; the farthest of those points behind the line of the
        #    bottom edge gives the depth. Points in front of the line (the ends of the outline,
        #    which are on the floor) do not count. "Behind" is away from the camera:
        #    [-dy, dx] is the normal of the edge on the floor, turned to point away from the
        #    camera, and @ measures each point along it
        candidate.depthMm = 0.0
        if not touchesTopBorder:
            topHeightMm: float = stone.widthMm * candidate.stackLevels
            topRays: np.ndarray = buildPixelRays(topChain, self.calibration, self.cameraToRobot)
            isValid, topPoints = intersectRaysWithHeight(topRays,
                                                         self.config.cameraMount,
                                                         topHeightMm)
            if np.any(isValid):
                edgeNorm: float = max(float(np.linalg.norm(edgeEnd - edgeStart)), 1e-9)
                edgeDirection: np.ndarray = (edgeEnd - edgeStart) / edgeNorm
                depthAcross: np.ndarray = np.array([-edgeDirection[1], edgeDirection[0]])
                edgeMiddle: np.ndarray = (edgeStart + edgeEnd) / 2
                if float(np.dot(depthAcross, edgeMiddle - self.cameraFloorPoint)) < 0:
                    depthAcross = -depthAcross
                behindDistances: np.ndarray = (topPoints[isValid, :2] - edgeStart) @ depthAcross
                candidate.depthMm = float(max(0.0, behindDistances.max()))

        # 2. Which side we see. Two hypotheses: a long side (edge up to 320 mm, depth 110) or an
        #    end (edge up to 110 mm, depth 320). An edge shorter than expected costs a quarter of
        #    a longer one (part of it may be hidden); a longer one or a wrong depth costs a lot.
        #    The one with the smaller relative error wins. With the far edge hidden (depth 0)
        #    the depth term is 1.0 in both, so it cancels out and only the edge decides
        edgeVector: np.ndarray = edgeEnd - edgeStart
        edgeLengthMm: float = float(np.linalg.norm(edgeVector))
        direction: np.ndarray = edgeVector / edgeLengthMm
        sideError: float = (max(0.0, edgeLengthMm - stone.lengthMm) / stone.lengthMm
                            + 0.25 * max(0.0, stone.lengthMm - edgeLengthMm) / stone.lengthMm
                            + abs(candidate.depthMm - stone.widthMm) / stone.widthMm)
        endError: float = (max(0.0, edgeLengthMm - stone.widthMm) / stone.widthMm
                           + 0.25 * max(0.0, stone.widthMm - edgeLengthMm) / stone.widthMm
                           + abs(candidate.depthMm - stone.lengthMm) / stone.lengthMm)
        isLongSide: bool = sideError <= endError

        # 3. Centre and yaw. Long side: the centre is 55 mm behind the edge. End: 160 mm behind,
        #    with the long side across the edge. The yaw is a line, not an arrow
        behindDistanceMm: float = stone.widthMm / 2 if isLongSide else stone.lengthMm / 2
        middle: np.ndarray = (edgeStart + edgeEnd) / 2
        across: np.ndarray = np.array([-direction[1], direction[0]])
        if float(np.dot(across, middle - self.cameraFloorPoint)) < 0:
            across = -across
        center: np.ndarray = middle + across * behindDistanceMm
        longDirection: np.ndarray = direction if isLongSide else across
        candidate.centerMm = (float(center[0]), float(center[1]))
        longAngleDeg: float = float(np.degrees(np.arctan2(longDirection[1], longDirection[0])))
        candidate.yawDeg = normalizeAxisAngleDeg(longAngleDeg)
        candidate.sideMatchError = min(sideError, endError)

        # 4. Height: where the ray of the highest blob pixel passes above the centre of the stone.
        #    By similar triangles, the ray climbs dz / dxy per mm it advances on the floor. A ray
        #    nearly vertical (no horizontal advance) gives no height
        rayDirection: np.ndarray = buildPixelRays(topPixel.reshape(1, 2),
                                                  self.calibration,
                                                  self.cameraToRobot)[0]
        horizontalSpeed: float = float(np.hypot(rayDirection[0], rayDirection[1]))
        candidate.heightMm = 0.0
        if horizontalSpeed >= 1e-9:
            distanceToCenter: float = float(np.linalg.norm(np.array(candidate.centerMm)
                                                           - self.cameraFloorPoint))
            candidate.heightMm = float(self.config.cameraMount.zMm
                                       + rayDirection[2] * distanceToCenter / horizontalSpeed)


# True if the segment rises more than maximumSlope times what it advances sideways.
def isSteep(firstPoint: np.ndarray, secondPoint: np.ndarray, maximumSlope: float) -> bool:
    deltaX: float = abs(float(secondPoint[0] - firstPoint[0]))
    deltaY: float = abs(float(secondPoint[1] - firstPoint[1]))
    return deltaY > maximumSlope * deltaX
