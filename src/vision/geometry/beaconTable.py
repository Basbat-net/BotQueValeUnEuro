"""Where a fixed beacon camera is, measured from the surveyed floor markers (ArUco 20-23).

Two frames share the origin (back corner of the yellow side) and X (towards blue):
- internal, right-handed with Z up: Y points away from the public, so table points have Y <= 0;
- displayed, as on the table plan: Y points towards the public. Only the maps and the user see
  this one.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from vision.common.visionConfig import CameraCalibration


# Camera pose in the internal table frame, and how much to trust it.
# Made by fitTablePose, at most one per image that locates the table (and 12 copies moved a
# little, made by floorPoints while measuring its uncertainty); the beacon map uses it to send
# pixels to the table and back.
@dataclass
class TablePose:
    # rvec and tvec of OpenCV (3 x 1): rotation as a Rodrigues vector in rad, translation in mm.
    # Together they take table points to the camera frame
    rotation: np.ndarray
    translation: np.ndarray
    calibration: CameraCalibration
    errorPx: float
    # Worst 1-sigma shift of a floor point caused by the expected corner noise of the references
    uncertaintyMm: float = 0.0

    # Table points (N x 3, mm) to pixels (N x 2), with the lens distortion.
    def project(self, points: np.ndarray) -> np.ndarray:
        pixels, _ = cv2.projectPoints(points.astype(float),
                                      self.rotation,
                                      self.translation,
                                      self.calibration.cameraMatrix,
                                      self.calibration.distCoeffs)
        return pixels.reshape(-1, 2)

    # Camera centre and one ray per pixel, both in the table frame. Rays are not normalised.
    def rays(self, pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        # 1. Pixels without lens distortion: (x / z, y / z) in the camera
        coordinates: np.ndarray = cv2.undistortPoints(pixels.astype(float).reshape(-1, 1, 2),
                                                      self.calibration.cameraMatrix,
                                                      self.calibration.distCoeffs)

        # 2. Camera to table. The camera centre is -R^T t; row vectors times R is the same as
        #    R transposed times column vectors
        rotation: np.ndarray = cv2.Rodrigues(self.rotation)[0]
        cameraRays: np.ndarray = np.column_stack((coordinates.reshape(-1, 2),
                                                  np.ones(len(pixels))))
        return (-rotation.T @ self.translation).ravel(), cameraRays @ rotation


# One section of config/beaconDemo.json: layout, simulator, evaluation or cameraLayout.
def loadProfile(section: str) -> dict:
    path: Path = Path(__file__).resolve().parents[1] / "config" / "beaconDemo.json"
    return json.loads(path.read_text(encoding="utf-8"))[section]


# Camera pose from the floor markers seen, or None if they do not give a reliable one.
# markers are ArUco markers (markerId and cornersPx); layout is loadProfile("layout").
def locateTable(markers: list, calibration: CameraCalibration, layout: dict) -> TablePose | None:
    # 1. The 4 corners of every floor marker seen, in the table and in the picture. The corners
    #    go in the order ArUco gives them (top-left, top-right, bottom-right, bottom-left),
    #    with the codes laid with their top towards internal +Y, away from the public. The
    #    internal frame has Y <= 0, hence -center[1].
    #    The same floor ID twice means a copy somewhere on the table: no way to know which is
    #    the real one
    cornerOffsets: np.ndarray = np.array([[-1, 1, 0],
                                          [1, 1, 0],
                                          [1, -1, 0],
                                          [-1, -1, 0]])
    world: list = []
    pixels: list = []
    seen: set = set()
    for marker in markers:
        key: str = str(marker.markerId)
        if key in layout["floorCenters"]:
            if key in seen:
                return None
            seen.add(key)
            center: list = layout["floorCenters"][key]
            world.extend(np.array([center[0], -center[1], 0])
                         + layout["floorMarkerSideMm"] / 2 * cornerOffsets)
            pixels.extend(marker.cornersPx)
    # solvePnP needs 2 markers (8 corners); whether 2 are enough is decided by the uncertainty
    # in fitTablePose, which in practice asks for 3
    if len(seen) < 2:
        return None

    # 2. The pose with all of them
    points: np.ndarray = np.array(world, dtype=float).reshape(-1, 4, 3)
    corners: np.ndarray = np.array(pixels, dtype=float).reshape(-1, 4, 2)
    pose: TablePose | None = fitTablePose(points, corners, calibration, layout)
    if pose is not None or len(seen) < 4:
        return pose

    # 3. A partially hidden tag can still decode with a displaced corner. With 4 tags, each one
    #    is left out in turn: only a unique consensus of three whole tags is accepted
    alternatives: list[TablePose] = []
    for index in range(len(seen)):
        keep: np.ndarray = np.arange(len(seen)) != index
        candidate: TablePose | None = fitTablePose(points[keep], corners[keep], calibration, layout)
        if candidate is not None:
            alternatives.append(candidate)
    return alternatives[0] if len(alternatives) == 1 else None


# solvePnP on the marker corners (points N x 4 x 3 in mm, corners N x 4 x 2 in px).
# Refused (None) if a corner misses, or if the pose is too uncertain to map with.
def fitTablePose(points: np.ndarray,
                 corners: np.ndarray,
                 calibration: CameraCalibration,
                 layout: dict) -> TablePose | None:
    # 1. The pose. The camera must be above the floor and every marker in front of it (the
    #    mirrored solution is not)
    points = points.reshape(-1, 3)
    corners = corners.reshape(-1, 2)
    isSolved, rotation, translation = cv2.solvePnP(points,
                                                   corners,
                                                   calibration.cameraMatrix,
                                                   calibration.distCoeffs)
    if not isSolved:
        return None
    matrix: np.ndarray = cv2.Rodrigues(rotation)[0]
    isCameraAbove: bool = (-matrix.T @ translation)[2, 0] > 0
    if not isCameraAbove or np.min((points @ matrix.T + translation.ravel())[:, 2]) <= 0:
        return None

    # 2. Reprojection error: every corner must land close to where it was seen. The same
    #    projectPoints gives the derivatives that step 3 needs
    projected, jacobian = cv2.projectPoints(points,
                                            rotation,
                                            translation,
                                            calibration.cameraMatrix,
                                            calibration.distCoeffs)
    errors: np.ndarray = np.linalg.norm(projected.reshape(-1, 2) - corners, axis=1)
    errorPx: float = float(np.sqrt(np.mean(errors**2)))
    pose: TablePose = TablePose(rotation, translation, calibration, errorPx)
    if np.max(errors) > layout["maxCalibrationErrorPx"]:
        return None

    # 3. Uncertainty of the pose. A low reprojection error is not enough: two close markers fit
    #    well and still tilt the whole table. Linear propagation: the pose covariance is
    #    noise^2 (J^T J)^-1, with J the derivative of the projected corners with respect to the
    #    6 pose numbers. A nearly singular J^T J means the pose is not fixed at all.
    #    projectPoints puts the derivatives with respect to rvec (3) and tvec (3) in the first 6
    #    columns; the rest are for the camera matrix and the distortion
    poseJacobian: np.ndarray = jacobian[:, :6]
    information: np.ndarray = poseJacobian.T @ poseJacobian
    if np.linalg.cond(information) > 1e12:
        return None
    covariance: np.ndarray = layout["cornerNoisePx"] ** 2 * np.linalg.inv(information)

    # 4. The visible part of the floor: a grid of points in front of the camera and inside the
    #    picture
    step: float = layout["uncertaintyGridMm"]
    gridX, gridY = np.meshgrid(np.arange(0, layout["widthMm"] + 1, step),
                               np.arange(0, layout["depthMm"] + 1, step))
    grid: np.ndarray = np.column_stack((gridX.ravel(), -gridY.ravel(), np.zeros(gridX.size)))
    gridPixels: np.ndarray = pose.project(grid)
    isInFront: np.ndarray = (grid @ matrix.T + pose.translation.ravel())[:, 2] > 0
    isInside: np.ndarray = (isInFront
                            & (gridPixels[:, 0] >= 0)
                            & (gridPixels[:, 0] < pose.calibration.widthPx)
                            & (gridPixels[:, 1] >= 0)
                            & (gridPixels[:, 1] < pose.calibration.heightPx))
    # A camera that sees little floor can have no grid point inside its picture
    gridPixels = gridPixels[isInside]
    if len(gridPixels) == 0:
        return None

    # 5. How each floor point moves when the pose moves: central differences, 1e-6 rad for the
    #    rotation and 1e-3 mm for the translation. For each floor point n, the einsum is the
    #    trace of D Cov D^T: var x + var y, the square of its 1-sigma shift. The worst one is
    #    the uncertainty
    derivative: np.ndarray = np.zeros((len(gridPixels), 2, 6))
    for index, delta in enumerate((1e-6, 1e-6, 1e-6, 1e-3, 1e-3, 1e-3)):
        change: np.ndarray = np.zeros(6)
        change[index] = delta
        derivative[:, :, index] = ((floorPoints(pose, gridPixels, change)
                                    - floorPoints(pose, gridPixels, -change))
                                   / (2 * delta))
    variances: np.ndarray = np.einsum("nij,jk,nik->n", derivative, covariance, derivative)
    pose.uncertaintyMm = float(np.sqrt(variances.max()))
    return pose if pose.uncertaintyMm <= layout["maxTableUncertaintyMm"] else None


# Where the rays of these pixels hit the floor (z = 0), with the pose moved by change
# (3 numbers of the rotation vector, then 3 of the translation). Returns N x 2 points in mm,
# in the internal table frame (Y <= 0).
def floorPoints(pose: TablePose, pixels: np.ndarray, change: np.ndarray) -> np.ndarray:
    moved: TablePose = TablePose(pose.rotation + change[:3].reshape(3, 1),
                                 pose.translation + change[3:].reshape(3, 1),
                                 pose.calibration,
                                 pose.errorPx)
    origin, rays = moved.rays(pixels)
    return origin[:2] + rays[:, :2] * (-origin[2] / rays[:, 2])[:, None]


# Which cells of the table (rows x cols of cellMm) are seen as floor in the picture.
# Only cells whose sampled patch looks like the known simulated floor (or its lines) are marked.
def visibleFloor(image: np.ndarray, pose: TablePose, layout: dict) -> np.ndarray:
    # 1. The grid of cells
    cell: int = layout["cellMm"]
    rows, cols = layout["depthMm"] // cell, layout["widthMm"] // cell
    yy, xx = np.indices((rows, cols))
    visible: np.ndarray = np.ones((rows, cols), dtype=bool)
    height, width = image.shape[:2]
    rotation: np.ndarray = cv2.Rodrigues(pose.rotation)[0]

    # 2. 9 samples per cell (near the corners and the centre; 5 % inwards, so a sample never
    #    falls on the border between two cells): a cell is floor only if all of them are in
    #    front of the camera, inside the picture and close to the floor or line colour
    for dx in (0.05, 0.5, 0.95):
        for dy in (0.05, 0.5, 0.95):
            points: np.ndarray = np.column_stack(((xx.ravel() + dx) * cell,
                                                  -(yy.ravel() + dy) * cell,
                                                  np.zeros(rows * cols)))
            pixels: np.ndarray = np.rint(pose.project(points)).astype(int)
            x, y = pixels.T
            isInside: np.ndarray = (((points @ rotation.T + pose.translation.ravel())[:, 2] > 0)
                                    & (x >= 0)
                                    & (x < width)
                                    & (y >= 0)
                                    & (y < height))
            # The clip only avoids reading outside the image; those samples are dropped by
            # isInside anyway
            colors: np.ndarray = image[y.clip(0, height - 1), x.clip(0, width - 1)].astype(float)
            error: np.ndarray = np.minimum(np.max(abs(colors - layout["floorBgr"]), axis=1),
                                           np.max(abs(colors - layout["lineBgr"]), axis=1))
            visible &= (isInside & (error <= layout["floorTolerance"])).reshape(rows, cols)
    return visible
