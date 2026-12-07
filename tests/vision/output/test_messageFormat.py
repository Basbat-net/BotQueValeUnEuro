"""Tests of the message to the robot. The reference bytes freeze version 1: if a test here fails,
the ESP32 side would read the messages wrong, so change the version instead of the bytes.
"""

from vision.common.visionConfig import OutputConfig, OutputTransport
from vision.common.visionTypes import DetectionSource, StoneDetection, VisionResult, VisionStatus
from vision.output.messageFormat import (
    MessageFields,
    MessageStone,
    decodeMessage,
    encodeMessage,
    extractMessages,
)
from vision.output.resultPublisher import ResultPublisher

# Checked by hand against the table in messageFormat.py (little-endian):
# 5653 'VS' | 01 version | 00 status OK | 0201 counter 258 | 04030201 timestamp | 0c00 age 12 | 5500 85 tenths
# | 02 stones | c201 x 450 | 88ff y -120 | 2c01 yaw 300 | 5f 95% | 02 BOTH | fbff -5 | e803 1000 | 7dfc -899
# | 28 40% | 01 COLOR | db95 CRC
REFERENCE_HEX: str = "565301000201040302010c00550002c20188ff2c015f02fbffe8037dfc2801db95"


def buildReferenceFields() -> MessageFields:
    return MessageFields(0, 258, 0x01020304, 12, 85,
                         [MessageStone(450, -120, 300, 95, 2), MessageStone(-5, 1000, -899, 40, 1)])


def testReferenceBytesDoNotChange() -> None:
    assert encodeMessage(buildReferenceFields()).hex() == REFERENCE_HEX


def testOneChangedByteIsDetected() -> None:
    damaged: bytearray = bytearray.fromhex(REFERENCE_HEX)
    damaged[17] ^= 0x01
    isValid, _, reason = decodeMessage(bytes(damaged))
    assert not isValid and "CRC" in reason


def testValuesOutOfRangeAreClampedNotFailed() -> None:
    fields: MessageFields = MessageFields(1, 70000, 1_763_000_000_000, 99999, -3,
                                          [MessageStone(50000, -50000, 0, 150, 0)])
    isValid, decoded, _ = decodeMessage(encodeMessage(fields))
    assert isValid
    # Counter and timestamp wrap; the rest is held at the edge of what the field can hold
    assert decoded.counter == 70000 & 0xFFFF and decoded.timestampMs == 1_763_000_000_000 & 0xFFFFFFFF
    assert decoded.ageMs == 0xFFFF and decoded.processingDeciMs == 0
    assert (decoded.stones[0].xMm, decoded.stones[0].yMm, decoded.stones[0].confidencePercent) == (32767, -32768, 100)


def testStreamResynchronisesAfterGarbageAndASplitMessage() -> None:
    message: bytes = bytes.fromhex(REFERENCE_HEX)
    damaged: bytearray = bytearray(message)
    damaged[20] ^= 0xFF
    buffer: bytearray = bytearray(b"\x00VSxx" + bytes(damaged) + message + message[:10])
    messages, droppedBytes = extractMessages(buffer)
    assert messages == [message]
    assert droppedBytes > 0
    # The first 10 bytes of the next message wait in the buffer for the rest
    assert bytes(buffer) == message[:10]
    buffer.extend(message[10:])
    messages, _ = extractMessages(buffer)
    assert messages == [message] and len(buffer) == 0


# Sends one result through a publisher on pyserial's loop:// (what is written comes back) and
# reads the fields of its message.
def sendThroughLoop(result: VisionResult, ageMs: float, maxStones: int) -> MessageFields:
    publisher: ResultPublisher = ResultPublisher(OutputConfig(OutputTransport.SERIAL,
                                                              serialPort="loop://",
                                                              maxStones=maxStones))
    assert publisher.open() and publisher.serialPort is not None
    assert publisher.send(result, ageMs)
    isValid, fields, _ = decodeMessage(publisher.serialPort.read(1000))
    publisher.close()
    assert isValid
    return fields


def testResultGoesOutWithThePrecisionOfTheMessage() -> None:
    result: VisionResult = VisionResult(123456, 8.37, VisionStatus.OK,
                                        [StoneDetection(512.4, -87.6, -45.27, 0.95, DetectionSource.BOTH)])
    fields: MessageFields = sendThroughLoop(result, 3.2, 32)
    assert fields.counter == 0 and fields.ageMs == 3 and fields.processingDeciMs == 84
    assert fields.statusCode == VisionStatus.OK.value and fields.timestampMs == 123456
    stone: MessageStone = fields.stones[0]
    # Whole mm, tenths of a degree and whole percent: the precision the message keeps
    assert (stone.xMm, stone.yMm, stone.yawDeciDeg, stone.confidencePercent) == (512, -88, -453, 95)
    assert stone.sourceCode == DetectionSource.BOTH.value


def testStonesThatAreNotNumbersAreLeftOut() -> None:
    stones: list[StoneDetection] = [StoneDetection(float("nan"), 0.0, 0.0, 0.9, DetectionSource.ARUCO),
                                    StoneDetection(500.0, 0.0, float("inf"), 0.9, DetectionSource.ARUCO),
                                    StoneDetection(600.0, 10.0, 5.0, 0.9, DetectionSource.ARUCO)]
    fields: MessageFields = sendThroughLoop(VisionResult(0, float("nan"), VisionStatus.OK, stones),
                                            float("nan"), 32)
    assert [stone.xMm for stone in fields.stones] == [600] and fields.ageMs == 0
    noStones: MessageFields = sendThroughLoop(VisionResult(0, 1.0, VisionStatus.OK, stones), 0.0, -1)
    assert noStones.stones == []


def testOnlyTheNearestStonesAreSent() -> None:
    stones: list[StoneDetection] = [StoneDetection(100.0 * index, 0.0, 0.0, 0.9, DetectionSource.ARUCO)
                                    for index in range(1, 6)]
    fields: MessageFields = sendThroughLoop(VisionResult(0, 1.0, VisionStatus.OK, stones), 0.0, 3)
    assert [stone.xMm for stone in fields.stones] == [100, 200, 300]
