"""Binary message with the stones, from the vision computer to the robot. Version 1.

Only the Python standard library: the robot Raspberry runs this file (to check and forward the
messages) without numpy or OpenCV. The byte table, for whoever writes the ESP32 side, is in
docs/vision/visionMessage.md. All numbers are little-endian (the ESP32 and the PCs are too).

    offset  size  field
    0       2     magic: the letters 'V' 'S' (0x56 0x53), to find the start of a message
    2       1     version: 1
    3       1     status: VisionStatus code (0 OK, 1 NO_FRAME, 2 NOT_CALIBRATED, 3 CONFIG_ERROR)
    4       2     counter: +1 per message, wraps 65535 -> 0 (a jump means lost messages)
    6       4     timestampMs: capture time, wraps after 49.7 days
    10      2     ageMs: from the frame reaching the vision program to the send (clocks differ!)
    12      2     processing time in tenths of ms
    14      1     stone count N (at most 255)
    15      8*N   per stone: x mm (int16), y mm (int16), yaw in tenths of degree (int16),
                  confidence in % (uint8), source code (uint8: 0 ARUCO, 1 COLOR, 2 BOTH)
    15+8N   2     CRC-16/CCITT-FALSE of every byte before it

The bytes are frozen by a test: change the version, never the bytes.
"""

import binascii
import struct
from dataclasses import dataclass, field


# One stone as it travels: whole numbers only.
# Made by ResultPublisher.send and decodeMessage, one per stone of a message.
@dataclass
class MessageStone:
    xMm: int
    yMm: int
    yawDeciDeg: int
    confidencePercent: int
    sourceCode: int


# Everything in one message, as whole numbers ready to pack.
# Made by ResultPublisher.send and decodeMessage, one per message.
@dataclass
class MessageFields:
    statusCode: int
    counter: int
    timestampMs: int
    ageMs: int
    processingDeciMs: int
    stones: list[MessageStone] = field(default_factory=list)


# Byte layout of version 1. Class attributes, not global variables (team rule): it is never
# instantiated.
class MessageLayout:
    magic: bytes = b"VS"
    version: int = 1
    # magic, version, status, counter, timestamp, age, processing time, stone count
    headerFormat: str = "<2sBBHIHHB"
    # x, y, yaw, confidence, source
    stoneFormat: str = "<hhhBB"
    crcFormat: str = "<H"
    headerSize: int = struct.calcsize(headerFormat)
    stoneSize: int = struct.calcsize(stoneFormat)
    crcSize: int = struct.calcsize(crcFormat)
    maxStones: int = 255


# CRC-16/CCITT-FALSE (polynomial 0x1021, start 0xFFFF): b'123456789' gives 0x29B1.
def computeCrc(data: bytes) -> int:
    return binascii.crc_hqx(data, 0xFFFF)


# Rounds and keeps a number inside what its field can hold, instead of failing to pack it.
def clampToRange(value: float, lowest: int, highest: int) -> int:
    return int(min(max(round(value), lowest), highest))


# Packs the fields into the bytes of one message (stones beyond 255 are cut).
def encodeMessage(fields: MessageFields) -> bytes:
    # 1. Header. Counter and timestamp wrap; the other numbers are held at the edge of their
    #    field
    stones: list[MessageStone] = fields.stones[: MessageLayout.maxStones]
    header: bytes = struct.pack(MessageLayout.headerFormat,
                                MessageLayout.magic,
                                MessageLayout.version,
                                clampToRange(fields.statusCode, 0, 255),
                                fields.counter & 0xFFFF,
                                fields.timestampMs & 0xFFFFFFFF,
                                clampToRange(fields.ageMs, 0, 0xFFFF),
                                clampToRange(fields.processingDeciMs, 0, 0xFFFF),
                                len(stones))

    # 2. One block of 8 bytes per stone, then the CRC of everything before it
    body: bytes = b"".join(struct.pack(MessageLayout.stoneFormat,
                                       clampToRange(stone.xMm, -32768, 32767),
                                       clampToRange(stone.yMm, -32768, 32767),
                                       clampToRange(stone.yawDeciDeg, -32768, 32767),
                                       clampToRange(stone.confidencePercent, 0, 100),
                                       clampToRange(stone.sourceCode, 0, 255))
                           for stone in stones)
    return header + body + struct.pack(MessageLayout.crcFormat, computeCrc(header + body))


# Bytes of a whole message with that many stones.
def expectedLength(stoneCount: int) -> int:
    return MessageLayout.headerSize + MessageLayout.stoneSize * stoneCount + MessageLayout.crcSize


# Unpacks one whole message. Returns (isValid, fields, reason it is not valid).
def decodeMessage(data: bytes) -> tuple[bool, MessageFields, str]:
    # 1. Start, version and length (the stone count is the last byte of the header)
    emptyFields: MessageFields = MessageFields(0, 0, 0, 0, 0)
    if len(data) < expectedLength(0) or data[:2] != MessageLayout.magic:
        return False, emptyFields, "too short or no 'VS' at the start"
    if data[2] != MessageLayout.version:
        return False, emptyFields, f"version {data[2]} is not {MessageLayout.version}"
    stoneCount: int = data[MessageLayout.headerSize - 1]
    if len(data) != expectedLength(stoneCount):
        return False, emptyFields, f"{len(data)} bytes, {expectedLength(stoneCount)} expected"

    # 2. The CRC of the last 2 bytes must match the rest
    crcStart: int = len(data) - MessageLayout.crcSize
    (receivedCrc,) = struct.unpack(MessageLayout.crcFormat, data[crcStart:])
    if receivedCrc != computeCrc(data[:crcStart]):
        return False, emptyFields, "wrong CRC: the message was damaged on the way"

    # 3. The fields: header, then one block per stone
    _, _, statusCode, counter, timestampMs, ageMs, processingDeciMs, _ = struct.unpack(
        MessageLayout.headerFormat,
        data[: MessageLayout.headerSize])
    stones: list[MessageStone] = [
        MessageStone(*struct.unpack_from(
            MessageLayout.stoneFormat,
            data,
            MessageLayout.headerSize + index * MessageLayout.stoneSize))
        for index in range(stoneCount)]
    fields: MessageFields = MessageFields(statusCode,
                                          counter,
                                          timestampMs,
                                          ageMs,
                                          processingDeciMs,
                                          stones)
    return True, fields, ""


# Index (after 0) where a whole valid message starts, or -1 if there is none yet. Called when
# the 'VS' at index 0 waits for more bytes, to know whether that start was false.
def findNextValidStart(buffer: bytearray) -> int:
    start: int = buffer.find(MessageLayout.magic, 1)
    while start > 0:
        if len(buffer) - start >= MessageLayout.headerSize:
            length: int = expectedLength(buffer[start + MessageLayout.headerSize - 1])
            if (len(buffer) - start >= length
                    and decodeMessage(bytes(buffer[start : start + length]))[0]):
                return start
        start = buffer.find(MessageLayout.magic, start + 1)
    return -1


# Takes every whole valid message out of a byte stream (a serial port).
# Returns (messages, bytes dropped). Bytes are removed from the buffer as they are used; an
# incomplete message stays for the next call. After garbage or a damaged message it searches
# the next 'VS', so one bad byte loses one message.
def extractMessages(buffer: bytearray) -> tuple[list[bytes], int]:
    messages: list[bytes] = []
    droppedBytes: int = 0
    while True:
        # 1. Drop everything before the next 'VS'. Without one, keep a last 'V': it may be the
        #    first half of the next magic
        start: int = buffer.find(MessageLayout.magic)
        if start < 0:
            keptBytes: int = 1 if buffer[-1:] == MessageLayout.magic[:1] else 0
            droppedBytes += len(buffer) - keptBytes
            del buffer[: len(buffer) - keptBytes]
            return messages, droppedBytes
        droppedBytes += start
        del buffer[:start]
        if len(buffer) < MessageLayout.headerSize:
            return messages, droppedBytes

        # 2. Not whole yet. A false 'VS' can announce many stones and make us wait for bytes
        #    that never form a message: if a whole valid message already starts later, this
        #    start was false
        length: int = expectedLength(buffer[MessageLayout.headerSize - 1])
        if len(buffer) < length:
            laterStart: int = findNextValidStart(buffer)
            if laterStart < 0:
                return messages, droppedBytes
            droppedBytes += laterStart
            del buffer[:laterStart]
            continue

        # 3. Whole: kept if valid. If not a real start (or damaged), skip this 'V' and look again
        isValid, _, _ = decodeMessage(bytes(buffer[:length]))
        if isValid:
            messages.append(bytes(buffer[:length]))
            del buffer[:length]
        else:
            droppedBytes += 1
            del buffer[:1]
