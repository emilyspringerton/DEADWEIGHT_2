#!/usr/bin/env python3
"""D2 league trainer: DEADWEIGHT's (training/dw_train.py there) 3-role PFSP league, for ship packing. THREE MaskablePPO models (MAIN /
MAIN_EXPLOITER / LEAGUE_EXPLOITER, rl_league.py, unchanged) train one after another against opponents sampled from the league; every
--save-freq generations all three are saved and registered together (register_generation_snapshot), roles inherit Elo (the Main Exploiter
resets every --reset-main-exploiter-every generations), and are pushed to IDUNA's game-scoped registry (/api/v1/game-checkpoints/d2).

Servers: each role gets its OWN `dw2_server --fast-forward --no-auth` on its own port (the same binary as the live server). Both seats join
as kind=human so the pair forms at once (the server holds a lone human back for a bot; two humans pair immediately). The opponent is a
background OpponentBot packing the sampled league member's policy, or, for the league's heuristic slot, a ship of the bot pool (the 12
default ships and the 12 heuristic builds: the ML baseline).

Every generation MAIN is also scored offline against the heuristic builds (d2_native.duel, both seats): "vs heuristic" in the log is the
number that has to beat the baseline.

  python3 d2_train.py --dry-run --generations 2 --episodes 10                # random policy: league/registry/env wiring, real server
  python3 d2_train.py --generations 50 --timesteps 4096 [--registry-url URL]  # MaskablePPO (pip install sb3-contrib)
"""
import argparse
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time

import d2_env
import d2_export
import d2_native as N
import d2_wire as W
from rl_league import (ALL_ROLES, register_generation_snapshot, HEURISTIC_ID, LeagueManager, LeagueRole, sample_for_league_exploiter,
                       sample_for_main, sample_for_main_exploiter, should_reset_main_exploiter, DEFAULT_STRUGGLE_WINDOW)
import rl_registry

try:  # optional heavy deps
    from sb3_contrib import MaskablePPO
except ImportError:
    MaskablePPO = None

DEFAULT_ENT_COEF = 0.01  # BRAWLPIT commit 055beb8: SB3's default 0 collapsed the policy; always explicit.
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SERVER = os.path.join(HERE, "..", "build", "dw2_server")
_procs = []


def spawn_server(binary, port):
    p = subprocess.Popen([binary, "--fast-forward", "--no-auth", "--bind", "127.0.0.1", "--human-wait-ms", "0", "--pack-ms", "300000", "--port", str(port)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _procs.append(p)
    time.sleep(0.3)
    if p.poll() is not None:
        raise RuntimeError(f"{binary} exited immediately (rc={p.returncode}); port {port} in use?")
    return p


def cleanup_servers():
    for p in _procs:  # exact PIDs we spawned only -- never pkill by name
        if p.poll() is None: p.terminate()
    for p in _procs:
        try: p.wait(timeout=5)
        except subprocess.TimeoutExpired: p.kill()
    _procs.clear()


def load_policy(path, deterministic=False):
    """policy(obs, mask)->action for a saved checkpoint; the bot pool's ships when there is none (the heuristic slot / dry run)"""
    if path and MaskablePPO is not None and os.path.exists(path) and not path.endswith(".json"):
        import numpy as np
        model = MaskablePPO.load(path, device="cpu")
        return lambda obs, mask: int(model.predict(np.asarray(obs, dtype=np.float32), action_masks=np.asarray(mask), deterministic=deterministic)[0])
    return d2_env.PoolPolicy()


def model_policy(model, deterministic=True):
    import numpy as np
    return lambda obs, mask: int(model.predict(np.asarray(obs, dtype=np.float32), action_masks=np.asarray(mask), deterministic=deterministic)[0])


class OpponentBot(threading.Thread):
    """Queues on the role's server and packs with `policy` until stop()."""

    def __init__(self, host, port, policy, name="league-opp"):
        super().__init__(daemon=True)
        self.env = d2_env.D2PackEnv(host, port, name=name, kind=W.KIND_HUMAN)
        self.policy, self._stop_flag = policy, False

    def run(self):
        try:
            while not self._stop_flag:
                d2_env.play_episodes(self.env, 1, self.policy)
        except (OSError, ConnectionError, RuntimeError, AttributeError):
            pass

    def stop(self):
        self._stop_flag = True
        self.env.close()
        self.join(timeout=2)
        time.sleep(0.25)  # let the server drop our queue entry, or the next generation's opponent pairs with this ghost


def pick_opponent(role, league, local_wl, recent_vs_main, rng=None):
    """Adapter over the ported rl_league sampling -> (checkpoint_path|None, member_id|None)."""
    paths = {m.id: m.path for m in league.all_members()}
    if role == LeagueRole.MAIN_EXPLOITER:
        pid = sample_for_main_exploiter(league, local_wl, recent_vs_main, rng=rng)
    elif role == LeagueRole.LEAGUE_EXPLOITER:
        pid = sample_for_league_exploiter(league, local_wl, rng=rng)
    else:
        pid = sample_for_main(league, local_wl, rng=rng)
    if pid is None or pid == HEURISTIC_ID or pid not in paths:
        return None, None
    return paths[pid], pid


def offline_pack(policy, ref=None):
    """packs a ship with `policy` on a local mirror (no server: packing depends on nothing but the ship itself)"""
    s = N.Ship(); ref = ref or d2_env.ref_ship()
    if hasattr(policy, "reset"): policy.reset()
    for _ in range(N.ACT_READY):
        m = s.mask()
        if not any(m[:N.ACT_READY]): break
        a = policy(s.features(ref), m)
        if a == N.ACT_READY or not m[a]: break
        s.place(*N.decode_action(a))
    return s


def score_vs(ship, ks):
    """win rate (tie = half) of `ship` against pool ships ks, both seats"""
    w = 0.0
    for k in ks:
        o = N.Ship(N.pool_ship(k))
        for a, b, mine in ((ship, o, 0), (o, ship, 1)):
            r = N.duel(a, b)[0]
            w += 0.5 if r == 2 else (1.0 if (r == 1) != bool(mine) else 0.0)
    return w / (2 * len(ks))


HEURISTIC_KS = list(range(N.N_HEURISTIC, N.POOL_COUNT))
DEFAULT_KS = list(range(N.N_HEURISTIC))


def run_role(role, host, port, model, opp_policy, budget, dry, seed):
    """Trains (or, dry, plays a random policy) one role for a budget; returns the finished matches' results (1 win / 0 loss / 2 tie)."""
    opp = OpponentBot(host, port, opp_policy); opp.start()
    env = d2_env.D2PackEnv(host, port, name=f"train-{role.value}"[:16], kind=W.KIND_HUMAN)
    results = []
    try:
        if dry:
            results = [i["match_result"] for i in d2_env.play_episodes(env, budget, d2_env.RandomPolicy(seed=seed))]
        else:
            from stable_baselines3.common.callbacks import BaseCallback

            class Rec(BaseCallback):
                def _on_step(self):
                    for i, d in enumerate(self.locals.get("dones", [])):
                        if d: results.append(self.locals["infos"][i].get("match_result", 2))
                    return True

            model.set_env(env)
            model.learn(total_timesteps=budget, callback=Rec(), reset_num_timesteps=False)
    finally:
        env.close(); opp.stop()
    return results


def fresh_model(env, ent_coef, seed):
    return MaskablePPO("MlpPolicy", env, ent_coef=ent_coef, n_steps=512, batch_size=128, verbose=0, device="cpu", seed=seed)


def resume_from_registry(registry, league, ckpt_dir, models, dry):
    """Warm-start each role from its NEWEST registry checkpoint (DEADWEIGHT/BRAWLPIT precedent: unconditional when pushing to a
    registry). Registry trouble never kills training: any failure prints and that role starts fresh. Returns the newest generation found."""
    paths, gens = {}, []
    for role in ALL_ROLES:
        try:
            recs = registry.list(role.value)
            if not recs: continue
            rec = max(recs, key=lambda r: r["generation"])
            dest = os.path.join(ckpt_dir, f"resume_{role.value}_g{rec['generation']}." + ("json" if dry else "zip"))
            registry.download(rec, dest)
            if not dry: models[role] = MaskablePPO.load(dest, device="cpu")
        except Exception as e:
            print(f"resume: {role.value}: could not resume from the registry ({e}); starting this role fresh", flush=True)
            continue
        paths[role] = dest; gens.append(rec["generation"])
        print(f"resume: {role.value} <- registry id={rec.get('id')} gen={rec['generation']} elo={rec.get('elo')}", flush=True)
    if len(paths) == len(ALL_ROLES):
        register_generation_snapshot(league, max(gens), paths)
    if not paths: print("resume: nothing in the registry yet -- starting a fresh league", flush=True)
    return max(gens) if gens else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="random policy; no sb3 needed")
    ap.add_argument("--server-bin", default=DEFAULT_SERVER)
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--base-port", type=int, default=7900)
    ap.add_argument("--league-dir", default="league_data")
    ap.add_argument("--generations", type=int, default=3)
    ap.add_argument("--save-freq", type=int, default=1, help="register a 3-role snapshot every N generations")
    ap.add_argument("--timesteps", type=int, default=4096, help="PPO timesteps (parts placed) per role per generation")
    ap.add_argument("--episodes", type=int, default=20, help="dry-run matches per role per generation")
    ap.add_argument("--ent-coef", type=float, default=DEFAULT_ENT_COEF)
    ap.add_argument("--reset-main-exploiter-every", type=int, default=5)
    ap.add_argument("--registry-url", help="IDUNA base URL; omit for local-only")
    ap.add_argument("--agent-secret", default=os.environ.get("IDUNA_AGENT_SECRET"))
    ap.add_argument("--source-location", default="local")
    ap.add_argument("--resume-from-registry", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)

    if not a.dry_run and MaskablePPO is None:
        raise SystemExit("sb3-contrib not installed: pip install sb3-contrib gymnasium (or use --dry-run)")
    rng = random.Random(a.seed)
    league = LeagueManager(a.league_dir)
    registry = rl_registry.make_registry(a.registry_url, a.agent_secret, os.path.join(a.league_dir, "registry_local"))
    ckpt_dir = os.path.join(a.league_dir, "checkpoints"); os.makedirs(ckpt_dir, exist_ok=True)
    ports = {}
    for i, role in enumerate(ALL_ROLES):
        ports[role] = a.base_port + i; spawn_server(a.server_bin, ports[role])
    signal.signal(signal.SIGTERM, lambda *_: (cleanup_servers(), sys.exit(1)))

    models = {r: None for r in ALL_ROLES}
    local_wl = {r: {} for r in ALL_ROLES}
    recent_vs_main = []
    history = []
    resumed_gen = resume_from_registry(registry, league, ckpt_dir, models, a.dry_run) if a.resume_from_registry else 0
    start_gen = max(1 + max([m.generation for m in league.all_members()] or [0]), resumed_gen + 1)
    try:
        for gen in range(start_gen, start_gen + a.generations):
            reset_roles = set()
            for ri, role in enumerate(ALL_ROLES):
                if role == LeagueRole.MAIN_EXPLOITER and should_reset_main_exploiter(gen, a.reset_main_exploiter_every):
                    models[role] = None; reset_roles.add(role)
                opp_path, opp_id = pick_opponent(role, league, local_wl[role], recent_vs_main, rng)
                opp_policy = load_policy(opp_path)
                if not a.dry_run and models[role] is None:
                    models[role] = fresh_model(d2_env.D2PackEnv(a.host, ports[role]), a.ent_coef, a.seed + ri)
                budget = a.episodes if a.dry_run else a.timesteps
                results = run_role(role, a.host, ports[role], models[role], opp_policy, budget, a.dry_run, a.seed * 1000 + gen * 10 + ri)
                me = league.latest_by_role(role)
                if opp_id:
                    w = sum(1 for r in results if r == 1); l = sum(1 for r in results if r == 0)
                    ow, ol = local_wl[role].get(opp_id, (0, 0)); local_wl[role][opp_id] = (ow + w, ol + l)
                    if me is not None:
                        for r in results: league.record_match_result(me.id, opp_id, {1: 1.0, 0: 0.0}.get(r, 0.5))
                    if role == LeagueRole.MAIN_EXPLOITER and opp_id == (league.latest_by_role(LeagueRole.MAIN) or me).id:
                        recent_vs_main = (recent_vs_main + [1 if r == 1 else 0 for r in results])[-DEFAULT_STRUGGLE_WINDOW:]
                wins = sum(1 for r in results if r == 1)
                print(f"gen {gen} {role.value:17s} vs {opp_id or 'heuristic pool':>28s}: {wins}/{len(results)} wins", flush=True)
            pol = d2_env.RandomPolicy(seed=gen) if a.dry_run else model_policy(models[LeagueRole.MAIN])
            ship = offline_pack(pol)
            h, d = score_vs(ship, HEURISTIC_KS), score_vs(ship, DEFAULT_KS)
            history.append({"gen": gen, "vs_heuristic": h, "vs_default": d, "parts": len(ship.parts), "cost": ship.cost, "weight": ship.weight})
            print(f"gen {gen} MAIN packs {len(ship.parts)} parts {ship.cost} cr {ship.weight} t: vs heuristic {h:.2f}, vs default {d:.2f}", flush=True)
            if (gen - start_gen + 1) % a.save_freq == 0:
                paths, weights = {}, {}
                for role in ALL_ROLES:
                    p = os.path.join(ckpt_dir, f"{role.value}_g{gen}." + ("json" if a.dry_run else "zip"))
                    if a.dry_run:
                        with open(p, "w") as f: json.dump({"dry_run": True, "role": role.value, "generation": gen}, f)
                    else:
                        models[role].save(p)
                        weights[role] = p[:-4] + ".bin"; d2_export.export_weights(models[role], weights[role])
                    paths[role] = p
                members = register_generation_snapshot(league, gen, paths, reset_roles=reset_roles)
                for role, m in members.items():
                    try:
                        registry.push(role.value, gen, league.get_elo(m.id), a.source_location, paths[role], weights.get(role))
                    except Exception as e:  # never lose a training run to a registry hiccup: the checkpoint is safe on disk
                        print(f"gen {gen}: registry push FAILED for {role.value} ({e}); checkpoint kept at {paths[role]}", flush=True)
                print(f"gen {gen}: registered snapshot ({', '.join(f'{r.value}={league.get_elo(m.id):.0f}' for r, m in members.items())})", flush=True)
    finally:
        cleanup_servers()
    with open(os.path.join(a.league_dir, "history.json"), "w") as f: json.dump(history, f, indent=1)
    return league, history


if __name__ == "__main__":
    main()
