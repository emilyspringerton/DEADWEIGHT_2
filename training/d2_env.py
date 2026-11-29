#!/usr/bin/env python3
"""D2 packing env: a real TCP client of core/protocol.h against `dw2_server --fast-forward` -- DEADWEIGHT's packet-level design
(training/dw_env.py there), so a trained policy is a drop-in bot: it sees exactly what a client sees and the server decides everything.

EPISODE: QUEUE -> MATCH_FOUND -> one PLACE per step ... -> READY -> the fight (the server runs it, fast-forward) -> MATCH_END.
  The next reset() re-QUEUEs on the same connection.
OBSERVATION (d2_native.FEAT_DIM = 303 floats in [0, 1]): the hand-written features of core/policy_features.h over the ship packed so
  far, with the reference probe fight against REF_SHIP (the first heuristic build). Packing is secret, so nothing about the opponent.
ACTION: Discrete(3457): a < 3456 = PLACE item a//144 at row a//24%6, col a//4%6, rotation a%4; 3456 = READY.
  ACTION MASK (action_masks()) = core/policy_features.c's dw2_action_mask on the local mirror, so a masked policy never sends an illegal
  PLACE. If the server rejects one anyway (the mirror disagreed), the step is a no-op with info["rejected"]; an unmasked illegal
  action is sent as READY. READY comes by itself once no part fits.
REWARD: terminal +1 win / -1 loss / 0 tie, plus SHAPING * (hull_you - hull_opp) / 100 from the last TICK. No per-step shaping: the
  only signal is the fight, the same one the heuristic builds were searched on.

Needs gymnasium + numpy for the gym interface; `python3 d2_env.py --smoke-test --port N` needs neither (two env clients play).
"""
import argparse
import random
import sys
import threading

import d2_native as N
import d2_wire as W

try:  # optional
    import gymnasium as gym
    import numpy as np
    _Base = gym.Env
except ImportError:  # pragma: no cover
    gym = np = None
    _Base = object

FEAT_DIM, ACT_DIM, ACT_READY = N.FEAT_DIM, N.ACT_DIM, N.ACT_READY
SHAPING = 0.1
REF_SHIP = N.N_HEURISTIC
_ref = None


def ref_ship():
    global _ref
    if _ref is None: _ref = N.Ship(N.pool_ship(REF_SHIP))
    return _ref


class D2PackEnv(_Base):
    def __init__(self, host="127.0.0.1", port=7800, name="d2-trainee", kind=W.KIND_HUMAN, timeout=30.0, token=None):
        self.host, self.port, self.name, self.kind, self.timeout, self.token = host, port, name, kind, timeout, token
        self.conn = None; self.match = None; self.ship = N.Ship(); self.rejected = 0
        self.hull = (100, 100); self._combat = False
        if gym is not None:
            self.observation_space = gym.spaces.Box(0.0, 1.0, (FEAT_DIM,), np.float32)
            self.action_space = gym.spaces.Discrete(ACT_DIM)

    def _out(self, obs): return np.asarray(obs, dtype=np.float32) if np is not None else obs

    def _obs(self): return self._out(self.ship.features(ref_ship()))

    def _connect(self):
        self.conn = W.Conn(self.host, self.port, self.timeout)
        self.conn.send(W.hello(self.name, self.kind))
        if self.token: self.conn.send(W.auth(self.token))
        t, d = self.conn.recv()
        if t != W.S_WELCOME: raise RuntimeError(f"expected WELCOME, got {t:#x} {d}")

    def _next(self, want):
        while True:
            t, d = self.conn.recv()
            if t == W.S_TICK: self.hull = (d["hull_you"], d["hull_opp"])
            if t == W.S_COMBAT_START: self._combat = True; self.hull = (d["hull_you"], d["hull_opp"])
            if t in want: return t, d
            if t == W.S_ERROR: raise RuntimeError(f"server ERROR {d}")

    def reset(self, seed=None, options=None):
        if self.conn is None: self._connect()
        self.conn.send(W.queue())
        _, self.match = self._next({W.S_MATCH_FOUND})
        self.ship = N.Ship(); self.rejected = 0; self.hull = (100, 100); self._combat = False
        return self._obs(), {"opp_name": self.match["opp_name"], "match_id": self.match["match_id"]}

    def action_masks(self):
        m = self.ship.mask()
        return np.asarray(m, dtype=bool) if np is not None else m

    def _finish(self, info):
        if not self._combat: self.conn.send(W.ready())
        _, d = self._next({W.S_MATCH_END})
        hy, ho = self.hull
        r = {W.RES_WIN: 1.0, W.RES_LOSS: -1.0}.get(d["result"], 0.0) + SHAPING * (hy - ho) / 100.0
        info.update(match_result=d["result"], match_end=d, hull_you=hy, hull_opp=ho, parts=list(self.ship.parts),
                    cost=self.ship.cost, weight=self.ship.weight, rejected=self.rejected)
        return self._obs(), r, True, False, info

    def step(self, action):
        a = int(action); info = {}
        mask = self.ship.mask()
        if a == ACT_READY or not (0 <= a < ACT_READY and mask[a]):
            return self._finish(info)
        item, row, col, rot = N.decode_action(a)
        self.conn.send(W.place(item, row, col, rot))
        t, d = self._next({W.S_PLACE_ACK, W.S_PLACE_REJECT, W.S_COMBAT_START, W.S_MATCH_END})
        if t == W.S_PLACE_ACK:
            self.ship.place(item, row, col, rot)
        elif t == W.S_PLACE_REJECT:
            self.rejected += 1; info["rejected"] = d["reason"]
        else:  # the pack clock ran out under us: the fight is already on
            if t == W.S_MATCH_END: raise RuntimeError("match ended during packing")
            return self._finish(info)
        if not any(self.ship.mask()[:ACT_READY]):
            return self._finish(info)
        return self._obs(), 0.0, False, False, info

    def close(self):
        if self.conn:
            try: self.conn.send(W.leave())
            except OSError: pass
            self.conn.close(); self.conn = None


# ---------------------------------------------------------------- policies (callables: policy(obs, mask) -> action; optional .reset())
class RandomPolicy:
    """random legal parts, READY with probability p_ready per step"""
    def __init__(self, p_ready=0.08, seed=None): self.rng = random.Random(seed); self.p = p_ready

    def __call__(self, obs, mask):
        legal = [i for i in range(ACT_READY) if mask[i]]
        if not legal or self.rng.random() < self.p: return ACT_READY
        return self.rng.choice(legal)


class PoolPolicy:
    """packs one of the bot pool's ships (default + heuristic builds), a fresh pick every match: the league's heuristic baseline"""
    def __init__(self, ships=None, seed=None):
        self.rng = random.Random(seed); self.ships = list(ships if ships is not None else range(N.POOL_COUNT)); self.q = []

    def reset(self): self.q = [N.encode_action(*p) for p in N.pool_ship(self.rng.choice(self.ships))]

    def __call__(self, obs, mask):
        while self.q:
            a = self.q.pop(0)
            if mask[a]: return a
        return ACT_READY


def play_episodes(env, n, policy):
    """stdlib rollout; returns the infos of the finished matches"""
    out = []
    for _ in range(n):
        obs, _ = env.reset()
        if hasattr(policy, "reset"): policy.reset()
        done = False
        while not done:
            obs, _, done, _, info = env.step(policy(obs, env.action_masks()))
        out.append(info)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--smoke-test", action="store_true"); ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True); ap.add_argument("--episodes", type=int, default=3)
    a = ap.parse_args()
    opp = D2PackEnv(a.host, a.port, name="smoke-opp")
    th = threading.Thread(target=lambda: play_episodes(opp, a.episodes, PoolPolicy(seed=1)), daemon=True); th.start()
    e = D2PackEnv(a.host, a.port, name="smoke-trainee")
    res = play_episodes(e, a.episodes, RandomPolicy(seed=2))
    th.join(timeout=30); e.close(); opp.close()
    print(f"smoke-test OK: {a.episodes} matches, results={[i['match_result'] for i in res]}, parts={[len(i['parts']) for i in res]}")
    sys.exit(0)
