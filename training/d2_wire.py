#!/usr/bin/env python3
"""D2 wire protocol v1 (core/protocol.h) for the trainer: frame = u16 len (bytes after it) + u8 type + payload, little-endian.
Only what a packing client needs: it sends HELLO / QUEUE / PLACE / READY / LEAVE and reads every server message (unknown ones are kept raw)."""
import socket
import struct

PROTO = 1
NAME_LEN = 16
MAX_PARTS = 36

C_HELLO, C_AUTH, C_QUEUE, C_PLACE, C_PANIC_CUT, C_READY, C_LEAVE, C_PING, C_ROUND_CALL = range(1, 10)
S_WELCOME, S_QUEUED, S_MATCH_FOUND, S_PLACE_ACK, S_PLACE_REJECT, S_CUT_ACK, S_CUT_REJECT, S_COMBAT_START, S_TICK, S_MATCH_END, S_PONG, \
    S_ROUND_BREAK, S_ROUND_RESULT = range(0x81, 0x8E)
S_ERROR, S_OPP_SHIP, S_OPP_CUT, S_EVENTS = 0x8F, 0x90, 0x91, 0x92
KIND_HUMAN, KIND_BOT = 0, 1
RES_LOSS, RES_WIN, RES_TIE = 0, 1, 2
FLAG_AUTH_REQUIRED = 1


def frame(t, payload=b""):
    return struct.pack("<HB", len(payload) + 1, t) + payload


def _name(s):
    b = s.encode()[:NAME_LEN]
    return b + b"\0" * (NAME_LEN - len(b))


def hello(name, kind, token=b""):
    return frame(C_HELLO, bytes([PROTO, kind]) + _name(name) + bytes([len(token)]) + token)


def auth(token):
    return frame(C_AUTH, struct.pack("<H", len(token)) + token)


def queue(): return frame(C_QUEUE)
def ready(): return frame(C_READY)
def leave(): return frame(C_LEAVE)
def place(item, row, col, rot): return frame(C_PLACE, bytes([item, row, col, rot]))


def decode(t, p):
    """payload -> dict (the fields core/protocol.h names)"""
    if t == S_WELCOME:
        sid, fl = struct.unpack("<IB", p); return {"session_id": sid, "flags": fl}
    if t == S_QUEUED: return {"waiting": struct.unpack("<H", p)[0]}
    if t == S_MATCH_FOUND:
        mid, seed, seat = struct.unpack_from("<IIB", p)
        name = p[9:9 + NAME_LEN].split(b"\0")[0].decode(errors="replace")
        kind, pack_ms = struct.unpack_from("<BI", p, 9 + NAME_LEN)
        return {"match_id": mid, "seed": seed, "seat": seat, "opp_name": name, "opp_kind": kind, "pack_ms": pack_ms}
    if t in (S_PLACE_ACK, S_CUT_ACK, S_OPP_CUT): return {"idx": p[0]}
    if t in (S_PLACE_REJECT, S_CUT_REJECT): return {"reason": p[0]}
    if t == S_COMBAT_START:
        hy, ho, ay, ao, cy, co = struct.unpack("<BBHHHH", p)
        return {"hull_you": hy, "hull_opp": ho, "armor_you": ay, "armor_opp": ao, "cargo_you": cy, "cargo_opp": co}
    if t == S_TICK:
        el, hy, ho, ay, ao, sy, so = struct.unpack("<BBBHHBB", p)
        return {"elapsed": el, "hull_you": hy, "hull_opp": ho, "armor_you": ay, "armor_opp": ao, "shatter_you": sy, "shatter_opp": so}
    if t == S_MATCH_END:
        mid, res, reason, ticks = struct.unpack("<IBBB", p)
        return {"match_id": mid, "result": res, "reason": reason, "ticks": ticks}
    if t == S_OPP_SHIP:
        n = p[0]
        return {"parts": [tuple(p[1 + 4 * i:5 + 4 * i]) for i in range(min(n, MAX_PARTS))]}
    if t == S_EVENTS:
        tick, n, dropped, sy, so = struct.unpack_from("<BBBHH", p)
        return {"tick": tick, "n": n, "dropped": dropped, "structure_you": sy, "structure_opp": so,
                "events": [tuple(p[7 + 7 * i:14 + 7 * i]) for i in range(n)]}
    if t == S_ERROR: return {"code": p[0]}
    return {"raw": bytes(p)}


class Conn:
    def __init__(self, host, port, timeout=30.0):
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.buf = b""

    def send(self, b): self.s.sendall(b)

    def recv(self):
        while True:
            if len(self.buf) >= 2:
                n = struct.unpack_from("<H", self.buf)[0]
                if len(self.buf) >= 2 + n:
                    t, p = self.buf[2], self.buf[3:2 + n]; self.buf = self.buf[2 + n:]
                    return t, decode(t, p)
            d = self.s.recv(65536)
            if not d: raise ConnectionError("server closed the connection")
            self.buf += d

    def close(self):
        try: self.s.close()
        except OSError: pass
