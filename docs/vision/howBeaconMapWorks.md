# How the beacon map works

`geometry/beaconTable.py`, `fusion/beaconMap.py`, `simulation/beaconScenes.py`, `apps/beaconEvaluationApp.py` and the beacon mode of the dashboard (`apps/dashboard/beaconSources.py`, `beaconSession.py`, `beaconPanel.py`, `beaconOverlay.py`, `dashboardModes.py`). A fixed webcam on a beacon support looks at the table and draws where the piles of stones are and how many stones each one has.

> Checked against the code on 2026-12-05. Validated **in simulation only**. The real webcam input exists (section 8) but has not been measured yet.

It is a separate path from the robot camera: it does not go through the black box and it is **not part of the contract** (`visionTypes.py`). Its output, `BeaconObservation`, stays inside the module until the team agrees how the robot receives it.

Legend of the diagrams: green = exists today, grey dashed = planned.

## 1. The big picture

One image in, one `BeaconObservation` out: the camera pose on the table, the piles and which part of the floor was really seen. Everything is in mm, in the table frame.

```mermaid
flowchart LR
    sim["BeaconSimulator.render<br/>simulated webcam"]:::done
    webcam["CameraBeaconSource<br/>USB webcam + its calibration"]:::done
    sim --> image["BGR image<br/>+ lens calibration"]:::outside
    webcam --> image
    image --> detect["ArucoStoneDetector.detect<br/>(the same detector as the robot)"]:::done
    detect -- "floor markers 20-23" --> locate["locateTable<br/>camera pose + uncertainty"]:::done
    detect -- "stone markers 13" --> fit["observe, step 3<br/>each face at its level"]:::done
    locate --> fit
    fit --> group["observe, steps 7-8<br/>faces to piles"]:::done
    locate --> floor["visibleFloor<br/>seen / unknown cells"]:::done
    group --> obs["BeaconObservation<br/>camera ID, time, pose, piles, floor"]:::done
    floor --> obs
    obs --> panel["BeaconPanel<br/>Qt map"]:::done
    obs --> report["beaconEvaluationApp<br/>error table"]:::done
    obs -.-> merge["merge the 3 beacons"]:::planned
    classDef done fill:#c8e6c9,stroke:#2e7d32,color:#1b1b1b
    classDef planned fill:#eeeeee,stroke:#9e9e9e,stroke-dasharray:4 3,color:#555555
    classDef outside fill:#ffffff,stroke:#616161,color:#1b1b1b
```

## 2. The table frame

The origin is the back corner of the yellow side; X goes towards blue. There are two versions of Y:

| Frame | Y points | Used by |
|---|---|---|
| Internal (right-handed, Z up) | away from the public, so table points have Y ≤ 0 | `beaconTable.py`, the face fit of `BeaconMapper.observe`, the simulator |
| Displayed, as on the table plan | towards the public | `Pile`, `Placement`, the map and the evaluation |

The change of sign happens in only two places: `locateTable` (floor markers in) and the last step of `BeaconMapper.observe` (piles out). A pile is drawn as the 320 × 110 mm footprint of its bottom stone, turned by its yaw.

## 3. Where the camera is: `locateTable`

The four floor markers (ArUco 20-23, 100 mm, about 600 mm from the edges) are surveyed in `beaconDemo.json`. Their corners and the lens calibration give the camera pose with `solvePnP`. A good fit is not enough: two markers close together fit with 0.4 px and still tilt the whole table. So the pose also carries `uncertaintyMm`.

```mermaid
flowchart TD
    start(["floor markers read"]) --> twice{"the same ID twice?"}
    twice -- "yes" --> refuse(["None: coordinates withheld"])
    twice -- "no" --> enough{"at least 2 markers?"}
    enough -- "no" --> refuse
    enough -- "yes" --> pnp["solvePnP on all their corners"]
    pnp --> sane{"camera above the floor<br/>and markers in front?"}
    sane -- "no" --> retry
    sane -- "yes" --> corners{"every corner within<br/>maxCalibrationErrorPx?"}
    corners -- "no" --> retry{"4 markers seen?"}
    retry -- "no" --> refuse
    retry -- "yes" --> leave["try again leaving out one marker at a time<br/>(a half-hidden tag can decode with a bad corner)"]
    leave --> unique{"exactly one of the 4 tries is good?"}
    unique -- "yes" --> pose(["TablePose"])
    unique -- "no" --> refuse
    corners -- "yes" --> unc["uncertainty of the pose<br/>(fitTablePose, steps 3-5)"]
    unc --> small{"≤ maxTableUncertaintyMm?"}
    small -- "yes" --> pose
    small -- "no" --> retry
```

**The uncertainty of the pose, in words** (`fitTablePose`, steps 3 to 5). If each corner is read with an error of `cornerNoisePx` (0.5 px), how far could a point of the floor move? The derivative of the projected corners with respect to the 6 numbers of the pose (`J`, given by `cv2.projectPoints`) gives the covariance of the pose: noise² · (JᵀJ)⁻¹. Then, for a grid of floor points that the camera sees (`uncertaintyGridMm`), `floorPoints` finds each one again from its pixel with the pose moved a little, and that turns the covariance into mm on the floor. The worst point is the result (1σ).

| Floor markers seen (simulation) | Uncertainty on the floor (1σ) | Result with the 15 mm limit |
|---|---|---|
| 4 | ±3.8 mm | accepted |
| 3 | ±6 to ±7 mm | accepted |
| 2 | ±28 to ±57 mm | refused |

The dashboard prints the figure in its status bar. Without a pose there are no piles and no map: the panel says "coordinates withheld".

## 4. From faces to piles

### Each marker at its level (`BeaconMapper.observe`, steps 3 to 6)

A stone marker could be on the top face or on a side (code upright or upside down), on level 0, 1 or 2. Seen from one oblique camera, the four corners are compatible with all of them, but only one gives a square of the real marker size (`stoneMarkerSideMm`) that projects back onto the read corners.

```mermaid
flowchart TD
    start(["corners of one stone marker"]) --> rays["4 rays from the camera"]
    subgraph each["repeated for each level 0..2 and each face: top, side with the code upright, side upside down"]
        cut["cut the rays at the heights of that face"] --> square["rebuild a square of the real size there"]
        square --> visible{"face turned to the camera?"}
        visible -- "yes" --> score["project it back:<br/>RMS distance to the read corners"]
    end
    rays --> cut
    score --> best{"best RMS ≤ maxFaceErrorPx?"}
    best -- "yes" --> face(["Face: base centre, yaw, level, top or not"])
    best -- "no" --> drop(["ignored"])
```

The face gives the **centre of the base** of its stone: from the centre of the face, half a stone width (55 mm) inwards, keeping only X and Y. Projecting the marker straight onto the floor would shift a high stone away from the camera; this is why the level matters.

### Faces to piles, and the count (`BeaconMapper.observe`, steps 7 and 8)

Faces closer than `groupRadiusMm` with a long side within `groupYawDeg` are the same pile: repeated faces of one stone, or stones of one pile. Two piles that touch stay apart because their centres are 110 mm away.

`Pile` keeps the **read levels** (`observedLevels`) apart from the **inferred** ones (`inferredLevels`): a stone cannot float, so a stone read at level *n* means the levels under it are full.

| What was read | `count` | `exact` | Label |
|---|---|---|---|
| Levels 0 and 1, top face of level 1 | 2 | yes | `2` |
| Levels 0 and 2 (middle label hidden) | 3, level 1 inferred | yes: level 2 is the last | `3` |
| Level 1 with its top face (base hidden) | 2, level 0 inferred | yes | `2` |
| Level 0, side only | 1 | no: something may be on top | `≥1` |

`exact` is true when the top face of the highest stone is read, or that stone is on the third level (`maxLevels`). This first version handles aligned piles of lying stones only.

### `visibleFloor`: seen or unknown

The table is split in cells of `cellMm`. A cell is "seen" when its 9 sample points fall inside the image and look like the floor (`floorBgr`, `lineBgr` within `floorTolerance`). Grey therefore covers what is outside the picture, behind a pile, under a floor tag, or a shadow. **This only works with the plain simulated floor**: the real mat is printed, so another method is needed before a hardware test (for example, comparing with a picture of the empty table).

## 5. Who imports whom

Checked with `pyreverse` and `grep`. Almost every file also imports `common/` (config, calibration loading, detection types); those arrows are left out so the rest can be read.

```mermaid
flowchart TD
    app["apps/dashboard/dashboardApp"] --> modes["apps/dashboard/dashboardModes"]
    app --> style["apps/dashboard/dashboardStyle"]
    modes --> robot["apps/dashboard/dashboardSession<br/>(robot mode)"]
    modes --> session["apps/dashboard/beaconSession"]
    modes --> sources["apps/dashboard/beaconSources"]
    session --> sources
    session --> panel["apps/dashboard/beaconPanel"]
    session --> mapper
    panel --> style
    panel --> overlay["apps/dashboard/beaconOverlay"]
    panel --> mapper
    overlay --> viewerDraw["apps/viewer/detectionOverlay<br/>+ hudOverlay"]
    overlay --> mapper["fusion/beaconMap"]
    sources --> reader["input/frameInput"]
    sources --> scenes["simulation/beaconScenes"]
    sources --> table
    evaluation["apps/beaconEvaluationApp"] --> mapper
    evaluation --> scenes
    evaluation --> table
    mapper --> aruco["aruco/arucoStoneDetector"]
    mapper --> table["geometry/beaconTable"]
    scenes --> table
```

The simulation helpers (`boxTexture`, `sceneCamera`, `sceneRenderer`) are left out too. The simulator draws the scenes with its own camera maths (`sceneCamera.py`). From `beaconTable` it only takes `loadProfile`, which reads `config/beaconDemo.json`, as the dashboard and the evaluation do, so the tests do not use the geometry they check. The mapper receives the image, the lens calibration and the surveyed layout, never the true pose of the camera or of the stones.

## 6. The data

```mermaid
classDiagram
    class BeaconObservation {
        cameraId : str
        timestampMs : int
        pose : TablePose or None
        piles : list of Pile
        visible : bool grid or None
        markers : ArucoDetection or None
        status : str why there is no pose
    }
    class TablePose {
        rotation : rvec
        translation : tvec mm
        errorPx : float
        uncertaintyMm : float
        project()
        rays()
    }
    class Pile {
        x : float mm
        y : float mm towards public
        yaw : float deg
        observedLevels : set of int
        exact : bool
        count()
        inferredLevels()
        label()
    }
    BeaconObservation --> TablePose
    BeaconObservation --> Pile
```

`cameraId` and `timestampMs` are there for the next step: three beacons whose observations are merged so that each pile is drawn once.

## 7. Parameters (`config/beaconDemo.json`)

| Section | Keys | What they are |
|---|---|---|
| `layout` | `widthMm`, `depthMm`, `boxLengthMm`, `boxWidthMm`, `maxLevels` | Table and stones `[2027 D.4]` |
| `layout` | `floorCenters`, `floorMarkerSideMm`, `stoneMarkerSideMm` | Surveyed markers. **Measure them on the real table and stones** |
| `layout` | `maxCalibrationErrorPx`, `cornerNoisePx`, `maxTableUncertaintyMm`, `uncertaintyGridMm` | When the camera pose is trusted |
| `layout` | `maxFaceErrorPx`, `groupRadiusMm`, `groupYawDeg`, `markerThresholdConstant` | Faces and piles |
| `layout` | `cellMm`, `floorBgr`, `lineBgr`, `floorTolerance` | Seen floor (simulated colours only) |
| `cameraLayout` | `widthMm`, `depthMm`, `floorCenters`, `floorMarkerSideMm`, `stoneMarkerSideMm` | **The real test**: replace the `layout` values with what was measured. The simulation never reads them |
| `simulator` | camera, image size, field of view, textures, noise, JPEG, seeds | The synthetic webcam; same picture every time |
| `evaluation` | `matchRadiusMm`, `zoneLimitsMm` | How detections are paired with the truth, and the near / middle / far limits |

## 8. With a real webcam

```bash
python3 -m vision.apps.dashboard.dashboardApp --beacons camera
```

`CameraBeaconSource` reads the camera of `config/visionConfig.json` (`frameSource`, 1280 × 720 by default) with the same reader as the robot mode, and its lens calibration from `calibrationFilePath`. The map uses `layout` with `cameraLayout` on top, so a test on a floor at home only needs the measured positions and sizes.

- **No calibration file:** the window opens and says to run `cameraCalibrationApp` at the camera size.
- **Picture of another size than the calibration**, or **not enough floor markers:** no coordinates, and the status bar says which markers were read.
- The worker always takes the newest picture, so old pictures are dropped and Qt does not freeze. The status bar shows the processing time of each picture.
- A selected pile stays selected while the map is redrawn, if it is still within `groupRadiusMm`.
- **The seen floor is not computed** (`marksFloor=False`): it compares with the simulated floor colours, and a real floor is different. The map stays grey.
- Robot and beacon mode share the webcam: switching closes the one that has it before the other one opens it.

Before the test: print the markers at 100 % and measure them, place the floor markers with the top of the code towards Y = 0 (all four the same way, as `markerCorners` expects), and calibrate the lens.

## 9. Accuracy in simulation

`python3 -m vision.apps.beaconEvaluationApp`, from `src/`. 15 scenes at 1440 × 810: empty table, piles of 1 to 3 stones in several orientations, two piles touching, a hidden middle label, one pile hiding another, and near / middle / far piles. One more scene keeps a single floor marker to check that coordinates are withheld.

Detections are paired one to one with the truth within 80 mm. Zones are the horizontal distance from the beacon. Errors are median / p95.

| Zone | Piles | Centre error mm | Error of the distance to the origin mm | Yaw error ° | Exact and right | Lower bound | Wrong | Missed | Duplicate / extra |
|---|---|---|---|---|---|---|---|---|---|
| near (< 1.2 m) | 4 | 0.12 / 0.19 | 0.09 / 0.19 | 0.24 / 0.49 | 4 | 0 | 0 | 0 | 0 |
| middle | 9 | 0.37 / 1.65 | 0.31 / 1.35 | 0.29 / 1.35 | 8 | 0 | 0 | 1 | 0 |
| far (≥ 2.2 m) | 4 | 2.78 / 5.95 | 2.68 / 4.53 | 2.27 / 2.88 | 4 | 0 | 0 | 0 | 0 |

The missed pile is a single stone fully hidden behind a pile of three. Errors under a millimetre are optimistic: the mapper gets the exact calibration of a lens without distortion. The real figures will come from a physical webcam and stones placed at measured points.

## 10. Tests

`tests/vision/apps/test_beaconMap.py` (scenes, unusable frames, a damaged reference, JPEG and blur, two distant references refused, the count rules) `tests/vision/apps/dashboard/test_beaconSession.py` (changing scene and selecting a pile in Qt, without a screen) and `tests/vision/apps/dashboard/test_beaconSources.py` (the webcam path with a folder of pictures as the camera: missing calibration, another image size, the live window).
