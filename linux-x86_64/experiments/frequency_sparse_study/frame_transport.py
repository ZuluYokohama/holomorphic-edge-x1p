"""Local request framing with bounded, deadline-aware scatter writes and direct reads."""
import os
import select
import socket
import struct
from time import monotonic_ns as clock

from experiments.frequency_cost259_solvers.study import Wire

MAX_FRAME = 64*1024**2
PREFIX = struct.Struct('!I')
DEADLINE = struct.Struct('!Q')


class RequestWire(Wire):
    def send_request(self, payload, deadline):
        if not 0<len(payload)<=MAX_FRAME:
            raise ValueError('Request exceeds the supported binary frame size')
        header=struct.pack('!IQ',len(payload)+8,deadline)
        parts=[memoryview(header),memoryview(payload)]
        while parts:
            remaining=(deadline-clock())/1e9
            if remaining<=0 or not select.select([], [self.socket], [], remaining)[1]:
                raise TimeoutError
            try:
                sent=self.socket.sendmsg(parts,[],socket.MSG_DONTWAIT)
            except BlockingIOError:
                continue
            if not sent: raise EOFError
            while parts and sent>=len(parts[0]):
                sent-=len(parts.pop(0))
            if sent: parts[0]=parts[0][sent:]


class RequestReader:
    def __init__(self,pipe):
        self.sock=socket.socket(fileno=os.dup(pipe.fileno()))

    def close(self):
        self.sock.close()

    def read_into(self,buf,deadline=None):
        dest=memoryview(buf)
        while dest:
            remaining=None if deadline is None else (deadline-clock())/1e9
            if remaining is not None and remaining<=0:
                raise TimeoutError
            if not select.select([self.sock],[],[],remaining)[0]:
                raise TimeoutError
            try:
                n=self.sock.recv_into(dest,flags=socket.MSG_DONTWAIT)
            except BlockingIOError:
                continue
            if not n: raise EOFError
            dest=dest[n:]

    def receive(self):
        prefix=bytearray(4)
        self.read_into(prefix)
        length=PREFIX.unpack(prefix)[0]
        if length==4:
            stop=bytearray(4)
            self.read_into(stop,clock()+100_000_000)
            if stop!=b'null': raise ValueError('Unknown worker control record')
            return None
        if not 8<length<=8+MAX_FRAME: raise ValueError('Invalid worker request length')
        stamp=bytearray(8)
        self.read_into(stamp,clock()+250_000_000)
        deadline=DEADLINE.unpack(stamp)[0]
        if deadline<=clock(): raise TimeoutError
        payload=bytearray(length-8)
        self.read_into(payload,deadline)
        return payload,deadline
