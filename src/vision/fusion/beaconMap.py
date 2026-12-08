"""Piles of stones on the table, from the stone faces that a fixed beacon camera reads.

1. The camera pose on the table comes from the surveyed floor markers (geometry/beaconTable.py).
2. Each stone marker read is fitted at the physical level and kind of face that explain it best.
3. Faces with the same footprint are one pile; a stone cannot float, so every level under the
   highest face read is full.
Not part of the contract: BeaconObservation stays inside the module until the team agrees how
the robot receives it.
"""

from dataclasses import dataclass, field

import numpy as np

from vision.aruco.arucoStoneDetector import ArucoStoneDetector
from vision.common.detectionTypes import ArucoDetection
from vision.common.visionConfig import ArucoConfig, CameraCalibration
from vision.geometry.beaconTable import TablePose, locateTable, visibleFloor


# One read stone marker, placed at the level that explains it best. center is the centre of
# the base of its stone in the internal table frame (mm, Y <= 0); yaw is already in the
# displayed frame (degrees); error is the RMS distance of the refitted corners (px).
# Made by BeaconMapper.observe, at most one per marker, only to build the piles.
@dataclass
class Face:
    center: np.ndarray
    yaw: float
    level: int
    top: bool
    error: float


# A pile of aligned lying stones, in the displayed table frame (Y towards the public).
# Made by BeaconMapper.observe, one per pile found in each image; the dashboard, the
# evaluation and the simulator read it.
@dataclass
class Pile:
    x: float
    y: float
    yaw: float
    # Levels with a marker read on them (0 = the stone on the floor)
    observedLevels: set[int]
    # True when nothing can be on top: the top face of the highest stone is read, or it is the
    # last level
    exact: bool

    # Stones known to be there: a stone cannot float, so every level under the highest one is
    # full.
    @property
    def count(self) -> int:
        return max(self.observedLevels) + 1

    # Levels under a read stone that the camera did not read.
    @property
    def inferredLevels(self) -> set[int]:
        return set(range(self.count)) - self.observedLevels

    # The number to show: "≥3" when there could be more stones on top.
    @property
    def label(self) -> str:
        return ("" if self.exact else "≥") + str(self.count)


# What one camera saw at one instant. Ready to be merged with the other beacons later.
# Made by BeaconMapper.observe, one per image.
@dataclass
class BeaconObservation:
    cameraId: str
    timestampMs: int
    pose: TablePose | None
    piles: list[Pile] = field(default_factory=list)
    # Floor cells seen by the camera (rows x cols of booleans), or None if not computed
    visible: np.ndarray | None = None
    # Every marker read in the picture, to draw them
    markers: ArucoDetection | None = None
    # Why there is no pose, for the user; empty when there is one
    status: str = ""


# Turns the images of one beacon camera into piles on the table, with its lens calibration and
# the surveyed table layout. Created once per beacon camera, by the dashboard and the
# evaluation app.
class BeaconMapper:

    # Keeps the calibration and the layout and sets up its ArUco detector. marksFloor: find the
    # floor seen by the camera. It works with the colours of the simulated floor, so it is off
    # with a real camera.
    def __init__(self,
                 calibration: CameraCalibration,
                 layout: dict,
                 marksFloor: bool = True) -> None:
        # 1. Layout, calibration and options
        self.layout: dict = layout
        self.calibration: CameraCalibration = calibration
        self.marksFloor: bool = marksFloor

        # 2. The ArUco detector, with the threshold of the beacon pictures (seen from far, the
        #    markers are small and need a softer threshold). It only finds the corners: it has no
        #    calibration, so the marker size of its config is not used (step 3 uses the layout one)
        self.detector: ArucoStoneDetector = ArucoStoneDetector(ArucoConfig())
        parameters = self.detector.detector.getDetectorParameters()
        parameters.adaptiveThreshConstant = layout["markerThresholdConstant"]
        self.detector.detector.setDetectorParameters(parameters)

    # One image of one beacon to piles on the table. Without a reliable camera pose, no piles,
    # and status says why.
    def observe(self, image: np.ndarray, cameraId: str, timestampMs: int) -> BeaconObservation:
        layout: dict = self.layout

        # 1. The image must have the size the lens was calibrated at
        result: BeaconObservation = BeaconObservation(cameraId, timestampMs, None)
        expectedShape: tuple = (self.calibration.heightPx, self.calibration.widthPx, 3)
        if image.dtype != np.uint8 or image.shape != expectedShape:
            imageWidth: int = image.shape[1] if image.ndim > 1 else 0
            result.status = (f"image {imageWidth}x{image.shape[0]}, lens calibrated at"
                             f" {self.calibration.widthPx}x{self.calibration.heightPx}:"
                             " calibrate at this size")
            return result

        # 2. The camera pose, from the floor markers
        markers: ArucoDetection = self.detector.detect(image)
        result.markers = markers
        pose: TablePose | None = locateTable(markers.otherMarkers, self.calibration, layout)
        if pose is None:
            seen: list[int] = sorted({marker.markerId for marker in markers.otherMarkers
                                      if str(marker.markerId) in layout["floorCenters"]})
            result.status = (f"floor markers read: {seen or 'none'}; the camera pose is not"
                             " reliable (at least 3 whole markers, measured where they really"
                             " are)")
            return result
        result.pose = pose

        # 3. Each stone marker as a face (steps 4 to 6 run for each level and kind of face). For
        #    each level and each kind of face (top, or a side with the code upright or upside down),
        #    the 4 corner rays are cut at the heights that face would have. The square of the real
        #    marker size is rebuilt there and projected back: the hypothesis whose corners land
        #    closest to the read ones wins. A ray nearly horizontal never reaches those heights
        side: float = layout["stoneMarkerSideMm"]
        width: float = layout["boxWidthMm"]
        faces: list[Face] = []
        for marker in markers.stoneFaces:
            pixels: np.ndarray = marker.cornersPx
            origin, rays = pose.rays(pixels)
            if np.any(np.abs(rays[:, 2]) < 1e-8):
                continue
            best: Face | None = None
            for level in range(layout["maxLevels"]):
                levelCenterZ: float = (level + 0.5) * width
                for direction in (0, 1, -1):
                    # 4. Heights of the 4 corners: the top face is half a width above the
                    #    centre; on a side the corners 0, 1 of the code are up and 2, 3 down
                    #    (direction 1: code upright; -1: code upside down). Scales <= 0 are
                    #    behind the camera
                    top: bool = direction == 0
                    heights = levelCenterZ + (width / 2 if top
                                              else direction * side / 2 * np.array([1, 1, -1, -1]))
                    scales: np.ndarray = (heights - origin[2]) / rays[:, 2]
                    if min(scales) <= 0:
                        continue

                    # 5. The face frame: edge along the top of the marker (made horizontal),
                    #    down along the face and normal out of it. On the top face, down is
                    #    edge turned 90 degrees in XY, so down x edge points up (+Z). On a side,
                    #    down is -Z with the code upright (direction 1) and +Z upside down (-1).
                    #    The face must look at the camera. edge adds the top and bottom sides of the
                    #    code, which point the same way, so it is never 0
                    points: np.ndarray = origin + rays * scales[:, None]
                    edge: np.ndarray = (points[1] - points[0]) + (points[2] - points[3])
                    edge[2] = 0
                    edge /= np.linalg.norm(edge)
                    down: np.ndarray = (np.array([edge[1], -edge[0], 0]) if top
                                        else np.array([0, 0, -direction]))
                    normal: np.ndarray = np.cross(down, edge)
                    center: np.ndarray = points.mean(axis=0)
                    if np.dot(normal, origin - center) <= 0:
                        continue

                    # 6. The square of the real size, projected back: RMS distance to the read
                    #    corners. The stone centre is half a width behind the face. The yaw
                    #    uses -edge[1]: it is given in the displayed frame (Y towards the public)
                    corners: np.ndarray = center + side / 2 * np.array([-edge - down,
                                                                        edge - down,
                                                                        edge + down,
                                                                        -edge + down])
                    squaredGaps: np.ndarray = np.sum((pose.project(corners) - pixels) ** 2, axis=1)
                    error: float = float(np.sqrt(np.mean(squaredGaps)))
                    if error <= layout["maxFaceErrorPx"] and (best is None or error < best.error):
                        base: np.ndarray = center - normal * width / 2
                        yawDeg: float = float(np.degrees(np.arctan2(-edge[1], edge[0])))
                        best = Face(base[:2], yawDeg, level, top, error)
            if best is not None:
                faces.append(best)

        # 7. Faces with the same footprint (centre closer than groupRadiusMm and the same
        #    direction of the long side, taken as a line) are one pile. The best fitted face
        #    of each group leads it
        groups: list[list[Face]] = []
        for face in sorted(faces, key=lambda item: item.error):
            matchingGroup: list[Face] | None = None
            for group in groups:
                isClose: bool = (np.linalg.norm(group[0].center - face.center)
                                 < layout["groupRadiusMm"])
                yawGapDeg: float = abs((group[0].yaw - face.yaw + 90) % 180 - 90)
                if isClose and yawGapDeg < layout["groupYawDeg"]:
                    matchingGroup = group
                    break
            if matchingGroup is None:
                groups.append([face])
            else:
                matchingGroup.append(face)

        # 8. One pile per group, at the median of its faces, if it is on the table (internal Y
        #    is negative). It is exact when its top face is read or it reaches the last level
        for group in groups:
            x, y = np.median([face.center for face in group], axis=0)
            if not (0 <= x <= layout["widthMm"] and 0 <= -y <= layout["depthMm"]):
                continue
            levels: set[int] = {face.level for face in group}
            highest: int = max(levels)
            isTopSeen: bool = any(face.top and face.level == highest for face in group)
            exact: bool = highest + 1 == layout["maxLevels"] or isTopSeen
            result.piles.append(Pile(float(x), float(-y), group[0].yaw, levels, exact))

        # 9. The floor seen by the camera, only with the simulated floor
        if self.marksFloor:
            result.visible = visibleFloor(image, pose, layout)
        return result
