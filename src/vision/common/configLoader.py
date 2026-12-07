"""Reads and writes the JSON files of the vision module.

Every function returns a success flag instead of raising errors,
so the caller decides what to do when a file is missing or broken.
The reason of each failure is written with logging.
"""

import json
import logging
import os
import sys

import numpy as np

from vision.common.visionConfig import CameraCalibration, VisionConfig


# Turns a path relative to the vision/ folder into an absolute one.
# Absolute paths and empty paths (a setting that is not used) are returned unchanged.
def resolveVisionPath(path: str) -> str:
    if path == "" or os.path.isabs(path):
        return path
    # This file is in vision/common/: two folders up is vision/
    visionFolder: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(visionFolder, path)


# Reads a JSON file that must hold an object {...}.
# Returns (isRead, content); a missing, unreadable or invalid file gives (False, {}).
def readJsonFile(filePath: str) -> tuple[bool, dict]:
    # 1. The file must exist
    if not os.path.isfile(filePath):
        logging.warning("file not found: %s", filePath)
        return False, {}

    # 2. Read it. Recovery only: a broken or wrongly encoded file is reported, not propagated.
    #    utf-8-sig also reads the files that some Windows editors save with a BOM
    try:
        with open(filePath, encoding="utf-8-sig") as jsonFile:
            content: object = json.load(jsonFile)
    except (OSError, ValueError) as error:
        logging.warning("cannot read %s: %s", filePath, error)
        return False, {}

    # 3. Only an object has named sections
    if not isinstance(content, dict):
        logging.warning("%s: the file must hold a JSON object {...}", filePath)
        return False, {}
    return True, content


# Copies the values of one JSON section onto a config dataclass, checking each one against
# the type of the default it replaces. An unknown key or a value of the wrong type is reported
# and keeps its default. Returns False if any value was rejected.
def applyJsonValues(target: object, jsonValues: object, sectionName: str) -> bool:
    # 1. A section must be an object
    if not isinstance(jsonValues, dict):
        logging.error("%s: expected a JSON object {...}", sectionName)
        return False

    # 2. Each key must exist in the dataclass
    currentValues: dict = vars(target)
    isValid: bool = True
    for key, value in jsonValues.items():
        if key not in currentValues:
            logging.error("%s: unknown key '%s'", sectionName, key)
            isValid = False
            continue

        # 3. Each value must have the type of its default
        defaultValue: object = currentValues[key]
        convertedValue: object = value
        if hasattr(type(defaultValue), "__members__"):
            # An Enum (frame source mode, transport...) is written in the JSON as its text value.
            # Every Enum class has __members__: checking it avoids one more import
            enumType: type = type(defaultValue)
            # The type checker cannot know enumType is an Enum class (checked just above)
            enumMembers: list = list(enumType)  # pyright: ignore[reportArgumentType]
            allowedTexts: list[object] = [member.value for member in enumMembers]
            isAccepted: bool = value in allowedTexts
            if isAccepted:
                convertedValue = enumType(value)
        elif isinstance(defaultValue, bool) or isinstance(value, bool):
            # bool goes before int because in Python True is also an int
            isAccepted = isinstance(defaultValue, bool) and isinstance(value, bool)
        elif isinstance(defaultValue, float) and isinstance(value, int):
            # JSON writes 25.0 as 25: an int is accepted where a float is expected
            isAccepted = True
            convertedValue = float(value)
        else:
            isAccepted = isinstance(value, type(defaultValue))

        # 4. Keep the value, or report it and keep the default
        if isAccepted:
            setattr(target, key, convertedValue)
        else:
            logging.error("%s.%s: wrong value %r", sectionName, key, value)
            isValid = False
    return isValid


# The config file given by the app, else the first command line argument, else the default.
def chooseConfigPath(argumentPath: str = "") -> str:
    if argumentPath != "":
        return argumentPath
    # Options such as --screenshot are not a config path
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        return sys.argv[1]
    return resolveVisionPath("config/visionConfig.json")


# Common start of every app: logging, the config file and the screen check.
# configPath empty means: the first command line argument, or config/visionConfig.json.
# Missing keys keep their default value. Returns False if the file cannot be read or holds an
# unknown key or a wrong value (the config is still returned, with the defaults).
def loadAppConfig(configPath: str = "") -> tuple[bool, VisionConfig]:
    # 1. Logging, the config path and reading the JSON file
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    chosenPath: str = chooseConfigPath(configPath)
    config: VisionConfig = VisionConfig()
    isRead, content = readJsonFile(chosenPath)
    if not isRead:
        logging.error("could not use the config file: %s", chosenPath)
        return False, config

    # 2. Top-level values, then every section
    sections: dict = {"frameSource": config.frameSource,
                      "calibrationBoard": config.calibrationBoard,
                      "aruco": config.aruco,
                      "viewer": config.viewer,
                      "stone": config.stone,
                      "cameraMount": config.cameraMount,
                      "color": config.color,
                      "fusion": config.fusion,
                      "output": config.output,
                      "sender": config.sender}
    topLevelValues: dict = {key: value for key, value in content.items() if key not in sections}
    isValid: bool = applyJsonValues(config, topLevelValues, "config")
    # applyJsonValues goes first: "and" would skip it after the first error, and every wrong
    # key of every section must be logged at once
    for sectionName, section in sections.items():
        isValid = applyJsonValues(section, content.get(sectionName, {}), sectionName) and isValid

    # 3. Paths resolved from vision/, so they do not depend on the folder the app is launched
    #    from. The recordings go outside the repo, so a path starting with ~ is accepted.
    #    Only then the result of step 2 is checked: even a rejected config is returned with its
    #    paths resolved
    config.calibrationFilePath = resolveVisionPath(config.calibrationFilePath)
    config.frameSource.videoPath = resolveVisionPath(config.frameSource.videoPath)
    config.frameSource.imagesFolder = resolveVisionPath(config.frameSource.imagesFolder)
    recordingsFolder: str = os.path.expanduser(config.viewer.recordingsFolder)
    config.viewer.recordingsFolder = resolveVisionPath(recordingsFolder)
    if not isValid:
        logging.error("could not use the config file: %s", chosenPath)
        return False, config

    # 4. No window without a screen: on Linux over SSH (the robot) cv2.imshow kills the program
    hasScreen: bool = (os.environ.get("DISPLAY", "") != ""
                       or os.environ.get("WAYLAND_DISPLAY", "") != "")
    if config.showWindow and sys.platform.startswith("linux") and not hasScreen:
        logging.warning("no screen found: showWindow turned off")
        config.showWindow = False
    return True, config


# Reads the camera matrix and distortion saved by the calibration app.
# On failure the calibration is empty (widthPx 0): never use it when the flag is False.
def loadCameraCalibration(filePath: str) -> tuple[bool, CameraCalibration]:
    # 1. The file must hold every key
    emptyCalibration: CameraCalibration = CameraCalibration(np.eye(3), np.zeros(5), 0, 0, 0.0)
    requiredKeys: tuple[str, ...] = ("cameraMatrix",
                                     "distCoeffs",
                                     "widthPx",
                                     "heightPx",
                                     "reprojectionErrorPx")
    isRead, content = readJsonFile(filePath)
    if not isRead or not all(key in content for key in requiredKeys):
        logging.warning("no complete calibration in %s", filePath)
        return False, emptyCalibration

    # 2. Numbers. Recovery only: a file edited by hand may hold text or null instead of numbers.
    #    OpenCV may save distCoeffs as 1 x 5: flatten() takes both forms
    try:
        calibration: CameraCalibration = CameraCalibration(
            cameraMatrix=np.array(content["cameraMatrix"], dtype=np.float64),
            distCoeffs=np.array(content["distCoeffs"], dtype=np.float64).flatten(),
            widthPx=int(content["widthPx"]),
            heightPx=int(content["heightPx"]),
            reprojectionErrorPx=float(content["reprojectionErrorPx"]))
    except (TypeError, ValueError):
        logging.warning("%s: the calibration values are not numbers", filePath)
        return False, emptyCalibration

    # 3. The shapes OpenCV expects
    if calibration.cameraMatrix.shape != (3, 3) or calibration.distCoeffs.shape != (5,):
        logging.warning("%s: expected a 3x3 matrix and 5 distortion values", filePath)
        return False, emptyCalibration
    return True, calibration


# Writes the calibration as JSON. Returns False if the file cannot be written.
def saveCameraCalibration(filePath: str, calibration: CameraCalibration) -> bool:
    # 1. The calibration as plain JSON values
    content: dict = {"cameraMatrix": calibration.cameraMatrix.tolist(),
                     "distCoeffs": calibration.distCoeffs.tolist(),
                     "widthPx": calibration.widthPx,
                     "heightPx": calibration.heightPx,
                     "reprojectionErrorPx": calibration.reprojectionErrorPx}

    # 2. Write it. Recovery only: a missing or read-only folder must not end the program
    try:
        with open(filePath, "w", encoding="utf-8") as jsonFile:
            json.dump(content, jsonFile, indent=2)
    except OSError as error:
        logging.error("could not write %s: %s", filePath, error)
        return False
    return True


# Writes a whole config as JSON: each section (a dataclass) as its fields, each mode (Enum)
# as its text. Returns False if the file cannot be written.
def saveVisionConfig(filePath: str, config: VisionConfig) -> bool:
    return _writeConfig(filePath, config)


# Replaces some keys of one section of a config file and keeps everything else as it was.
# Used by the dashboard to save the colour range measured on the table. False if it cannot.
def saveConfigSection(filePath: str, sectionName: str, values: dict) -> bool:
    # 1. Read the whole file
    isRead, content = readJsonFile(filePath)
    if not isRead:
        return False

    # 2. Change only the given keys of the section, and write the file
    section: object = content.get(sectionName, {})
    if not isinstance(section, dict):
        logging.error("%s: section '%s' is not a JSON object", filePath, sectionName)
        return False
    section.update(values)
    content[sectionName] = section
    return _writeConfig(filePath, content)


# Writes a config (dataclass or dict) to a temporary file and only then replaces the real one,
# so a failure halfway never leaves a broken config. Returns False if it cannot.
def _writeConfig(filePath: str, content: VisionConfig | dict) -> bool:
    # 1. A temporary name nobody else uses ("x" fails instead of overwriting)
    temporaryPath: str = f"{filePath}.{os.urandom(8).hex()}.tmp"

    # 2. Write and rename. Recovery only: a full disk or a read-only folder must not end the
    #    program. Enums are written as their text, dataclasses as their fields
    try:
        with open(temporaryPath, "x", encoding="utf-8") as jsonFile:
            json.dump(content,
                      jsonFile,
                      indent=2,
                      default=lambda value: (value.value if hasattr(type(value), "__members__")
                                             else vars(value)))
            jsonFile.write("\n")
        os.replace(temporaryPath, filePath)
    except OSError as error:
        logging.error("could not write %s: %s", filePath, error)

        # Remove what was left of the temporary file. FileExistsError means that name was
        # already there, made by someone else: it is not ours to delete
        if os.path.isfile(temporaryPath) and not isinstance(error, FileExistsError):
            try:
                os.remove(temporaryPath)
            except OSError as cleanupError:
                logging.warning("could not remove %s: %s", temporaryPath, cleanupError)
        return False
    return True
