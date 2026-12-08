"""Video sender: serves the configured image source as MJPEG over HTTP (sender section of the
config).

Run from the src/ folder:
    python3 -m vision.apps.stream.videoSenderApp [configPath]
Then open http://<this computer>:<sender.port>/video in a browser, in VLC, or in the vision
(frameSource.mode "stream", streamUrl that address). Ctrl+C stops it.

On the robot Raspberry it reads a USB camera with OpenCV (the Camera Module 3 would need picamera2
or rpicam-vid: see docs/emisor-video.md in the team notes). On a PC it also sends a recorded video,
to test the whole chain (sender -> network -> vision -> relay) without the robot.

MJPEG over HTTP is a never-ending answer of type multipart/x-mixed-replace: each part is one JPEG
picture. The server is written with plain sockets (http.server needs inheritance). Each client gets
only the newest picture: if it is slow, the pictures in between are skipped instead of queuing up,
so the delay never grows.
"""

import logging
import selectors
import signal
import socket
import threading
import time

import cv2

from vision.common.configLoader import loadAppConfig
from vision.common.visionConfig import VisionConfig
from vision.input.frameInput import FrameSource


# Serves the pictures given to publishFrame. Created once, by VideoSender.
class MjpegServer:
    boundary: bytes = b"frame"

    # Nothing is opened here: start() does it.
    def __init__(self, port: int) -> None:
        self.port: int = port
        self.listener: socket.socket | None = None
        self.condition: threading.Condition = threading.Condition()
        self.latestJpeg: bytes = b""
        # +1 per published picture: a client sends a picture only when this is newer than its last
        # one
        self.frameNumber: int = 0
        self.isRunning: bool = False
        self.clientCount: int = 0
        self.lastError: str = ""

    # Starts listening, and the thread that accepts the clients. False if the port is busy.
    def start(self) -> bool:
        # 1. The listening socket (recovery only: a busy port is reported, not propagated).
        #    SO_REUSEADDR lets the sender start again at once on the same port
        try:
            self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.listener.bind(("0.0.0.0", self.port))
            self.listener.listen()
        except OSError as error:
            self.lastError = f"cannot listen on port {self.port}: {error}"
            return False

        # 2. Accept clients in the background (daemon: it never keeps the program alive)
        self.isRunning = True
        threading.Thread(target=self._acceptLoop, daemon=True).start()
        return True

    # Makes this picture the newest one and wakes the clients.
    def publishFrame(self, jpegBytes: bytes) -> None:
        with self.condition:
            self.latestJpeg = jpegBytes
            self.frameNumber += 1
            self.condition.notify_all()

    # Stops accepting and ends every client connection.
    def stop(self) -> None:
        with self.condition:
            self.isRunning = False
            self.condition.notify_all()
        if self.listener is not None:
            self.listener.close()

    # Body of the listening thread: one new thread per client.
    def _acceptLoop(self) -> None:
        # 1. Register the listening socket in a selector
        selector: selectors.DefaultSelector = selectors.DefaultSelector()
        if self.listener is None:
            return
        selector.register(self.listener, selectors.EVENT_READ)

        # 2. Accept. Waking up every half second lets stop() end this loop (recovery only: the
        #    listener may be closed by stop() in the middle of accept)
        while self.isRunning:
            if not selector.select(timeout=0.5) or not self.isRunning:
                continue
            try:
                connection, _ = self.listener.accept()
            except OSError:
                break
            threading.Thread(target=self._serveClient, args=(connection,), daemon=True).start()
        selector.close()

    # Body of the thread of one client: the HTTP header, then pictures until it leaves or the
    # server stops.
    def _serveClient(self, connection: socket.socket) -> None:
        # 1. The answer header. The client has 2 s to send its request, which is read and ignored
        requestWaitSeconds: float = 2.0
        connection.settimeout(requestWaitSeconds)
        header: bytes = (b"HTTP/1.0 200 OK\r\nCache-Control: no-cache\r\nConnection: close\r\n"
                         b"Content-Type: multipart/x-mixed-replace; boundary=" + self.boundary
                         + b"\r\n\r\n")
        sentFrameNumber: int = 0
        self.clientCount += 1

        # 2. One part per newer picture. Recovery only: when a client leaves (or its network drops),
        #    sendall fails; that ends the thread of that client and nothing else, the server goes on
        try:
            connection.recv(1024)
            connection.sendall(header)
            while True:
                # Wait for a picture newer than the last one sent (waking every second to notice a
                # stop); empty bytes when the server stops
                with self.condition:
                    while self.isRunning and self.frameNumber == sentFrameNumber:
                        self.condition.wait(timeout=1.0)
                    jpegBytes: bytes = self.latestJpeg if self.isRunning else b""
                    sentFrameNumber = self.frameNumber if self.isRunning else sentFrameNumber
                if not jpegBytes:
                    break
                partHeader: bytes = (b"--" + self.boundary
                                     + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(jpegBytes)).encode() + b"\r\n\r\n")
                connection.sendall(partHeader + jpegBytes + b"\r\n")
        except OSError:
            pass

        # 3. Close this client
        connection.close()
        self.clientCount -= 1


# Camera (or video) in, MJPEG server out. Created once at startup by main.
class VideoSender:
    # Nothing is opened here: run() does it.
    def __init__(self, config: VisionConfig) -> None:
        self.config: VisionConfig = config
        self.frameSource: FrameSource = FrameSource(config.frameSource)
        self.server: MjpegServer = MjpegServer(config.sender.port)
        self.isStopRequested: bool = False
        self.sentCount: int = 0
        self.lastError: str = ""

    # Asks the loop to finish (from the Ctrl+C handler).
    def requestStop(self) -> None:
        self.isStopRequested = True

    # Sends frames until the source ends or a stop is requested. Returns why it failed, or empty.
    def run(self) -> str:
        # 1. Server and source
        if not self.server.start():
            return self.server.lastError
        if not self.frameSource.open():
            self.server.stop()
            return f"could not open the frame source: {self.frameSource.lastError}"

        # 2. Read, encode as JPEG and publish. The end of a video is not an error. The rate is kept
        #    at 0.1 images/s or more, so a 0 in the config does not divide by zero
        framePeriodSeconds: float = 1.0 / max(self.config.sender.maxFramesPerSecond, 0.1)
        jpegOptions: list[int] = [cv2.IMWRITE_JPEG_QUALITY, self.config.sender.jpegQuality]
        nextFrameTime: float = time.perf_counter()
        errorText: str = ""
        while not self.isStopRequested:
            isRead, frame = self.frameSource.read()
            if not isRead:
                hasEnded: bool = self.frameSource.hasEnded()
                errorText = "" if hasEnded else f"reading stopped: {self.frameSource.lastError}"
                break
            isEncoded, jpegBytes = cv2.imencode(".jpg", frame.image, jpegOptions)
            if isEncoded:
                self.server.publishFrame(jpegBytes.tobytes())
                self.sentCount += 1

            # Never faster than maxFramesPerSecond: a recorded video plays at its own speed too.
            # After a slow frame the schedule restarts from now, so it does not rush to catch up
            nextFrameTime = max(nextFrameTime + framePeriodSeconds,
                                time.perf_counter() - framePeriodSeconds)
            time.sleep(max(0.0, nextFrameTime - time.perf_counter()))

        # 3. Release everything
        self.frameSource.close()
        self.server.stop()
        return errorText


# Loads the config and sends until Ctrl+C or the end of the source.
def main() -> None:
    # 1. Config; Ctrl+C and a stop of the service end the loop cleanly
    isLoaded, config = loadAppConfig()
    if not isLoaded:
        return
    sender: VideoSender = VideoSender(config)
    signal.signal(signal.SIGINT, lambda signalNumber, frame: sender.requestStop())
    signal.signal(signal.SIGTERM, lambda signalNumber, frame: sender.requestStop())

    # 2. Send until stopped
    logging.info("sending %s as MJPEG on http://0.0.0.0:%d/video (Ctrl+C to stop)",
                 config.frameSource.mode.value,
                 config.sender.port)
    errorText: str = sender.run()
    if errorText != "":
        logging.error(errorText)
    logging.info("%d frames sent", sender.sentCount)


if __name__ == "__main__":
    main()
