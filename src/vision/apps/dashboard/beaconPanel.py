"""One fixed camera and its surveyed 2D map, with selectable pile footprints."""

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from vision.apps.dashboard.beaconOverlay import drawBeaconOverlay
from vision.apps.dashboard.dashboardStyle import DashboardColors
from vision.fusion.beaconMap import BeaconObservation, Pile


class BeaconPanel:
    """Beacon picture on the left, table map on the right; clicking a pile shows where it is."""

    def __init__(self, layout: dict, isLive: bool = False) -> None:
        self.layout = layout
        self.isLive = isLive
        source: str = "webcam" if isLive else "simulated webcam"
        self.window = QtWidgets.QMainWindow()
        self.window.setWindowTitle(f"Beacon 1 · {source}")
        self.window.resize(1250, 620)
        toolbar = self.window.addToolBar("Vision")
        self.robotAction = toolbar.addAction("Robot view")
        sceneLabel = toolbar.addWidget(QtWidgets.QLabel("  Beacon 1 · Scene  "))
        self.selector = QtWidgets.QComboBox()
        sceneSelector = toolbar.addWidget(self.selector)
        # A camera has no scenes to choose
        sceneLabel.setVisible(not isLive)
        sceneSelector.setVisible(not isLive)
        views = QtWidgets.QSplitter()
        self.window.setCentralWidget(views)
        camera = pg.PlotWidget(title=f"Beacon 1 · {source}")
        camera.setAspectLocked(True)
        camera.invertY(True)
        camera.hideAxis("bottom")
        camera.hideAxis("left")
        self.image = pg.ImageItem(axisOrder="row-major")
        camera.addItem(self.image)
        views.addWidget(camera)
        mapTitle: str = "floor coverage is not measured with a real camera" if isLive \
            else "light = observed floor · grey = unknown"
        self.map = pg.PlotWidget(title=f"Table · {mapTitle}")
        self.map.setLabel("bottom", "X · yellow to blue (mm)")
        self.map.setLabel("left", "Y · towards audience (mm)")
        self.map.setAspectLocked(True)
        self.map.invertY(True)
        self.map.getViewBox().setRange(rect=QtCore.QRectF(0, 0, layout["widthMm"], layout["depthMm"]))
        views.addWidget(self.map)
        self.detail = QtWidgets.QLabel()
        self.window.statusBar().addWidget(self.detail, 1)
        self.observation: BeaconObservation | None = None
        self.items: list = []
        # What the status bar shows when no pile is selected
        self.summary: str = ""

    def display(self, image: np.ndarray, observation: BeaconObservation, elapsedMs: float = 0.0) -> None:
        """Draws a new picture and its map; a selection of the previous map is lost."""
        self.observation = observation
        # A live map is redrawn many times a second: keep the selection on the pile at the same place
        selected: list[Pile] = [pile for item, pile in self.items if item.scene() is not None and item.isSelected()]
        canvas = drawBeaconOverlay(image, observation, self.layout)
        self.image.setImage(canvas[:, :, ::-1], autoLevels=False, levels=(0, 255))
        self.items.clear()
        self.map.clear()
        layout = self.layout
        shape = (layout["depthMm"] // layout["cellMm"], layout["widthMm"] // layout["cellMm"])
        visible = np.zeros(shape, bool) if observation.visible is None else observation.visible
        # "#rrggbb" to the three numbers of each colour
        seen = [int(DashboardColors.floorSeen[i:i + 2], 16) for i in (1, 3, 5)]
        unknown = [int(DashboardColors.floorUnknown[i:i + 2], 16) for i in (1, 3, 5)]
        background = np.where(visible[:, :, None], seen, unknown).astype(np.uint8)
        floor = pg.ImageItem(background, axisOrder="row-major", levels=(0, 255))
        floor.setRect(QtCore.QRectF(0, 0, layout["widthMm"], layout["depthMm"]))
        self.map.addItem(floor)
        for pile in observation.piles:
            self._addPile(pile)
        timing: str = f" · {elapsedMs:.0f} ms" if self.isLive else ""
        if observation.pose is None:
            reason: str = observation.status or "table calibration unavailable or unreliable"
            self.summary = f"Coordinates withheld · {reason}{timing}"
        else:
            self.summary = (
                f"{len(observation.piles)} piles · calibration RMS {observation.pose.errorPx:.2f} px,"
                f" ±{observation.pose.uncertaintyMm:.1f} mm on the floor (1σ)"
                f"{timing} · Select a rectangle for coordinates and distance."
            )
        self.detail.setText(self.summary)
        if selected:
            self._reselect(selected[0])

    def _addPile(self, pile: Pile) -> None:
        """The footprint of the base stone, turned like the pile, and its count in the middle."""
        halfLength, halfWidth = self.layout["boxLengthMm"] / 2, self.layout["boxWidthMm"] / 2
        corners = [
            (-halfLength, -halfWidth),
            (halfLength, -halfWidth),
            (halfLength, halfWidth),
            (-halfLength, halfWidth),
        ]
        polygon = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in corners])
        item = QtWidgets.QGraphicsPolygonItem(polygon)
        item.setFlag(QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        item.setBrush(pg.mkBrush(DashboardColors.pileExact if pile.exact else DashboardColors.pileLowerBound))
        item.setPen(pg.mkPen(DashboardColors.pileEdge, width=2))
        item.setPos(pile.x, pile.y)
        item.setRotation(pile.yaw)
        self.map.addItem(item)
        self.items.append((item, pile))
        label = pg.TextItem(pile.label, color=DashboardColors.pileText, anchor=(0.5, 0.5))
        label.setPos(pile.x, pile.y)
        label.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
        self.map.addItem(label)

    def _reselect(self, previous: Pile) -> None:
        """Selects the new pile closest to the one selected before, if it is still there."""
        for item, pile in self.items:
            if np.hypot(pile.x - previous.x, pile.y - previous.y) < self.layout["groupRadiusMm"]:
                item.setSelected(True)
                return

    def selectionChanged(self) -> None:
        """Coordinates of the selected pile, or the summary again when nothing is selected."""
        for item, pile in self.items:
            if item.scene() is not None and item.isSelected():
                distance: float = float(np.hypot(pile.x, pile.y))
                stones: str = "stone" if pile.label == "1" else "stones"
                inferred: str = f" ({len(pile.inferredLevels)} inferred)" if pile.inferredLevels else ""
                self.detail.setText(
                    f"{pile.label} {stones}{inferred}   ·   X {pile.x:.1f} mm   ·   Y {pile.y:.1f} mm"
                    f"   ·   From the yellow back corner {distance:.1f} mm"
                )
                return
        self.detail.setText(self.summary)
