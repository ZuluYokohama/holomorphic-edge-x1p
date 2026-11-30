# Canonical frequency-planning request frame

The frame carries exactly five application fields. Station identifiers are dense zero-based positions implied by the station count. Domains, prior channels, and forbidden tuple rows retain their input order. A prior can fall outside its station’s current domain. Reversed or repeated forbidden tuples, self-tuples, and tuples containing unavailable channels retain their original values. An empty domain represents an infeasible input. Source identities, reference allocations, objective receipts and transport deadlines belong outside this frame.

## Wire format, version 1

All multibyte integers use little-endian byte order. The 32-byte header has the Python struct format `<4sHHIIIIq`.

| Offset in bytes | Type | Meaning |
| ---: | --- | --- |
| 0 | 4 literal bytes | `FSPB` |
| 4 | uint16 | Version 1 |
| 6 | uint16 | Reserved, zero |
| 8 | uint32 | Exact body length excluding the header |
| 12 | uint32 | Number of stations, N |
| 16 | uint32 | Total domain labels, D |
| 20 | uint32 | Forbidden tuple count, M |
| 24 | int64 | Inclusive retune cap |

The body contains N+1 uint32 cumulative domain offsets, D int32 channel labels, and N int32 prior channels, in order. From there zero-fill to a 16-byte boundary measured from the frame start. Append M records in `<IiIi` format, each a uint32 station, int32 channel, uint32 station, and int32 channel. Bodies always end exactly after the last record. The reserved bits and alignment bytes must all be zero.

A station domain contains at most 64 distinct signed 32-bit labels. Station endpoints must lie in `0..N-1`. The entire frame including header and padding must fit in 67,108,864 bytes. Representable signed-64-bit caps round-trip exactly. For a Python integer outside that range the encoder maps negative values to −1 and positive values to N. This preserves every assignment's threshold decision because the retune count lies between 0 and N. The ordinary FCC case caps need no conversion.

## Caller and worker integration

- The caller invokes `codec.encode(case, deadline_ns)`. This validates types, ranges, labels and tuple endpoints and allocates a single writable frame. Integer fields reject booleans. Include encoding, hashing these exact bytes and transfer in the request clock.
- The worker reads the outer length and deadline separately from the payload. Check the transport length before allocating a `bytearray(length)`, then receive into that allocation. `codec.decode(payload, deadline_ns)` validates the complete body, offsets, domain widths, channel uniqueness, tuple endpoints and padding. It returns a view holding the original buffer and a memoryview pin so its address stays stable. A payload made by dropping a prefix can have an unaligned address; the decoder checks actual 16-byte base alignment before making a view.
- On a compatible little-endian host, the worker can read the existing buffer using `view.offsets_at`, `labels_at`, `prior_at` and `forbidden_at` without copying the arrays. `view.n`, `count`, `m` and `cap` give their validated geometry. Check the native ABI's endianness, field sizes and offsets before using native casts. Keep exclusive worker ownership through the return from C. The pin prevents resizing; it does not stop another Python alias from modifying bytes. Only the receiver’s own validated view may enter native code.
- Python controls use `view.to_case(deadline_ns)` on the paid request clock. It returns the same five fields with list-valued arrays. Its Python objects are separate control storage. The native memory bound must count the received `len(view.buffer)`, retained native structures, output and C arena once each. Temporary codec validation uses a domain set of at most 64 labels; no full native input section is copied during decode.
- An expired deadline raises `TimeoutError`, invalid inputs raise `ValueError`, and a valid request beyond a version-1 frame or domain capacity raises `codec.ResourceError`, a subclass of `MemoryError`. Caller and worker checks use the common absolute monotonic deadline. The outer service must also enforce its end-to-end deadline.

The source-independent tests include a hand-written binary fixture, random round-trips, full-width and extreme signed fields, immutable geometry, misaligned storage, malformed lengths and offsets, resource bounds, and expired operations.

```sh
python3 -B -m unittest experiments.frequency_sparse_frame.test_codec
```
