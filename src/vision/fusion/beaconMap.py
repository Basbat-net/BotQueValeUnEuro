"""Fit each read stone face at a physical level, then group face evidence in table coordinates."""

from dataclasses import dataclass, field

import numpy as np

from vision.aruco.arucoStoneDetector import ArucoStoneDetector
from vision.common.detectionTypes import ArucoDetection
from vision.common.visionConfig import ArucoConfig, CameraCalibration
from vision.geometry.beaconTable import TablePose, locateTable, visibleFloor


@dataclass
class Face:
    """One read stone marker, placed in the table frame at the level that explains it best."""

    center: np.ndarray
    yaw: float
    level: int
    top: bool
    error: float


@dataclass
class Pile:
    """A pile of aligned lying stones, in the displayed table frame (Y towards the public)."""

    x: float
    y: float
    yaw: float
    # Levels with a marker read on them (0 = the stone on the floor)
    observedLevels: set[int]
    # True when nothing can be on top: the top face of the highest stone is read, or it is the last level
    exact: bool

    @property
    def count(self) -> int:
        """Stones known to be there: a stone cannot float, so every level under the highest one is full."""
        return max(self.observedLevels) + 1

    @property
    def inferredLevels(self) -> set[int]:
        """Levels under a read stone that the camera did not read."""
        return set(range(self.count)) - self.observedLevels

    @property
    def label(self) -> str:
        return ("" if self.exact else "≥") + str(self.count)


@dataclass
class BeaconObservation:
    """What one camera saw at one instant. Ready to be merged with the other beacons later."""

    cameraId: str
    timestampMs: int
    pose: TablePose | None
    piles: list[Pile] = field(default_factory=list)
    visible: np.ndarray | None = None
    # Every marker read in the picture, to draw them
    markers: ArucoDetection | None = None
    # Why there is no pose, for the user; empty when there is one
    status: str = ""


def fitFace(pixels: np.ndarray, pose: TablePose, layout: dict) -> Face | None:
    """Try top and vertical faces. Fit a square of measured size and score its image corners.

    For each level and each kind of face (top, or a side seen from above or below), the 4 corner rays
    are cut at the heights that face would have. The square of the real marker size is rebuilt there
    and projected back: the hypothesis whose corners land closest to the read ones wins.
    """
    origin, rays = pose.rays(pixels)
    if np.any(np.abs(rays[:, 2]) < 1e-8):
        return None
    side, width = layout["stoneMarkerSideMm"], layout["boxWidthMm"]
    best = None
    for level in range(layout["maxLevels"]):
        z = (level + 0.5) * width
        for direction in (0, 1, -1):
            top = direction == 0
            heights = z + (width / 2 if top else direction * side / 2 * np.array([1, 1, -1, -1]))
            scales = (heights - origin[2]) / rays[:, 2]
            if min(scales) <= 0:
                continue
            points = origin + rays * scales[:, None]
            edge = (points[1] - points[0]) + (points[2] - points[3])
            edge[2] = 0
            edge /= max(np.linalg.norm(edge), 1e-9)
            down = np.array([edge[1], -edge[0], 0]) if top else np.array([0, 0, -direction])
            normal = np.cross(down, edge)
            center = points.mean(axis=0)
            if np.dot(normal, origin - center) <= 0:
                continue
            corners = center + side / 2 * np.array([-edge - down, edge - down, edge + down, -edge + down])
            error = float(np.sqrt(np.mean(np.sum((pose.project(corners) - pixels) ** 2, axis=1))))
            if error <= layout["maxFaceErrorPx"] and (best is None or error < best.error):
                base = center - normal * width / 2
                best = Face(base[:2], float(np.degrees(np.arctan2(-edge[1], edge[0]))), level, top, error)
    return best


def groupFaces(faces: list[Face], layout: dict) -> list[Pile]:
    """Faces with the same footprint (centre and direction of the long side) are one pile."""
    groups: list[list[Face]] = []
    for face in sorted(faces, key=lambda item: item.error):
        group = next(
            (
                items
                for items in groups
                if np.linalg.norm(items[0].center - face.center) < layout["groupRadiusMm"]
                and abs((items[0].yaw - face.yaw + 90) % 180 - 90) < layout["groupYawDeg"]
            ),
            None,
        )
        if group is None:
            groups.append([face])
        else:
            group.append(face)
    piles = []
    for group in groups:
        x, y = np.median([face.center for face in group], axis=0)
        if not (0 <= x <= layout["widthMm"] and 0 <= -y <= layout["depthMm"]):
            continue
        levels: set[int] = {face.level for face in group}
        highest: int = max(levels)
        isTopSeen: bool = any(face.top and face.level == highest for face in group)
        exact: bool = highest + 1 == layout["maxLevels"] or isTopSeen
        piles.append(Pile(float(x), float(-y), group[0].yaw, levels, exact))
    return piles


class BeaconMapper:
    """Everything one beacon camera needs: its lens calibration and the surveyed table layout."""

    def __init__(self, calibration: CameraCalibration, layout: dict, marksFloor: bool = True) -> None:
        self.layout = layout
        self.calibration = calibration
        # The seen floor is found by the colours of the simulated floor: off with a real camera
        self.marksFloor = marksFloor
        self.detector = ArucoStoneDetector(ArucoConfig(markerSideMm=layout["stoneMarkerSideMm"]))

        parameters = self.detector.detector.getDetectorParameters()
        parameters.adaptiveThreshConstant = layout["markerThresholdConstant"]
        self.detector.detector.setDetectorParameters(parameters)

    def observe(self, image: np.ndarray, cameraId: str, timestampMs: int) -> BeaconObservation:
        """One image of one beacon to piles on the table. Without a reliable camera pose, no piles."""
        result = BeaconObservation(cameraId, timestampMs, None)
        expectedShape = (self.calibration.heightPx, self.calibration.widthPx, 3)
        if image.dtype != np.uint8 or image.shape != expectedShape:
            result.status = (f"image {image.shape[1] if image.ndim > 1 else 0}x{image.shape[0]}, lens calibrated at"
                             f" {self.calibration.widthPx}x{self.calibration.heightPx}: calibrate at this size")
            return result
        markers = self.detector.detect(image)
        result.markers = markers
        pose = locateTable(markers.otherMarkers, self.calibration, self.layout)
        if pose is None:
            seen = sorted({marker.markerId for marker in markers.otherMarkers
                           if str(marker.markerId) in self.layout["floorCenters"]})
            result.status = (f"floor markers read: {seen or 'none'}; the camera pose is not reliable"
                             " (at least 3 whole markers, measured where they really are)")
            return result
        result.pose = pose
        faces = [fitFace(marker.cornersPx, pose, self.layout) for marker in markers.stoneFaces]
        result.piles = groupFaces([face for face in faces if face is not None], self.layout)
        if self.marksFloor:
            result.visible = visibleFloor(image, pose, self.layout)
        return result
