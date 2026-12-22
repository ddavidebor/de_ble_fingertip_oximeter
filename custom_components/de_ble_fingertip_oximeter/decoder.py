"""Frame decoder for PC-60FW / OxySmart clips.

Frame: AA 55 | type | len | payload (len-1 bytes) | CRC-8/MAXIM.
Notifications may hold several frames or part of one, so bytes are buffered.
"""


def crc8(data) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


def command(func: int, value: int) -> bytes:
    body = bytes([0xAA, 0x55, 0x0F, 0x03, func, value])
    return body + bytes([crc8(body)])


class Decoder:
    def __init__(self) -> None:
        self.buf = bytearray()
        self.frames = 0

    def feed(self, data) -> list:
        self.buf += data
        out = []
        while True:
            start = self.buf.find(b"\xaa\x55")
            if start < 0:
                del self.buf[: max(0, len(self.buf) - 1)]
                return out
            del self.buf[:start]
            if len(self.buf) < 4:
                return out
            size = self.buf[3]
            if not 2 <= size <= 64:
                del self.buf[:2]
                continue
            if len(self.buf) < 4 + size:
                return out
            frame = bytes(self.buf[: 4 + size])
            if crc8(frame[:-1]) != frame[-1]:
                del self.buf[:2]
                continue
            del self.buf[: 4 + size]
            self.frames += 1
            kind, body = frame[2], frame[4:-1]
            if kind == 0x0F and body[0] == 0x01 and len(body) >= 5:
                # Zero means "still settling", not a real reading.
                if body[1]:
                    out.append(("spo2", body[1]))
                if body[2]:
                    out.append(("pulse", body[2]))
                if body[4]:
                    out.append(("perf_index", body[4] / 10))
            elif kind == 0xF0 and body[0] == 0x03 and len(body) >= 2:
                out.append(("battery", round(min(body[1], 3) / 3 * 100)))
