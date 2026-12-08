# How the vision subproject works

Diagrams of `src/vision/`, from the big picture to the details.
They are written in [Mermaid](https://mermaid.js.org/): GitHub draws them, and so does VS Code with a Markdown preview that supports Mermaid.

> Checked against the code on 2026-12-08 (files joined and rewritten, sections 8 and 9; guards that never acted removed,
> section 10; branch `vision`).
> When `src/vision/` changes, these files change in the same branch.

**The other files of this folder:**

| File | What it explains |
|---|---|
| `howDetectionWorks.md` | The two detectors: ArUco with its pose in mm, and colour + shape |
| `howFusionWorks.md` | How both detectors become one list of stones, and the black box |
| `howOutputWorks.md` | The message to the robot, the transports, the video stream and the relay of the Raspberry |
| `visionMessage.md` | The byte table of the message, for whoever writes the ESP32 side |
| `howDashboardWorks.md` | The dashboard (Qt, with the 3D twin) |
| `howBeaconMapWorks.md` | The map of piles seen by a fixed beacon camera (simulation only for now) |

**Legend:** green = exists today · white = outside the vision code (hardware, other subprojects).

## 1. The big picture

One image goes in, one result goes out. The black box never opens the camera and never talks to the robot: `input/` and `output/` do that.
Since 2026-11-18 the images are processed on a Jetson on the central platform: the camera of the robot sends them over Wi-Fi, and the result goes back the same way.

```mermaid
flowchart LR
    camera["Robot camera<br/>+ video sender"] -- "MJPEG over Wi-Fi" --> reader
    files["Video or folder<br/>of pictures (recordings)"] --> reader
    reader["input/<br/>FrameSource + LatestFrameReader<br/>always the newest image"]
    reader -- "FrameInput<br/>image + capture time" --> blackBox
    subgraph blackBox ["Vision black box: visionBlackBox.py"]
        aruco["aruco/<br/>ArUco 13 + pose in mm"]
        color["color/<br/>colour + shape"]
        fusion["fusion/<br/>one stone per stone"]
        geometry["geometry/<br/>camera to robot"]
        aruco --> fusion
        color --> fusion
        fusion -. "uses" .-> geometry
        color -. "uses" .-> geometry
    end
    blackBox -- "VisionResult<br/>status + stones" --> publisher["output/<br/>binary message + CRC<br/>UDP or serial"]
    publisher -- "Wi-Fi" --> relay["Robot Raspberry<br/>apps/link/robotRelayApp"]
    relay -- "UART" --> esp32["ESP32<br/>(motors, strategy)"]
    blackBox -. "VisionDetails" .-> apps["apps/dashboard<br/>shows what it found, with a 3D twin"]

    classDef done fill:#c8e6c9,stroke:#2e7d32,color:#1b1b1b
    classDef outside fill:#ffffff,stroke:#616161,color:#1b1b1b
    class reader,aruco,color,fusion,geometry,publisher,relay,apps done
    class camera,files,esp32 outside
```

## 2. Who imports whom (by folder)

Made from the imports of the code (a script reads every `from vision...` line). An arrow means "uses". No detector imports an app, and `apps/link/` only needs `output/messageFormat.py`, which uses the standard library only: the robot Raspberry runs it with Python and pyserial, without numpy or OpenCV.

```mermaid
flowchart TD
    dashboard["apps/dashboard<br/>Qt window + 3D twin"] --> factory
    mainApps["apps/*.py<br/>visionApp, calibration, synthetic video"] --> factory
    stream["apps/stream<br/>MJPEG video sender"] --> input
    link["apps/link<br/>robot relay, test receiver"] --> output
    factory["buildVisionBlackBox<br/>builds the box from the config"] --> box["visionBlackBox.py"]
    box --> aruco["aruco/"] & color["color/"] & fusion["fusion/"]
    color --> geometry["geometry/"]
    fusion --> geometry
    dashboard --> geometry
    mainApps --> input["input/"] & output["output/"] & simulation["simulation/<br/>synthetic scenes for the demos"]
    dashboard --> input
    aruco & color & fusion & geometry & input & output & simulation & box --> common["common/<br/>contract, internal types, config"]

    classDef done fill:#c8e6c9,stroke:#2e7d32,color:#1b1b1b
    class dashboard,mainApps,stream,link,factory,box,aruco,color,fusion,geometry,input,output,simulation,common done
```

## 3. The contract

`common/visionTypes.py`, unchanged since phase 1. `VisionResult`, `StoneDetection` and the two enums reach the ESP32 in the message (`visionMessage.md`); `FrameInput` stays in Python. The enum numbers are message codes: never renumber, only add at the end (a test freezes them).

```mermaid
classDiagram
    direction LR
    class FrameInput {
        image : ndarray BGR uint8
        timestampMs : int
    }
    class VisionResult {
        timestampMs : int
        processingTimeMs : float
        status : VisionStatus
        stones : list~StoneDetection~
    }
    class StoneDetection {
        xMm : float
        yMm : float
        yawDeg : float
        confidence : float 0 to 1
        source : DetectionSource
    }
    class VisionStatus {
        <<enumeration>>
        OK = 0
        NO_FRAME = 1
        NOT_CALIBRATED = 2
        CONFIG_ERROR = 3
    }
    class DetectionSource {
        <<enumeration>>
        ARUCO = 0
        COLOR = 1
        BOTH = 2
    }
    FrameInput ..> VisionResult : the black box turns one into the other
    VisionResult "1" *-- "0..*" StoneDetection : stones
    VisionResult --> VisionStatus
    StoneDetection --> DetectionSource
```

What each field means since phases 2b to 4 (in the robot frame: x forward, y left, origin on the floor under the robot, mm):

| Field | Meaning |
|---|---|
| `xMm`, `yMm` | Centre of the stone seen from above. A pile gives one stone per level, with the same x and y (team question 7) |
| `yawDeg` | Angle of the 320 mm side from the robot x axis, to the left, in [-90, 90): a stone turned 180 degrees is the same stone. A standing stone has no long side on the floor: the angle of a short side is given (team question 6) |
| `confidence` | ArUco 0.9 (0.7 if its pose was a doubt), +0.05 per extra face and +0.05 if the colour agrees; colour alone at most 0.5 |
| `stones` | Nearest first. Empty unless the status is `OK` |

`NOT_CALIBRATED` now also covers a camera mount that nobody has measured (`cameraMount.isMeasured` false): made-up positions never reach the robot.

## 4. How the configuration is loaded

`common/configLoader.py`. A missing key keeps its default; an unknown key or a wrong type stops the app and says which one. Every section lives in `common/visionConfig.py` (frame source, calibration board, ArUco, stone, camera mount, colour, fusion, output, video sender, viewer, the whole `VisionConfig` and the camera calibration). Any `Enum` is written in the JSON as its text (`"mode": "stream"`, `"transport": "udp"`).

```mermaid
flowchart TD
    start(["An app starts: main()"]) --> appConfig["loadAppConfig(path)<br/>path given, else first argument,<br/>else config/visionConfig.json"]
    appConfig --> loadConfig["step 1 of loadAppConfig<br/>starts from the defaults"]
    loadConfig --> readJson{"readJsonFile:<br/>exists, readable,<br/>a JSON object?"}
    readJson -- "no" --> failed(["False: the app stops<br/>and logs the reason"])
    readJson -- "yes" --> apply["applyJsonValues for the top level and<br/>the 10 sections: frameSource, calibrationBoard,<br/>aruco, viewer, stone, cameraMount, color,<br/>fusion, output, sender"]
    apply --> convert{"applyJsonValues, per key:<br/>known key and right type?<br/>an Enum: one of its texts?"}
    convert -- "yes" --> stored["value stored"]
    convert -- "no" --> rejected["logged as an error,<br/>default kept"]
    stored --> paths["resolveVisionPath:<br/>relative paths from vision/"]
    rejected --> paths
    paths --> valid{"every value accepted?"}
    valid -- "no" --> failed
    valid -- "yes" --> ready(["True + VisionConfig"])
```

The dashboard writes back too: `saveConfigSection` replaces only the colour range and keeps the rest of the file; `saveVisionConfig` writes a whole config (the synthetic demo uses it).

## 5. Reading images

`input/frameInput.py` holds both parts. `FrameSource` gives one image at a time from a camera, a video, a folder or a **stream** (a URL, opened with a time limit so a dead sender never blocks). `LatestFrameReader` reads it in a thread:

```mermaid
sequenceDiagram
    participant main as Main loop
    participant reader as LatestFrameReader thread
    participant source as FrameSource
    main->>reader: start()
    reader->>source: open()
    loop reading, in the thread
        reader->>source: read()
        alt live source: camera or stream
            source-->>reader: a frame
            Note over reader: replaces the frame not taken yet (counted as dropped)
        else recorded source: video or folder
            source-->>reader: a frame
            Note over reader: waits until the main loop takes it (none dropped)
        else live source fails: stream cut, camera unplugged
            reader->>source: close() and open() again, then wait reconnectDelayMs if it fails
        else a picture of a folder cannot be read
            Note over reader: skipped, the next read takes the next picture
        else end of a video or folder (a failed read of a video counts as its end)
            Note over reader: hasEnded = True, the thread stops
        end
    end
    main->>reader: takeLatest(wait)
    reader-->>main: the newest frame, or nothing yet
    main->>reader: stop()
```

A live source is never given up: one bad read must not end the vision of a match.

Why only the newest: measured on 2026-11-23 with the MJPEG sender on this computer, a reader that takes one image every 200 ms straight from the stream ends up 38 images (1.3 s) late after 1.6 s, and the delay keeps growing. With `LatestFrameReader` the delay stayed at 0 images.

## 6. The calibration app

`apps/cameraCalibrationApp.py`, unchanged since phase 1. A camera or video saves a view every `captureIntervalMs`, so the board can be moved; in a folder every picture is a view. Nothing is saved after a failure or without your confirmation.

```mermaid
flowchart TD
    start(["main()"]) --> config{"loadAppConfig OK?"}
    config -- "no" --> stopped(["stop"])
    config -- "yes" --> collect
    subgraph collect ["collectBoardViews: repeated for each image"]
        read["read() an image"] --> found{"board found and<br/>a view is due?"}
        found -- "yes" --> sameSize{"same size as<br/>the first view?"}
        sameSize -- "yes" --> saved["cornerSubPix,<br/>view saved"]
        sameSize -- "no" --> skipped["warning:<br/>view skipped"]
    end
    collect -- "the source failed" --> nothing(["nothing saved"])
    collect -- "requiredViews reached,<br/>video or folder finished,<br/>or q pressed" --> enough{"at least<br/>minimumViews?"}
    enough -- "no" --> stopped
    enough -- "yes" --> calibrate["calibrateCamera:<br/>fx, fy, cx, cy, distortion"]
    calibrate --> ask{"result shown:<br/>save it? y/N"}
    ask -- "n" --> notSaved(["not saved"])
    ask -- "y" --> write(["saveCameraCalibration"])
```

## 7. How it was tested (without any real stone)

There is no box, printed code or calibrated camera yet, so everything is tested on **synthetic scenes** (`simulation/`): a pinhole camera with its own look-at maths (it does not use `geometry/`, so a sign error cannot hide in both), stones drawn face by face with a depth buffer, JPEG, noise, blur and lens distortion. 76 automated tests checked it (since 2026-12-08 the team keeps no tests in the repo); the main numbers are in each file of this folder. What only the real hardware can tell is listed in the team notes (calibration at the stream resolution, the real code size, the camera mount, the brown of the real mat, motion blur, Wi-Fi delay).

## 8. Files joined on 2026-12-07 (control part)

After the team review, the part that runs on the robot went from 21 to 14 files, each rewritten so it reads top to bottom: the comment of each function above its `def`, a helper used only once written inside its caller as a numbered section, at most 100 columns. The behaviour did not change: everything the control computes on the 450 frames of the synthetic demo, the demo video and a dashboard capture are the same, byte for byte, before and after. Where each old file went:

| Before | Now | Where its code is |
|---|---|---|
| `common/detectionConfig.py` | `common/visionConfig.py` | Section "Detection": stone, camera mount, colour, fusion |
| `common/outputConfig.py` | `common/visionConfig.py` | Section "Output": output and video sender |
| `input/frameSource.py` | `input/frameInput.py` | `FrameSource` (`reconnect()` is now `close()` + `open()`) |
| `input/latestFrameReader.py` | `input/frameInput.py` | `LatestFrameReader` and `buildLatestFrameReader` |
| `color/blobFloorGeometry.py` | `color/colorShapeDetector.py` | `_measureFloor` and `_placeOnFloor` |
| `geometry/boxProjection.py` | `geometry/poseTransforms.py` | `BoxProjector`, `buildBoxCorners`, `listBoxEdges` (section 1) |
| `blackBoxFactory.py` | `visionBlackBox.py` | `buildVisionBlackBox` |
| `output/messageCodec.py` | `output/resultPublisher.py` | Steps 1 and 2 of `ResultPublisher.send`; `decodeResult` is gone (`decodeMessage` of `messageFormat.py` reads a message back) |

Helpers that now are sections of their caller: `loadVisionConfig` and `convertJsonValue` (in `loadAppConfig` and `applyJsonValues`), `_loadDictionary`, `_buildMarker` and `_estimatePose` (ArUco detector), `buildMask`, `_findLabelPixels`, `_measureBlob` and `_judgeCandidate` (`ColorShapeDetector.detect`), `markerCorners` and `tableUncertaintyMm` (`locateTable`, `fitTablePose`), `fitFace` and `groupFaces` (`BeaconMapper.observe`), `_buildFaceStone`, `_groupFaces` and `_mergeGroup` (`StoneFusion.merge`), `_buildColorStones` and `_joinColorPieces` (`_attachColor`), `_describeCalibration` (`processWithDetails`) and `robotToCameraPoints` (`BoxProjector.projectStone`). The tests went from 105 to 81: the ones of single helpers and the repeated ones were removed, with no line of the control left uncovered.

## 9. Files joined on 2026-12-08 (apps and simulation)

The same rules, applied to the programs and the synthetic scenes: from 46 to 24 files (`apps/` 39 → 20, `simulation/` 7 → 4). The OpenCV viewer was removed, because the dashboard does everything it did, and so was `frameSourceTestApp` (the dashboard shows the images per second of any source). The behaviour did not change: the demo video, the beacon report and the pictures of the dashboard and of the beacon map are the same as before; the drawings on the picture are the same pixel by pixel in every mode and view.

| Before | Now |
|---|---|
| `simulation/sceneCamera.py` | `simulation/sceneRenderer.py` (`SceneCamera`, `buildLookAtCamera`, `buildMountedCamera`) |
| `simulation/sceneSetup.py`, `demoScript.py`, `demoWriter.py` | `simulation/demoScene.py` |
| `apps/visionRunner.py` | `apps/visionApp.py` (`VisionRunner`) |
| `apps/link/robotRelay.py`, `messageReceiver.py` | `apps/link/robotRelayApp.py`, `resultReceiverApp.py` |
| `apps/stream/videoSender.py`, `mjpegServer.py` | `apps/stream/videoSenderApp.py` |
| `apps/dashboard/dashboardModes.py` | `apps/dashboard/dashboardApp.py` (`DashboardModes`) |
| `apps/viewer/viewerPipeline.py`, the modes and frames of `viewerState.py` | `apps/dashboard/dashboardPipeline.py` (`ViewerMode`, `ViewerFrame`, `ViewerState`; it also measures the images per second) |
| `apps/viewer/detectionOverlay.py`, `poseOverlay.py`, part of `hudOverlay.py` and `viewerDrawing.py` | `apps/dashboard/imageDrawing.py` |
| `apps/viewer/frameRecorder.py` | `apps/dashboard/frameRecorder.py` |
| `apps/dashboard/cameraPanel.py` | `apps/dashboard/dashboardWindow.py` (`CameraPanel`) |
| `apps/dashboard/stonesPanel.py`, `colorTuningPanel.py` | `apps/dashboard/dashboardPanels.py` |
| `apps/dashboard/twinGeometry.py` | `apps/dashboard/twinPanel.py` (`buildLabelMesh`; the rest inside `showTwin`) |
| `apps/dashboard/beaconOverlay.py` | `apps/dashboard/beaconPanel.py` (step 2 of `display`) |
| `apps/viewer/visionViewerApp.py`, `viewerSession.py`, `viewerScreen.py`, the keys and counts of `viewerState.py`, `apps/frameSourceTestApp.py` | removed |

`beaconSources.py` stays on its own: inside `beaconSession.py` the file would have 18 functions (the limit is 15). The tests went from 81 to 76: the 4 of the viewer keys and counts, and the one of the box triangles, which are now drawn inside the 3D panel (checked with the picture of the window).

## 10. Guards that never acted, removed on 2026-12-08

A guard that can never act only makes the reader think the case can happen. Each one was checked against where its
value comes from; the ones that never act were removed and the needed ones explain why in a comment. Same
behaviour, byte for byte.

| Removed | Why it never acted |
|---|---|
| `max(norm, 1e-9)` in `snapToFloor` | The second axis is at least 55 degrees from the vertical (step 1 took the most vertical one), so its horizontal part is never 0. The function now reads row 2 of the rotation (the z of each axis) |
| Four `max(..., 1e-9)` in the colour detector | The blob area is computed once and a blob with no area is skipped; the convex hull is never smaller than the blob and `m00` is the area |
| `_placeOnFloor` computed the edge direction twice | Once now; the edge is at least 1 mm (`_measureFloor` checks it) |
| The length of the two normals in `StoneFusion.merge` | They are columns of rotations: they measure 1 |
| Step 5 of `StoneFusion.merge` computed the level again | Its leading face got it in step 3 from the same pose |
| `hasFailed` of `LatestFrameReader` | A failed read of a video is its end (`hasEnded`), and a live source is opened again: it was always False |
| Two `projectPoints` in `fitTablePose` | One call gives the pixels and the derivatives |

Kept, with their reason: `solidityRange` (a `minSolidity` of 1.0 in the config), the rays nearly parallel to the floor
(a camera looking straight down), `min(1.0, ...)` before `acos` (rounding), `max(0, ...)` of the level (noise below the
floor) and `edge[2] = 0` in the beacon map (rounding).

## How to keep these files right

- Change them in the same branch as the code they describe, and update the date at the top.
- Check the imports of section 2 against the code (the folders have no `__init__.py`, so list the files): from `src/`, `pyreverse -o mmd -p vision --source-roots . vision/*.py vision/*/*.py vision/apps/*/*.py`.
- Keep to the classic Mermaid diagrams (flowchart, sequence, class): GitHub may not draw the newest syntax.
