"""Test receiver that stands in for the ESP32: prints what arrives and how well.

Run from the src/ folder, one of:
    python3 -m vision.apps.link.resultReceiverApp --udp-port 5005
    python3 -m vision.apps.link.resultReceiverApp --serial /dev/ttyUSB0 --baud 115200
Every second it prints the messages per second, the lost ones (counter jumps), the damaged bytes,
the mean age (time inside the vision program) and the nearest stone. --every-message prints them
all.

It does what the ESP32 will have to do: find each message in the byte stream, check its CRC,
read the stones and notice lost messages (a jump in the counter). Only the standard library
and pyserial, like the relay.
"""

import argparse
import logging
import selectors
import signal
import socket
import time

import serial

from vision.output.messageFormat import MessageFields, decodeMessage, extractMessages


# Reads messages from a UDP port or a serial port. Created once at startup by main (and by the
# tests).
class MessageReceiver:
    # udpPort > 0 listens on UDP; otherwise it reads serialPortName. Nothing is opened here.
    def __init__(self, udpPort: int, serialPortName: str, baudRate: int) -> None:
        # 1. Where to read, and the ports (still closed)
        self.udpPort: int = udpPort
        self.serialPortName: str = serialPortName
        self.baudRate: int = baudRate
        self.udpSocket: socket.socket | None = None
        self.serialPort: serial.Serial | None = None
        self.selector: selectors.DefaultSelector = selectors.DefaultSelector()

        # 2. Bytes waiting for the rest of their message, and the counts of what arrived
        self.serialBuffer: bytearray = bytearray()
        self.receivedCount: int = 0
        self.lostCount: int = 0
        self.damagedBytes: int = 0
        # -1: no message yet, so the first one is not counted as a loss
        self.lastCounter: int = -1
        # Empty until the first message arrives
        self.lastFields: MessageFields = MessageFields(statusCode=0,
                                                       counter=0,
                                                       timestampMs=0,
                                                       ageMs=0,
                                                       processingDeciMs=0)
        self.isStopRequested: bool = False
        self.lastError: str = ""

    # Opens the UDP port or the serial port. False if it fails (see lastError).
    def open(self) -> bool:
        # Recovery only: a busy or missing port is reported, not propagated
        try:
            # 1. UDP: a socket that never waits, watched by the selector
            if self.udpPort > 0:
                self.udpSocket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.udpSocket.bind(("0.0.0.0", self.udpPort))
                self.udpSocket.setblocking(False)
                self.selector.register(self.udpSocket, selectors.EVENT_READ)

            # 2. Serial: timeout=0, so reads never wait
            else:
                self.serialPort = serial.serial_for_url(self.serialPortName,
                                                        baudrate=self.baudRate,
                                                        timeout=0)
        except (OSError, serial.SerialException) as error:
            self.lastError = f"cannot open the receiver: {error}"
            return False
        return True

    # Asks the loop of main to finish (from the Ctrl+C handler).
    def requestStop(self) -> None:
        self.isStopRequested = True

    # Every whole valid message that arrived, waiting at most waitSeconds for the first one.
    def readAvailable(self, waitSeconds: float) -> list[MessageFields]:
        # 1. UDP: each datagram is one message. After the first wait, read whatever is waiting
        #    (recovery only: select said it is ready, but the network can still fail)
        rawMessages: list[bytes] = []
        # Bigger than any vision message, so a datagram is never cut
        maximumDatagramBytes: int = 2048
        if self.udpSocket is not None:
            if self.selector.select(timeout=waitSeconds):
                while self.selector.select(timeout=0):
                    try:
                        datagram, _ = self.udpSocket.recvfrom(maximumDatagramBytes)
                    except OSError as error:
                        self.lastError = f"receive failed: {error}"
                        break
                    rawMessages.append(datagram)

        # 2. Serial: a stream of bytes, so the messages are cut out of it by their 'VS' and CRC.
        #    It only sleeps when nothing is waiting yet
        elif self.serialPort is not None:
            time.sleep(waitSeconds if self.serialPort.in_waiting == 0 else 0.0)
            self.serialBuffer.extend(self.serialPort.read(self.serialPort.in_waiting))
            rawMessages, droppedBytes = extractMessages(self.serialBuffer)
            self.damagedBytes += droppedBytes

        # 3. Check each message and count the ones lost before it (the counter wraps at 65536)
        validFields: list[MessageFields] = []
        for rawMessage in rawMessages:
            isValid, fields, _ = decodeMessage(rawMessage)
            if not isValid:
                self.damagedBytes += len(rawMessage)
                continue
            if self.lastCounter >= 0:
                self.lostCount += (fields.counter - self.lastCounter - 1) % 0x10000
            self.lastCounter = fields.counter
            self.receivedCount += 1
            self.lastFields = fields
            validFields.append(fields)
        return validFields

    # Releases the port.
    def close(self) -> None:
        self.selector.close()
        if self.udpSocket is not None:
            self.udpSocket.close()
        if self.serialPort is not None:
            self.serialPort.close()


# The first stone of the last message (the nearest one), in plain words.
def describeNearestStone(receiver: MessageReceiver) -> str:
    fields = receiver.lastFields
    if not fields.stones:
        return f"status {fields.statusCode}, no stones"
    stone = fields.stones[0]
    sourceNames: dict[int, str] = {0: "ARUCO", 1: "COLOR", 2: "BOTH"}
    return (f"status {fields.statusCode}, {len(fields.stones)} stones, "
            f"nearest at x {stone.xMm} mm, y {stone.yMm} mm, "
            f"yaw {stone.yawDeciDeg / 10:.1f} deg, "
            f"{stone.confidencePercent}% {sourceNames.get(stone.sourceCode, '?')}")


# Reads the arguments, opens the receiver and prints what arrives until Ctrl+C.
def main() -> None:
    # 1. Arguments
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="Checks the vision messages")
    parser.add_argument("--udp-port",
                        type=int,
                        default=0,
                        help="listen on this UDP port (0: use --serial)")
    parser.add_argument("--serial", default="/dev/ttyUSB0", help="serial port or pyserial URL")
    parser.add_argument("--baud", type=int, default=115200, help="speed of the serial port")
    parser.add_argument("--every-message",
                        action="store_true",
                        help="print every message, not one line per second")
    arguments: argparse.Namespace = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # 2. Open the receiver; Ctrl+C ends the loop cleanly
    receiver: MessageReceiver = MessageReceiver(arguments.udp_port,
                                                arguments.serial,
                                                arguments.baud)
    if not receiver.open():
        logging.error(receiver.lastError)
        return
    signal.signal(signal.SIGINT, lambda signalNumber, frame: receiver.requestStop())

    # 3. Read every 0.2 s and print one summary line per second (a window of messages). The short
    #    wait lets Ctrl+C stop it soon without a busy loop
    windowStart: float = time.perf_counter()
    windowCount: int = 0
    windowAgeMs: float = 0.0
    while not receiver.isStopRequested:
        for fields in receiver.readAvailable(0.2):
            windowCount += 1
            windowAgeMs += fields.ageMs
            if arguments.every_message:
                logging.info("#%d %s", fields.counter, describeNearestStone(receiver))
        elapsedSeconds: float = time.perf_counter() - windowStart
        if elapsedSeconds >= 1.0:
            # max(windowCount, 1): a window without messages gives age 0, not a division by zero
            logging.info("%.1f msg/s | lost %d | damaged bytes %d | mean age %.1f ms | %s",
                         windowCount / elapsedSeconds,
                         receiver.lostCount,
                         receiver.damagedBytes,
                         windowAgeMs / max(windowCount, 1),
                         describeNearestStone(receiver))
            windowStart = time.perf_counter()
            windowCount = 0
            windowAgeMs = 0.0

    # 4. Close the receiver
    receiver.close()


if __name__ == "__main__":
    main()
