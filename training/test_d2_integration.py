"""Two env clients play real matches through a real `dw2_server --fast-forward` (skipped when build/dw2_server is missing)."""
import os
import socket
import subprocess
import threading
import time
import unittest

import d2_env as E

BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "build", "dw2_server")


@unittest.skipUnless(os.path.exists(BIN), "build/dw2_server not built")
class TestIntegration(unittest.TestCase):
    def test_matches(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        p = subprocess.Popen([BIN, "--fast-forward", "--no-auth", "--human-wait-ms", "0", "--pack-ms", "60000", "--port", str(port)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(0.4)
            opp = E.D2PackEnv(port=port, name="it-opp")
            th = threading.Thread(target=lambda: E.play_episodes(opp, 3, E.PoolPolicy(ships=[E.N.N_HEURISTIC], seed=1)), daemon=True)
            th.start()
            me = E.D2PackEnv(port=port, name="it-me")
            infos = E.play_episodes(me, 3, E.PoolPolicy(ships=[0], seed=2))
            th.join(timeout=20); me.close(); opp.close()
            self.assertEqual(len(infos), 3)
            for i in infos:
                self.assertEqual(i["rejected"], 0)
                self.assertEqual(i["parts"], E.N.pool_ship(0))
                # the server's verdict matches the offline fight of the same two ships
                r = E.N.duel(E.N.Ship(E.N.pool_ship(0)), E.N.Ship(E.N.pool_ship(E.N.N_HEURISTIC)))[0]
                self.assertIn(i["match_result"], (0, 1, 2))
                self.assertEqual(i["match_result"], r)
        finally:
            p.terminate(); p.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
