# CLAUDE.md — src/vision

Rules that only apply to the vision subproject. The team rules in the root `CLAUDE.md` still apply.

## What it does

Detects the stones (cardboard boxes with an ArUco marker, ID 13, dictionary 4x4) from a camera on the robot.
Main detector: ArUco, with its pose in mm. Support detector: colour + shape, for when the marker is not visible.
Both are fused into stones in the robot frame and sent to the robot as a binary message.
A second, separate path maps piles of stones on the table from a fixed beacon camera (simulation only for now).
How it works, with diagrams: `docs/vision/howVisionWorks.md` and the files next to it.

## Language exception

This subproject is written in **Python 3 + OpenCV**, not Arduino/C++.
The rules of `projectRules.md` that do not depend on the language still apply:

- Code and comments in English, `camelCase` names that explain themselves.
- Type hints on every function and `dataclass` for data (the equivalent of static typing).
- At most 15 functions and 6 imports per file, 150 lines per function.
- No global variables: parameters live in `config/` (`visionConfig.json`, and `beaconDemo.json` for the beacon map); constants of a protocol are class attributes.
- More than 5 parameters: use a `dataclass`.
- No inheritance, also with Qt: build widgets and connect Qt's own signals (no subclass, no custom signal).
- Functions return a success flag; exceptions are only for recovery, never part of the normal flow.

`projectRules.md` has no limit of lines per file; its 250 lines are per commit. Exception agreed with the owner of the subproject (2026-11-23): commits here may go over 250 lines.

Pending the tech lead (2026-12-07): merging small files left some files over the 6 imports per file. Control: `input/frameInput.py`, `output/resultPublisher.py` (7) and `visionBlackBox.py` (8). Apps and simulation: `apps/visionApp.py`, `apps/link/` (8 each), `apps/stream/videoSenderApp.py` (10), `simulation/demoScene.py` (9) and, in `apps/dashboard/`, `dashboardPipeline.py` (11), `dashboardWindow.py` (10), `dashboardPanels.py` (9), `dashboardApp.py` (8), `beaconPanel.py`, `imageDrawing.py` and `twinPanel.py` (7).

## The black box contract

`common/visionTypes.py` is the contract with the rest of the robot:

- **Input:** `FrameInput` (one image and its capture time in ms).
- **Output:** `VisionResult` (status, processing time and a list of `StoneDetection`: `xMm`, `yMm`, `yawDeg` in the robot frame — x forward, y left —, `confidence` and `source`).

Rules of the contract:

- One frame in, one result out, always. No stones means an empty list.
- It never blocks; a failure is reported in `status`. `NOT_CALIBRATED` also means the camera mount is not measured.
- The box does not open the camera and does not send anything to the robot: `input/` and `output/` do that.
- **Do not change `visionTypes.py` without the team agreeing.** Other subprojects depend on it.
- The message to the robot (`output/messageFormat.py`, `docs/vision/visionMessage.md`) is frozen: change its version, never its bytes.

## Structure

| Folder | Content | State |
|---|---|---|
| `common/` | Contract (`visionTypes.py`), internal types (`detectionTypes.py`), every config section and the camera calibration (`visionConfig.py`), JSON loading (`configLoader.py`) | done |
| `input/` | `frameInput.py`: image source (camera, video, folder, stream) and the reader thread that keeps the newest frame only | done |
| `aruco/` | ArUco detector, pose in mm with `solvePnPGeneric` + IPPE_SQUARE (both solutions kept) | done |
| `color/` | Colour + shape detector; it also places each blob from its floor-contact edge | done |
| `geometry/` | Camera to robot and stones back on the picture (`poseTransforms.py`), beacon camera pose from the floor ArUco 20-23 and its uncertainty (`beaconTable.py`) | done |
| `fusion/` | Merges both detectors into stones; `beaconMap.py` turns stone faces seen by a beacon into piles on the table | done; beacon map validated in simulation only |
| `visionBlackBox.py` | The black box, and `buildVisionBlackBox`, the only place that builds it from the config | done |
| `output/` | Message format (standard library only), and the publisher that encodes each result and sends it (UDP or serial) | done |
| `simulation/` | Synthetic scenes (own camera maths, renderer) for the demo video; `beaconScenes.py` for the beacon | done |
| `apps/` | `visionApp` (final program), `dashboard/` (Qt + 3D twin, and a beacon map mode, simulated or with a webcam), `link/`, `stream/`, calibration, synthetic demo, `beaconEvaluationApp` (accuracy report) | done |
| `config/` | Parameters and camera calibration; `beaconDemo.json` for the beacon map (layout, simulator, evaluation, and `cameraLayout` with what was measured for a real test) | done; the mount, the marker size and the brown range must be measured on the real robot, the floor ArUco on the real table |

Rules of the structure:

- The detectors do not know each other. Only `fusion/` knows there are two.
- Drawing on screen belongs to `apps/`, never to a detector: the robot has no screen.
- Only `visionTypes.py` is the contract. `detectionTypes.py` holds what the detectors return inside the module, debug data included.
- `output/messageFormat.py` and `apps/link/` must keep working with the standard library and pyserial only: they run on the robot Raspberry.
- Synthetic scenes are built with the camera maths of `simulation/sceneRenderer.py`, never with `geometry/`: a check that used the geometry it checks would hide its sign errors.
- In `apps/dashboard/`, only `dashboardPipeline.py` knows the black box (no Qt there, so it runs without a screen) and only `imageDrawing.py` draws on the robot picture (the piles on the beacon picture are drawn by `beaconPanel.py`, with `drawArucoDetection` of `imageDrawing.py`).
- Imports always start with the package name: `from vision.common.visionTypes import ...`.
- The beacon map is not part of the contract: `BeaconObservation` (camera ID, time, piles in table mm) stays inside the module until the team agrees how the robot receives it.

## Run

From the `src/` folder, with the virtual environment active (`pip install -r vision/requirements.txt`, and
`vision/requirements-dashboard.txt` for the dashboard):

```bash
python3 -m vision.apps.syntheticVideoApp                      # demo video in ~/visionTests/synthetic
python3 -m vision.apps.dashboard.dashboardApp [config]        # dashboard (Ubuntu: sudo apt install libxcb-cursor0)
python3 -m vision.apps.visionApp [config]                     # the final program, no screen
python3 -m vision.apps.dashboard.dashboardApp --beacons       # beacon map with a simulated webcam
python3 -m vision.apps.dashboard.dashboardApp --beacons camera  # the same with the real webcam (needs its calibration)
python3 -m vision.apps.beaconEvaluationApp                    # beacon map accuracy table by zone
```

There are no automated tests in the repo (team decision, 2026-12-08): check a change with the synthetic demo and the dashboard.
The full list of programs and a step-by-step "try it on your computer" are in `README.md`.
An app takes another config file as its first argument. Recorded and synthetic videos are heavy: they are not committed.
Check the code with `ruff check --line-length 100 --ignore EXE,LOG015` and `pyright` before handing it over.

Gotchas:

- An `Enum` of the config is recognised with `hasattr(type(value), "__members__")`, not `isinstance(value, Enum)`: it saves an import in files already at 6.
- On a disk without symlinks (the NTFS drive of the team PC) create the environment with `python3 -m venv --copies` or outside the repo.
- The beacon map shows "observed floor" by matching the colours of the simulated floor, so with a webcam it is turned off (`marksFloor=False`) until there is a method for a real mat.
- With `--beacons camera`, robot and beacon mode use the same webcam: `DashboardModes` (in `dashboardApp.py`) frees it before the other mode opens it.
- The dashboard 3D view cannot be grabbed with `QT_QPA_PLATFORM=offscreen` (no OpenGL there): check it on a real screen (`--screenshot`).
- The config section `viewer` now only serves the dashboard (the OpenCV viewer was removed on 2026-12-08). Its name was kept so saved configs keep working: do not rename it without the team.
