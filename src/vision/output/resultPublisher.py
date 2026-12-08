"""Turns each black box result into a message and sends it to the robot, by the transport chosen
in the config.

- udp: one datagram per result to the robot Raspberry over Wi-Fi (the proposal of 2026-11-23).
- serial: a serial port or a pyserial URL. It covers a UART or USB cable, a Bluetooth serial
  port and an ESP-NOW bridge plugged by USB: changing the radio is changing the config.
- none: nothing is sent (tests, dashboard).
Sending never blocks for long: UDP never waits, and a serial write waits at most
serialWriteTimeoutMs. If a message cannot go out, it is counted as failed and the next result
goes on: a late result is worse than a lost one.

The byte layout lives in messageFormat.py, which does not know the contract, so the robot
Raspberry can use it without numpy (visionTypes.py needs numpy).
"""

import logging
import math
import socket

import serial

from vision.common.visionConfig import OutputConfig, OutputTransport
from vision.common.visionTypes import StoneDetection, VisionResult
from vision.output.messageFormat import MessageFields, MessageStone, encodeMessage


# Owns the socket or the serial port. Created once at startup, by visionApp.
class ResultPublisher:

    # Keeps the config. Nothing is opened until open().
    def __init__(self, config: OutputConfig) -> None:
        # 1. Config, and the socket or the port (only one of them is used)
        self.config: OutputConfig = config
        self.udpSocket: socket.socket | None = None
        # Address of the robot, looked up once in open(): a name lookup on every send could block
        self.udpAddress: tuple[str, int] = ("", 0)
        self.serialPort: serial.Serial | None = None

        # 2. Counters, for the receiver and the summary in the log.
        #    Message number, +1 per send (the receiver sees a jump when messages are lost)
        self.counter: int = 0
        self.sentCount: int = 0
        self.failedCount: int = 0
        # Why the last open or send failed. Empty if nothing failed
        self.lastError: str = ""

    # Opens the socket or the port. False if it cannot (see lastError).
    def open(self) -> bool:
        # 1. The config must make sense
        self.lastError = ""
        isUdpPortValid: bool = 0 < self.config.udpPort < 65536
        if not isUdpPortValid or self.config.serialBaudRate <= 0:
            self.lastError = (f"wrong output config: udpPort {self.config.udpPort},"
                              f" baud {self.config.serialBaudRate}")
            logging.error(self.lastError)
            return False

        # 2. The socket (non-blocking) or the port (write timeout in seconds, as pyserial takes it).
        #    Recovery only: a missing port, an unknown host or a busy network is reported, not
        #    propagated
        try:
            if self.config.transport == OutputTransport.UDP:
                addresses: list = socket.getaddrinfo(self.config.udpHost,
                                                     self.config.udpPort,
                                                     socket.AF_INET,
                                                     socket.SOCK_DGRAM)
                # The first answer; its item 4 is the (ip, port) pair to send to
                self.udpAddress = addresses[0][4]
                self.udpSocket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.udpSocket.setblocking(False)
            elif self.config.transport == OutputTransport.SERIAL:
                writeTimeoutSeconds: float = self.config.serialWriteTimeoutMs / 1000
                self.serialPort = serial.serial_for_url(self.config.serialPort,
                                                        baudrate=self.config.serialBaudRate,
                                                        timeout=0,
                                                        write_timeout=writeTimeoutSeconds)
        except (OSError, serial.SerialException) as error:
            self.lastError = f"cannot open the {self.config.transport.value} output: {error}"
            logging.error(self.lastError)
            return False
        return True

    # Encodes and sends one result. ageMs: how old the image was when the result was ready.
    # False if it could not go out now.
    def send(self, result: VisionResult, ageMs: float) -> bool:
        # 1. Only the nearest maxStones stones, and none with a value that is not a number (NaN,
        #    infinite): it cannot be sent. The result keeps them nearest first. Each stone as
        #    whole numbers: mm, tenths of a degree (* 10) and percent (* 100). max(0, ...): a
        #    negative maxStones in the config would cut from the end of the list instead
        finiteStones: list[StoneDetection] = [
            stone for stone in result.stones
            if all(math.isfinite(value)
                   for value in (stone.xMm, stone.yMm, stone.yawDeg, stone.confidence))]
        stones: list[MessageStone] = [MessageStone(round(stone.xMm),
                                                   round(stone.yMm),
                                                   round(stone.yawDeg * 10),
                                                   round(stone.confidence * 100),
                                                   stone.source.value)
                                      for stone in finiteStones[: max(0, self.config.maxStones)]]

        # 2. The header: age in ms and processing time in tenths of a ms (* 10). A value that is
        #    not a number goes as 0: round() cannot turn it into a whole number
        safeAgeMs: float = ageMs if math.isfinite(ageMs) else 0.0
        safeProcessingMs: float = (result.processingTimeMs if math.isfinite(result.processingTimeMs)
                                   else 0.0)
        fields: MessageFields = MessageFields(result.status.value,
                                              self.counter,
                                              result.timestampMs,
                                              round(safeAgeMs),
                                              round(safeProcessingMs * 10),
                                              stones)
        message: bytes = encodeMessage(fields)
        # The counter is 16 bits in the message: it wraps 65535 -> 0
        self.counter = (self.counter + 1) & 0xFFFF

        # 3. Send the encoded message. Recovery only: a full buffer or a lost network drops this
        #    message, not the program
        try:
            if self.udpSocket is not None:
                self.udpSocket.sendto(message, self.udpAddress)
            elif self.serialPort is not None:
                self.serialPort.write(message)
        except (OSError, serial.SerialException) as error:
            self.failedCount += 1
            self.lastError = f"message {self.counter} not sent: {error}"
            return False
        self.sentCount += 1
        return True

    # Releases the socket or the port.
    def close(self) -> None:
        if self.udpSocket is not None:
            self.udpSocket.close()
            self.udpSocket = None
        if self.serialPort is not None:
            self.serialPort.close()
            self.serialPort = None
