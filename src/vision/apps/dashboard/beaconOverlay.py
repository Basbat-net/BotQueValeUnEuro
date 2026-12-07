"""Draws on the beacon picture what the map used: the markers read and the count of each pile."""

import cv2
import numpy as np

from vision.apps.viewer.detectionOverlay import drawArucoDetection
from vision.apps.viewer.hudOverlay import DrawStyle, buildDrawStyle
from vision.fusion.beaconMap import BeaconObservation


def drawBeaconOverlay(image: np.ndarray, observation: BeaconObservation, layout: dict) -> np.ndarray:
    """A copy of the picture: floor markers in grey, stone markers in green, pile counts in yellow."""
    canvas: np.ndarray = image.copy()
    style: DrawStyle = buildDrawStyle(canvas.shape[1])
    if observation.markers is not None:
        drawArucoDetection(canvas, observation.markers, False, style)
    if observation.pose is None:
        return canvas
    for pile in observation.piles:
        # Mark the top of the pile, where its count can be read in the picture
        heightMm: float = pile.count * layout["boxWidthMm"]
        pixel: np.ndarray = observation.pose.project(np.array([[pile.x, -pile.y, heightMm]]))[0]
        anchor: tuple[int, int] = (int(pixel[0]), int(pixel[1]))
        cv2.drawMarker(canvas, anchor, style.warningColor, cv2.MARKER_CROSS, style.lineHeightPx, 2)
        # OpenCV fonts have no "≥"
        text: str = ("" if pile.exact else ">=") + str(pile.count)
        cv2.putText(canvas, text, (anchor[0] + style.lineHeightPx // 2, anchor[1] - style.lineHeightPx // 3),
                    cv2.FONT_HERSHEY_SIMPLEX, style.fontScale * 1.5, style.warningColor, 2, cv2.LINE_AA)
    return canvas
