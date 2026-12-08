"""Runs on the robot Raspberry: vision messages from Wi-Fi (UDP) to the ESP32 (UART).

Run from the src/ folder:
    python3 -m vision.apps.link.robotRelayApp --udp-port 5005 --serial /dev/serial0 --baud 115200
To try it without an ESP32, --serial loop:// sends the bytes back to itself.
Needs only Python 3 and pyserial (pip install pyserial): no numpy or OpenCV on the robot for this.
Ctrl+C stops it.

Each datagram is checked (magic, length, CRC) before it is written to the serial port, so damaged
datagrams never reach the ESP32. Little is waited for: if the UART cannot take a message within
writeTimeoutMs, the rest of it is dropped and counted; part of it may already be on the line, so
the ESP32 must check the CRC and look for the next 'VS' (docs/vision/visionMessage.md).
"""

import argparse
import logging
import selectors
import signal
import socket
import time

import serial

from vision.output.messageFormat import decodeMessage


# UDP in, UART out. Created once at startup by main (and by the tests).
class RobotRelay:
    # Nothing is opened here: open() does it. writeTimeoutMs is the longest wait to write one
    # message.
    def __init__(self,
                 udpPort: int,
                 serialPortName: str,
                 baudRate: int,
                 writeTimeoutMs: int = 50) -> None:
        # 1. Where to listen and where to write. A UART write waits at most writeTimeoutMs; then
        #    the message is dropped (the next one is fresher)
        self.udpPort: int = udpPort
        self.serialPortName: str = serialPortName
        self.baudRate: int = baudRate
        self.writeTimeoutMs: int = writeTimeoutMs

        # 2. The ports (still closed) and the counts of what went through
        self.udpSocket: socket.socket | None = None
        self.serialPort: serial.Serial | None = None
        self.selector: selectors.DefaultSelector = selectors.DefaultSelector()
        self.forwardedCount: int = 0
        self.rejectedCount: int = 0
        self.droppedCount: int = 0
        self.lastReport: float = time.perf_counter()
        self.isStopRequested: bool = False
        self.lastError: str = ""

    # Listens on the UDP port and opens the UART. False if either fails (see lastError).
    def open(self) -> bool:
        # 1. Socket and UART (recovery only: a busy port or a missing UART is reported, not
        #    propagated). timeout=0: reads never wait
        try:
            self.udpSocket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.udpSocket.bind(("0.0.0.0", self.udpPort))
            self.udpSocket.setblocking(False)
            self.serialPort = serial.serial_for_url(self.serialPortName,
                                                    baudrate=self.baudRate,
                                                    timeout=0,
                                                    write_timeout=self.writeTimeoutMs / 1000)
        except (OSError, serial.SerialException) as error:
            self.lastError = f"cannot open the relay: {error}"
            return False

        # 2. The selector wakes run() when a datagram arrives
        self.selector.register(self.udpSocket, selectors.EVENT_READ)
        return True

    # Asks the loop to finish (from the Ctrl+C handler or another thread).
    def requestStop(self) -> None:
        self.isStopRequested = True

    # Forwards messages until a stop is requested, and logs the counters every
    # reportIntervalSeconds. Waits at most half a second at a time, so a stop is noticed soon.
    def run(self, reportIntervalSeconds: float) -> None:
        maximumWaitSeconds: float = 0.5
        # Bigger than any vision message, so a datagram is never cut
        maximumDatagramBytes: int = 2048
        while not self.isStopRequested:
            # 1. Wait for a datagram and read it (recovery only: select said it is ready, but the
            #    network can still fail). None means nothing was read: an empty datagram is read,
            #    and rejected in step 2
            datagram: bytes | None = None
            isReady: bool = bool(self.selector.select(timeout=maximumWaitSeconds))
            if isReady and self.udpSocket is not None and self.serialPort is not None:
                try:
                    datagram, _ = self.udpSocket.recvfrom(maximumDatagramBytes)
                except OSError as error:
                    self.lastError = f"receive failed: {error}"

            # 2. Only whole, valid messages go on to the UART. A write that does not fit in the
            #    UART buffer drops this message (recovery only); the next one is fresher anyway
            if datagram is not None and self.serialPort is not None:
                isValid, _, reason = decodeMessage(datagram)
                if not isValid:
                    self.rejectedCount += 1
                    self.lastError = reason
                else:
                    try:
                        self.serialPort.write(datagram)
                        self.forwardedCount += 1
                    except serial.SerialException:
                        self.droppedCount += 1

            # 3. The counters, now and then
            if time.perf_counter() - self.lastReport >= reportIntervalSeconds:
                logging.info("forwarded %d | rejected %d (damaged) | dropped %d (UART busy)",
                             self.forwardedCount,
                             self.rejectedCount,
                             self.droppedCount)
                self.lastReport = time.perf_counter()

    # Releases the socket and the UART.
    def close(self) -> None:
        self.selector.close()
        if self.udpSocket is not None:
            self.udpSocket.close()
        if self.serialPort is not None:
            self.serialPort.close()


# Reads the arguments, opens the relay and runs it until Ctrl+C.
def main() -> None:
    # 1. Arguments
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="UDP to UART relay")
    parser.add_argument("--udp-port",
                        type=int,
                        default=5005,
                        help="port where the vision sends (output.udpPort)")
    parser.add_argument("--serial",
                        default="/dev/serial0",
                        help="UART of the ESP32, or a pyserial URL")
    parser.add_argument("--baud", type=int, default=115200, help="speed of the UART, as the ESP32")
    parser.add_argument("--write-timeout-ms",
                        type=int,
                        default=50,
                        help="longest wait to write one message")
    parser.add_argument("--report-seconds",
                        type=float,
                        default=5.0,
                        help="how often the counters are logged")
    arguments: argparse.Namespace = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    # 2. Open the relay; Ctrl+C and a stop of the service end the loop cleanly
    relay: RobotRelay = RobotRelay(arguments.udp_port,
                                   arguments.serial,
                                   arguments.baud,
                                   arguments.write_timeout_ms)
    if not relay.open():
        logging.error(relay.lastError)
        return
    signal.signal(signal.SIGINT, lambda signalNumber, frame: relay.requestStop())
    signal.signal(signal.SIGTERM, lambda signalNumber, frame: relay.requestStop())

    # 3. Run until stopped
    logging.info("relaying UDP %d -> %s at %d baud (Ctrl+C to stop)",
                 arguments.udp_port,
                 arguments.serial,
                 arguments.baud)
    relay.run(arguments.report_seconds)
    relay.close()


if __name__ == "__main__":
    main()
