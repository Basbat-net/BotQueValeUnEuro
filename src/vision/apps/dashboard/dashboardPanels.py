"""The panels of numbers of the dashboard: status cards, the table of stones and the colour tuning.

- The table shows the twin of each stone (smoothed, with its track number). The robot gets the raw
  values of each image, which differ from these by a few mm at most.
- The colour panel sets the HSV range taken as cardboard, by hand or with a click on a stone.
  The sliders change the config in memory, so the detector uses the new range from the next image.
  "Pick on image" measures the colour around a click (the median of a small square) and opens a
  range around it; "Save to config" writes the range in the JSON file, for the robot to use it too.
  This is the tool for the 3 minutes of preparation on the real table [vision.md, colour].
"""

from collections.abc import Callable
from functools import partial

import cv2
import numpy as np
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from vision.apps.dashboard.dashboardStyle import DashboardColors
from vision.apps.dashboard.twinSmoother import TwinStone
from vision.common.visionConfig import ColorConfig
from vision.geometry.poseTransforms import computeYawDeg, snapToFloor


# A grid of small cards (4 per row): a title and a big value each. Created once by the window.
class StatusCards:
    # cardTitles: key of each card (for setCard) and its title, in the order they are shown.
    def __init__(self, cardTitles: dict[str, str]) -> None:
        # 1. A grid without margins
        self.widget: QtWidgets.QWidget = QtWidgets.QWidget()
        layout: QtWidgets.QGridLayout = QtWidgets.QGridLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        cardsPerRow: int = 4
        self.values: dict[str, QtWidgets.QLabel] = {}

        # 2. One card per title. The object names choose the look of each part in the style sheet
        #    (dashboardStyle)
        for index, (key, title) in enumerate(cardTitles.items()):
            card: QtWidgets.QFrame = QtWidgets.QFrame()
            card.setObjectName("card")
            cardLayout: QtWidgets.QVBoxLayout = QtWidgets.QVBoxLayout(card)
            cardLayout.setContentsMargins(12, 8, 12, 8)
            titleLabel: QtWidgets.QLabel = QtWidgets.QLabel(title)
            titleLabel.setObjectName("cardTitle")
            cardLayout.addWidget(titleLabel)
            self.values[key] = QtWidgets.QLabel("-")
            self.values[key].setObjectName("cardValue")
            cardLayout.addWidget(self.values[key])
            layout.addWidget(card, index // cardsPerRow, index % cardsPerRow)

    # Changes one value. level: normal, good, warning or bad (its colour).
    def setCard(self, key: str, text: str, level: str = "normal") -> None:
        colors: dict[str, str] = {"normal": DashboardColors.text,
                                  "good": DashboardColors.good,
                                  "warning": DashboardColors.warning,
                                  "bad": DashboardColors.bad}
        self.values[key].setText(text)
        self.values[key].setStyleSheet(f"color: {colors.get(level, DashboardColors.text)};")


# The table of the stones of the twin. Selecting a row highlights its box in 3D. Created once by
# the window.
class StonesTable:
    # An empty table, one row per stone later, that cannot be edited.
    def __init__(self) -> None:
        # 1. The columns; whole rows are selected, one at a time, and nothing can be edited
        headers: list[str] = ["#", "Source", "x (mm)", "y (mm)", "Yaw (deg)", "Level", "Confidence"]
        self.table: QtWidgets.QTableWidget = QtWidgets.QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)

        # 2. Set by the session: what to do when a stone is selected (its track number, 0 = none)
        self.onTrackSelected: Callable[[int], None] | None = None
        self.shownTrackIds: list[int] = []
        self.table.itemSelectionChanged.connect(self._handleSelection)

    # Fills the table: seen stones first, lost ones (ghosts) after, in grey. The row of
    # selectedTrackId stays selected (0 = none).
    def showTracks(self, tracks: list[TwinStone], selectedTrackId: int) -> None:
        # 1. Order: seen stones first (False sorts before True), then by number. The signals are
        #    blocked while the rows are rewritten, so _handleSelection is not called for each one
        ordered: list[TwinStone] = sorted(tracks, key=lambda track: (track.isGhost, track.trackId))
        sourceColors: dict[str, str] = {"ARUCO": DashboardColors.aruco,
                                        "COLOR": DashboardColors.color,
                                        "BOTH": DashboardColors.both}
        self.table.blockSignals(True)
        self.table.setRowCount(len(ordered))

        # 2. One row per track. The yaw is measured as the robot gets it: on the box snapped flat
        #    on the floor. Only the source cell of a seen stone takes the colour of its source
        for row, track in enumerate(ordered):
            snapped, _, verticalIndex = snapToFloor(track.rotation)
            isYawDefined, yawDeg = computeYawDeg(snapped, verticalIndex)
            cells: list[str] = [str(track.trackId),
                                track.source.name,
                                f"{track.centerMm[0]:.0f}",
                                f"{track.centerMm[1]:.0f}",
                                f"{yawDeg:+.1f}" if isYawDefined else "standing",
                                str(track.level),
                                "lost" if track.isGhost else f"{track.confidence:.0%}"]
            textColor: str = DashboardColors.muted if track.isGhost else DashboardColors.text
            for column, text in enumerate(cells):
                item: QtWidgets.QTableWidgetItem = QtWidgets.QTableWidgetItem(text)
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                isSourceCell: bool = column == 1 and not track.isGhost
                cellColor: str = textColor
                if isSourceCell:
                    cellColor = sourceColors.get(track.source.name, textColor)
                item.setForeground(QtGui.QColor(cellColor))
                self.table.setItem(row, column, item)
            if track.trackId == selectedTrackId:
                self.table.selectRow(row)
        self.shownTrackIds = [track.trackId for track in ordered]
        self.table.blockSignals(False)

    # Qt callback of a selection: passes on the track number of the selected row (0 for none).
    def _handleSelection(self) -> None:
        # A whole row is selected, so there is one index per column: the set keeps each row once
        rows: list[int] = sorted({index.row() for index in self.table.selectedIndexes()})
        isRowShown: bool = bool(rows) and rows[0] < len(self.shownTrackIds)
        selectedTrackId: int = self.shownTrackIds[rows[0]] if isRowShown else 0
        if self.onTrackSelected is not None:
            self.onTrackSelected(selectedTrackId)


# Tunes the colour range of the cardboard live: six sliders (min and max of hue, saturation and
# value), pick from the picture, reset and save. Created once by the window.
class ColorTuningPanel:
    # The sliders start at the range of the config; Reset goes back to it.
    def __init__(self, colorConfig: ColorConfig) -> None:
        # 1. One slider per number of the range. Name in ColorConfig, label, highest value
        #    (OpenCV hue goes 0-179, the others 0-255)
        self.colorConfig: ColorConfig = colorConfig
        self.originalValues: dict[str, int] = self.readValues()
        self.group: QtWidgets.QGroupBox = QtWidgets.QGroupBox("Cardboard colour (HSV)")
        layout: QtWidgets.QGridLayout = QtWidgets.QGridLayout(self.group)
        rows: list[tuple[str, str, int]] = [("hueMin", "Hue min", 179),
                                            ("hueMax", "Hue max", 179),
                                            ("saturationMin", "Saturation min", 255),
                                            ("saturationMax", "Saturation max", 255),
                                            ("valueMin", "Value min", 255),
                                            ("valueMax", "Value max", 255)]
        self.sliders: dict[str, QtWidgets.QSlider] = {}
        self.valueLabels: dict[str, QtWidgets.QLabel] = {}
        for row, (name, label, highest) in enumerate(rows):
            slider: QtWidgets.QSlider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
            slider.setRange(0, highest)
            slider.setValue(int(getattr(colorConfig, name)))
            # partial passes the slider name first, then Qt adds the value
            slider.valueChanged.connect(partial(self._handleSlider, name))
            self.sliders[name] = slider
            self.valueLabels[name] = QtWidgets.QLabel(str(slider.value()))
            layout.addWidget(QtWidgets.QLabel(label), row, 0)
            layout.addWidget(slider, row, 1)
            layout.addWidget(self.valueLabels[name], row, 2)

        # 2. The buttons and a hint under them
        self.pickButton: QtWidgets.QPushButton = QtWidgets.QPushButton("Pick on image (P)")
        self.pickButton.setCheckable(True)
        self.resetButton: QtWidgets.QPushButton = QtWidgets.QPushButton("Reset")
        self.saveButton: QtWidgets.QPushButton = QtWidgets.QPushButton("Save to config")
        buttons: QtWidgets.QHBoxLayout = QtWidgets.QHBoxLayout()
        for button in (self.pickButton, self.resetButton, self.saveButton):
            buttons.addWidget(button)
        layout.addLayout(buttons, len(rows), 0, 1, 3)
        hintText: str = "Tip: press Pick, then click on the cardboard of a stone."
        self.hint: QtWidgets.QLabel = QtWidgets.QLabel(hintText)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint, len(rows) + 1, 0, 1, 3)

        # 3. Set by the session: called after any change of the range
        self.onRangeChanged: Callable[[], None] | None = None
        self.resetButton.clicked.connect(lambda: self.setValues(self.originalValues))

    # The six numbers of the range, as they are now in the config.
    def readValues(self) -> dict[str, int]:
        names: list[str] = ["hueMin",
                            "hueMax",
                            "saturationMin",
                            "saturationMax",
                            "valueMin",
                            "valueMax"]
        return {name: int(getattr(self.colorConfig, name)) for name in names}

    # Moves the sliders (and so the config) to these values.
    def setValues(self, values: dict[str, int]) -> None:
        for name, value in values.items():
            self.sliders[name].setValue(value)

    # Measures the colour around a pixel and opens the range around it. Returns a message for the
    # user.
    def pickFrom(self, image: np.ndarray, xPx: float, yPx: float) -> str:
        # 1. The median HSV of a small square around the click (the median ignores a few odd
        #    pixels). max(0, ...): a negative index would count from the other side of the image;
        #    past the end, the slice just stops
        config: ColorConfig = self.colorConfig
        halfSidePx: int = config.pickHalfSidePx
        column, row = int(xPx), int(yPx)
        patch: np.ndarray = image[max(0, row - halfSidePx) : row + halfSidePx + 1,
                                  max(0, column - halfSidePx) : column + halfSidePx + 1]
        if patch.size == 0:
            return "no picture under the click"
        hsvPixels: np.ndarray = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3)
        hue, saturation, value = np.median(hsvPixels, axis=0)

        # 2. A range around it. Saturation and value are open upwards: more light only raises them
        self.setValues({"hueMin": int(max(0, hue - config.pickHueMargin)),
                        "hueMax": int(min(179, hue + config.pickHueMargin)),
                        "saturationMin": int(max(0, saturation - config.pickSaturationMargin)),
                        "saturationMax": 255,
                        "valueMin": int(max(0, value - config.pickValueMargin)),
                        "valueMax": 255})
        self.pickButton.setChecked(False)
        return f"colour picked: H {hue:.0f}, S {saturation:.0f}, V {value:.0f}"

    # Qt callback of a slider: writes it into the config and keeps each minimum below its maximum
    # (moving the other slider of the pair if needed).
    def _handleSlider(self, name: str, value: int) -> None:
        # 1. The new value in the config and on screen
        setattr(self.colorConfig, name, value)
        self.valueLabels[name].setText(str(value))

        # 2. The other slider of the pair follows if they cross
        pairs: dict[str, str] = {"hueMin": "hueMax",
                                 "saturationMin": "saturationMax",
                                 "valueMin": "valueMax"}
        reversedPairs: dict[str, str] = {maximum: minimum for minimum, maximum in pairs.items()}
        partners: dict[str, str] = {**pairs, **reversedPairs}
        partner: str = partners[name]
        isMinimum: bool = name in pairs
        partnerValue: int = self.sliders[partner].value()
        if (isMinimum and value > partnerValue) or (not isMinimum and value < partnerValue):
            self.sliders[partner].setValue(value)

        # 3. The session processes the image again with the new range
        if self.onRangeChanged is not None:
            self.onRangeChanged()


# One line that says what each colour of the boxes means, for the top of the 3D view.
def buildLegend() -> QtWidgets.QLabel:
    # 1. The colours and what they mean
    colors = DashboardColors
    entries: list[tuple[str, str]] = [(colors.aruco, "ArUco"),
                                      (colors.color, "colour only"),
                                      (colors.both, "both"),
                                      (colors.muted, "lost (ghost)"),
                                      # The yellow of the selected box in the 3D twin
                                      ("#ffd60a", "selected")]

    # 2. One line of rich text. &#9632; is a black square, painted in the colour of each entry
    squares: str = "&nbsp;&nbsp;".join(f'<span style="color:{color}">&#9632;</span> {name}'
                                       for color, name in entries)
    hintText: str = f'<span style="color:{colors.muted}">drag: turn · wheel: zoom</span>'
    legendText: str = f"3D twin (robot frame, mm) &nbsp; {squares} &nbsp; {hintText}"
    legend: QtWidgets.QLabel = QtWidgets.QLabel(legendText)
    legend.setTextFormat(QtCore.Qt.TextFormat.RichText)
    legend.setStyleSheet(f"padding: 6px; background: {colors.panel};")
    return legend
