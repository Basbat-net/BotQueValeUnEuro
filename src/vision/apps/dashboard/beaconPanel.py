"""One fixed camera and its surveyed 2D map, with selectable pile footprints.

On the beacon picture it draws what the map used: the markers read and the count of each pile.
"""

import cv2
import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from vision.apps.dashboard.dashboardStyle import DashboardColors
from vision.apps.dashboard.imageDrawing import DrawStyle, buildDrawStyle, drawArucoDetection
from vision.fusion.beaconMap import BeaconObservation, Pile


# Beacon picture on the left, table map on the right; clicking a pile shows where it is. Created
# by each beacon session.
class BeaconPanel:
    # The window, its toolbar and the two views, still empty. isLive: a real webcam (no scenes to
    # choose, no seen floor).
    def __init__(self, layout: dict, isLive: bool = False) -> None:
        # 1. The window and the toolbar. A camera has no scenes to choose
        self.layout: dict = layout
        self.isLive: bool = isLive
        source: str = "webcam" if isLive else "simulated webcam"
        self.window: QtWidgets.QMainWindow = QtWidgets.QMainWindow()
        self.window.setWindowTitle(f"Beacon 1 · {source}")
        self.window.resize(1250, 620)
        toolbar = self.window.addToolBar("Vision")
        self.robotAction: QtGui.QAction = toolbar.addAction("Robot view")
        sceneLabel = toolbar.addWidget(QtWidgets.QLabel("  Beacon 1 · Scene  "))
        self.selector: QtWidgets.QComboBox = QtWidgets.QComboBox()
        sceneSelector = toolbar.addWidget(self.selector)
        sceneLabel.setVisible(not isLive)
        sceneSelector.setVisible(not isLive)

        # 2. The picture of the beacon, without axes. row-major: numpy images are (row, column),
        #    as OpenCV gives them, not transposed
        views = QtWidgets.QSplitter()
        self.window.setCentralWidget(views)
        camera = pg.PlotWidget(title=f"Beacon 1 · {source}")
        camera.setAspectLocked(True)
        camera.invertY(True)
        camera.hideAxis("bottom")
        camera.hideAxis("left")
        self.image: pg.ImageItem = pg.ImageItem(axisOrder="row-major")
        camera.addItem(self.image)
        views.addWidget(camera)

        # 3. The map of the table, in table mm (y grows towards the audience, so it goes down)
        mapTitle: str = "light = observed floor · grey = unknown"
        if isLive:
            mapTitle = "floor coverage is not measured with a real camera"
        self.map: pg.PlotWidget = pg.PlotWidget(title=f"Table · {mapTitle}")
        self.map.setLabel("bottom", "X · yellow to blue (mm)")
        self.map.setLabel("left", "Y · towards audience (mm)")
        self.map.setAspectLocked(True)
        self.map.invertY(True)
        tableRect: QtCore.QRectF = QtCore.QRectF(0, 0, layout["widthMm"], layout["depthMm"])
        self.map.getViewBox().setRange(rect=tableRect)
        views.addWidget(self.map)

        # 4. The status bar, and what it shows when no pile is selected
        self.detail: QtWidgets.QLabel = QtWidgets.QLabel()
        self.window.statusBar().addWidget(self.detail, 1)
        self.observation: BeaconObservation | None = None
        # Each pile footprint on the map with its pile, to find the selected one
        self.items: list[tuple[QtWidgets.QGraphicsPolygonItem, Pile]] = []
        self.summary: str = ""

    # Draws a new picture and its map. A live map is redrawn many times a second, so the selection
    # moves to the pile at the same place.
    def display(self,
                image: np.ndarray,
                observation: BeaconObservation,
                elapsedMs: float = 0.0) -> None:
        # 1. The pile selected now, if any, before the map is cleared
        self.observation = observation
        layout = self.layout
        selected: list[Pile] = [pile for item, pile in self.items
                                if item.scene() is not None and item.isSelected()]

        # 2. The picture: floor markers in grey, stone markers in green and, with a table pose, a
        #    yellow cross and the count on top of each pile, where its count can be read
        canvas: np.ndarray = image.copy()
        style: DrawStyle = buildDrawStyle(canvas.shape[1])
        if observation.markers is not None:
            # False: the rejected markers are not drawn
            drawArucoDetection(canvas, observation.markers, False, style)
        if observation.pose is not None:
            for pile in observation.piles:
                # A lying stone is boxWidthMm high (its section is square). The pose works in the
                # internal table frame, whose y is the map y with the sign changed (negative
                # towards the audience)
                heightMm: float = pile.count * layout["boxWidthMm"]
                topMm: np.ndarray = np.array([[pile.x, -pile.y, heightMm]])
                pixel: np.ndarray = observation.pose.project(topMm)[0]
                anchor: tuple[int, int] = (int(pixel[0]), int(pixel[1]))
                cv2.drawMarker(canvas,
                               anchor,
                               style.warningColor,
                               cv2.MARKER_CROSS,
                               style.lineHeightPx,
                               2)
                # OpenCV fonts have no "≥". The count goes up and to the right of the cross, half
                # as big again as the normal text, so it does not cover the mark
                text: str = ("" if pile.exact else ">=") + str(pile.count)
                cv2.putText(canvas,
                            text,
                            (anchor[0] + style.lineHeightPx // 2,
                             anchor[1] - style.lineHeightPx // 3),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            style.fontScale * 1.5,
                            style.warningColor,
                            2,
                            cv2.LINE_AA)
        # OpenCV gives BGR and Qt shows RGB: [::-1] turns the channels round. autoLevels=False
        # keeps the colours as they are, instead of stretching the contrast of each picture
        self.image.setImage(canvas[:, :, ::-1], autoLevels=False, levels=(0, 255))

        # 3. The floor of the map: seen cells light, unknown ones grey ("#rrggbb" to three numbers)
        self.items.clear()
        self.map.clear()
        shape = (layout["depthMm"] // layout["cellMm"], layout["widthMm"] // layout["cellMm"])
        visible = np.zeros(shape, bool) if observation.visible is None else observation.visible
        seen = [int(DashboardColors.floorSeen[i:i + 2], 16) for i in (1, 3, 5)]
        unknown = [int(DashboardColors.floorUnknown[i:i + 2], 16) for i in (1, 3, 5)]
        # [:, :, None] adds the colour axis, so each cell takes the three numbers of its colour
        background = np.where(visible[:, :, None], seen, unknown).astype(np.uint8)
        floor = pg.ImageItem(background, axisOrder="row-major", levels=(0, 255))
        floor.setRect(QtCore.QRectF(0, 0, layout["widthMm"], layout["depthMm"]))
        self.map.addItem(floor)

        # 4. Each pile: the footprint of its base stone, turned like the pile and selectable, and
        #    its count in the middle (the label lets the clicks through to the footprint)
        halfLength = layout["boxLengthMm"] / 2
        halfWidth = layout["boxWidthMm"] / 2
        corners = [(-halfLength, -halfWidth),
                   (halfLength, -halfWidth),
                   (halfLength, halfWidth),
                   (-halfLength, halfWidth)]
        for pile in observation.piles:
            footprint = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in corners])
            item = QtWidgets.QGraphicsPolygonItem(footprint)
            item.setFlag(QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
            fillColor: str = DashboardColors.pileLowerBound
            if pile.exact:
                fillColor = DashboardColors.pileExact
            item.setBrush(pg.mkBrush(fillColor))
            item.setPen(pg.mkPen(DashboardColors.pileEdge, width=2))
            item.setPos(pile.x, pile.y)
            item.setRotation(pile.yaw)
            self.map.addItem(item)
            self.items.append((item, pile))
            label = pg.TextItem(pile.label, color=DashboardColors.pileText, anchor=(0.5, 0.5))
            label.setPos(pile.x, pile.y)
            label.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
            self.map.addItem(label)

        # 5. The summary of the status bar: why there are no coordinates, or how good they are
        timing: str = f" · {elapsedMs:.0f} ms" if self.isLive else ""
        if observation.pose is None:
            reason: str = observation.status or "table calibration unavailable or unreliable"
            self.summary = f"Coordinates withheld · {reason}{timing}"
        else:
            self.summary = (
                f"{len(observation.piles)} piles · "
                f"calibration RMS {observation.pose.errorPx:.2f} px,"
                f" ±{observation.pose.uncertaintyMm:.1f} mm on the floor (1σ)"
                f"{timing} · Select a rectangle for coordinates and distance."
            )
        self.detail.setText(self.summary)

        # 6. Select again the pile at the same place (within groupRadiusMm), if it is still there
        if selected:
            for item, pile in self.items:
                distanceMm: float = float(np.hypot(pile.x - selected[0].x, pile.y - selected[0].y))
                if distanceMm < layout["groupRadiusMm"]:
                    item.setSelected(True)
                    break

    # Qt callback of the map selection: coordinates of the selected pile, or the summary again when
    # nothing is selected.
    def selectionChanged(self) -> None:
        # 1. The first selected pile (the map lets one be selected): its count, place and distance
        #    to the corner of the table (0, 0)
        for item, pile in self.items:
            if item.scene() is not None and item.isSelected():
                distance: float = float(np.hypot(pile.x, pile.y))
                stones: str = "stone" if pile.label == "1" else "stones"
                inferred: str = ""
                if pile.inferredLevels:
                    inferred = f" ({len(pile.inferredLevels)} inferred)"
                self.detail.setText(
                    f"{pile.label} {stones}{inferred}   ·   X {pile.x:.1f} mm   ·   "
                    f"Y {pile.y:.1f} mm   ·   From the yellow back corner {distance:.1f} mm"
                )
                return

        # 2. Nothing selected
        self.detail.setText(self.summary)
