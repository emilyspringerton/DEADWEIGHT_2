#!/usr/bin/env python3
"""Writes a tiny, deterministic BPMW policy blob (stdlib only) for tests: one linear layer with zero weights and a bias that prefers
low action indices, so the packer fills the ship with the first legal parts. Not a trained policy.
  python3 make_test_policy.py OUT.bin"""
import struct
import sys

FEAT, ACT = 303, 24 * 6 * 6 * 4 + 1


def blob():
    out = bytearray(b"BPMW" + struct.pack("<II", 1, 1) + struct.pack("<IIB", FEAT, ACT, 0))
    out += bytes(4 * FEAT * ACT)
    out += struct.pack("<%df" % ACT, *[-(a / 10000.0) for a in range(ACT - 1)] + [-1.0])
    return bytes(out)


if __name__ == "__main__":
    with open(sys.argv[1], "wb") as f: f.write(blob())
