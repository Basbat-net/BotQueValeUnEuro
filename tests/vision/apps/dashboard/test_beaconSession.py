"""Scene changes must never leave coordinates or loading messages from another selection."""
from concurrent.futures import Future

import pytest


def testReturnToDisplayedScene(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pg = pytest.importorskip("pyqtgraph")
    from vision.apps.dashboard.beaconSession import BeaconSession
    from vision.apps.dashboard.beaconSources import SimulatedBeaconSource

    app = pg.mkQApp()
    session = BeaconSession(SimulatedBeaconSource(), "")
    assert session.start() == ""
    session.timer.stop()
    # The first scene renders in the worker; wait for it and show it
    assert session.future is not None
    image, observation, elapsedMs = session.future.result()
    session.tick()
    name = session.panel.selector.currentText()
    assert session.displayed == name
    item, pile = session.panel.items[0]
    item.setSelected(True)
    assert f"{pile.x:.1f} mm" in session.panel.detail.text()
    job = Future()
    monkeypatch.setattr(session.worker, "submit", lambda *args: job)
    session.panel.selector.setCurrentText("Empty")
    session.tick()
    assert "Rendering Empty" in session.panel.window.statusBar().currentMessage()
    session.panel.selector.setCurrentText(name)
    job.set_result((image, observation, elapsedMs))
    session.tick()
    assert session.panel.window.statusBar().currentMessage() == ""
    assert f"{pile.x:.1f} mm" in session.panel.detail.text()
    item.setSelected(False)
    assert "Select a rectangle" in session.panel.detail.text()
    session.stop()
    session.stop()
    session.panel.window.close()
    session.panel.window.deleteLater()
    app.processEvents()
