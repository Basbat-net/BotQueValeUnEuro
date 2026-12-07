"""Switch between the robot dashboard and the beacon map (simulated or with a real webcam).

Only one window is open at a time. With a webcam both modes use the same camera, so the one that has it
always lets it go before the other one opens it.
"""

import logging

from vision.apps.dashboard.beaconSession import BeaconSession
from vision.apps.dashboard.beaconSources import (
    CameraBeaconSource,
    SimulatedBeaconSource,
    loadCameraLayout,
)
from vision.apps.dashboard.dashboardSession import DashboardSession
from vision.common.visionConfig import VisionConfig


class DashboardModes:
    """Owns the open window (robot or beacon) and the buttons that switch between them."""

    def __init__(self, config: VisionConfig, configPath: str, screenshot: str, frames: int,
                 beaconSource: str = "simulation") -> None:
        self.config = config
        self.configPath = configPath
        self.screenshot = screenshot
        self.frames = frames
        # "simulation" or "camera"
        self.beaconSource = beaconSource
        self.beacon: BeaconSession | None = None
        self.robot: DashboardSession | None = None

    def showRobot(self) -> bool:
        """Opens the robot view. If it fails, the beacon map stays (or comes back) and says why."""
        usesCamera: bool = self.beacon is not None and self.beaconSource == "camera"
        if usesCamera and self.beacon is not None:
            # Free the webcam first; the window stays open until the robot view works
            self.beacon.stop()
        session = DashboardSession(self.config, self.configPath, self.screenshot, self.frames)
        error = session.start()
        if error:
            session.stop()
            session.window.window.deleteLater()
            logging.warning(error)
            if usesCamera:
                self._reopenBeacons()
            if self.beacon is not None:
                self.beacon.panel.window.statusBar().showMessage(error, 6000)
            return False
        self.robot = session
        toolbar = session.window.window.addToolBar("Sources")
        toolbar.addAction("Beacon map").triggered.connect(self.showBeacons)
        self._closeBeacons()
        return True

    def showBeacons(self) -> None:
        """Opens the beacon map; with a webcam, only after the robot view has let the camera go."""
        if self.beacon is not None:
            self._closeRobot()
            return
        source = SimulatedBeaconSource() if self.beaconSource != "camera" \
            else CameraBeaconSource(self.config, loadCameraLayout())
        beacon = BeaconSession(source, self.screenshot)
        beacon.panel.robotAction.triggered.connect(self.showRobot)
        # Shown before the robot window closes, so the application never runs out of windows
        beacon.panel.window.show()
        self._closeRobot()
        error: str = beacon.start()
        if error:
            logging.warning(error)
        self.beacon = beacon

    def stop(self) -> None:
        """Called when the application quits."""
        if self.robot is not None:
            self.robot.stop()
        if self.beacon is not None:
            self.beacon.stop()

    def _reopenBeacons(self) -> None:
        """A new beacon session in place of a stopped one (a camera reader cannot be started twice)."""
        old = self.beacon
        self.beacon = None
        self.showBeacons()
        if old is not None:
            old.panel.window.close()
            old.panel.window.deleteLater()

    def _closeRobot(self) -> None:
        """Stops the robot view and closes its window, if it is open."""
        if self.robot is not None:
            self.robot.stop()
            self.robot.window.window.close()
            self.robot.window.window.deleteLater()
            self.robot = None

    def _closeBeacons(self) -> None:
        """Stops the beacon map and closes its window, if it is open."""
        if self.beacon is not None:
            self.beacon.stop()
            self.beacon.panel.window.close()
            self.beacon.panel.window.deleteLater()
            self.beacon = None
