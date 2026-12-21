"""Minimal read-only async UDP client for Ruida laser controllers (RDC644x).

Ported from the AndroidRuidaTV app (RuidaClient.kt).

- Controller listens on UDP 50200 and replies to source port 40200.
- Every byte is "swizzled" with a model magic (0x88 on the RDC6442S).
- Packet = 2-byte big-endian checksum of the swizzled payload + swizzled payload.
- Read memory: DA 00 <hi> <lo>  ->  ACK (0xCC), then  DA 01 <hi> <lo> <int35> [<int35>]
"""

from __future__ import annotations

import asyncio
import socket

DEV_PORT = 50200
SRC_PORT = 40200

# A memory read reply is DA 01 <hi> <lo> plus one or two int35 values (9 or 14 bytes).
# Anything much larger is not a reply we asked for; drop it before decoding.
MAX_REPLY_LEN = 64
# Replies are flushed before each request, so only a few can be pending.
MAX_QUEUED_REPLIES = 16

# Memory addresses (hi, lo)
STATUS = (0x04, 0x00)            # status bits
TOTAL_WORK_COUNT = (0x04, 0x03)  # +1 when a job finishes normally
PREV_JOB_MS = (0x04, 0x08)       # last job's run time, ms (0 while running)
LASER_ON_S = (0x04, 0x11)        # lifetime laser-on seconds
POS_X = (0x04, 0x21)             # micrometres
POS_Y = (0x04, 0x31)
JOB_LENGTH = (0x06, 0x20)        # differs per loaded file -> job fingerprint
JOB_ELAPSED_MS = (0x06, 0x17)    # live run time of the current job, ms
FILE_DONE = (0x06, 0x21)         # "file progress" on some controllers

BIT_RUNNING = 1 << 0
BIT_PAUSED = 1 << 1
BIT_RETURNING = 1 << 2
BIT_STOPPING = 1 << 17


def swizzle(v: int, magic: int) -> int:
    b = v
    b ^= (b >> 7) & 0xFF
    b ^= (b << 7) & 0xFF
    b ^= (b >> 7) & 0xFF
    b ^= magic
    return (b + 1) & 0xFF


def unswizzle(v: int, magic: int) -> int:
    b = (v - 1) & 0xFF
    b ^= magic
    b ^= (b >> 7) & 0xFF
    b ^= (b << 7) & 0xFF
    b ^= (b >> 7) & 0xFF
    return b


def build_packet(payload: bytes, magic: int) -> bytes:
    sw = bytes(swizzle(b, magic) for b in payload)
    ck = sum(sw) & 0xFFFF
    return bytes([(ck >> 8) & 0xFF, ck & 0xFF]) + sw


def decode_int35(d: bytes | list[int], off: int) -> int:
    v = 0
    for k in range(5):
        v = (v << 7) | (d[off + k] & 0x7F)
    if v & (1 << 34):
        v -= 1 << 35
    return v


def encode_int35(v: int) -> bytes:
    """Used by tests / the mock controller."""
    v &= (1 << 35) - 1
    return bytes((v >> (7 * (4 - k))) & 0x7F for k in range(5))


def parse_reply(data: bytes, hi: int, lo: int, magic: int) -> list[int] | None:
    """Return the int35 values in a DA 01 reply for (hi, lo), or None if not ours."""
    if len(data) <= 1:
        return None  # 0xCC ack / 0xCF checksum failure
    d = bytes(unswizzle(b, magic) for b in data)
    pat = bytes([0xDA, 0x01, hi, lo])
    i = d.find(pat)
    if i < 0:
        return None
    body = d[i + 4:]
    n = len(body) // 5
    if n == 0:
        return None
    return [decode_int35(body, k * 5) for k in range(n)]


async def resolve(host: str) -> str:
    """Resolve a host name or IP to an IPv4 address without blocking the loop."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM)
    if not infos:
        raise OSError(f"cannot resolve {host}")
    return infos[0][4][0]


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, peer: tuple[str, int]) -> None:
        self.peer = peer
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=MAX_QUEUED_REPLIES)

    def datagram_received(self, data: bytes, addr) -> None:  # noqa: ANN001
        # The socket is connected to the controller, so the kernel already drops
        # datagrams from other sources. Check again in case the platform does not.
        if tuple(addr[:2]) != self.peer:
            return
        if len(data) > MAX_REPLY_LEN:
            return
        try:
            self.queue.put_nowait(data)
        except asyncio.QueueFull:
            pass  # flooded: drop instead of buffering without limit

    def error_received(self, exc: Exception) -> None:
        pass


class RuidaClient:
    """Async UDP client. One request in flight at a time."""

    def __init__(
        self,
        host: str,
        magic: int = 0x88,
        timeout: float = 0.4,
        dev_port: int = DEV_PORT,
        src_port: int = SRC_PORT,
    ) -> None:
        self.host = host
        self.magic = magic
        self.timeout = timeout
        self.dev_port = dev_port
        self.src_port = src_port
        self._transport: asyncio.DatagramTransport | None = None
        self._proto: _Proto | None = None
        self._peer: tuple[str, int] | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        if self._transport is not None:
            return
        loop = asyncio.get_running_loop()
        peer = (await resolve(self.host), self.dev_port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", self.src_port))
            # Only accept datagrams from the controller's address and port.
            sock.connect(peer)
            sock.setblocking(False)
        except OSError:
            sock.close()
            raise
        transport, proto = await loop.create_datagram_endpoint(
            lambda: _Proto(peer), sock=sock
        )
        self._transport = transport  # type: ignore[assignment]
        self._proto = proto
        self._peer = peer

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
        self._transport = None
        self._proto = None
        self._peer = None

    async def read(self, addr: tuple[int, int]) -> list[int] | None:
        """Read one memory address; returns its int35 values, or None."""
        await self.connect()
        assert self._transport is not None and self._proto is not None
        assert self._peer is not None
        hi, lo = addr
        async with self._lock:
            q = self._proto.queue
            while not q.empty():  # drop stale replies
                q.get_nowait()
            pkt = build_packet(bytes([0xDA, 0x00, hi, lo]), self.magic)
            self._transport.sendto(pkt, self._peer)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self.timeout
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return None
                try:
                    data = await asyncio.wait_for(q.get(), remaining)
                except asyncio.TimeoutError:
                    return None
                vals = parse_reply(data, hi, lo, self.magic)
                if vals is not None:
                    return vals

    async def read_one(self, addr: tuple[int, int]) -> int | None:
        vals = await self.read(addr)
        return vals[0] if vals else None
