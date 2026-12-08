"""The window of the dashboard: where each panel goes, the toolbar and the camera view.

    ┌ toolbar: mode · pause · step · view · rejected · record · snapshot · fit ─────────────┐
    │ camera with the detections (2D)        │ 3D twin: floor, robot, camera cone, boxes  │
    ├─────────────────────────────────────────┴───────────────────────────────────────────┤
    │ status cards + table of stones          │ cardboard colour (HSV sliders, pick, save) │
    └ status bar: messages ────────────────────────────────────────────────────────────────┘
It only builds widgets: the session connects them to the pipeline.
The camera view can be zoomed with the wheel and moved by dragging; a click is passed on (to pick
the colour).
"""

from collections.abc import Callable

import cv2
import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from vision.apps.dashboard.dashboardPanels import (
    ColorTuningPanel,
    StatusCards,
    StonesTable,
    buildLegend,
)
from vision.apps.dashboard.dashboardPipeline import ViewerFrame, ViewerState
from vision.apps.dashboard.imageDrawing import drawDetections
from vision.apps.dashboard.twinPanel import TwinPanel
from vision.common.visionConfig import VisionConfig


# The camera view: the picture with what the detectors found drawn on it. Created once by the
# window.
class CameraPanel:
    # An empty picture that keeps its aspect; clicks on it are passed to onImageClicked.
    def __init__(self) -> None:
        # 1. The picture, in a view that keeps its aspect (y goes down, as in an image), on the
        #    dark background of the panel. ci is the central item of pyqtgraph's layout. row-major:
        #    numpy images are (row, column), not transposed
        self.widget: pg.GraphicsLayoutWidget = pg.GraphicsLayoutWidget()
        self.widget.setBackground("#0b0c10")
        self.viewBox: pg.ViewBox = self.widget.ci.addViewBox(lockAspect=True,
                                                             invertY=True,
                                                             enableMenu=False)
        self.imageItem: pg.ImageItem = pg.ImageItem(axisOrder="row-major")
        self.viewBox.addItem(self.imageItem)

        # 2. What is shown: the size of the picture (to fit it when it changes) and the last
        #    picture with its drawings (BGR), which the snapshot saves
        self.imageSize: tuple[int, int] = (0, 0)
        self.lastCanvas: np.ndarray = np.zeros((0, 0, 3), dtype=np.uint8)

        # 3. Clicks: the session sets what to do with one (x, y in image pixels)
        self.onImageClicked: Callable[[float, float], None] | None = None
        scene = self.widget.sceneObj
        if scene is not None:
            scene.sigMouseClicked.connect(self._handleClick)

    # Draws the detections on the picture and shows it (the first time, fitted to the panel).
    def showFrame(self, image: np.ndarray, viewerFrame: ViewerFrame, state: ViewerState) -> None:
        # 1. Draw and show. OpenCV gives BGR and Qt shows RGB; fixed levels keep the colours
        #    instead of stretching the contrast
        canvas: np.ndarray = drawDetections(image, viewerFrame, state)
        self.lastCanvas = canvas
        self.imageItem.setImage(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB),
                                autoLevels=False,
                                levels=(0, 255))

        # 2. Fit the view when the size of the picture changes (the first one too)
        imageSize: tuple[int, int] = (image.shape[1], image.shape[0])
        if imageSize != self.imageSize:
            self.imageSize = imageSize
            self.viewBox.autoRange(padding=0.0)

    # Back to the whole picture after zooming.
    def fitView(self) -> None:
        self.viewBox.autoRange(padding=0.0)

    # Qt callback of a click: turns it into image coordinates and passes it on if it is inside.
    # pyqtgraph passes its own click event, which works like a QGraphicsSceneMouseEvent; only its
    # position in the scene is needed.
    def _handleClick(self, event: QtWidgets.QGraphicsSceneMouseEvent) -> None:
        imagePoint = self.viewBox.mapSceneToView(event.scenePos())
        isInsideX: bool = 0 <= imagePoint.x() < self.imageSize[0]
        isInsideY: bool = 0 <= imagePoint.y() < self.imageSize[1]
        isInside: bool = isInsideX and isInsideY
        if isInside and self.onImageClicked is not None:
            self.onImageClicked(imagePoint.x(), imagePoint.y())


# The main window and its panels. Created once by the dashboard session.
class DashboardWindow:
    # Builds every panel, the toolbar and the layout. viewCone goes to the 3D twin.
    def __init__(self, config: VisionConfig, viewCone: list[list[float]]) -> None:
        # 1. The window and its panels
        self.window: QtWidgets.QMainWindow = QtWidgets.QMainWindow()
        sourceName: str = config.frameSource.mode.value
        self.window.setWindowTitle(f"Vision dashboard · Eurobot 2027 · {sourceName}")
        self.window.resize(1600, 960)
        self.cameraPanel: CameraPanel = CameraPanel()
        self.twinPanel: TwinPanel = TwinPanel(config.stone, config.aruco.markerSideMm, viewCone)
        self.statusCards: StatusCards = StatusCards({"fps": "Images / s",
                                                     "total": "Process (ms)",
                                                     "aruco": "ArUco (ms)",
                                                     "color": "Colour (ms)",
                                                     "stones": "Stones now",
                                                     "status": "Robot receives",
                                                     "calibration": "Calibration",
                                                     "mount": "Camera mount"})
        self.stonesTable: StonesTable = StonesTable()
        self.colorPanel: ColorTuningPanel = ColorTuningPanel(config.color)
        self.actions: dict[str, QtGui.QAction] = {}
        self.viewSelector: QtWidgets.QComboBox = QtWidgets.QComboBox()
        self.viewSelector.addItems(["Picture", "Colour mask (M)", "ArUco threshold (T)"])

        # 2. Toolbar, first the mode buttons: only one checked at a time, in a group
        toolbar: QtWidgets.QToolBar = self.window.addToolBar("Controls")
        toolbar.setMovable(False)
        toolbar.addWidget(QtWidgets.QLabel("Detectors"))
        modeGroup: QtGui.QActionGroup = QtGui.QActionGroup(self.window)
        modes: list[tuple[str, str, str]] = [
            ("aruco",
             "ArUco (1)",
             "Only the ArUco detector: exact pose, needs the code to be seen"),
            ("color",
             "Colour (2)",
             "Only colour + shape: finds the stone when its code is hidden"),
            ("both",
             "Both (3)",
             "Both detectors and the fusion: what the robot receives")]
        for name, text, tip in modes:
            modeGroup.addAction(self._addAction(toolbar, (name, text, tip), isCheckable=True))
        self.actions["both"].setChecked(True)

        # 3. Playback and view
        toolbar.addSeparator()
        self._addAction(toolbar,
                        ("pause", "Pause (Space)", "Freeze on this image (settings still apply)"),
                        isCheckable=True)
        self._addAction(toolbar,
                        ("step", "Step (N)", "While paused, go to the next image"),
                        isCheckable=False)
        toolbar.addSeparator()
        toolbar.addWidget(QtWidgets.QLabel("View"))
        self.viewSelector.setToolTip("Picture, what colour takes as cardboard, "
                                     "or what ArUco looks at")
        toolbar.addWidget(self.viewSelector)
        self._addAction(toolbar,
                        ("rejected",
                         "Rejected (X)",
                         "Also draw what each detector threw away, and why"),
                        isCheckable=True)

        # 4. Recording and fitting the views
        toolbar.addSeparator()
        self._addAction(toolbar,
                        ("record", "Record (R)", "Record the raw video in viewer.recordingsFolder"),
                        isCheckable=True)
        self._addAction(toolbar,
                        ("snapshot", "Snapshot (S)", "Save this picture, raw and with drawings"),
                        isCheckable=False)
        self._addAction(toolbar,
                        ("fit",
                         "Fit views (F)",
                         "Back to the whole picture and the default 3D view"),
                        isCheckable=False)

        # 5. Top row: the camera and the 3D twin with its legend
        twinArea: QtWidgets.QWidget = QtWidgets.QWidget()
        twinLayout: QtWidgets.QVBoxLayout = QtWidgets.QVBoxLayout(twinArea)
        twinLayout.setContentsMargins(0, 0, 0, 0)
        twinLayout.addWidget(buildLegend())
        twinLayout.addWidget(self.twinPanel.widget, stretch=1)
        top: QtWidgets.QSplitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        top.addWidget(self.cameraPanel.widget)
        top.addWidget(twinArea)
        top.setSizes([800, 800])

        # 6. Bottom row: the numbers and the colour
        numbers: QtWidgets.QWidget = QtWidgets.QWidget()
        numbersLayout: QtWidgets.QVBoxLayout = QtWidgets.QVBoxLayout(numbers)
        numbersLayout.setContentsMargins(0, 0, 0, 0)
        numbersLayout.addWidget(self.statusCards.widget)
        numbersLayout.addWidget(self.stonesTable.table)
        bottom: QtWidgets.QSplitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        bottom.addWidget(numbers)
        bottom.addWidget(self.colorPanel.group)
        bottom.setSizes([1050, 550])

        # 7. Both rows in a splitter, so the user can resize them
        whole: QtWidgets.QSplitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        whole.addWidget(top)
        whole.addWidget(bottom)
        whole.setSizes([620, 340])
        whole.setContentsMargins(8, 8, 8, 8)
        self.window.setCentralWidget(whole)

    # Shows the window.
    def show(self) -> None:
        self.window.show()

    # A message in the status bar at the bottom.
    def showMessage(self, text: str) -> None:
        self.window.statusBar().showMessage(text)

    # A key that runs callback (a function without arguments) while the window is focused.
    def addShortcut(self, keys: str, callback: object) -> None:
        shortcut: QtGui.QShortcut = QtGui.QShortcut(QtGui.QKeySequence(keys), self.window)
        shortcut.activated.connect(callback)

    # Adds a button to toolbar and keeps it in self.actions. texts is (name in self.actions, button
    # text, tooltip). Returns the new QAction.
    def _addAction(self,
                   toolbar: QtWidgets.QToolBar,
                   texts: tuple[str, str, str],
                   isCheckable: bool) -> QtGui.QAction:
        name, text, tip = texts
        action: QtGui.QAction = QtGui.QAction(text, self.window)
        action.setToolTip(tip)
        action.setCheckable(isCheckable)
        toolbar.addAction(action)
        self.actions[name] = action
        return action
