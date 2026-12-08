"""The 3D twin of the dashboard: the floor in front of the robot, the camera and each stone as a
box.

Robot frame, in mm: x forward, y left, z up. Drag to turn the view, wheel to zoom.
Each box is drawn where the black box says it is, coloured by who found it: the same colours as
DashboardColors of dashboardStyle. pyqtgraph takes two scales: the background, the grid and the
text in 0 to 255, the boxes and the lines (GLMeshItem, GLLinePlotItem) in 0.0 to 1.0.
The camera cone shows what the camera can see, from the calibration and the camera mount.
A box is 8 corners and 12 triangles (2 per face). Each long face also gets a white square label
and a black square code on top of it, a hair outside the face so they are drawn over it.
"""

import numpy as np
import pyqtgraph as pg
import pyqtgraph.opengl as gl

from vision.apps.dashboard.twinSmoother import TwinStone
from vision.common.visionConfig import StoneConfig
from vision.common.visionTypes import DetectionSource
from vision.geometry.poseTransforms import buildBoxCorners, listBoxEdges


# The GL items of one box. Created by TwinPanel.showTwin when a new track appears; its items
# leave the view when the track is gone.
class TwinBox:
    # Adds the body, labels, codes, edges and tag of a box to the view (empty until moved).
    def __init__(self, view: gl.GLViewWidget) -> None:
        # 1. The items: see-through body, white labels, black codes, edges and the tag
        self.body: gl.GLMeshItem = gl.GLMeshItem(smooth=False, glOptions="translucent")
        self.labels: gl.GLMeshItem = gl.GLMeshItem(smooth=False,
                                                   color=(0.96, 0.96, 0.96, 1.0),
                                                   glOptions="opaque")
        self.codes: gl.GLMeshItem = gl.GLMeshItem(smooth=False,
                                                  color=(0.08, 0.08, 0.08, 1.0),
                                                  glOptions="opaque")
        self.edges: gl.GLLinePlotItem = gl.GLLinePlotItem(mode="lines", width=2.0, antialias=True)
        self.tag: gl.GLTextItem = gl.GLTextItem()

        # 2. All of them in the view
        for item in (self.body, self.labels, self.codes, self.edges, self.tag):
            view.addItem(item)

    # Shows or hides every item of the box.
    def setVisible(self, isVisible: bool) -> None:
        for item in (self.body, self.labels, self.codes, self.edges, self.tag):
            item.setVisible(isVisible)

    # Takes the items out of the view (the track is gone for good).
    def removeFrom(self, view: gl.GLViewWidget) -> None:
        for item in (self.body, self.labels, self.codes, self.edges, self.tag):
            view.removeItem(item)


# Owns the 3D view. Created once by the dashboard window.
class TwinPanel:
    # The floor grid, the robot and its axes and, with a calibration, the camera cone. viewCone is
    # the camera and the 4 far corners of what it sees (empty without a calibration).
    def __init__(self,
                 stone: StoneConfig,
                 markerSideMm: float,
                 viewCone: list[list[float]]) -> None:
        # 1. The view
        self.stone: StoneConfig = stone
        self.markerSideMm: float = markerSideMm
        self.widget: gl.GLViewWidget = gl.GLViewWidget()
        self.widget.setBackgroundColor((17, 19, 24))
        self.boxes: dict[int, TwinBox] = {}

        # 2. A 100 mm grid on the floor in front of the robot: 3 m square, moved 1200 mm forward,
        #    so it goes from 300 mm behind the robot to 2700 mm in front
        grid: gl.GLGridItem = gl.GLGridItem(color=(255, 255, 255, 28))
        grid.setSize(3000, 3000)
        grid.setSpacing(100, 100)
        grid.translate(1200, 0, 0)
        self.widget.addItem(grid)

        # 3. The robot outline (300 mm square) and its x, y, z arrows in red, green and blue
        footprint: np.ndarray = np.array([[-150, -150, 0],
                                          [150, -150, 0],
                                          [150, 150, 0],
                                          [-150, 150, 0],
                                          [-150, -150, 0]],
                                         dtype=np.float64)
        self.widget.addItem(gl.GLLinePlotItem(pos=footprint,
                                              color=(0.55, 0.58, 0.65, 1.0),
                                              width=2.0))
        arrowLengthMm: float = 250.0
        arrowColors: list[tuple[float, float, float, float]] = [(1.0, 0.35, 0.3, 1.0),
                                                                (0.3, 0.85, 0.4, 1.0),
                                                                (0.35, 0.55, 1.0, 1.0)]
        for axis, color in enumerate(arrowColors):
            tip: np.ndarray = np.zeros(3)
            tip[axis] = arrowLengthMm
            self.widget.addItem(gl.GLLinePlotItem(pos=np.array([np.zeros(3), tip]),
                                                  color=color,
                                                  width=3.0))
        self.widget.addItem(gl.GLTextItem(pos=np.array([-150.0, -150.0, 20.0]),
                                          text="robot",
                                          color=(138, 147, 166, 255)))

        # 4. Lines from the camera to the 4 corners of what it sees, and the frame of the picture.
        #    In "lines" mode GLLinePlotItem takes pairs of points: each ray, then each side
        if len(viewCone) == 5:
            apex: np.ndarray = np.array(viewCone[0])
            corners: np.ndarray = np.array(viewCone[1:])
            segments: list[np.ndarray] = []
            for index in range(4):
                segments.extend([apex, corners[index], corners[index], corners[(index + 1) % 4]])
            self.widget.addItem(gl.GLLinePlotItem(pos=np.array(segments),
                                                  mode="lines",
                                                  color=(0.13, 0.76, 0.9, 0.7),
                                                  width=1.5,
                                                  antialias=True))
            self.widget.addItem(gl.GLTextItem(pos=apex + np.array([0.0, 0.0, 30.0]),
                                              text="camera",
                                              color=(34, 195, 230, 255)))

        # 5. The first view
        self.resetView()

    # A view from behind and above the robot, looking at the floor in front of it: centred 750 mm
    # ahead, and turned 195 degrees (180 is straight behind; 15 more show the depth better).
    def resetView(self) -> None:
        self.widget.setCameraPosition(pos=pg.Vector(750.0, 0.0, 60.0),
                                      distance=1700.0,
                                      elevation=30.0,
                                      azimuth=195.0)

    # Moves each box to its track; the boxes whose track is gone leave the view. The box of
    # selectedTrackId is drawn brighter with yellow edges (0 = none selected).
    def showTwin(self, tracks: list[TwinStone], selectedTrackId: int) -> None:
        # 1. Create or move the 3D box of each track
        shownIds: set[int] = set()
        for track in tracks:
            # A new track gets its GL items once; later they are only moved
            if track.trackId not in self.boxes:
                self.boxes[track.trackId] = TwinBox(self.widget)
            twinBox: TwinBox = self.boxes[track.trackId]
            isSelected: bool = track.trackId == selectedTrackId

            # Body: 12 triangles, face by face (axis x - then +, axis y, axis z), each face as the 4
            # corners round it (corner numbering as in buildBoxCorners: bit i = side on axis i)
            corners: np.ndarray = buildBoxCorners(track.centerMm, track.rotation, self.stone)
            triangles: list[list[int]] = []
            for axis in range(3):
                for side in (0, 1):
                    others: list[int] = [otherAxis for otherAxis in range(3) if otherAxis != axis]
                    square: list[int] = []
                    for firstBit, secondBit in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        square.append((side << axis)
                                      | (firstBit << others[0])
                                      | (secondBit << others[1]))
                    triangles.extend([[square[0], square[1], square[2]],
                                      [square[0], square[2], square[3]]])

            # Colour of the body: kraft tinted by its source (brighter when selected), grey and
            # see-through when it is a ghost
            if track.isGhost:
                boxColor: tuple[float, float, float, float] = (0.55, 0.55, 0.6, 0.35)
            else:
                tints: dict[DetectionSource, tuple[float, float, float]] = {
                    DetectionSource.ARUCO: (0.62, 0.72, 0.45),
                    DetectionSource.COLOR: (0.95, 0.6, 0.25),
                    DetectionSource.BOTH: (0.55, 0.75, 0.8)}
                red, green, blue = tints[track.source]
                boost: float = 1.15 if isSelected else 1.0
                boxColor = (min(1.0, red * boost),
                            min(1.0, green * boost),
                            min(1.0, blue * boost),
                            0.95)

            # One colour per triangle, brighter where the face looks up, as with a lamp above the
            # table. Done by hand (not by the GL shader) so the look does not depend on the graphics
            # card. The faces go in the same order as the triangles above, 2 triangles each. 0.55 is
            # the light every face gets, so no face is black; up to 0.45 more for the faces lit
            lightDirection: np.ndarray = np.array([-0.35, 0.25, 0.9])
            lightDirection = lightDirection / np.linalg.norm(lightDirection)
            faceColors: list[list[float]] = []
            for axis in range(3):
                for sign in (-1.0, 1.0):
                    faceNormal: np.ndarray = track.rotation[:, axis] * sign
                    facing: float = max(0.0, float(np.dot(faceNormal, lightDirection)))
                    brightness: float = 0.55 + 0.45 * facing
                    faceColor: list[float] = [min(1.0, channel * brightness)
                                              for channel in boxColor[:3]]
                    faceColors.extend([faceColor + [boxColor[3]], faceColor + [boxColor[3]]])
            twinBox.body.setMeshData(vertexes=corners,
                                     faces=np.array(triangles),
                                     faceColors=np.array(faceColors))

            # The labels and the codes on the 4 long faces
            labelVertices, labelTriangles = buildLabelMesh(track.centerMm,
                                                           track.rotation,
                                                           self.stone,
                                                           self.stone.labelSideMm)
            twinBox.labels.setMeshData(vertexes=labelVertices, faces=labelTriangles)
            codeVertices, codeTriangles = buildLabelMesh(track.centerMm,
                                                         track.rotation,
                                                         self.stone,
                                                         self.markerSideMm)
            twinBox.codes.setMeshData(vertexes=codeVertices, faces=codeTriangles)

            # Edges: the source colour of the 2D view (green, orange, cyan), yellow when selected.
            # GLLinePlotItem in "lines" mode takes the two ends of each of the 12 edges
            if isSelected:
                edgeColor: tuple[float, float, float, float] = (1.0, 0.9, 0.2, 1.0)
            elif track.isGhost:
                edgeColor = (0.7, 0.7, 0.75, 0.5)
            else:
                edgeColors: dict[DetectionSource, tuple[float, float, float, float]] = {
                    DetectionSource.ARUCO: (0.31, 0.86, 0.31, 1.0),
                    DetectionSource.COLOR: (1.0, 0.55, 0.0, 1.0),
                    DetectionSource.BOTH: (0.0, 0.78, 0.9, 1.0)}
                edgeColor = edgeColors[track.source]
            edgeEnds: np.ndarray = np.array([corners[index]
                                             for edge in listBoxEdges()
                                             for index in edge])
            twinBox.edges.setData(pos=edgeEnds, color=edgeColor)

            # The tag, 0.9 widths above the centre: a little above the top face (at half a width)
            tagText: str = f"#{track.trackId} {track.source.name} {track.confidence:.0%}"
            tagText += " lost" if track.isGhost else ""
            twinBox.tag.setData(pos=track.centerMm + np.array([0.0, 0.0, self.stone.widthMm * 0.9]),
                                text=tagText,
                                color=(230, 232, 238, 255))

            # Shown, and kept for step 2
            twinBox.setVisible(True)
            shownIds.add(track.trackId)

        # 2. Tracks that are gone free their GL items, so a long session does not get slower. The
        #    list is made first: a dictionary cannot change while it is being walked
        staleIds: list[int] = [trackId for trackId in self.boxes if trackId not in shownIds]
        for staleId in staleIds:
            self.boxes.pop(staleId).removeFrom(self.widget)


# Squares of side sideMm centred on the 4 long faces of a box (its labels or its codes), as 2
# triangles each. Returns (16 x 3 vertices, 8 x 3 triangles).
def buildLabelMesh(centerMm: np.ndarray,
                   rotation: np.ndarray,
                   stone: StoneConfig,
                   sideMm: float) -> tuple[np.ndarray, np.ndarray]:
    # 1. A hair outside the face, so the square is drawn over it. The code (smaller than 90 % of
    #    the width; the label almost covers the face) goes a hair more out than the label, so it is
    #    drawn over the label too
    vertices: list[np.ndarray] = []
    triangles: list[list[int]] = []
    outsideMm: float = 0.6 if sideMm < stone.widthMm * 0.9 else 0.3
    halfSide: float = sideMm / 2

    # 2. The two pairs of long faces: the ones facing y and the ones facing z (x is the long side)
    for normalAxis in (1, 2):
        # The other axis across the box: 1 and 2 swap (0 is the long side)
        acrossAxis: int = 3 - normalAxis
        for sign in (-1.0, 1.0):
            offsetMm: float = stone.widthMm / 2 + outsideMm
            faceCenter: np.ndarray = centerMm + rotation[:, normalAxis] * sign * offsetMm
            alongLong: np.ndarray = rotation[:, 0] * halfSide
            alongAcross: np.ndarray = rotation[:, acrossAxis] * halfSide
            start: int = len(vertices)
            vertices.extend([faceCenter - alongLong - alongAcross,
                             faceCenter + alongLong - alongAcross,
                             faceCenter + alongLong + alongAcross,
                             faceCenter - alongLong + alongAcross])
            triangles.extend([[start, start + 1, start + 2], [start, start + 2, start + 3]])
    return np.array(vertices), np.array(triangles)
