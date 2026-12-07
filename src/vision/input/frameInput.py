"""Gives images to the vision module, one at a time.

The rest of the code never knows if a frame comes from a live camera, a recorded video,
a folder of pictures or a stream sent over the network: that is chosen in the config.

- FrameSource opens the source and reads one image when asked.
- LatestFrameReader reads in a background thread, so the main loop always gets the newest one:
  - live sources (camera, stream): when the processing is slower than the camera, old frames are
    dropped. Without this, frames pile up in the network and driver buffers and the robot would
    act on images that get older and older;
  - recorded sources (video, folder): no frame is dropped; the thread waits until each one is
    taken. With playbackFramesPerSecond above 0 they are played at that rate (the dashboard).
  The thread never draws and never processes: it only reads.
"""

import os
import threading
import time

import cv2
import numpy as np

from vision.common.visionConfig import FrameSourceConfig, FrameSourceMode
from vision.common.visionTypes import FrameInput


# Single entry point for images: camera, video, folder or stream, as the config says.
# Created once at startup, by the app or by buildLatestFrameReader.
class FrameSource:

    # Keeps the config; nothing is opened until open().
    def __init__(self, config: FrameSourceConfig) -> None:
        self.config: FrameSourceConfig = config
        self.capture: cv2.VideoCapture = cv2.VideoCapture()
        self.imagePaths: list[str] = []
        self.frameIndex: int = 0
        self.isOpen: bool = False
        # Why the last open() or read() failed, for the apps to print. Empty if nothing failed
        self.lastError: str = ""

    # Opens the source selected in the config. Returns False if it fails (see lastError).
    def open(self) -> bool:
        errorText: str = ""
        self.frameIndex = 0

        # 1. Camera. The format is asked before the size: some drivers only offer the big sizes
        #    at full rate in MJPG. The size is only a request: the driver may choose another
        #    one (the real one is in frame.image.shape)
        if self.config.mode == FrameSourceMode.CAMERA:
            self.isOpen = self.capture.open(self.config.cameraIndex)
            if len(self.config.fourcc) == 4:
                self.capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter.fourcc(*self.config.fourcc))
            self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.widthPx)
            self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.heightPx)
            errorText = f"camera {self.config.cameraIndex} not found or busy"

        # 2. Recorded video
        elif self.config.mode == FrameSourceMode.VIDEO:
            self.isOpen = self.capture.open(self.config.videoPath)
            errorText = f"cannot open the video '{self.config.videoPath}'"

        # 3. Stream. Both waits are bounded: a dead sender must never block the program.
        #    VideoCapture.open takes the settings as a flat list (property, value, property,
        #    value), and only the FFMPEG backend applies these timeouts
        elif self.config.mode == FrameSourceMode.STREAM:
            timeouts: list[int] = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                                   self.config.streamTimeoutMs,
                                   cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                                   self.config.streamTimeoutMs]
            self.isOpen = self.capture.open(self.config.streamUrl, cv2.CAP_FFMPEG, timeouts)
            errorText = f"cannot open the stream '{self.config.streamUrl}'"

        # 4. Folder: the pictures sorted by name. The sort is by text (img10 goes before img2),
        #    so the pictures must be named with zeros: img02
        else:
            validExtensions: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".bmp")
            folder: str = self.config.imagesFolder
            self.imagePaths = []
            if os.path.isdir(folder):
                self.imagePaths = [os.path.join(folder, fileName)
                                   for fileName in sorted(os.listdir(folder))
                                   if fileName.lower().endswith(validExtensions)]
            self.isOpen = len(self.imagePaths) > 0
            errorText = f"no .png, .jpg or .bmp pictures in '{folder}'"

        self.lastError = "" if self.isOpen else errorText
        return self.isOpen

    # Reads the next image. Returns (isValid, frame); on False, hasEnded() tells if the source
    # simply ran out, and lastError says why it failed.
    def read(self) -> tuple[bool, FrameInput]:
        # 1. Nothing to read from a source that is not open
        emptyFrame: FrameInput = FrameInput(np.zeros((0, 0, 3), dtype=np.uint8), 0)
        self.lastError = ""
        if not self.isOpen:
            self.lastError = "the source is not open"
            return False, emptyFrame

        # 2. The next image. An unreadable picture of a folder is passed over, so the next
        #    read() tries the following picture, not this one again
        image: np.ndarray | None = None
        if self.config.mode == FrameSourceMode.IMAGES:
            isValid: bool = False
            if self.frameIndex < len(self.imagePaths):
                imagePath: str = self.imagePaths[self.frameIndex]
                image = cv2.imread(imagePath)
                isValid = image is not None
                if not isValid:
                    self.frameIndex += 1
                    self.lastError = f"cannot read the picture '{imagePath}'"
        else:
            isValid, image = self.capture.read()
        if not isValid or image is None:
            if self.lastError == "":
                self.lastError = f"no image from the {self.config.mode.value}"
            return False, emptyFrame

        # 3. Capture time. Live sources: the system clock when the frame arrives, so it includes
        #    the delay of the camera driver (and of the network). A video: its position. A folder:
        #    the picture number times imagesPeriodMs, taken before moving on to the next one
        if self.config.mode.isLive:
            timestampMs: int = int(time.time() * 1000)
        elif self.config.mode == FrameSourceMode.VIDEO:
            timestampMs = int(self.capture.get(cv2.CAP_PROP_POS_MSEC))
        else:
            timestampMs = self.frameIndex * self.config.imagesPeriodMs
        self.frameIndex += 1
        return True, FrameInput(image, timestampMs)

    # After read() returned False: True if a recorded source simply ran out of frames.
    # The end of a video or folder is normal. A live camera or a stream never ends: False means
    # it failed (for a stream, the reader opens it again). OpenCV does not tell the end of a
    # video from a read error, so any failed read of a video counts as its end.
    def hasEnded(self) -> bool:
        if self.config.mode == FrameSourceMode.IMAGES:
            return self.frameIndex >= len(self.imagePaths)
        return self.config.mode == FrameSourceMode.VIDEO

    # Releases the camera or the video file.
    def close(self) -> None:
        self.capture.release()
        self.isOpen = False


# Owns the reading thread of one FrameSource and keeps only the newest frame.
# Created once at startup, with buildLatestFrameReader.
class LatestFrameReader:

    # Prepares the thread; nothing is read until start(). playbackFramesPerSecond plays a
    # recorded source at that rate; 0.0 means as fast as the main loop takes the frames.
    def __init__(self, frameSource: FrameSource, playbackFramesPerSecond: float = 0.0) -> None:
        # 1. The source and how it is played
        self.frameSource: FrameSource = frameSource
        self.isLive: bool = frameSource.config.mode.isLive
        self.playbackFramesPerSecond: float = playbackFramesPerSecond

        # 2. What the two threads share, with one lock and its signal for all of it
        self.condition: threading.Condition = threading.Condition()
        self.latestFrame: FrameInput = FrameInput(np.zeros((0, 0, 3), dtype=np.uint8), 0)
        self.hasNewFrame: bool = False
        self.isRunning: bool = False
        self.isPaused: bool = False
        self.isStepRequested: bool = False
        # A recorded source that ran out, and a source that failed (camera unplugged):
        # both stop the thread
        self.hasEnded: bool = False
        self.hasFailed: bool = False
        self.lastError: str = ""
        self.droppedCount: int = 0

        # 3. The thread (a daemon: it never keeps the program alive)
        self.thread: threading.Thread = threading.Thread(target=self._readLoop, daemon=True)

    # Opens the source and starts reading. False if the source cannot be opened (see lastError).
    def start(self) -> bool:
        if not self.frameSource.open():
            self.lastError = self.frameSource.lastError
            return False
        self.isRunning = True
        self.thread.start()
        return True

    # The newest frame not taken yet, waiting at most waitSeconds.
    # Returns (False, empty frame) if none came.
    def takeLatest(self, waitSeconds: float) -> tuple[bool, FrameInput]:
        with self.condition:
            if not self.hasNewFrame:
                self.condition.wait(timeout=waitSeconds)
            if not self.hasNewFrame:
                return False, FrameInput(np.zeros((0, 0, 3), dtype=np.uint8), 0)
            self.hasNewFrame = False
            # Wakes the reader thread: with a recorded source it waits until its frame is taken
            self.condition.notify_all()
            return True, self.latestFrame

    # While paused nothing is read, so a video does not move on.
    def setPaused(self, isPaused: bool) -> None:
        with self.condition:
            self.isPaused = isPaused
            self.condition.notify_all()

    # While paused: read exactly one more frame.
    def requestStep(self) -> None:
        with self.condition:
            self.isStepRequested = True
            self.condition.notify_all()

    # Stops the thread. The thread itself closes the source when it ends, never this caller:
    # closing a capture that the thread is still opening or reading could crash the program.
    def stop(self) -> None:
        # 1. Tell the thread to stop
        with self.condition:
            self.isRunning = False
            self.condition.notify_all()
        if not self.thread.is_alive():
            self.frameSource.close()
            return

        # 2. Wait for it. A read or an open waits at most streamTimeoutMs each; if it takes
        #    longer, the thread (a daemon) closes the source on its own when it ends
        self.thread.join(timeout=2 * self.frameSource.config.streamTimeoutMs / 1000 + 1.0)

    # Body of the thread: read, keep the newest, repeat until stopped, ended or failed.
    # One bad read must not end the vision of a match: a stream or a camera is opened again
    # (a cut Wi-Fi, a USB hiccup), and an unreadable picture of a folder is skipped.
    def _readLoop(self) -> None:
        nextFrameTime: float = time.perf_counter()
        # Every change wakes the thread with notify_all; the limit is only a safety net, so a
        # missed signal never holds the thread for more than 0.1 s
        pollSeconds: float = 0.1
        while True:
            # 1. Wait while paused, or while a recorded frame has not been taken.
            #    Leave when stop() was called
            isReadAllowed: bool = False
            with self.condition:
                while self.isRunning:
                    isHeldByPause: bool = self.isPaused and not self.isStepRequested
                    isHeldByConsumer: bool = not self.isLive and self.hasNewFrame
                    if not isHeldByPause and not isHeldByConsumer:
                        self.isStepRequested = False
                        isReadAllowed = True
                        break
                    self.condition.wait(timeout=pollSeconds)
            if not isReadAllowed:
                break

            # 2. Read one frame
            isRead, frame = self.frameSource.read()

            # 3. A failed read. What to do depends on the source
            if not isRead:
                # The end of a recorded source (a video or the last picture) stops the thread
                if self.frameSource.hasEnded():
                    self.hasEnded = True
                    break

                # Otherwise it failed: keep why, for the apps
                self.lastError = self.frameSource.lastError
                mode: FrameSourceMode = self.frameSource.config.mode

                # A broken picture of a folder is skipped: the next read takes the next one
                # (the loop goes on to step 5, so the playback rate is kept)
                if mode == FrameSourceMode.IMAGES:
                    if not self.isRunning:
                        break

                # Any other recorded source cannot be read again: the thread stops
                elif not mode.isLive:
                    self.hasFailed = True
                    break

                # A live source is opened again (at most streamTimeoutMs). A refused connection
                # fails at once, so then wait reconnectDelayMs, a wait that stop() wakes up
                else:
                    if self.isRunning:
                        self.frameSource.close()
                        if not self.frameSource.open():
                            delaySeconds: float = self.frameSource.config.reconnectDelayMs / 1000
                            with self.condition:
                                self.condition.wait(timeout=delaySeconds)
                    if not self.isRunning:
                        break

            # 4. Keep it as the newest one; a frame nobody took is counted as dropped.
            #    Images arrive again: an old error (a cut that was reconnected) is no longer true
            if isRead:
                with self.condition:
                    if self.hasNewFrame:
                        self.droppedCount += 1
                    self.lastError = ""
                    self.latestFrame = frame
                    self.hasNewFrame = True
                    self.condition.notify_all()

            # 5. Recorded source at a fixed rate. Never behind "now": after a pause the video
            #    goes on at its rate, without a burst
            if not self.isLive and self.playbackFramesPerSecond > 0:
                nextFrameTime = max(nextFrameTime + 1.0 / self.playbackFramesPerSecond,
                                    time.perf_counter())
                time.sleep(max(0.0, nextFrameTime - time.perf_counter()))

        # 6. Close the source here, in the thread that used it, and wake up whoever waits
        self.frameSource.close()
        with self.condition:
            self.condition.notify_all()


# A reader with its own FrameSource, ready to start(). playbackFramesPerSecond: as in
# LatestFrameReader (0.0, no limit; only recorded sources).
def buildLatestFrameReader(sourceConfig: FrameSourceConfig,
                           playbackFramesPerSecond: float = 0.0) -> LatestFrameReader:
    return LatestFrameReader(FrameSource(sourceConfig), playbackFramesPerSecond)
