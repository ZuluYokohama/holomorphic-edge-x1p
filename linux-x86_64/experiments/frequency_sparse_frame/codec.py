"""Canonical little-endian wire format for dense stations, sparse forbidden tuples and retunes."""
import ctypes
from dataclasses import dataclass, field
import struct
from time import monotonic_ns

MAX_FRAME_BYTES = 64 * 1024 * 1024
MAX_DOMAIN = 64
MAGIC = b"FSPB"
VERSION = 1
HEADER = struct.Struct("<4sHHIIIIq")
U32 = struct.Struct("<I")
I32 = struct.Struct("<i")
PAIR = struct.Struct("<IiIi")
FIELDS = frozenset(("stations", "domains", "prior", "forbidden", "max_retunes"))
MIN_I32, MAX_I32 = -(1 << 31), (1 << 31) - 1
MIN_I64, MAX_I64 = -(1 << 63), (1 << 63) - 1


class ResourceError(MemoryError):
    """Request needs a wider domain or a larger frame than this version permits."""


def _check_time(end):
    if monotonic_ns() >= end:
        raise TimeoutError("Frequency request deadline expired")


def _deadline(end):
    if type(end) is not int or not 0 <= end < 1 << 64:
        raise ValueError("Invalid unsigned monotonic deadline")
    _check_time(end)


def _word(x):
    return type(x) is int and MIN_I32 <= x <= MAX_I32


def _layout(n, count, m, *, validate_size=True):
    offsets_at = HEADER.size
    labels_at = offsets_at + U32.size * (n + 1)
    prior_at = labels_at + I32.size * count
    forbidden_at = (prior_at + I32.size * n + 15) & ~15
    total = forbidden_at + PAIR.size * m
    if validate_size and total > MAX_FRAME_BYTES:
        raise ResourceError("Request exceeds the 64 MiB wire limit")
    return offsets_at, labels_at, prior_at, forbidden_at, total


def encode(case, deadline_ns):
    """Validate and pack into one writable buffer, preserving row and domain order."""
    _deadline(deadline_ns)
    if not isinstance(case, dict) or case.keys() != FIELDS:
        raise ValueError("Expected exactly the five planning fields")
    stations, domains, prior, rows = (case[k] for k in ("stations", "domains", "prior", "forbidden"))
    cap = case["max_retunes"]
    if any(not isinstance(values, (list, tuple)) for values in (stations, domains, prior, rows)):
        raise ValueError("Expected station, domain, prior and tuple sequences")
    n, m = len(domains), len(rows)
    if n != len(stations) or n != len(prior) or type(cap) is not int:
        raise ValueError("Inconsistent station count or invalid retune cap")
    if not MIN_I64 <= cap <= MAX_I64:
        cap = -1 if cap < 0 else n
    _layout(n, 0, m)
    count = 0
    for i, domain in enumerate(domains):
        if i % 256 == 0:
            _check_time(deadline_ns)
        if (type(stations[i]) is not int or stations[i] != i or not _word(prior[i])
                or not isinstance(domain, (list, tuple))):
            raise ValueError("Invalid station, prior or domain")
        if len(domain) > MAX_DOMAIN:
            raise ResourceError("Station domain exceeds 64 channels")
        count += len(domain)
    offsets_at, labels_at, prior_at, forbidden_at, total = _layout(n, count, m)
    buffer = bytearray(total)
    HEADER.pack_into(buffer, 0, MAGIC, VERSION, 0, total - HEADER.size, n, count, m, cap)
    cursor = 0
    for i, domain in enumerate(domains):
        if i % 64 == 0:
            _check_time(deadline_ns)
        U32.pack_into(buffer, offsets_at + 4*i, cursor)
        I32.pack_into(buffer, prior_at + 4*i, prior[i])
        seen = set()
        for value in domain:
            if not _word(value) or value in seen:
                raise ValueError("Invalid or duplicate domain channel")
            seen.add(value)
            I32.pack_into(buffer, labels_at + 4*cursor, value)
            cursor += 1
    U32.pack_into(buffer, offsets_at + 4*n, cursor)
    for i, row in enumerate(rows):
        if i % 128 == 0:
            _check_time(deadline_ns)
        if not isinstance(row, (list, tuple)) or len(row) != 4:
            raise ValueError("Expected four integers per forbidden tuple")
        u, x, v, y = row
        if (type(u) is not int or type(v) is not int or not 0 <= u < n or not 0 <= v < n
                or not _word(x) or not _word(y)):
            raise ValueError("Forbidden tuple endpoint or channel out of range")
        PAIR.pack_into(buffer, forbidden_at + PAIR.size*i, u, x, v, y)
    _check_time(deadline_ns)
    return buffer


@dataclass(frozen=True, slots=True, eq=False)
class View:
    """Positions refer directly to an exclusively owned, validated bytearray."""
    buffer: bytearray = field(repr=False, compare=False)
    _pin: memoryview = field(repr=False, compare=False)
    n: int
    count: int
    m: int
    cap: int
    offsets_at: int
    labels_at: int
    prior_at: int
    forbidden_at: int

    def to_case(self, deadline_ns):
        """Materialize the identical five fields for Python solvers on their request clock."""
        _deadline(deadline_ns)
        domains, priors, rows = [], [], []
        start = 0
        for i in range(self.n):
            if i % 64 == 0:
                _check_time(deadline_ns)
            end = U32.unpack_from(self.buffer, self.offsets_at + 4*(i+1))[0]
            domains.append([I32.unpack_from(self.buffer, self.labels_at + 4*j)[0] for j in range(start, end)])
            priors.append(I32.unpack_from(self.buffer, self.prior_at + 4*i)[0])
            start = end
        for i, row in enumerate(PAIR.iter_unpack(self._pin[self.forbidden_at:])):
            if i % 128 == 0:
                _check_time(deadline_ns)
            rows.append(list(row))
        case = dict(stations=list(range(self.n)), domains=domains, prior=priors,
                    forbidden=rows, max_retunes=self.cap)
        _check_time(deadline_ns)
        return case


def decode(payload, deadline_ns):
    """Validate before exposing offsets to native code. No full-frame or section copy is made."""
    _deadline(deadline_ns)
    if type(payload) is not bytearray:
        raise ValueError("Receiver must own a writable bytearray")
    if len(payload) > MAX_FRAME_BYTES:
        raise ResourceError("Request exceeds the 64 MiB wire limit")
    if len(payload) < HEADER.size:
        raise ValueError("Truncated frame header")
    pin = memoryview(payload)
    # A prefix-deleted bytearray can have an unaligned address despite its type.
    # Reject it before any backend can cast sections to native integer pointers.
    if ctypes.addressof(ctypes.c_char.from_buffer(pin)) % 16:
        raise ValueError("Frame storage must be 16-byte aligned")
    magic, version, reserved, body, n, count, m, cap = HEADER.unpack_from(pin, 0)
    if magic != MAGIC or version != VERSION or reserved or body != len(pin) - HEADER.size:
        raise ValueError("Unknown or inconsistent frame header")
    offsets_at, labels_at, prior_at, forbidden_at, total = _layout(n, count, m, validate_size=False)
    if total != len(pin):
        raise ValueError("Frame counts do not match body length")
    if count > MAX_DOMAIN*n:
        raise ResourceError("Channel count exceeds 64 per station")
    if U32.unpack_from(pin, offsets_at)[0] != 0:
        raise ValueError("First domain offset must be zero")
    start = 0
    for i in range(n):
        if i % 64 == 0:
            _check_time(deadline_ns)
        end = U32.unpack_from(pin, offsets_at + 4*(i+1))[0]
        if not start <= end <= count:
            raise ValueError("Nonmonotone or overflowing domain bounds")
        if end-start > MAX_DOMAIN:
            raise ResourceError("Station domain exceeds 64 channels")
        seen = set()
        for j in range(start, end):
            value = I32.unpack_from(pin, labels_at + 4*j)[0]
            if value in seen:
                raise ValueError("Duplicate domain channel")
            seen.add(value)
        start = end
    if start != count:
        raise ValueError("Last offset does not match channel count")
    if any(pin[prior_at + 4*n:forbidden_at]):
        raise ValueError("Nonzero alignment bytes")
    for i, (u, _, v, _) in enumerate(PAIR.iter_unpack(pin[forbidden_at:])):
        if i % 128 == 0:
            _check_time(deadline_ns)
        if u >= n or v >= n:
            raise ValueError("Forbidden tuple station outside frame")
    _check_time(deadline_ns)
    return View(payload, pin, n, count, m, cap, offsets_at, labels_at, prior_at, forbidden_at)
