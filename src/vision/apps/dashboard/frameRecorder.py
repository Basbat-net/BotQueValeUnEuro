"""Saves what the camera sees: videos and pictures for the bank of test videos.

Videos are saved without drawings, so they can be fed back to the detectors
(frameSource in video mode) and every test runs on exactly the same images.
"""

import os
import time

import cv2
import numpy as np


# Writes videos and snapshots into one folder. Created once by the dashboard session.
class FrameRecorder:
    # folder: where the files go. Empty means recording is turned off in the config.
    def __init__(self, folder: str) -> None:
        self.folder: str = folder
        self.writer: cv2.VideoWriter = cv2.VideoWriter()
        self.videoPath: str = ""
        self.isRecording: bool = False
        # Why the last start or snapshot failed, for the dashboard to show. Empty if nothing failed
        self.lastError: str = ""

    # Opens a new video file. frameSize is (width, height) in px. False if it cannot.
    def startRecording(self, frameSize: tuple[int, int], framesPerSecond: float) -> bool:
        # 1. Make sure of the folder and choose a new file name
        if not self._ensureFolder():
            return False
        self.videoPath = self._buildPath("video", ".avi")
        # MJPG: every frame is a JPEG of good quality. Bigger files, but any OpenCV can read them
        codec: int = cv2.VideoWriter.fourcc(*"MJPG")

        # 2. Open the video. The rate is only used to play it back: it does not change the saved
        #    images. It is kept between 1 and 60 because the measured rate may still be 0
        minimumRate: float = 1.0
        maximumRate: float = 60.0
        playbackRate: float = min(max(framesPerSecond, minimumRate), maximumRate)
        self.isRecording = self.writer.open(self.videoPath, codec, playbackRate, frameSize)
        self.lastError = "" if self.isRecording else f"cannot create the video '{self.videoPath}'"
        return self.isRecording

    # Adds one image to the open video. Does nothing if it is not recording.
    def writeFrame(self, image: np.ndarray) -> None:
        if self.isRecording:
            self.writer.write(image)

    # Closes the video and returns its file name (empty if it was not recording).
    def stopRecording(self) -> str:
        savedName: str = os.path.basename(self.videoPath) if self.isRecording else ""
        self.writer.release()
        self.isRecording = False
        return savedName

    # Saves the image as it came and as it is shown. Returns (isSaved, file name of the raw one).
    def saveSnapshot(self, rawImage: np.ndarray, annotatedImage: np.ndarray) -> tuple[bool, str]:
        if not self._ensureFolder():
            return False, ""
        rawPath: str = self._buildPath("snapshot", "-raw.png")
        annotatedPath: str = rawPath.replace("-raw.png", "-annotated.png")
        isRawSaved: bool = cv2.imwrite(rawPath, rawImage)
        isSaved: bool = isRawSaved and cv2.imwrite(annotatedPath, annotatedImage)
        self.lastError = "" if isSaved else f"cannot write the pictures in '{self.folder}'"
        return isSaved, os.path.basename(rawPath)

    # Creates the folder if it does not exist yet. False if it is not set or cannot be created.
    def _ensureFolder(self) -> bool:
        if self.folder == "":
            self.lastError = "recordings are off: set viewer.recordingsFolder in the config"
            return False
        try:
            # Recovery only: a path without permission must not end the dashboard
            os.makedirs(self.folder, exist_ok=True)
        except OSError as error:
            self.lastError = f"cannot create '{self.folder}': {error.strerror}"
            return False
        return True

    # Path of a new file named after the date and time, so files never overwrite each other.
    def _buildPath(self, prefix: str, ending: str) -> str:
        # Milliseconds too: two snapshots in the same second must not share a name
        milliseconds: int = int(time.time() * 1000) % 1000
        timeText: str = time.strftime("%Y%m%d-%H%M%S") + f"-{milliseconds:03d}"
        return os.path.join(self.folder, f"{prefix}-{timeText}{ending}")
