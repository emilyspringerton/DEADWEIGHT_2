"""A MaskablePPO actor exported to BPMW packs the same ship in C (what a live bot runs) as in torch. Skipped without sb3-contrib."""
import os
import tempfile
import unittest

try:
    from sb3_contrib import MaskablePPO
except ImportError:
    MaskablePPO = None


@unittest.skipUnless(MaskablePPO is not None, "sb3-contrib not installed")
class TestExport(unittest.TestCase):
    def test_c_pack_matches_torch(self):
        import d2_env, d2_export
        for seed in (0, 1):
            m = MaskablePPO("MlpPolicy", d2_env.D2PackEnv(), seed=seed, device="cpu")
            with tempfile.TemporaryDirectory() as d:
                blob = d2_export.export_weights(m, os.path.join(d, "w.bin"))
            ok, c, p = d2_export.check(m, blob)
            self.assertTrue(ok, (c, p))
            self.assertGreater(len(c), 0)


if __name__ == "__main__":
    unittest.main()
