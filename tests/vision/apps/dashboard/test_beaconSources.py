"""The webcam path of the beacon map, without a webcam: a folder of rendered pictures stands in for it."""

import time
from pathlib import Path

import cv2
import pytest

from vision.apps.dashboard.beaconSources import CameraBeaconSource
from vision.common.configLoader import saveCameraCalibration
from vision.common.visionConfig import FrameSourceMode, VisionConfig
from vision.fusion.beaconMap import BeaconMapper
from vision.geometry.beaconTable import loadProfile
from vision.simulation.beaconScenes import BeaconSimulator


def buildFolderCamera(folder: Path, withCalibration: bool) -> tuple[CameraBeaconSource, BeaconSimulator]:
    """One rendered picture in a folder, read as a camera; its lens saved as a calibration file."""
    layout = loadProfile("layout")
    simulator = BeaconSimulator(layout)
    assert cv2.imwrite(str(folder / "frame00.png"), simulator.render("Across the table"))
    config = VisionConfig()
    config.frameSource.mode = FrameSourceMode.IMAGES
    config.frameSource.imagesFolder = str(folder)
    config.calibrationFilePath = str(folder / "calibration.json")
    if withCalibration:
        assert saveCameraCalibration(config.calibrationFilePath, simulator.calibration)
    return CameraBeaconSource(config, layout), simulator


def takeFirstImage(source: CameraBeaconSource) -> tuple:
    """The reader thread needs a moment: wait at most 3 s for the first picture."""
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        isNew, image, timestampMs = source.takeImage("")
        if isNew:
            return image, timestampMs
        time.sleep(0.01)
    pytest.fail("no picture from the folder camera")


def testCameraSourceMapsLikeTheSimulation(tmp_path: Path) -> None:
    source, _ = buildFolderCamera(tmp_path, True)
    assert source.start() == ""
    image, timestampMs = takeFirstImage(source)
    source.stop()
    mapper = BeaconMapper(source.calibration, source.layout, marksFloor=False)
    observation = mapper.observe(image, "B1", timestampMs)
    assert observation.pose is not None and observation.status == ""
    # The seen floor is not measured with a camera, but the piles are
    assert observation.visible is None
    assert sorted(pile.label for pile in observation.piles) == ["1", "2", "3"]
    assert observation.markers is not None and len(observation.markers.stoneFaces) > 0


def testCameraSourceWithoutCalibrationSaysWhatToDo(tmp_path: Path) -> None:
    source, _ = buildFolderCamera(tmp_path, False)
    error = source.start()
    assert "cameraCalibrationApp" in error
    source.stop()


def testImageOfAnotherSizeIsExplained(tmp_path: Path) -> None:
    source, simulator = buildFolderCamera(tmp_path, True)
    mapper = BeaconMapper(simulator.calibration, source.layout, marksFloor=False)
    observation = mapper.observe(simulator.render("Empty")[::2, ::2], "B1", 0)
    assert observation.pose is None and observation.piles == []
    assert "calibrate at this size" in observation.status


def testLiveSessionShowsTheCamera(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pg = pytest.importorskip("pyqtgraph")
    from vision.apps.dashboard.beaconSession import BeaconSession

    app = pg.mkQApp()
    source, _ = buildFolderCamera(tmp_path, True)
    session = BeaconSession(source, "")
    assert session.start() == ""
    deadline = time.monotonic() + 5
    while session.panel.observation is None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)
    assert session.panel.observation is not None
    assert len(session.panel.items) == 3
    assert " ms · Select a rectangle" in session.panel.detail.text()
    assert not session.panel.selector.isVisible()
    session.stop()
    session.panel.window.close()
    session.panel.window.deleteLater()
    app.processEvents()
