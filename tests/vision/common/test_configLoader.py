"""Tests of the JSON config: new sections, enums, unknown keys and saving one section."""

import json
from pathlib import Path

from vision.common.configLoader import loadAppConfig, resolveVisionPath, saveConfigSection
from vision.common.visionConfig import MarkerAxis


def writeConfig(folder: Path, content: dict) -> str:
    path: Path = folder / "config.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    return str(path)


def testTheConfigOfTheRepoLoads() -> None:
    isLoaded, config = loadAppConfig(resolveVisionPath("config/visionConfig.json"))
    assert isLoaded
    assert config.aruco.markerLongAxis == MarkerAxis.X
    assert config.stone.lengthMm == 320.0


def testUnknownKeyOrWrongValueIsRejected(tmp_path: Path) -> None:
    for content in ({"cameraMount": {"heightMm": 300}}, {"output": {"transport": "carrier pigeon"}},
                    {"color": {"hueMin": "brown"}}):
        isLoaded, _ = loadAppConfig(writeConfig(tmp_path, content))
        assert not isLoaded


def testSaveSectionKeepsTheRestOfTheFile(tmp_path: Path) -> None:
    path: str = writeConfig(tmp_path, {"color": {"hueMin": 5, "minAreaPx": 600}, "showWindow": False})
    assert saveConfigSection(path, "color", {"hueMin": 8, "hueMax": 22})
    saved: dict = json.loads(Path(path).read_text(encoding="utf-8"))
    assert saved == {"color": {"hueMin": 8, "minAreaPx": 600, "hueMax": 22}, "showWindow": False}
    assert not saveConfigSection(str(tmp_path / "missing.json"), "color", {"hueMin": 1})
