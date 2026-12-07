"""Maps beacon pictures in a worker thread, so Qt stays responsive.

Simulation: one picture per selected scene. Camera: the newest picture each time the worker is free,
so old pictures are dropped instead of piling up.
"""

from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
from pyqtgraph.Qt import QtCore

from vision.apps.dashboard.beaconPanel import BeaconPanel
from vision.apps.dashboard.beaconSources import CameraBeaconSource, SimulatedBeaconSource
from vision.fusion.beaconMap import BeaconMapper


class BeaconSession:
    """One beacon window: its picture source, its mapper and the timer that moves them."""

    def __init__(self, source: SimulatedBeaconSource | CameraBeaconSource, screenshot: str) -> None:
        self.source = source
        self.panel = BeaconPanel(source.layout, source.isLive)
        self.panel.selector.addItems(source.sceneNames)
        self.selectionConnection = self.panel.map.scene().selectionChanged.connect(self.panel.selectionChanged)
        # Built in start(): a camera only knows its lens calibration then
        self.mapper: BeaconMapper | None = None
        self.screenshot = screenshot
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.future: Future | None = None
        self.frameNumber = 0
        self.rendering = ""
        self.displayed = ""
        self.errorText = ""
        self.isStopped = False
        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.tick)

    def start(self) -> str:
        """Shows the window and starts the source. Empty text if it works; else the window says why."""
        self.panel.window.show()
        self.errorText = self.source.start()
        if self.errorText:
            self.panel.detail.setText(f"Not started · {self.errorText}")
            if self.screenshot:
                # Nothing will be shown: save the message now, after Qt has drawn the window
                QtCore.QTimer.singleShot(200, self._saveScreenshotAndQuit)
            return self.errorText
        # The seen floor only works with the colours of the simulated floor
        self.mapper = BeaconMapper(self.source.calibration, self.source.layout, not self.source.isLive)
        self.timer.start(40)
        self.tick()
        return ""

    def tick(self) -> None:
        """Shows a finished result and, when the worker is free, gives it the next picture."""
        name = self.panel.selector.currentText()
        if self.future is not None and self.future.done():
            image, result, elapsedMs = self.future.result()
            self.future = None
            self.panel.window.statusBar().clearMessage()
            # result is None only if the session stopped while the worker was busy
            if result is not None and (self.source.isLive or name == self.rendering):
                self.panel.display(image, result, elapsedMs)
                self.displayed = name
                if self.screenshot:
                    self._saveScreenshotAndQuit()
        if self.future is not None:
            return
        if self.source.isLive:
            self._takeCameraImage()
        elif name != self.displayed:
            self.rendering = name
            self.frameNumber += 1
            self.panel.window.statusBar().showMessage(f"Rendering {name}…")
            self.future = self.worker.submit(self.process, name, self.frameNumber)

    def _saveScreenshotAndQuit(self) -> None:
        """For automatic checks: a picture of the window, then the application ends."""
        self.panel.window.grab().save(self.screenshot)
        QtCore.QCoreApplication.quit()

    def _takeCameraImage(self) -> None:
        """Gives the newest camera picture to the worker, or says why none arrives."""
        isNew, image, timestampMs = self.source.takeImage("")
        if isNew:
            self.future = self.worker.submit(self.mapImage, image, timestampMs)
            return
        problem: str = self.source.problem()
        if problem:
            self.panel.window.statusBar().showMessage(problem)

    def process(self, name: str, frame: int) -> tuple:
        """Simulation, in the worker: renders the scene and maps it."""
        _, image, _ = self.source.takeImage(name)
        return self.mapImage(image, frame * 1000)

    def mapImage(self, image: np.ndarray, timestampMs: int) -> tuple:
        """In the worker: the picture, what the beacon saw in it and how long it took in ms."""
        clock = QtCore.QElapsedTimer()
        clock.start()
        observation = self.mapper.observe(image, "B1", timestampMs) if self.mapper is not None else None
        return image, observation, clock.nsecsElapsed() / 1e6

    def stop(self) -> None:
        """Stops the timer, the worker and the source. Safe to call twice."""
        if self.isStopped:
            return
        self.isStopped = True
        self.timer.stop()
        self.mapper = None
        QtCore.QObject.disconnect(self.selectionConnection)
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.source.stop()
