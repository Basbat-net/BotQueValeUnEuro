"""One-view map regressions, measured against the independent scene renderer."""

import cv2
import numpy as np
import pytest

from vision.fusion.beaconMap import BeaconMapper, Pile
from vision.geometry.beaconTable import loadProfile, locateTable
from vision.simulation.beaconScenes import BeaconSimulator, Placement


@pytest.fixture(scope="module")
def demo() -> tuple[BeaconSimulator, BeaconMapper]:
    layout = loadProfile("layout")
    simulator = BeaconSimulator(layout)
    return simulator, BeaconMapper(simulator.calibration, layout)


@pytest.mark.parametrize("name", ["Across the table", "Touching", "Hidden middle label", "Empty", "Lost references"])
def testBeaconMap(demo: tuple[BeaconSimulator, BeaconMapper], name: str) -> None:
    simulator, mapper = demo
    result = mapper.observe(simulator.render(name), "B1", 1250)
    assert (result.cameraId, result.timestampMs) == ("B1", 1250)
    if name == "Lost references":
        assert result.pose is None and result.visible is None and result.piles == []
        return
    assert result.pose is not None and result.visible is not None
    assert result.visible.any() and not result.visible.all()
    truth = simulator.scenes[name]
    assert len(result.piles) == len(truth)
    for expected in truth:
        pile = min(result.piles, key=lambda item: np.hypot(item.x-expected.x, item.y-expected.y))
        assert np.hypot(pile.x-expected.x, pile.y-expected.y) < 15
        assert abs((pile.yaw-expected.yaw+90) % 180-90) < 5
        if name == "Hidden middle label":
            # The middle stone is not read, but the top one cannot float: 3, with level 1 inferred
            assert pile.label == "3" and pile.inferredLevels == {1}
        if name == "Across the table":
            assert pile.label == str(expected.count)
        assert not result.visible[int(pile.y // 50), int(pile.x // 50)]


@pytest.mark.parametrize("kind", ["gray", "fourChannels", "float", "wrongSize", "empty"])
def testUnusableBeaconFrame(demo: tuple[BeaconSimulator, BeaconMapper], kind: str) -> None:
    simulator, mapper = demo
    image = simulator.render("Across the table")
    if kind == "gray":
        image = image[:, :, 0]
    elif kind == "fourChannels":
        image = np.concatenate((image, image[:, :, :1]), axis=2)
    elif kind == "float":
        image = image.astype(np.float32)
    elif kind == "wrongSize":
        image = image[::2, ::2]
    else:
        image = image[:0]
    result = mapper.observe(image, "B1", 1251)
    assert result.pose is None and not result.piles and result.visible is None


def testOneDamagedReference(demo: tuple[BeaconSimulator, BeaconMapper]) -> None:
    simulator, mapper = demo
    image = simulator.render("Empty")
    markers = mapper.detector.detect(image).otherMarkers
    assert len(markers) == 4
    markers[0].cornersPx[1] += (15, 20)
    assert locateTable(markers, mapper.calibration, mapper.layout) is not None
    markers[1].cornersPx[1] += (15, 20)
    assert locateTable(markers, mapper.calibration, mapper.layout) is None


@pytest.mark.parametrize("target", [Placement(2667.39, 591.67, -0.16, 3), Placement(746.82, 1548.77, 29.77, 1)])
def testCompressedBeaconViews(demo: tuple[BeaconSimulator, BeaconMapper], target: Placement) -> None:
    simulator, mapper = demo
    simulator.scenes["Compression"] = [target]
    image = cv2.GaussianBlur(simulator.render("Compression"), (3, 3), 0.7)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 75])
    assert ok
    observation = mapper.observe(cv2.imdecode(encoded, cv2.IMREAD_COLOR), "B1", 1)
    assert observation.pose is not None
    assert len(observation.piles) == 1
    pile = observation.piles[0]
    assert np.hypot(pile.x-target.x, pile.y-target.y) < 15
    assert pile.count <= target.count
    if pile.exact:
        assert pile.count == target.count


def testDistantReferencePair(demo: tuple[BeaconSimulator, BeaconMapper]) -> None:
    simulator, mapper = demo
    markers = mapper.detector.detect(simulator.render("Empty")).otherMarkers
    distant = [marker for marker in markers if marker.markerId in (21, 23)]
    assert len(distant) == 2
    assert locateTable(distant, mapper.calibration, mapper.layout) is None


def testTouchingPileInfersItsHiddenBase(demo: tuple[BeaconSimulator, BeaconMapper]) -> None:
    simulator, mapper = demo
    piles = mapper.observe(simulator.render("Touching"), "B1", 1).piles
    back = min(piles, key=lambda item: item.y)
    # Only the second stone of the back pile is read (side and top): the base is inferred, total 2
    assert back.label == "2" and back.inferredLevels == {0}


def testCalibrationUncertaintyIsReported(demo: tuple[BeaconSimulator, BeaconMapper]) -> None:
    simulator, mapper = demo
    markers = mapper.detector.detect(simulator.render("Empty")).otherMarkers
    pose = locateTable(markers, mapper.calibration, mapper.layout)
    assert pose is not None and 0 < pose.uncertaintyMm <= mapper.layout["maxTableUncertaintyMm"]
    three = locateTable(markers[:3], mapper.calibration, mapper.layout)
    assert three is not None and three.uncertaintyMm > pose.uncertaintyMm


@pytest.mark.parametrize(("levels", "exact", "label"), [({0}, False, "≥1"), ({2}, True, "3"), ({0, 1}, True, "2")])
def testPileLabel(levels: set[int], exact: bool, label: str) -> None:
    pile = Pile(0, 0, 0, levels, exact)
    assert pile.label == label
    assert pile.inferredLevels == set(range(pile.count)) - levels
