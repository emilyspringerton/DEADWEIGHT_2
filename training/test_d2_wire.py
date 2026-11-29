import struct
import unittest

import d2_wire as W


class TestWire(unittest.TestCase):
    def test_client_frames(self):
        self.assertEqual(W.place(5, 1, 2, 3), bytes([5, 0, W.C_PLACE, 5, 1, 2, 3]))
        self.assertEqual(W.ready(), bytes([1, 0, W.C_READY]))
        h = W.hello("bot", W.KIND_HUMAN)
        self.assertEqual(struct.unpack_from("<H", h)[0], len(h) - 2)
        self.assertEqual(len(h), 3 + 19)

    def test_decode(self):
        mf = struct.pack("<IIB", 7, 9, 1) + b"opp".ljust(16, b"\0") + struct.pack("<BI", 0, 60000)
        d = W.decode(W.S_MATCH_FOUND, mf)
        self.assertEqual((d["match_id"], d["seat"], d["opp_name"], d["pack_ms"]), (7, 1, "opp", 60000))
        self.assertEqual(W.decode(W.S_MATCH_END, struct.pack("<IBBB", 7, 1, 0, 21))["result"], W.RES_WIN)
        self.assertEqual(W.decode(W.S_TICK, struct.pack("<BBBHHBB", 3, 90, 40, 0, 0, 0, 0))["hull_opp"], 40)


if __name__ == "__main__":
    unittest.main()
