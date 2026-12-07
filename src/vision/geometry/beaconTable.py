"""Where a fixed beacon camera is, measured from the surveyed floor markers (ArUco 20-23).

Two frames share the origin (back corner of the yellow side) and X (towards blue):
- internal, right-handed with Z up: Y points away from the public, so table points have Y <= 0;
- displayed, as on the table plan: Y points towards the public. Only the maps and the user see this one.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from vision.common.visionConfig import CameraCalibration


@dataclass
class TablePose:
    """Camera pose in the internal table frame, and how much to trust it."""

    rotation: np.ndarray
    translation: np.ndarray
    calibration: CameraCalibration
    errorPx: float
    # Worst 1-sigma shift of a floor point caused by the expected corner noise of the references
    uncertaintyMm: float = 0.0

    def project(self, points: np.ndarray) -> np.ndarray:
        """Table points (N x 3, mm) to pixels (N x 2)."""
        pixels, _ = cv2.projectPoints(
            points.astype(float),
            self.rotation,
            self.translation,
            self.calibration.cameraMatrix,
            self.calibration.distCoeffs,
        )
        return pixels.reshape(-1, 2)

    def rays(self, pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Camera centre and one ray per pixel, both in the table frame. Rays are not normalised."""
        coordinates: np.ndarray = cv2.undistortPoints(
            pixels.astype(float).reshape(-1, 1, 2), self.calibration.cameraMatrix, self.calibration.distCoeffs
        )
        rotation: np.ndarray = cv2.Rodrigues(self.rotation)[0]
        # Row vectors times R is the same as R transposed times column vectors: camera to table
        return (-rotation.T @ self.translation).ravel(), np.column_stack(
            (coordinates.reshape(-1, 2), np.ones(len(pixels)))
        ) @ rotation


def loadProfile(section: str) -> dict:
    """One section of config/beaconDemo.json: layout, simulator or evaluation."""
    path: Path = Path(__file__).resolve().parents[1] / "config" / "beaconDemo.json"
    return json.loads(path.read_text(encoding="utf-8"))[section]


def markerCorners(center: list, side: float) -> np.ndarray:
    """The 4 corners of a floor marker, in the order ArUco gives them, in the internal frame."""
    offsets: np.ndarray = np.array([[-1, 1, 0], [1, 1, 0], [1, -1, 0], [-1, -1, 0]])
    return np.array([center[0], -center[1], 0]) + side / 2 * offsets


def locateTable(markers: list, calibration: CameraCalibration, layout: dict) -> TablePose | None:
    """Camera pose from the floor markers seen, or None if they do not give a reliable one."""
    world, pixels, seen = [], [], set()
    for marker in markers:
        key: str = str(marker.markerId)
        if key in layout["floorCenters"]:
            # The same floor ID twice means a copy somewhere on the table: no way to know which is real
            if key in seen:
                return None
            seen.add(key)
            world.extend(markerCorners(layout["floorCenters"][key], layout["floorMarkerSideMm"]))
            pixels.extend(marker.cornersPx)
    if len(seen) < 2:
        return None
    points: np.ndarray = np.array(world, dtype=float).reshape(-1, 4, 3)
    corners: np.ndarray = np.array(pixels, dtype=float).reshape(-1, 4, 2)
    pose: TablePose | None = fitTablePose(points, corners, calibration, layout)
    if pose is not None or len(seen) < 4:
        return pose
    # A partially hidden tag can still decode with a displaced corner. Require a
    # unique consensus of at least three whole, independently identified tags.
    alternatives: list[TablePose] = []
    for index in range(len(seen)):
        keep: np.ndarray = np.arange(len(seen)) != index
        candidate: TablePose | None = fitTablePose(points[keep], corners[keep], calibration, layout)
        if candidate is not None:
            alternatives.append(candidate)
    return alternatives[0] if len(alternatives) == 1 else None


def fitTablePose(points: np.ndarray, corners: np.ndarray, calibration: CameraCalibration,
                 layout: dict) -> TablePose | None:
    """solvePnP on the marker corners. Refused if a corner misses, or if it is too uncertain to map with."""
    points = points.reshape(-1, 3)
    corners = corners.reshape(-1, 2)
    isSolved, rotation, translation = cv2.solvePnP(points, corners, calibration.cameraMatrix, calibration.distCoeffs)
    if not isSolved:
        return None
    matrix: np.ndarray = cv2.Rodrigues(rotation)[0]
    # The camera must be above the floor and every marker in front of it (the mirrored solution is not)
    if (-matrix.T @ translation)[2, 0] <= 0 or np.min((points @ matrix.T + translation.ravel())[:, 2]) <= 0:
        return None
    pose: TablePose = TablePose(rotation, translation, calibration, 0)
    errors: np.ndarray = np.linalg.norm(pose.project(points) - corners, axis=1)
    pose.errorPx = float(np.sqrt(np.mean(errors**2)))
    if np.max(errors) > layout["maxCalibrationErrorPx"]:
        return None
    # A low reprojection error is not enough: two close markers fit well and still tilt the whole table
    pose.uncertaintyMm = tableUncertaintyMm(pose, points, layout)
    return pose if pose.uncertaintyMm <= layout["maxTableUncertaintyMm"] else None


def tableUncertaintyMm(pose: TablePose, points: np.ndarray, layout: dict) -> float:
    """Worst 1-sigma error, on the visible floor, that corner noise of cornerNoisePx would cause.

    Linear propagation: the pose covariance is noise^2 (J^T J)^-1, with J the derivative of the
    projected corners with respect to the 6 pose numbers. Each floor point of a grid is then
    found again from its pixel with the pose moved a little, to see how the covariance moves it.
    """
    _, jacobian = cv2.projectPoints(points, pose.rotation, pose.translation,
                                    pose.calibration.cameraMatrix, pose.calibration.distCoeffs)
    poseJacobian: np.ndarray = jacobian[:, :6]
    information: np.ndarray = poseJacobian.T @ poseJacobian
    if np.linalg.cond(information) > 1e12:
        return float("inf")
    covariance: np.ndarray = layout["cornerNoisePx"] ** 2 * np.linalg.inv(information)
    step: float = layout["uncertaintyGridMm"]
    gridX, gridY = np.meshgrid(np.arange(0, layout["widthMm"] + 1, step), np.arange(0, layout["depthMm"] + 1, step))
    grid: np.ndarray = np.column_stack((gridX.ravel(), -gridY.ravel(), np.zeros(gridX.size)))
    pixels: np.ndarray = pose.project(grid)
    rotation: np.ndarray = cv2.Rodrigues(pose.rotation)[0]
    inFront: np.ndarray = (grid @ rotation.T + pose.translation.ravel())[:, 2] > 0
    inside: np.ndarray = inFront & (pixels[:, 0] >= 0) & (pixels[:, 0] < pose.calibration.widthPx) \
        & (pixels[:, 1] >= 0) & (pixels[:, 1] < pose.calibration.heightPx)
    pixels = pixels[inside]
    if len(pixels) == 0:
        return float("inf")
    # Central differences: 1e-6 rad for the rotation, 1e-3 mm for the translation
    derivative: np.ndarray = np.zeros((len(pixels), 2, 6))
    for index, delta in enumerate((1e-6, 1e-6, 1e-6, 1e-3, 1e-3, 1e-3)):
        change: np.ndarray = np.zeros(6)
        change[index] = delta
        derivative[:, :, index] = (floorPoints(pose, pixels, change) - floorPoints(pose, pixels, -change)) / (2 * delta)
    variances: np.ndarray = np.einsum("nij,jk,nik->n", derivative, covariance, derivative)
    return float(np.sqrt(variances.max()))


def floorPoints(pose: TablePose, pixels: np.ndarray, change: np.ndarray) -> np.ndarray:
    """Where the rays of these pixels hit the floor (z = 0), with the pose moved by change (rvec, tvec)."""
    moved: TablePose = TablePose(pose.rotation + change[:3].reshape(3, 1), pose.translation + change[3:].reshape(3, 1),
                                 pose.calibration, pose.errorPx)
    origin, rays = moved.rays(pixels)
    return origin[:2] + rays[:, :2] * (-origin[2] / rays[:, 2])[:, None]


def visibleFloor(image: np.ndarray, pose: TablePose, layout: dict) -> np.ndarray:
    """Only mark cells whose sampled patch looks like the known simulated floor."""
    cell: int = layout["cellMm"]
    rows, cols = layout["depthMm"] // cell, layout["widthMm"] // cell
    yy, xx = np.indices((rows, cols))
    visible: np.ndarray = np.ones((rows, cols), dtype=bool)
    height, width = image.shape[:2]
    rotation: np.ndarray = cv2.Rodrigues(pose.rotation)[0]
    # 9 samples per cell (corners and centre): a cell is floor only if all of them look like floor
    for dx in (0.05, 0.5, 0.95):
        for dy in (0.05, 0.5, 0.95):
            points = np.column_stack(((xx.ravel() + dx) * cell, -(yy.ravel() + dy) * cell, np.zeros(rows * cols)))
            pixels = np.rint(pose.project(points)).astype(int)
            x, y = pixels.T
            inside = (
                ((points @ rotation.T + pose.translation.ravel())[:, 2] > 0)
                & (x >= 0)
                & (x < width)
                & (y >= 0)
                & (y < height)
            )
            colors = image[y.clip(0, height - 1), x.clip(0, width - 1)].astype(float)
            error = np.minimum(
                np.max(abs(colors - layout["floorBgr"]), axis=1), np.max(abs(colors - layout["lineBgr"]), axis=1)
            )
            visible &= (inside & (error <= layout["floorTolerance"])).reshape(rows, cols)
    return visible
