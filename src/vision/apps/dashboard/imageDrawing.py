"""What the dashboard draws on a picture with OpenCV: detections, stones and the debug views.

- ArUco: stone markers in green, other IDs in grey and, if asked, the rejected squares in red.
- Colour: accepted blobs in orange with their score; if asked, the rejected ones in red with why.
- Stones: each one the black box believes in, as a wire box. If it sits on the real box, the pose,
  the calibration and the camera mount are all right; if it floats or turns, one of them is wrong.
  Colour by source: green ArUco, orange colour, cyan both.
The texts are plain ASCII: the OpenCV fonts cannot draw accents or symbols.
"""

from dataclasses import dataclass

import cv2
import numpy as np

from vision.apps.dashboard.dashboardPipeline import ViewerFrame, ViewerMode, ViewerState
from vision.common.detectionTypes import ArucoDetection, ArucoMarker, ColorCandidate
from vision.common.visionTypes import DetectionSource
from vision.geometry.poseTransforms import listBoxEdges


# Colours (in BGR order, as OpenCV uses them) and sizes of the drawings, in one place.
# Created by buildDrawStyle, once per drawn picture.
@dataclass
class DrawStyle:
    fontScale: float = 0.5
    lineHeightPx: int = 22
    textColor: tuple[int, int, int] = (255, 255, 255)
    barColor: tuple[int, int, int] = (30, 30, 30)
    goodColor: tuple[int, int, int] = (80, 220, 80)
    warningColor: tuple[int, int, int] = (0, 170, 255)
    errorColor: tuple[int, int, int] = (60, 60, 255)
    neutralColor: tuple[int, int, int] = (170, 170, 170)
    # The first corner of a marker (top-left of the printed code), to see how it reads the rotation
    cornerZeroColor: tuple[int, int, int] = (255, 0, 255)
    # Stones by source: ArUco uses goodColor, colour only is orange, both detectors is cyan
    colorStoneColor: tuple[int, int, int] = (0, 140, 255)
    bothColor: tuple[int, int, int] = (230, 200, 0)


# The style for a picture this wide: the text grows with the image, so it reads the same at 640
# and at 1280 px wide.
def buildDrawStyle(imageWidthPx: int) -> DrawStyle:
    referenceWidthPx: int = 1280
    referenceFontScale: float = 0.6
    minimumFontScale: float = 0.45
    fontScale: float = max(minimumFontScale, referenceFontScale * imageWidthPx / referenceWidthPx)
    # A Hershey letter is about 22 px high at scale 1: the line leaves some room around it
    return DrawStyle(fontScale=fontScale, lineHeightPx=int(40 * fontScale))


# Writes text on a dark box, so it can be read over any background. origin is the bottom-left.
def putBoxedText(image: np.ndarray,
                 text: str,
                 origin: tuple[int, int],
                 color: tuple[int, int, int],
                 style: DrawStyle) -> None:
    # 1. The size of the text, to fit the box round it
    font: int = cv2.FONT_HERSHEY_SIMPLEX
    paddingPx: int = 2
    (textWidthPx, textHeightPx), baselinePx = cv2.getTextSize(text, font, style.fontScale, 1)

    # 2. The box, then the text on it
    topLeft: tuple[int, int] = (origin[0] - paddingPx, origin[1] - textHeightPx - paddingPx)
    bottomRight: tuple[int, int] = (origin[0] + textWidthPx + paddingPx, origin[1] + baselinePx)
    cv2.rectangle(image, topLeft, bottomRight, style.barColor, cv2.FILLED)
    cv2.putText(image, text, origin, font, style.fontScale, color, 1, cv2.LINE_AA)


# Stone markers in green, other IDs in grey and, if asked, the rejected squares in red.
# Used by the camera view and by the beacon picture.
def drawArucoDetection(image: np.ndarray,
                       detection: ArucoDetection,
                       showRejected: bool,
                       style: DrawStyle) -> None:
    # 1. What ArUco threw away, in thin red lines under the rest
    if showRejected:
        for cornersPx in detection.rejectedCornersPx:
            cv2.polylines(image,
                          [np.round(cornersPx).astype(np.int32)],
                          True,
                          style.errorColor,
                          1,
                          cv2.LINE_AA)

    # 2. The markers with other IDs (the floor ones, for example), then the stone markers
    for marker in detection.otherMarkers:
        drawMarker(image, marker, style.neutralColor, f"id {marker.markerId}", style)
    for marker in detection.stoneFaces:
        label: str = f"{marker.markerId} | {marker.sidePx:.0f} px"
        drawMarker(image, marker, style.goodColor, label, style)


# Outline, first corner, center and a label above the marker.
def drawMarker(image: np.ndarray,
               marker: ArucoMarker,
               color: tuple[int, int, int],
               label: str,
               style: DrawStyle) -> None:
    # 1. Outline, corner 0 and centre. Corner 0 is the top-left of the printed code: if the code
    #    is upside down, it is not top-left on screen. The dot and the cross grow with the text,
    #    but never below 3 and 6 px, so they can still be seen
    cornersPx: np.ndarray = np.round(marker.cornersPx).astype(np.int32)
    centerPx: tuple[int, int] = (round(marker.centerPx[0]), round(marker.centerPx[1]))
    cv2.polylines(image, [cornersPx], True, color, 2, cv2.LINE_AA)
    cornerZero: tuple[int, int] = (int(cornersPx[0][0]), int(cornersPx[0][1]))
    cv2.circle(image,
               cornerZero,
               max(3, style.lineHeightPx // 4),
               style.cornerZeroColor,
               cv2.FILLED,
               cv2.LINE_AA)
    cv2.drawMarker(image,
                   centerPx,
                   color,
                   cv2.MARKER_CROSS,
                   max(6, style.lineHeightPx // 2),
                   1,
                   cv2.LINE_AA)

    # 2. Label just above the highest corner, but never out of the image
    labelX: int = int(cornersPx[:, 0].min())
    labelY: int = max(style.lineHeightPx, int(cornersPx[:, 1].min()) - style.lineHeightPx // 3)
    putBoxedText(image, label, (labelX, labelY), color, style)


# Outline of a colour blob, its centre and a label under its lowest point.
def drawCandidate(image: np.ndarray,
                  candidate: ColorCandidate,
                  color: tuple[int, int, int],
                  label: str,
                  style: DrawStyle) -> None:
    # 1. Outline and centre. polylines wants the points as an N x 1 x 2 array of integers; the
    #    cross never below 6 px
    contour: np.ndarray = candidate.contourPx.reshape(-1, 1, 2).astype(np.int32)
    cv2.polylines(image, [contour], True, color, 2, cv2.LINE_AA)
    centerPx: tuple[int, int] = (round(candidate.centerPx[0]), round(candidate.centerPx[1]))
    cv2.drawMarker(image,
                   centerPx,
                   color,
                   cv2.MARKER_TILTED_CROSS,
                   max(6, style.lineHeightPx // 2),
                   1,
                   cv2.LINE_AA)

    # 2. Label under the lowest point, but never out of the image (4 px above the bottom edge)
    labelX: int = int(candidate.contourPx[:, 0].min())
    labelY: int = min(image.shape[0] - 4, int(candidate.contourPx[:, 1].max()) + style.lineHeightPx)
    putBoxedText(image, label, (labelX, labelY), color, style)


# A new picture: the image (or a debug view of it) with what the detectors found and the stones.
def drawDetections(image: np.ndarray, frame: ViewerFrame, state: ViewerState) -> np.ndarray:
    # 1. The picture to draw on
    style: DrawStyle = buildDrawStyle(image.shape[1])
    viewName: str = ""
    if state.showMask:
        # The picture darkened, with the pixels taken as cardboard (or label) painted orange on top
        mask: np.ndarray = frame.details.color.maskPx
        canvas: np.ndarray = image.copy()
        # The mask is empty when the colour detector did not run (ArUco only mode)
        if mask.shape[:2] == image.shape[:2]:
            darkened: np.ndarray = (image * 0.35).astype(np.uint8)
            painted: np.ndarray = darkened.copy()
            painted[mask > 0] = style.colorStoneColor
            canvas = cv2.addWeighted(painted, 0.6, darkened, 0.4, 0)
        viewName = "mask view: what color takes as cardboard (m to go back)"
    elif state.showThreshold:
        # About the black and white image where ArUco looks for squares (dark parts become white).
        # OpenCV tries several window sizes (adaptiveThreshWinSizeMin to Max): this shows the
        # second one, with the defaults of the detector. The window must be odd: | 1 rounds it up.
        # With little light or reflections, the black border of the code breaks here and the
        # code is lost
        parameters: cv2.aruco.DetectorParameters = cv2.aruco.DetectorParameters()
        secondWindowPx: int = (parameters.adaptiveThreshWinSizeMin
                               + parameters.adaptiveThreshWinSizeStep)
        windowSizePx: int = min(secondWindowPx, parameters.adaptiveThreshWinSizeMax)
        windowSizePx = windowSizePx | 1
        grayImage: np.ndarray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        binaryImage: np.ndarray = cv2.adaptiveThreshold(grayImage,
                                                        255,
                                                        cv2.ADAPTIVE_THRESH_MEAN_C,
                                                        cv2.THRESH_BINARY_INV,
                                                        windowSizePx,
                                                        parameters.adaptiveThreshConstant)
        # Back to 3 channels, so the coloured drawings can go on top
        canvas = cv2.cvtColor(binaryImage, cv2.COLOR_GRAY2BGR)
        viewName = "threshold view (approx.): t to go back"
    else:
        canvas = image.copy()

    # 2. The name of the debug view, at the bottom left
    if viewName != "":
        putBoxedText(canvas,
                     viewName,
                     (style.lineHeightPx // 2, image.shape[0] - style.lineHeightPx // 2),
                     style.warningColor,
                     style)

    # 3. Colour blobs: accepted in orange with their score (and the levels of a pile); with
    #    showRejected, the rejected ones in red with the reason
    if state.mode in (ViewerMode.COLOR, ViewerMode.BOTH):
        if state.showRejected:
            for candidate in frame.details.color.rejected:
                drawCandidate(canvas,
                              candidate,
                              style.errorColor,
                              f"no: {candidate.rejectReason}",
                              style)
        for candidate in frame.details.color.candidates:
            pileText: str = f" pile {candidate.stackLevels}" if candidate.stackLevels > 1 else ""
            drawCandidate(canvas,
                          candidate,
                          style.colorStoneColor,
                          f"color {candidate.score:.2f}{pileText}",
                          style)

    # 4. ArUco markers
    if state.mode in (ViewerMode.ARUCO, ViewerMode.BOTH):
        drawArucoDetection(canvas, frame.details.aruco, state.showRejected, style)

    # 5. Every stone as 12 edges, with a label: source, x and y (mm), yaw (a standing stone has
    #    none), confidence and, only for a stacked stone, its level (0 is the floor). A stone
    #    behind the camera cannot be drawn on the picture
    sourceColors: dict[DetectionSource, tuple[int, int, int]] = {
        DetectionSource.ARUCO: style.goodColor,
        DetectionSource.COLOR: style.colorStoneColor,
        DetectionSource.BOTH: style.bothColor,
    }
    edges: list[tuple[int, int]] = listBoxEdges()
    for projected in frame.projectedStones:
        if not projected.isInFront:
            continue
        color: tuple[int, int, int] = sourceColors[projected.stone.source]
        cornersPx: np.ndarray = np.round(projected.cornersPx).astype(np.int32)
        for firstCorner, secondCorner in edges:
            cv2.line(canvas,
                     tuple(int(value) for value in cornersPx[firstCorner]),
                     tuple(int(value) for value in cornersPx[secondCorner]),
                     color,
                     2,
                     cv2.LINE_AA)

        # The label, just above the highest corner of the box but never out of the picture
        stone = projected.stone
        yawText: str = f"{stone.yawDeg:+.0f}deg" if stone.isYawDefined else "standing"
        levelText: str = f" L{stone.level}" if stone.level > 0 else ""
        label: str = (f"{stone.source.name} x{stone.centerMm[0]:.0f} y{stone.centerMm[1]:.0f} "
                      f"{yawText} {stone.confidence:.0%}{levelText}")
        labelX: int = max(0, int(cornersPx[:, 0].min()))
        labelY: int = max(style.lineHeightPx, int(cornersPx[:, 1].min()) - style.lineHeightPx // 3)
        putBoxedText(canvas, label, (labelX, labelY), color, style)
    return canvas
