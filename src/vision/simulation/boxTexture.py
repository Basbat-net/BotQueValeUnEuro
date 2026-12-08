"""Pictures of the faces of a stone and the boxes placed in a synthetic scene.

The large faces are kraft cardboard with a white label and the ArUco 13 in the middle,
oriented as in Figure 5 of the rules: the x axis of the code along the 320 mm side.
simulation/ is there for the tests and the demo, so a function that only the tests use
(buildStandingBox) is still its public interface.
"""

import math
from dataclasses import dataclass, field

import cv2
import numpy as np


# The three kinds of faces of a stone, at pxPerMm pixels per millimetre.
# Created once per scene set-up or beacon simulator, by buildStoneTextures.
@dataclass
class StoneTextures:
    labelledFace: np.ndarray
    # The same face with something grey over the code: it cannot be read
    coveredFace: np.ndarray
    endFace: np.ndarray
    pxPerMm: float


# One stone in the scene. rotation columns = box axes in the world (x along the 320 mm side).
# Created by buildLyingBox or buildStandingBox, once per stone and picture.
@dataclass
class SceneBox:
    centerMm: np.ndarray
    rotation: np.ndarray
    isMarkerCovered: bool = False
    # Sizes of the box: length along its x axis, and the square side of the other two
    lengthMm: float = 320.0
    widthMm: float = 110.0
    tags: list[str] = field(default_factory=list)


# Brown cardboard with a little noise and the faint stripes of the corrugation.
def buildKraftTexture(widthPx: int,
                      heightPx: int,
                      randomGenerator: np.random.Generator) -> np.ndarray:
    # Kraft brown in BGR order, the one OpenCV uses. The noise and the stripes have one channel, so
    # they change B, G and R alike: lighter or darker brown, never another colour. 0.9 rad per
    # pixel sets how close the stripes are
    kraftColor: np.ndarray = np.array([105.0, 150.0, 192.0])
    noise: np.ndarray = randomGenerator.normal(0.0, 5.0, (heightPx, widthPx, 1))
    stripes: np.ndarray = 4.0 * np.sin(np.arange(widthPx) * 0.9)[np.newaxis, :, np.newaxis]
    return np.clip(kraftColor + noise + stripes, 0, 255).astype(np.uint8)


# Draws the faces of a 320 x 110 x 110 mm stone. The code is a 4x4 ArUco (DICT_4X4_50).
def buildStoneTextures(markerSideMm: float,
                       labelSideMm: float,
                       markerId: int,
                       pxPerMm: float,
                       randomGenerator: np.random.Generator) -> StoneTextures:
    # 1. Large face: cardboard and a white label in the middle (as big as the face at most)
    lengthMm: float = 320.0
    widthMm: float = 110.0
    lengthPx: int = round(lengthMm * pxPerMm)
    widthPx: int = round(widthMm * pxPerMm)
    labelledFace: np.ndarray = buildKraftTexture(lengthPx, widthPx, randomGenerator)
    labelPx: int = min(round(labelSideMm * pxPerMm), widthPx)
    markerPx: int = round(markerSideMm * pxPerMm)
    labelLeft: int = (lengthPx - labelPx) // 2
    labelTop: int = (widthPx - labelPx) // 2
    labelledFace[labelTop : labelTop + labelPx, labelLeft : labelLeft + labelPx] = 245

    # 2. The code in the middle of the label (grey picture copied into the 3 colour channels)
    dictionary: cv2.aruco.Dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    marker: np.ndarray = cv2.aruco.generateImageMarker(dictionary, markerId, markerPx)
    markerLeft: int = (lengthPx - markerPx) // 2
    markerTop: int = (widthPx - markerPx) // 2
    markerRows: slice = slice(markerTop, markerTop + markerPx)
    labelledFace[markerRows, markerLeft : markerLeft + markerPx] = marker[:, :, np.newaxis]

    # 3. The covered face: a grey hand-sized patch over most of the code
    coveredFace: np.ndarray = labelledFace.copy()
    coverMarginPx: int = markerPx // 8
    coveredFace[markerTop - coverMarginPx : markerTop + markerPx + coverMarginPx,
                markerLeft + markerPx // 4 : markerLeft + markerPx + coverMarginPx] = (90, 90, 100)

    # 4. The square ends: plain cardboard
    endFace: np.ndarray = buildKraftTexture(widthPx, widthPx, randomGenerator)
    return StoneTextures(labelledFace, coveredFace, endFace, pxPerMm)


# A stone lying on the floor (level 0) or on top of others: long side horizontal, turned yawDeg.
def buildLyingBox(xMm: float,
                  yMm: float,
                  yawDeg: float,
                  level: int = 0,
                  isMarkerCovered: bool = False) -> SceneBox:
    # 1. Axes: long side turned yawDeg, the side across it, and up
    yaw: float = math.radians(yawDeg)
    longAxis: np.ndarray = np.array([math.cos(yaw), math.sin(yaw), 0.0])
    sideAxis: np.ndarray = np.array([-math.sin(yaw), math.cos(yaw), 0.0])
    upAxis: np.ndarray = np.array([0.0, 0.0, 1.0])

    # 2. Centre: half a box above the floor, plus one box per level below it
    centerMm: np.ndarray = np.array([xMm, yMm, 55.0 + 110.0 * level])
    return SceneBox(centerMm, np.column_stack([longAxis, sideAxis, upAxis]), isMarkerCovered)


# A stone standing on one of its small faces: long side vertical, its centre half a length up.
def buildStandingBox(xMm: float, yMm: float, yawDeg: float) -> SceneBox:
    yaw: float = math.radians(yawDeg)
    longAxis: np.ndarray = np.array([0.0, 0.0, 1.0])
    sideAxis: np.ndarray = np.array([math.cos(yaw), math.sin(yaw), 0.0])
    rotation: np.ndarray = np.column_stack([longAxis, sideAxis, np.cross(longAxis, sideAxis)])
    return SceneBox(np.array([xMm, yMm, 160.0]), rotation)


# The 6 faces of a box: (4 corners in the world, outward normal, kind of face).
# The corners follow the picture of the face: top-left, top-right, bottom-right, bottom-left.
# Along the picture width goes the axis a; down the picture goes b = a x normal, so the printed
# code keeps its x axis on a and its z axis on the outward normal, as a real printed label does.
def buildBoxFaces(box: SceneBox) -> list[tuple[np.ndarray, np.ndarray, str]]:
    # 1. The 4 large faces, along the long side
    faces: list[tuple[np.ndarray, np.ndarray, str]] = []
    halfLength: float = box.lengthMm / 2
    halfWidth: float = box.widthMm / 2
    longAxis, sideAxis, thirdAxis = box.rotation[:, 0], box.rotation[:, 1], box.rotation[:, 2]
    largeFaceKind: str = "covered" if box.isMarkerCovered else "labelled"
    for normal in (sideAxis, -sideAxis, thirdAxis, -thirdAxis):
        faceCenter: np.ndarray = box.centerMm + normal * halfWidth
        downAxis: np.ndarray = np.cross(longAxis, normal)
        corners: np.ndarray = buildFaceCorners(faceCenter,
                                               longAxis * halfLength,
                                               downAxis * halfWidth)
        faces.append((corners, normal, largeFaceKind))

    # 2. The 2 square ends
    for normal in (longAxis, -longAxis):
        faceCenter = box.centerMm + normal * halfLength
        downAxis = np.cross(sideAxis, normal)
        corners = buildFaceCorners(faceCenter, sideAxis * halfWidth, downAxis * halfWidth)
        faces.append((corners, normal, "end"))
    return faces


# 4 x 3 corners: top-left, top-right, bottom-right, bottom-left of the face picture.
def buildFaceCorners(faceCenter: np.ndarray,
                     halfAcross: np.ndarray,
                     halfDown: np.ndarray) -> np.ndarray:
    return np.array([faceCenter - halfAcross - halfDown,
                     faceCenter + halfAcross - halfDown,
                     faceCenter + halfAcross + halfDown,
                     faceCenter - halfAcross + halfDown])
