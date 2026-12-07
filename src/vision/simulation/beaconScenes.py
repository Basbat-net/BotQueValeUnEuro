"""Reproducible stills from a side beacon. Truth is available only to the evaluator."""

from dataclasses import dataclass

import cv2
import numpy as np

from vision.common.visionConfig import CameraCalibration
from vision.geometry.beaconTable import loadProfile
from vision.simulation import boxTexture, sceneCamera, sceneRenderer


@dataclass(frozen=True)
class Placement:
    """Ground truth of one pile, in the displayed table frame (Y towards the public)."""

    x: float
    y: float
    yaw: float
    count: int
    hiddenLevels: tuple[int, ...] = ()


def demoScenes() -> dict[str, list[Placement]]:
    """The scenes of the demo and of the accuracy report, by name."""
    scenes = {
        "Across the table": [Placement(780, 850, 72, 1), Placement(1530, 1150, 55, 2), Placement(2520, 740, 78, 3)],
        "Empty": [],
        "Touching": [Placement(1320, 1000, 0, 2), Placement(1320, 1110, 0, 1)],
        "Hidden middle label": [Placement(1170, 1160, 80, 3, (1,))],
        "Occlusion": [Placement(1240, 1000, 90, 3), Placement(1460, 1000, 90, 1)],
        "Lost references": [Placement(1450, 850, 65, 2)],
    }
    for zone, x in (("Near", 750), ("Middle", 1550), ("Far", 2580)):
        for count, yaw in ((1, 25), (2, 70), (3, -55)):
            scenes[f"{zone} / {count}"] = [Placement(x, 1000, yaw, count)]
    return scenes


class BeaconSimulator:
    """One beacon camera looking at the table, built with the simulation camera maths, not with geometry/."""

    def __init__(self, layout: dict) -> None:
        self.layout = layout
        self.setup = loadProfile("simulator")
        size = tuple(self.setup["imageSize"])
        matrix = sceneCamera.buildCameraMatrix(size[0], size[1], self.setup["horizontalFovDeg"])
        self.camera = sceneCamera.buildLookAtCamera(
            self.setup["cameraPosition"], self.setup["cameraTarget"], matrix, size
        )
        self.calibration = CameraCalibration(matrix.copy(), np.zeros(5), size[0], size[1], 0)
        self.textures = boxTexture.buildStoneTextures(
            layout["stoneMarkerSideMm"], self.setup["labelSideMm"], self.setup["stoneMarkerId"],
            self.setup["texturePxPerMm"], np.random.default_rng(self.setup["textureSeed"])
        )
        self.scenes = demoScenes()

    def render(self, name: str) -> np.ndarray:
        """The BGR picture of a scene: stones, floor markers, noise and JPEG, always the same for a name."""
        boxes = []
        for pile in self.scenes[name]:
            for level in range(pile.count):
                boxes.append(boxTexture.buildLyingBox(pile.x, -pile.y, -pile.yaw, level, level in pile.hiddenLevels))
        options = sceneRenderer.SceneOptions(
            noiseSigma=self.setup["noiseSigma"],
            jpegQuality=self.setup["jpegQuality"],
            floorColor=tuple(self.layout["floorBgr"]),
            lineColor=tuple(self.layout["lineBgr"]),
        )
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        for key, (x, y) in self.layout["floorCenters"].items():
            if name == "Lost references" and key != "20":
                continue
            # The black square measures floorMarkerSideMm; a white quiet border goes around it
            border: float = self.setup["floorTagBorderRatio"]
            tag = cv2.aruco.generateImageMarker(dictionary, int(key), 100)
            texture = np.pad(tag, round(100 * border), constant_values=255)
            half = self.layout["floorMarkerSideMm"] * (0.5 + border)
            corners = np.array(
                [[x - half, -y + half, 0], [x + half, -y + half, 0], [x + half, -y - half, 0], [x - half, -y - half, 0]]
            )
            options.floorDecals.append((corners, cv2.cvtColor(texture, cv2.COLOR_GRAY2BGR)))
        return sceneRenderer.renderScene(self.camera, boxes, self.textures, options, np.random.default_rng(self.setup["renderSeed"]))
