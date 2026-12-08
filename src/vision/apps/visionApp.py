"""The final vision program (phase 5): images in, results out to the robot. No screen, no keys.

Run from the src/ folder:
    python3 -m vision.apps.visionApp [configPath]
Where the images come from (frameSource) and where the results go (output) are in the config.
Ctrl+C (or the system stopping it) ends it cleanly, closing the camera and the port.

Images are read by a LatestFrameReader thread: with a live camera or stream the loop always gets
the newest image (old ones are dropped), so the delay never grows; a recorded video loses none.
Every statsIntervalMs it writes one line to the log, so a match can be followed (and kept)
without a screen: images per second, processing time, how many stones and how many sends failed.
"""

import logging
import signal
import time

from vision.common.configLoader import loadAppConfig
from vision.common.visionConfig import VisionConfig
from vision.input.frameInput import LatestFrameReader, buildLatestFrameReader
from vision.output.resultPublisher import ResultPublisher
from vision.visionBlackBox import VisionBlackBox, buildVisionBlackBox


# One run of the vision program, from opening the source to closing it. Created once by main.
class VisionRunner:
    # Builds the reader, the black box and the publisher from the config; nothing is opened yet.
    def __init__(self, config: VisionConfig) -> None:
        # 1. The source, the black box and the publisher
        self.config: VisionConfig = config
        self.frameReader: LatestFrameReader = buildLatestFrameReader(config.frameSource)
        self.blackBox: VisionBlackBox = buildVisionBlackBox(config)
        self.publisher: ResultPublisher = ResultPublisher(config.output)

        # 2. Set by the signal handler of main (Ctrl+C or the system stopping the program)
        self.isStopRequested: bool = False

        # 3. The window of the log line: since when, how many images and how long they took
        self.windowStart: float = time.perf_counter()
        self.windowFrames: int = 0
        self.windowProcessingMs: float = 0.0
        self.lastStatusName: str = ""
        self.lastStoneCount: int = 0

    # Asks the loop to finish after the current image.
    def requestStop(self) -> None:
        self.isStopRequested = True

    # Processes images until the source ends or a stop is requested. Returns why it failed, or
    # empty (the end of a recording is not a failure).
    def run(self) -> str:
        # 1. Open the output and start reading
        if self.blackBox.lastError != "":
            return f"wrong detector config: {self.blackBox.lastError}"
        if not self.publisher.open():
            return self.publisher.lastError
        if not self.frameReader.start():
            self.publisher.close()
            return f"could not open the frame source: {self.frameReader.lastError}"

        # 0.5 s: the longest the loop takes to notice a stop when no image arrives
        maximumWaitSeconds: float = 0.5
        while not self.isStopRequested:
            # 2. The newest image. Nothing new: the recording ended, or a cut stream is being
            #    reconnected by the reader thread (then this loop just waits)
            isNew, frame = self.frameReader.takeLatest(maximumWaitSeconds)
            if not isNew:
                if self.frameReader.hasEnded:
                    break
                continue

            # 3. Through the box and out. Live sources carry the wall clock of arrival: the age
            #    also counts the wait in the reader; a recording only knows the processing time.
            #    The age is never less than the processing time, even if the wall clock jumps back
            arrivalTime: float = time.perf_counter()
            result = self.blackBox.process(frame)
            processingAgeMs: float = (time.perf_counter() - arrivalTime) * 1000
            isLive: bool = self.config.frameSource.mode.isLive
            ageMs: float = time.time() * 1000 - frame.timestampMs if isLive else processingAgeMs
            self.publisher.send(result, max(ageMs, processingAgeMs))
            self.windowFrames += 1
            self.windowProcessingMs += result.processingTimeMs
            self.lastStatusName = result.status.name
            self.lastStoneCount = len(result.stones)

            # 4. The summary line every statsIntervalMs, then a new window
            elapsedSeconds: float = time.perf_counter() - self.windowStart
            if elapsedSeconds * 1000 >= self.config.output.statsIntervalMs:
                logging.info("%.1f fps | %.1f ms per image | status %s | %d stones | "
                             "sent %d, failed %d",
                             self.windowFrames / elapsedSeconds,
                             self.windowProcessingMs / max(self.windowFrames, 1),
                             self.lastStatusName,
                             self.lastStoneCount,
                             self.publisher.sentCount,
                             self.publisher.failedCount)
                self.windowStart = time.perf_counter()
                self.windowFrames = 0
                self.windowProcessingMs = 0.0

        # 5. Close everything
        self.frameReader.stop()
        self.publisher.close()
        return ""


# Loads the config and runs the vision until Ctrl+C or the end of the source.
def main() -> None:
    # 1. Config. The signal handler only raises a flag: the loop ends after the current image,
    #    with everything closed
    isLoaded, config = loadAppConfig()
    if not isLoaded:
        return
    runner: VisionRunner = VisionRunner(config)
    signal.signal(signal.SIGINT, lambda signalNumber, frame: runner.requestStop())
    signal.signal(signal.SIGTERM, lambda signalNumber, frame: runner.requestStop())

    # 2. Run until stopped
    logging.info("vision running: frames from %s, results by %s (Ctrl+C to stop)",
                 config.frameSource.mode.value,
                 config.output.transport.value)
    errorText: str = runner.run()
    if errorText != "":
        logging.error(errorText)


if __name__ == "__main__":
    main()
