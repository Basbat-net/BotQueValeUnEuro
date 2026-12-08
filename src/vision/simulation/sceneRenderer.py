"""Draws a synthetic picture of stones on the floor, as a camera would see it.

The camera is a pinhole built with its own look-at maths. It does not use geometry/poseTransforms.py
on purpose: the tests compare that file with this one, so a sign error cannot hide in both.
Each face is a flat picture warped into place (warpPerspective). A depth buffer keeps, for every
pixel, only the nearest surface, so stacked or touching boxes hide each other right. Then the
picture is degraded like a real one: light, lens distortion, blur, noise and JPEG.
Only for tests and demos: the robot never renders anything.
World frame of the scenes = robot frame: x forward, y left, z up, origin on the floor, in mm.
"""

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

from vision.simulation.boxTexture import SceneBox, StoneTextures, buildBoxFaces


# A camera placed in the world: a world point p is seen at rotation @ p + translation.
# Created once per scene set-up (demoScene.buildSceneSetup) or per beacon (BeaconSimulator).
@dataclass
class SceneCamera:
    widthPx: int
    heightPx: int
    # 3x3 matrix with fx, fy, cx, cy, as in a real calibration
    cameraMatrix: np.ndarray
    # Lens distortion k1, k2, p1, p2, k3: all zeros for a perfect lens
    distCoeffs: np.ndarray
    # Rows: the camera axes (x right, y down, z forward) written in world coordinates
    rotation: np.ndarray
    translation: np.ndarray
    positionMm: np.ndarray


# What the floor looks like and how the picture is degraded.
# Created by whoever draws a scene (demo, beacon simulator, tests), once per picture or per run.
@dataclass
class SceneOptions:
    # Grey-green floor in BGR, with darker lines every lineSpacingMm
    floorColor: tuple[int, int, int] = (110, 125, 105)
    lineColor: tuple[int, int, int] = (80, 90, 75)
    lineSpacingMm: float = 500.0
    lineWidthMm: float = 12.0
    # Floor rectangles painted brown (xMin, yMin, xMax, yMax in mm): flat things that are not stones
    brownPatchesMm: list[tuple[float, float, float, float]] = field(default_factory=list)
    backgroundColor: tuple[int, int, int] = (200, 200, 205)
    # Everything is multiplied by this: 0.7 is a darker room, 1.3 a brighter one
    lightFactor: float = 1.0
    blurKernelPx: int = 0
    noiseSigma: float = 0.0
    # 0 keeps the perfect picture; 1 to 100 saves and reads it back as a JPEG of that quality
    jpegQuality: int = 0
    # Flat pictures printed on the floor: (4 x 3 corners in the world, BGR picture)
    floorDecals: list[tuple[np.ndarray, np.ndarray]] = field(default_factory=list)


# 3x3 camera matrix with square pixels and the optical centre in the middle of the image.
def buildCameraMatrix(widthPx: int, heightPx: int, horizontalFovDeg: float) -> np.ndarray:
    focalPx: float = (widthPx / 2) / math.tan(math.radians(horizontalFovDeg) / 2)
    return np.array([[focalPx, 0.0, widthPx / 2],
                     [0.0, focalPx, heightPx / 2],
                     [0.0, 0.0, 1.0]])


# A camera at positionMm looking at targetMm, with no roll. imageSize is (width, height).
def buildLookAtCamera(positionMm: tuple[float, float, float],
                      targetMm: tuple[float, float, float],
                      cameraMatrix: np.ndarray,
                      imageSize: tuple[int, int]) -> SceneCamera:
    # 1. Forward: from the camera to the target
    position: np.ndarray = np.array(positionMm, dtype=np.float64)
    forward: np.ndarray = np.array(targetMm, dtype=np.float64) - position
    forward /= np.linalg.norm(forward)

    # 2. Right is horizontal (no roll): forward x up. Looking straight down has no right, so one is
    #    chosen; down completes the frame (x right, y down, z forward, as OpenCV)
    right: np.ndarray = np.cross(forward, np.array([0.0, 0.0, 1.0]))
    if np.linalg.norm(right) < 1e-9:
        right = np.array([0.0, -1.0, 0.0])
    right /= np.linalg.norm(right)
    down: np.ndarray = np.cross(forward, right)
    rotation: np.ndarray = np.vstack([right, down, forward])
    return SceneCamera(imageSize[0],
                       imageSize[1],
                       cameraMatrix,
                       np.zeros(5),
                       rotation,
                       -rotation @ position,
                       position)


# A camera on the robot: pitch down and yaw left, written with plain trigonometry.
# The point straight ahead of the lens, one metre away, is the look-at target.
def buildMountedCamera(mountMm: tuple[float, float, float],
                       pitchDeg: float,
                       yawDeg: float,
                       cameraMatrix: np.ndarray,
                       imageSize: tuple[int, int]) -> SceneCamera:
    # 1. Unit vector straight ahead of the lens
    pitch: float = math.radians(pitchDeg)
    yaw: float = math.radians(yawDeg)
    ahead: tuple[float, float, float] = (math.cos(pitch) * math.cos(yaw),
                                         math.cos(pitch) * math.sin(yaw),
                                         -math.sin(pitch))

    # 2. The target, one metre along it
    targetMm: tuple[float, float, float] = (mountMm[0] + 1000.0 * ahead[0],
                                            mountMm[1] + 1000.0 * ahead[1],
                                            mountMm[2] + 1000.0 * ahead[2])
    return buildLookAtCamera(mountMm, targetMm, cameraMatrix, imageSize)


# The BGR picture of the boxes on the floor seen from the camera, degraded like a real one.
def renderScene(camera: SceneCamera,
                boxes: list[SceneBox],
                textures: StoneTextures,
                options: SceneOptions,
                randomGenerator: np.random.Generator) -> np.ndarray:
    # 1. Direction of every pixel in the camera frame, scaled to z = 1 (height x width x 3).
    #    It ignores the distortion: the picture is drawn perfect and bent in step 6
    columns, rows = np.meshgrid(np.arange(camera.widthPx), np.arange(camera.heightPx))
    pixels: np.ndarray = np.stack([columns, rows, np.ones_like(columns)], axis=-1)
    pixels = pixels.astype(np.float64)
    raysCamera: np.ndarray = pixels @ np.linalg.inv(camera.cameraMatrix).T

    # 2. Where each ray meets the floor, and the depth of each pixel. Ray in the world: origin =
    #    camera position, direction = rotation transposed x ray; the rays are rows, so
    #    raysCamera @ rotation is that same product. hitDepth is the distance along the ray to the
    #    plane z = 0, in units of the camera z, so it is also the depth; rays that never reach the
    #    floor get 0 in finiteDepth, only to avoid infinity times zero
    heightPx, widthPx = raysCamera.shape[:2]
    raysWorld: np.ndarray = raysCamera @ camera.rotation
    downward: np.ndarray = raysWorld[:, :, 2] < -1e-9
    safeRayZ: np.ndarray = np.where(downward, raysWorld[:, :, 2], -1.0)
    hitDepth: np.ndarray = np.where(downward, -camera.positionMm[2] / safeRayZ, np.inf)
    finiteDepth: np.ndarray = np.where(downward, hitDepth, 0.0)
    floorX: np.ndarray = camera.positionMm[0] + finiteDepth * raysWorld[:, :, 0]
    floorY: np.ndarray = camera.positionMm[1] + finiteDepth * raysWorld[:, :, 1]

    # 3. Floor where the ray goes down, background elsewhere. A point is on a line when it is less
    #    than half a line width from a multiple of spacing. The patches are brown like the
    #    cardboard (BGR), to check that a flat brown shape on the floor is not taken for a stone
    image: np.ndarray = np.empty((heightPx, widthPx, 3), dtype=np.float64)
    image[:] = options.backgroundColor
    image[downward] = options.floorColor
    halfLine: float = options.lineWidthMm / 2
    spacing: float = options.lineSpacingMm
    onLineX: np.ndarray = np.abs(np.mod(floorX + halfLine, spacing) - halfLine) < halfLine
    onLineY: np.ndarray = np.abs(np.mod(floorY + halfLine, spacing) - halfLine) < halfLine
    image[downward & (onLineX | onLineY)] = options.lineColor
    for xMin, yMin, xMax, yMax in options.brownPatchesMm:
        insidePatch: np.ndarray = (downward
                                   & (floorX >= xMin) & (floorX <= xMax)
                                   & (floorY >= yMin) & (floorY <= yMax))
        image[insidePatch] = (100, 145, 188)
    depth: np.ndarray = np.where(downward, hitDepth, np.inf)

    # 4. Pictures printed on the floor. They lie on the floor plane: the depth of the floor is
    #    pushed back a hair so they pass the depth test, and still go behind the boxes
    if options.floorDecals:
        depth *= 1.000001
        for corners, texture in options.floorDecals:
            drawFace(image, depth, camera, raysCamera, (corners, np.array([0, 0, 1]), texture))

    # 5. The 6 faces of every box
    textureByKind: dict[str, np.ndarray] = {"labelled": textures.labelledFace,
                                            "covered": textures.coveredFace,
                                            "end": textures.endFace}
    for box in boxes:
        for corners, normal, kind in buildBoxFaces(box):
            drawFace(image, depth, camera, raysCamera, (corners, normal, textureByKind[kind]))

    # 6. Light, then the lens distortion. Light, distortion, blur, noise and JPEG go in the order a
    #    real camera adds them. The distortion bends the perfect picture: each output pixel takes
    #    its undistorted source
    picture: np.ndarray = np.clip(image * options.lightFactor, 0, 255).astype(np.uint8)
    if np.any(camera.distCoeffs != 0):
        columnsPx, rowsPx = np.meshgrid(np.arange(camera.widthPx, dtype=np.float32),
                                        np.arange(camera.heightPx, dtype=np.float32))
        distortedPixels: np.ndarray = np.stack([columnsPx, rowsPx], axis=-1).reshape(-1, 1, 2)
        sourcePixels: np.ndarray = cv2.undistortPoints(distortedPixels,
                                                       camera.cameraMatrix,
                                                       camera.distCoeffs,
                                                       P=camera.cameraMatrix)
        mapShape: tuple[int, int] = (camera.heightPx, camera.widthPx)
        mapX: np.ndarray = sourcePixels[:, 0, 0].reshape(mapShape).astype(np.float32)
        mapY: np.ndarray = sourcePixels[:, 0, 1].reshape(mapShape).astype(np.float32)
        picture = cv2.remap(picture, mapX, mapY, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    # 7. Blur, noise and JPEG
    if options.blurKernelPx > 1:
        # GaussianBlur needs an odd kernel: | 1 rounds an even size up
        kernelPx: int = options.blurKernelPx | 1
        picture = cv2.GaussianBlur(picture, (kernelPx, kernelPx), 0)
    if options.noiseSigma > 0:
        noise: np.ndarray = randomGenerator.normal(0.0, options.noiseSigma, picture.shape)
        picture = np.clip(picture + noise, 0, 255).astype(np.uint8)
    if options.jpegQuality > 0:
        _, encoded = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, options.jpegQuality])
        decoded = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
        picture = picture if decoded is None else decoded
    return picture


# Warps one face picture into the image where it is nearer than what is already drawn.
# face is (4 x 3 corners in the world, outward normal, BGR picture). image and depth change in
# place.
def drawFace(image: np.ndarray,
             depth: np.ndarray,
             camera: SceneCamera,
             raysCamera: np.ndarray,
             face: tuple[np.ndarray, np.ndarray, np.ndarray]) -> None:
    # 1. Skip back faces (they look away from the camera) and faces crossing the camera plane
    corners, normal, texture = face
    cornersCamera: np.ndarray = (camera.rotation @ corners.reshape(-1, 3).T).T + camera.translation
    isFacingCamera: bool = float(np.dot(normal, camera.positionMm - corners.mean(axis=0))) > 0.0
    if not isFacingCamera or cornersCamera[:, 2].min() < 1.0:
        return

    # 2. The face picture warped onto its 4 corners in the image, and the pixels it covers
    cornersPx: np.ndarray = (cornersCamera @ camera.cameraMatrix.T)[:, :2] / cornersCamera[:, 2:3]
    textureHeight, textureWidth = texture.shape[:2]
    textureCorners: np.ndarray = np.array([[0, 0],
                                           [textureWidth - 1, 0],
                                           [textureWidth - 1, textureHeight - 1],
                                           [0, textureHeight - 1]],
                                          dtype=np.float32)
    homography: np.ndarray = cv2.getPerspectiveTransform(textureCorners,
                                                         cornersPx.astype(np.float32))
    imageSize: tuple[int, int] = (camera.widthPx, camera.heightPx)
    warped: np.ndarray = cv2.warpPerspective(texture, homography, imageSize, flags=cv2.INTER_LINEAR)
    mask: np.ndarray = cv2.warpPerspective(np.full((textureHeight, textureWidth), 255, np.uint8),
                                           homography,
                                           imageSize,
                                           flags=cv2.INTER_NEAREST) > 0

    # 3. Depth of the face plane on each pixel: n . (t * ray) = n . p0, solved for t. A ray
    #    parallel to the face would divide by 0: it is divided by 1 instead and then dropped (inf)
    normalCamera: np.ndarray = camera.rotation @ normal
    planeOffset: float = float(np.dot(normalCamera, cornersCamera[0]))
    denominator: np.ndarray = raysCamera @ normalCamera
    faceDepth: np.ndarray = np.where(np.abs(denominator) > 1e-9,
                                     planeOffset / np.where(denominator == 0, 1.0, denominator),
                                     np.inf)
    isNearer: np.ndarray = mask & (faceDepth > 0) & (faceDepth < depth)

    # 4. Light from above and a bit from the front: top faces brighter than the sides
    lightDirection: np.ndarray = np.array([-0.3, 0.2, 0.93])
    shade: float = 0.7 + 0.3 * max(0.0, float(np.dot(normal, lightDirection)))
    image[isNearer] = warped[isNearer] * shade
    depth[isNearer] = faceDepth[isNearer]
