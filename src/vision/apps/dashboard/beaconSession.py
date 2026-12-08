"""Maps beacon pictures in a worker thread, so Qt stays responsive.

The pictures come from beaconSources: the simulator or a real webcam.
Simulation: one picture per selected scene. Camera: the newest picture each time the worker is free,
so old pictures are dropped instead of piling up.
"""

from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
from pyqtgraph.Qt import QtCore

from vision.apps.dashboard.beaconPanel import BeaconPanel
from vision.apps.dashboard.beaconSources import CameraBeaconSource, SimulatedBeaconSource
from vision.fusion.beaconMap import BeaconMapper


# One beacon window: its picture source, its mapper and the timer that moves them. Created by
# DashboardModes each time the beacon map opens.
class BeaconSession:
    # Builds the window and the worker; nothing starts yet. screenshot: for the automatic check,
    # save a picture of the window after the first map, then quit (empty = never).
    def __init__(self, source: SimulatedBeaconSource | CameraBeaconSource, screenshot: str) -> None:
        # 1. The window, with the scenes to choose and the selection of the map connected
        self.source: SimulatedBeaconSource | CameraBeaconSource = source
        self.panel: BeaconPanel = BeaconPanel(source.layout, source.isLive)
        self.panel.selector.addItems(source.sceneNames)
        selectionSignal = self.panel.map.scene().selectionChanged
        self.selectionConnection: QtCore.QMetaObject.Connection = selectionSignal.connect(
            self.panel.selectionChanged)

        # 2. One worker thread and what it is doing. The mapper is built in start(): a camera only
        #    knows its lens calibration then. rendering and displayed are names of simulated
        #    scenes: a result that arrives for a scene no longer selected is thrown away
        self.mapper: BeaconMapper | None = None
        self.screenshot: str = screenshot
        self.worker: ThreadPoolExecutor = ThreadPoolExecutor(max_workers=1)
        self.future: Future | None = None
        self.frameNumber: int = 0
        self.rendering: str = ""
        self.displayed: str = ""
        self.errorText: str = ""
        self.isStopped: bool = False

        # 3. The timer that moves everything (started by start())
        self.timer: QtCore.QTimer = QtCore.QTimer()
        self.timer.timeout.connect(self.tick)

    # Shows the window and starts the source. Returns "" if it works, or the error text (also
    # shown in the window).
    def start(self) -> str:
        # 1. The window, and the source; if it cannot start, the window says why
        self.panel.window.show()
        self.errorText = self.source.start()
        if self.errorText:
            self.panel.detail.setText(f"Not started · {self.errorText}")
            if self.screenshot:
                # Nothing will be shown: save the message now, after Qt has drawn the window
                QtCore.QTimer.singleShot(200, self._saveScreenshotAndQuit)
            return self.errorText

        # 2. The mapper. The seen floor only works with the colours of the simulated floor
        self.mapper = BeaconMapper(self.source.calibration,
                                   self.source.layout,
                                   not self.source.isLive)
        # Every 40 ms (25 times a second) the timer looks for a finished map
        self.timer.start(40)
        self.tick()
        return ""

    # Qt callback of the timer: shows a finished result and, when the worker is free, gives it the
    # next picture.
    def tick(self) -> None:
        # 1. A finished result. It is None only if the session stopped while the worker was busy;
        #    a simulated scene is shown only if it is still the one selected
        name = self.panel.selector.currentText()
        if self.future is not None and self.future.done():
            image, result, elapsedMs = self.future.result()
            self.future = None
            self.panel.window.statusBar().clearMessage()
            if result is not None and (self.source.isLive or name == self.rendering):
                self.panel.display(image, result, elapsedMs)
                self.displayed = name
                if self.screenshot:
                    self._saveScreenshotAndQuit()
        if self.future is not None:
            return

        # 2. Camera: the newest picture to the worker, or say why none arrives
        if self.source.isLive:
            # A camera has no scenes: the name is empty
            isNew, image, timestampMs = self.source.takeImage("")
            if isNew:
                self.future = self.worker.submit(self.mapImage, image, timestampMs)
                return
            problem: str = self.source.problem()
            if problem:
                self.panel.window.statusBar().showMessage(problem)

        # 3. Simulation: render the selected scene, only if it is not the one shown
        elif name != self.displayed:
            self.rendering = name
            self.frameNumber += 1
            self.panel.window.statusBar().showMessage(f"Rendering {name}…")
            self.future = self.worker.submit(self.process, name, self.frameNumber)

    # For automatic checks: a picture of the window, then the application ends.
    def _saveScreenshotAndQuit(self) -> None:
        self.panel.window.grab().save(self.screenshot)
        QtCore.QCoreApplication.quit()

    # Simulation, in the worker: renders the scene and maps it. Returns (image, observation,
    # elapsedMs), as mapImage. The time of a scene is made up: 1 s per scene rendered.
    def process(self, name: str, frame: int) -> tuple:
        _, image, _ = self.source.takeImage(name)
        return self.mapImage(image, frame * 1000)

    # In the worker: the picture, what the beacon saw in it and how long it took in ms. "B1" is the
    # name of this beacon camera in the observation (there is only one for now).
    def mapImage(self, image: np.ndarray, timestampMs: int) -> tuple:
        clock = QtCore.QElapsedTimer()
        clock.start()
        observation = None
        if self.mapper is not None:
            observation = self.mapper.observe(image, "B1", timestampMs)
        return image, observation, clock.nsecsElapsed() / 1e6

    # Stops the timer, the worker and the source. Safe to call twice.
    def stop(self) -> None:
        if self.isStopped:
            return
        self.isStopped = True
        self.timer.stop()
        # No mapper: a job not started yet maps nothing. Disconnected: no selection callback
        # while the scene is destroyed. wait=False: the window does not freeze for the worker
        self.mapper = None
        QtCore.QObject.disconnect(self.selectionConnection)
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.source.stop()
