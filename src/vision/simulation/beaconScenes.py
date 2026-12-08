"""Reproducible stills from a side beacon. Truth is available only to the evaluator."""

from dataclasses import dataclass

import cv2
import numpy as np

from vision.common.visionConfig import CameraCalibration
from vision.geometry.beaconTable import loadProfile
from vision.simulation import boxTexture, sceneRenderer


# Ground truth of one pile, in the displayed table frame (Y towards the public): x and y in mm,
# yaw in degrees and count, the stones in the pile.
# Created in BeaconSimulator.__init__ (the named scenes) and by the tests.
@dataclass(frozen=True)
class Placement:
    x: float
    y: float
    yaw: float
    count: int
    # Levels whose code is covered, counted from 0 (the stone on the floor)
    hiddenLevels: tuple[int, ...] = ()


# One beacon camera looking at the table, built with the simulation camera maths, not with
# geometry/. Created once by the beacon sources of the dashboard, the evaluator and the tests.
class BeaconSimulator:
    # The camera and the textures from the "simulator" profile of beaconDemo.json, and the named
    # scenes of the demo and of the accuracy report. layout: the table profile of beaconDemo.json
    # (sizes of the table, the stones and the floor ArUco).
    def __init__(self, layout: dict) -> None:
        # 1. Camera, calibration (a perfect lens) and stone textures
        self.layout: dict = layout
        self.setup: dict = loadProfile("simulator")
        size: tuple[int, int] = tuple(self.setup["imageSize"])
        matrix: np.ndarray = sceneRenderer.buildCameraMatrix(size[0],
                                                             size[1],
                                                             self.setup["horizontalFovDeg"])
        self.camera: sceneRenderer.SceneCamera = sceneRenderer.buildLookAtCamera(
            self.setup["cameraPosition"],
            self.setup["cameraTarget"],
            matrix,
            size)
        self.calibration: CameraCalibration = CameraCalibration(matrix.copy(),
                                                                np.zeros(5),
                                                                size[0],
                                                                size[1],
                                                                0)
        self.textures: boxTexture.StoneTextures = boxTexture.buildStoneTextures(
            layout["stoneMarkerSideMm"],
            self.setup["labelSideMm"],
            self.setup["stoneMarkerId"],
            self.setup["texturePxPerMm"],
            np.random.default_rng(self.setup["textureSeed"]))

        # 2. The scenes, by name. "Near / 2" and the like put one pile in each zone of the report
        self.scenes: dict[str, list[Placement]] = {
            "Across the table": [Placement(780, 850, 72, 1),
                                 Placement(1530, 1150, 55, 2),
                                 Placement(2520, 740, 78, 3)],
            "Empty": [],
            "Touching": [Placement(1320, 1000, 0, 2), Placement(1320, 1110, 0, 1)],
            "Hidden middle label": [Placement(1170, 1160, 80, 3, (1,))],
            "Occlusion": [Placement(1240, 1000, 90, 3), Placement(1460, 1000, 90, 1)],
            "Lost references": [Placement(1450, 850, 65, 2)],
        }
        for zone, x in (("Near", 750), ("Middle", 1550), ("Far", 2580)):
            for count, yaw in ((1, 25), (2, 70), (3, -55)):
                self.scenes[f"{zone} / {count}"] = [Placement(x, 1000, yaw, count)]

    # The BGR picture of a scene: stones, floor markers, noise and JPEG, always the same for a name.
    def render(self, name: str) -> np.ndarray:
        # 1. The stones. The table frame has Y towards the public; the scene frame has y to the
        #    left of the camera, so y and yaw change sign
        boxes: list[boxTexture.SceneBox] = []
        for pile in self.scenes[name]:
            for level in range(pile.count):
                boxes.append(boxTexture.buildLyingBox(pile.x,
                                                      -pile.y,
                                                      -pile.yaw,
                                                      level,
                                                      level in pile.hiddenLevels))
        options: sceneRenderer.SceneOptions = sceneRenderer.SceneOptions(
            noiseSigma=self.setup["noiseSigma"],
            jpegQuality=self.setup["jpegQuality"],
            floorColor=tuple(self.layout["floorBgr"]),
            lineColor=tuple(self.layout["lineBgr"]))

        # 2. The floor ArUco markers. "Lost references" keeps only one, to test a beacon that
        #    cannot place itself. The black square measures floorMarkerSideMm; a white quiet
        #    border goes around it. The tag is made at 100 px and padded with white (255) in
        #    proportion, so the whole printed square is floorMarkerSideMm * (1 + 2 * border) wide
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        for key, (x, y) in self.layout["floorCenters"].items():
            if name == "Lost references" and key != "20":
                continue
            border: float = self.setup["floorTagBorderRatio"]
            tag: np.ndarray = cv2.aruco.generateImageMarker(dictionary, int(key), 100)
            texture: np.ndarray = np.pad(tag, round(100 * border), constant_values=255)
            half: float = self.layout["floorMarkerSideMm"] * (0.5 + border)
            corners: np.ndarray = np.array([[x - half, -y + half, 0],
                                            [x + half, -y + half, 0],
                                            [x + half, -y - half, 0],
                                            [x - half, -y - half, 0]])
            options.floorDecals.append((corners, cv2.cvtColor(texture, cv2.COLOR_GRAY2BGR)))

        # 3. The picture, with the same noise every time
        return sceneRenderer.renderScene(self.camera,
                                         boxes,
                                         self.textures,
                                         options,
                                         np.random.default_rng(self.setup["renderSeed"]))
