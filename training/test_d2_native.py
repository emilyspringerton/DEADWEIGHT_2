"""The ctypes binding over the real core: feature shape and range, the action mask agrees with the core, the pool ships are legal."""
import unittest

import d2_native as N


class TestNative(unittest.TestCase):
    def test_dims(self):
        self.assertEqual(N.FEAT_DIM, 303)
        self.assertEqual(N.ACT_DIM, 24 * 6 * 6 * 4 + 1)
        self.assertEqual(N.POOL_COUNT, 24)

    def test_action_roundtrip(self):
        for a in (0, 1, 143, 144, 3455):
            self.assertEqual(N.encode_action(*N.decode_action(a)), a)

    def test_features_in_range_and_deterministic(self):
        ref = N.Ship(N.pool_ship(N.N_HEURISTIC))
        for k in range(N.POOL_COUNT):
            s = N.Ship(N.pool_ship(k))
            f = s.features(ref)
            self.assertEqual(len(f), N.FEAT_DIM)
            self.assertTrue(all(0.0 <= x <= 1.0 for x in f), k)
            self.assertEqual(f, s.features(ref))
        self.assertEqual(N.Ship().features()[15], 0.0)   # no reference -> its flag stays off

    def test_mask_matches_core(self):
        s = N.Ship(N.pool_ship(3))
        m = s.mask()
        self.assertTrue(m[N.ACT_READY])
        for a in range(0, N.ACT_READY, 7):
            t = N.Ship(s.parts)
            self.assertEqual(m[a], t.place(*N.decode_action(a)) >= 0, a)

    def test_heuristic_builds_beat_their_defaults(self):
        wins = sum(N.duel(N.Ship(N.pool_ship(N.N_HEURISTIC + k)), N.Ship(N.pool_ship(k)))[0] == 1 for k in range(N.N_HEURISTIC))
        self.assertGreaterEqual(wins, N.N_HEURISTIC // 2)


if __name__ == "__main__":
    unittest.main()
