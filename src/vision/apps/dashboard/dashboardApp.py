"""The vision dashboard: the camera with what is detected, a 3D twin of the stones, the numbers and the colour.

Run from the src/ folder (needs requirements-dashboard.txt; on Ubuntu, once: sudo apt install libxcb-cursor0):
    python3 -m vision.apps.dashboard.dashboardApp [configPath]
The synthetic demo:  python3 -m vision.apps.syntheticVideoApp, then open ~/visionTests/synthetic/demoConfig.json
The beacon map: --beacons (simulated webcam) or --beacons camera (the camera and calibration of the config).
Options for an automatic check: --screenshot window.png --frames 60 saves the window and quits.
"""

import argparse
import logging

from vision.apps.dashboard.dashboardModes import DashboardModes
from vision.apps.dashboard.dashboardStyle import createDashboardApplication
from vision.common.configLoader import chooseConfigPath, loadAppConfig


def main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Vision dashboard")
    parser.add_argument("configPath", nargs="?", default="", help="config file (default: config/visionConfig.json)")
    parser.add_argument("--screenshot", default="", help="save a picture of the window here and quit")
    parser.add_argument("--frames", type=int, default=60, help="images to process before the screenshot")
    parser.add_argument("--beacons", nargs="?", const="simulation", default=None, choices=["simulation", "camera"],
                        help="open the beacon map: simulated webcam (default) or the camera of the config")
    arguments: argparse.Namespace = parser.parse_args()
    isLoaded, config = loadAppConfig(arguments.configPath)
    if not isLoaded:
        return
    if not config.showWindow:
        logging.error("the dashboard needs a screen: showWindow is false or there is no display")
        return
    application = createDashboardApplication()
    modes = DashboardModes(config, chooseConfigPath(arguments.configPath), arguments.screenshot, arguments.frames,
                           arguments.beacons or "simulation")
    if arguments.beacons:
        modes.showBeacons()
    elif not modes.showRobot():
        return
    application.aboutToQuit.connect(modes.stop)
    application.exec()


if __name__ == "__main__":
    main()
