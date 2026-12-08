"""The vision dashboard: the camera with what is detected, a 3D twin of the stones, the numbers and
the colour.

Run from the src/ folder (needs requirements-dashboard.txt; on Ubuntu, once:
sudo apt install libxcb-cursor0):
    python3 -m vision.apps.dashboard.dashboardApp [configPath]
The synthetic demo: python3 -m vision.apps.syntheticVideoApp, then open
~/visionTests/synthetic/demoConfig.json
The beacon map: --beacons (simulated webcam) or --beacons camera (the camera and calibration of the
config).
Options for an automatic check: --screenshot window.png --frames 60 saves the window and quits.
Only one window is open at a time: the robot view or the beacon map. With a webcam both modes use
the same camera, so the one that has it always lets it go before the other one opens it.
"""

import argparse
import logging

from vision.apps.dashboard.beaconSession import BeaconSession
from vision.apps.dashboard.beaconSources import (
    CameraBeaconSource,
    SimulatedBeaconSource,
    loadCameraLayout,
)
from vision.apps.dashboard.dashboardSession import DashboardSession
from vision.apps.dashboard.dashboardStyle import createDashboardApplication
from vision.common.configLoader import chooseConfigPath, loadAppConfig
from vision.common.visionConfig import VisionConfig


# Owns the open window (robot or beacon) and the buttons that switch between them. Created once
# by main.
class DashboardModes:
    # Nothing is opened yet. beaconSource: "simulation" or "camera".
    def __init__(self,
                 config: VisionConfig,
                 configPath: str,
                 screenshot: str,
                 frames: int,
                 beaconSource: str = "simulation") -> None:
        # 1. The arguments of each new window
        self.config: VisionConfig = config
        self.configPath: str = configPath
        self.screenshot: str = screenshot
        self.frames: int = frames
        self.beaconSource: str = beaconSource

        # 2. No window yet
        self.beacon: BeaconSession | None = None
        self.robot: DashboardSession | None = None

    # Opens the robot view. If it fails, the beacon map stays (or comes back) and says why.
    # Returns True if the robot view opened.
    def showRobot(self) -> bool:
        # 1. Free the webcam first; the beacon window stays open until the robot view works
        usesCamera: bool = self.beacon is not None and self.beaconSource == "camera"
        if usesCamera and self.beacon is not None:
            self.beacon.stop()

        # 2. The robot view. If it fails and the camera was let go, a new beacon session takes
        #    the place of the stopped one (a camera reader cannot be started twice)
        session = DashboardSession(self.config, self.configPath, self.screenshot, self.frames)
        error = session.start()
        if error:
            session.stop()
            # deleteLater frees the window at the next turn of the Qt loop, not in the middle of
            # the button signal that got here
            session.window.window.deleteLater()
            logging.warning(error)
            # The stopped beacon session cannot start again: a new one opens first and the old
            # window closes after, so Qt never runs out of windows (it would quit)
            if usesCamera:
                old = self.beacon
                self.beacon = None
                self.showBeacons()
                if old is not None:
                    old.panel.window.close()
                    old.panel.window.deleteLater()
            # The error stays 6000 ms (6 s) in the status bar of the beacon map
            if self.beacon is not None:
                self.beacon.panel.window.statusBar().showMessage(error, 6000)
            return False

        # 3. It works: a button to go back to the beacons, and the beacon map closes
        self.robot = session
        toolbar = session.window.window.addToolBar("Sources")
        toolbar.addAction("Beacon map").triggered.connect(self.showBeacons)
        if self.beacon is not None:
            self.beacon.stop()
            self.beacon.panel.window.close()
            self.beacon.panel.window.deleteLater()
            self.beacon = None
        return True

    # Opens the beacon map; with a webcam, only after the robot view has let the camera go.
    def showBeacons(self) -> None:
        # 1. Already open (the robot view failed and the map stayed): only close the robot view
        if self.beacon is not None:
            self._closeRobot()
            return

        # 2. A new beacon session, shown before the robot window closes, so the application never
        #    runs out of windows
        if self.beaconSource == "camera":
            source: SimulatedBeaconSource | CameraBeaconSource = CameraBeaconSource(
                self.config,
                loadCameraLayout())
        else:
            source = SimulatedBeaconSource()
        beacon = BeaconSession(source, self.screenshot)
        beacon.panel.robotAction.triggered.connect(self.showRobot)
        beacon.panel.window.show()
        self._closeRobot()
        error: str = beacon.start()
        if error:
            logging.warning(error)
        self.beacon = beacon

    # Qt callback when the application quits.
    def stop(self) -> None:
        if self.robot is not None:
            self.robot.stop()
        if self.beacon is not None:
            self.beacon.stop()

    # Stops the robot view and closes its window, if it is open.
    def _closeRobot(self) -> None:
        if self.robot is not None:
            self.robot.stop()
            self.robot.window.window.close()
            self.robot.window.window.deleteLater()
            self.robot = None


# Reads the arguments and the config, and opens the robot view or the beacon map.
def main() -> None:
    # 1. Arguments and config
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Vision dashboard")
    parser.add_argument("configPath",
                        nargs="?",
                        default="",
                        help="config file (default: config/visionConfig.json)")
    parser.add_argument("--screenshot",
                        default="",
                        help="save a picture of the window here and quit")
    parser.add_argument("--frames",
                        type=int,
                        default=60,
                        help="images to process before the screenshot")
    # Without --beacons the robot view opens; --beacons alone opens the simulated beacon map, and
    # --beacons camera the real webcam. The beacon button of the robot view uses the same choice
    # (simulation when --beacons was not given)
    parser.add_argument("--beacons",
                        nargs="?",
                        const="simulation",
                        default=None,
                        choices=["simulation", "camera"],
                        help="open the beacon map: simulated webcam (default) "
                             "or the camera of the config")
    arguments: argparse.Namespace = parser.parse_args()
    isLoaded, config = loadAppConfig(arguments.configPath)
    if not isLoaded:
        return
    if not config.showWindow:
        logging.error("the dashboard needs a screen: showWindow is false or there is no display")
        return

    # 2. The first window, then Qt runs until the last one closes
    application = createDashboardApplication()
    modes = DashboardModes(config,
                           chooseConfigPath(arguments.configPath),
                           arguments.screenshot,
                           arguments.frames,
                           arguments.beacons or "simulation")
    if arguments.beacons:
        modes.showBeacons()
    elif not modes.showRobot():
        return
    application.aboutToQuit.connect(modes.stop)
    application.exec()


if __name__ == "__main__":
    main()
