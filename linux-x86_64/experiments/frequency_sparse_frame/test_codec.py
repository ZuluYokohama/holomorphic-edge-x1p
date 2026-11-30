import ctypes
from itertools import product
import random
import struct
import sys
from unittest import TestCase, main, mock

from . import codec

END = (1 << 64) - 1
LOW, HIGH = -(1 << 31), (1 << 31) - 1


def example():
    return dict(stations=[0, 1], domains=[[LOW, 0], [HIGH]], prior=[123, -1],
                forbidden=[[0, LOW, 1, HIGH], [1, HIGH, 1, HIGH]], max_retunes=-3)


def mutated(frame, fmt, offset, value):
    alias = bytearray(frame)
    struct.pack_into(fmt, alias, offset, value)
    return alias


class CodecTests(TestCase):
    def test_frozen_little_endian_byte_fixture_and_native_aliases(self):
        expected = bytes.fromhex(
            '46535042 0100 0000 40000000 02000000 03000000 02000000 fdffffffffffffff '
            '00000000 02000000 03000000 00000080 00000000 ffffff7f 7b000000 ffffffff '
            '00000000 00000080 01000000 ffffff7f 01000000 ffffff7f 01000000 ffffff7f')
        q = example()
        frame = codec.encode(q, END)
        self.assertEqual(frame, expected)
        view = codec.decode(frame, END)
        self.assertIs(view.buffer, frame)
        self.assertEqual((view.n, view.count, view.m, view.cap), (2, 3, 2, -3))
        self.assertEqual((view.offsets_at, view.labels_at, view.prior_at, view.forbidden_at), (32, 44, 56, 64))
        self.assertEqual(view.to_case(END), q)
        with self.assertRaises(BufferError):
            frame.append(0)
        if sys.byteorder == 'little':
            self.assertEqual(list((ctypes.c_int32*3).from_buffer(frame, view.labels_at)), [LOW, 0, HIGH])
        # The same geometry on different requests doesn't imply identical content.
        self.assertNotEqual(view, codec.decode(bytearray(frame), END))

    def test_front_trimmed_buffer_cannot_reach_an_unaligned_native_pointer(self):
        shifted=bytearray(b'x')+codec.encode(example(),END)
        del shifted[0]
        self.assertEqual(shifted,codec.encode(example(),END))
        if ctypes.addressof(ctypes.c_char.from_buffer(shifted)) % 16:
            with self.assertRaisesRegex(ValueError,'aligned'):
                codec.decode(shifted,END)
        else:
            self.assertEqual(codec.decode(shifted,END).to_case(END),example())

    def test_source_independent_random_roundtrips_and_retune_decisions(self):
        rng = random.Random(904218)
        for _ in range(320):
            n = rng.randrange(0, 6)
            labels = [LOW, -71, -1, 0, 3, HIGH]
            ds = [rng.sample(labels, rng.randrange(0, 5)) for i in range(n)]
            q = dict(stations=list(range(n)), domains=ds, prior=[rng.randrange(-3, 4) for i in ds],
                     forbidden=[[rng.randrange(n), rng.choice(labels), rng.randrange(n), rng.choice(labels)]
                                for _ in range(rng.randrange(9) if n else 0)], max_retunes=rng.randrange(-2, n+3))
            if q['forbidden']:
                q['forbidden'].append(q['forbidden'][0])
            encoded = codec.encode(q, END)
            view = codec.decode(encoded, END)
            out = view.to_case(END)
            self.assertEqual(out, q)
            self.assertEqual(codec.encode(out, END), encoded)
            self.assertEqual(view.forbidden_at % 16, 0)
            prior = q['prior']
            for assignment in product(*ds):
                def accepts(case):
                    return (sum(x!=y for x,y in zip(assignment,prior)) <= case['max_retunes'] and
                            all((assignment[i],assignment[j])!=(x,y) for i,x,j,y in case['forbidden']))
                self.assertEqual(accepts(q), accepts(out))

    def test_full_domain_and_signed_cap_extremes(self):
        ds = [[LOW, *range(62), HIGH], []]
        q = {**example(), 'domains':ds}
        for given, normalized in [(-2**70,-1),(-2**63,-2**63),(2**63-1,2**63-1),(2**80,2),(-2,-2),(3,3)]:
            q['max_retunes'] = given
            view = codec.decode(codec.encode(q, END), END)
            self.assertEqual(view.cap, normalized)
            self.assertEqual(view.to_case(END), {**q,'max_retunes':normalized})

    def test_known_malformed_headers_offsets_tuples_and_padding(self):
        frame = codec.encode(example(), END)
        for size in range(len(frame)):
            with self.subTest(size=size), self.assertRaises(ValueError):
                codec.decode(frame[:size], END)
        bad = [frame + b'\0', mutated(frame,'<I',0,0), mutated(frame,'<H',4,0), mutated(frame,'<H',6,2),
               mutated(frame,'<I',8,0xffffffff), mutated(frame,'<I',12,0xffffffff),
               mutated(frame,'<I',16,0xffffffff), mutated(frame,'<I',20,0xffffffff),
               mutated(frame,'<I',32,1), mutated(frame,'<I',36,4), mutated(frame,'<I',40,1),
               mutated(frame,'<I',40,2), mutated(frame,'<i',48,LOW),
               mutated(frame,'<I',64,2), mutated(frame,'<I',72,2)]
        extended = frame + bytearray(16)
        struct.pack_into('<I',extended,8,len(extended)-32)
        bad.append(extended)
        q={**example(),'domains':[[LOW],[HIGH]]}
        padded=codec.encode(q,END)
        padded[60]=1
        bad.append(padded)
        for item in bad:
            with self.subTest(hex=bytes(item[:32]).hex()), self.assertRaises(ValueError):
                codec.decode(item,END)
        # Two genuine domains can total 65, a malformed offset assigns all to one.
        q['domains'] = [list(range(64)),[1]]
        with self.assertRaises(codec.ResourceError):
            codec.decode(mutated(codec.encode(q,END),'<I',36,65),END)

    def test_invalid_types_ranges_and_caps(self):
        q=example()
        for field, value in [('stations',[False,1]),('stations',[1,0]),('max_retunes',False),
                             ('prior',[1,False]),('prior',[HIGH+1,0]),('domains',[[True],[1]]),
                             ('domains',[[1,1],[2]]),('domains',[[],[LOW-1]]),('domains',[[1],{}]),
                             ('forbidden',[[False,1,1,2]]),('forbidden',[[0,True,1,1]]),
                             ('forbidden',[[0,1,2,0]]),('forbidden',[[1,1,0,LOW-1]]),
                             ('forbidden',[[0,0,1]]),('prior',[1])]:
            with self.subTest(field=field,value=value), self.assertRaises(ValueError):
                codec.encode({**q,field:value}, END)
        with self.assertRaises(ValueError):
            codec.encode({**q,'id':'not-on-wire'},END)
        with self.assertRaises(codec.ResourceError):
            codec.encode({**q,'domains':[list(range(65)),[]]},END)
        with self.assertRaises(ValueError):
            codec.decode(bytes(codec.encode(q,END)),END)

    def test_exact_inclusive_frame_resource_limit_and_deadlines(self):
        frame=codec.encode(example(),END)
        with mock.patch.object(codec,'MAX_FRAME_BYTES',len(frame)):
            self.assertEqual(codec.decode(codec.encode(example(),END),END).to_case(END),example())
        with mock.patch.object(codec,'MAX_FRAME_BYTES',len(frame)-1):
            with self.assertRaises(codec.ResourceError):codec.encode(example(),END)
            with self.assertRaises(codec.ResourceError):codec.decode(frame,END)
        view=codec.decode(frame,END)
        for action in (lambda t: codec.encode(example(),t),lambda t:codec.decode(frame,t),view.to_case):
            with self.assertRaises(TimeoutError):action(0)
            for invalid in [-1, 2**64, 1.5, True]:
                with self.assertRaises(ValueError):action(invalid)
        for action in (lambda:codec.encode(example(),50), lambda:codec.decode(frame,50),lambda:view.to_case(50)):
            ticks=iter([12,14,50,50])
            with mock.patch.object(codec,'monotonic_ns',side_effect=lambda:next(ticks,50)):
                with self.assertRaises(TimeoutError):action()


if __name__ == '__main__':
    main()
