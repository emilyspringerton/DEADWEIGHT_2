#!/usr/bin/env python3
"""ctypes binding to build/libdw2.so (training/d2_native.c): the real D2 core, so the trainer never ports the rules.

  Ship()            a local mirror of a ship being packed (the server stays the authority on every PLACE)
  ship.features(ref) the hand-written features of core/policy_features.h (FEAT_DIM floats in [0, 1])
  ship.mask()       the legal-action mask (ACT_DIM bytes; READY always legal)
  pool_ship(k)      one of the bot pool's ships (0..11 the defaults, 12..23 the heuristic builds) as a list of (item, row, col, rot)
  duel(a, b)        the fight offline -> (result from a's side: 1 win / 0 loss / 2 tie, hull_a, hull_b)

Build: scripts/build.sh (or the gcc line in training/README.md). D2_NATIVE_LIB overrides the path."""
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_PATH = os.environ.get("D2_NATIVE_LIB", os.path.join(_HERE, "..", "build", "libdw2.so"))
L = ctypes.CDLL(_PATH)
L.d2n_policy_pack.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
for fn in ("d2n_place", "d2n_policy_pack", "d2n_ship_parts", "d2n_mask", "d2n_duel", "d2n_pool_n", "d2n_cost", "d2n_weight"):
    getattr(L, fn).restype = ctypes.c_int

SHIP_SIZE = L.d2n_ship_size()
FEAT_DIM = L.d2n_feat_dim()
ACT_DIM = L.d2n_act_dim()
ACT_READY = ACT_DIM - 1
POOL_COUNT = L.d2n_pool_count()
N_HEURISTIC = POOL_COUNT // 2   # pool ships [N_HEURISTIC, POOL_COUNT) are the heuristic builds


def decode_action(a):
    return a // 144, a // 24 % 6, a // 4 % 6, a % 4


def encode_action(item, row, col, rot):
    return ((item * 6 + row) * 6 + col) * 4 + rot


class Ship:
    def __init__(self, parts=()):
        self.buf = ctypes.create_string_buffer(SHIP_SIZE)
        L.d2n_ship_init(self.buf)
        self.parts = []
        for p in parts:
            if self.place(*p) < 0: raise ValueError(f"illegal part {p}")

    def place(self, item, row, col, rot):
        i = L.d2n_place(self.buf, item, row, col, rot)
        if i >= 0: self.parts.append((item, row, col, rot))
        return i

    def features(self, ref=None):
        out = (ctypes.c_float * FEAT_DIM)()
        L.d2n_features(self.buf, ref.buf if ref is not None else None, out)
        return list(out)

    def mask(self):
        m = (ctypes.c_ubyte * ACT_DIM)()
        L.d2n_mask(self.buf, m)
        return [bool(x) for x in m]

    @property
    def cost(self): return L.d2n_cost(self.buf)

    @property
    def weight(self): return L.d2n_weight(self.buf)


def pool_ship(k):
    o = (ctypes.c_int * 4)()
    out = []
    for i in range(L.d2n_pool_n(k)):
        L.d2n_pool_op(k, i, o); out.append(tuple(o))
    return out


def policy_pack(blob):
    """packs a ship with a BPMW policy blob in C (core/policy_net.h), as a live bot would"""
    s = Ship()
    n = L.d2n_policy_pack(blob, len(blob), s.buf)
    if n < 0: raise ValueError("bad policy blob")
    s.parts = _parts(s)
    return s


def _parts(s):
    o = (ctypes.c_int * 4)()
    out = []
    for i in range(L.d2n_ship_parts(s.buf)):
        L.d2n_ship_part(s.buf, i, o); out.append(tuple(o))
    return out


def duel(a, b):
    ha, hb = ctypes.c_float(), ctypes.c_float()
    r = L.d2n_duel(a.buf, b.buf, ctypes.byref(ha), ctypes.byref(hb))
    return r, ha.value, hb.value
