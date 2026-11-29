# D2 training league

DEADWEIGHT's training pipeline (`DEADWEIGHT/training`), carried over to D2's one real decision: **packing the ship**. A policy is a
packer. One step is one PLACE (item x anchor row x anchor col x rotation) or READY. After READY the fight plays itself on the server.

| File | What |
|---|---|
| `../core/policy_features.{h,c}` | the hand-written features (303) and the legal-action mask (3457), in C on the real combat core |
| `d2_native.c` / `d2_native.py` | `build/libdw2.so` + its ctypes binding: a local mirror ship, features, mask, the bot pool's 24 ships, an offline duel |
| `d2_wire.py` | the `core/protocol.h` codec |
| `d2_env.py` | gymnasium env: a real TCP client of `dw2_server --fast-forward`, so a trained policy is a drop-in bot |
| `d2_export.py` / `../core/policy_net.{h,c}` | MaskablePPO actor -> BPMW weights blob, and the C forward pass + greedy packer `dw2_bot --policy-file` runs |
| `d2_train.py` | 3-role PFSP league (MAIN / MAIN_EXPLOITER / LEAGUE_EXPLOITER), MaskablePPO, one fast-forward server per role, `--dry-run` |
| `rl_league.py` | copied unchanged from DEADWEIGHT (PFSP, Elo, snapshots) |
| `rl_registry.py` | IDUNA checkpoint registry client, `GAME="d2"`, agent `D2-RL`; `LocalRegistry` when no IDUNA is given |

## The features

The features are hand-written, not learned, and computed by the C core itself, so there is no Python port of the rules to drift out
of parity:

- **Global (16)**
  - credits and tons left, free cells, part count
  - dodge chance, weapon count
  - the share of weapons that actually fire
  - three **probe fights** run on copies of the ship: hull taken off an empty ship in 30 s, how soon the first shot lands, and a
    full match against a reference ship (the first heuristic build) giving its own hull at the end and the result
  - heat, Back-EMF burn, Titanium-boosted weapons, structure, and the reference flag
- **Roles (17):** how many cells of each part role the ship carries.
- **Lanes (6 x 9):** per lane:
  - lasers, rails and cannons
  - lasers with a clear lane
  - how many laser, rail and cannon shots it takes to open the lane
  - cells and HP
- **Cells (36 x 6):** per cell: occupied, its class (power, weapon, armor or support), and whether power reaches it in the probe fight.

## The opponents

The league's heuristic slot packs a ship from the bot pool: the 12 default ships plus the 12 heuristic builds from
`tools/dw2_heuristic_builds.c`. Those builds are the baseline. Every generation, MAIN packs a ship offline and is scored against
both seats of all 12 heuristic builds and all 12 defaults; this is the `vs heuristic` line in the log.

## Run

```bash
bash scripts/build.sh                                          # builds build/libdw2.so + build/dw2_server, runs these tests
cd training
python3 -m unittest discover -p "test_*.py"                    # stdlib only (numpy/gymnasium optional)
python3 d2_train.py --dry-run --generations 2 --episodes 10    # random policy, real servers, league + registry wiring
pip install sb3-contrib                                        # MaskablePPO (pulls torch + gymnasium)
python3 -u d2_train.py --generations 100 --timesteps 4096 --save-freq 5 \
    --registry-url https://okemily.com --resume-from-registry --source-location <where>
```

A role's checkpoint (`.zip`, about 3.3 MB) goes to `POST /api/v1/game-checkpoints/d2` every `--save-freq` generations. Reads
(`GET /api/v1/game-checkpoints/d2`, `/<id>/download`) are public. `--resume-from-registry` warm-starts each role from its newest
checkpoint there.

## Running on the games box

The standing league runs on the Vultr `games` box (play.okemily.com, 4 vCPU / 8 GB, shared with the live game servers) as the
systemd service `d2-train` (`ops/training/d2-train.service`):

- code `/srv/d2-train/src` (a `git archive` of this repo), venv `/srv/d2-train/venv`, league + local checkpoints `/srv/d2-train/league`
- three fast-forward `dw2_server`s on `127.0.0.1:7980-7982` (localhost only; the live server on :7800 is untouched)
- `Nice=19`, batch/idle scheduling, `CPUQuota=250%`, `MemoryMax=4G`: the live servers always win the CPU
- every 5 generations all three roles go to `https://okemily.com/api/v1/game-checkpoints/d2`; on restart it resumes from there

```bash
# update the code / restart (from a checkout of this repo)
git archive HEAD | ssh root@play.okemily.com 'rm -rf /srv/d2-train/src && mkdir -p /srv/d2-train/src && tar -x -C /srv/d2-train/src'
ssh root@play.okemily.com 'bash /srv/d2-train/src/ops/training/install.sh'   # builds, venv, 57 tests, (re)starts the service

# watch it
ssh root@play.okemily.com 'journalctl -u d2-train -f -o cat | grep -E "^gen|resume|FAIL"'
curl -s -A d2-check https://okemily.com/api/v1/game-checkpoints/d2 | python3 -m json.tool | head

# stop / start
ssh root@play.okemily.com 'systemctl stop d2-train'    # or start / restart
```

What to read in the log: `gen N <role> vs <opponent>: W/M wins` is the training matches; `gen N MAIN packs ...: vs heuristic X` is
MAIN's ship scored offline against the 12 heuristic builds (both seats). That second number has to climb past 0.5 to beat the
baseline. A generation is about 3 x 4096 parts placed (roughly 400 matches); `--timesteps` and `--generations` are in the unit file.

Only one trainer should push to the registry at a time (two leagues would interleave generations); stop `d2-train` before
training somewhere else against the same registry, or run that one without `--registry-url`.

## Picking the live opponent (NOCK)

`https://okemily.com/admin/nock/#d2-ai-opponents` lists every checkpoint the league pushed: role, generation, **Elo** (sort by Elo for
the league table), whether it carries weights, where it trained. **Set as opponent** makes it IDUNA's active d2 checkpoint, and from
then on the live bots pack with it:

1. `d2_train.py` saves each role's actor as a BPMW v1 blob (`d2_export.py`) and pushes it as the checkpoint's `weights_file`.
2. On the games box, `d2-policy-sync.timer` (`ops/policy-sync`) polls `GET /api/v1/game-checkpoints/d2/active` every minute. When the
   active checkpoint changes, it downloads `/<id>/weights?compress=none` to `/srv/games/d2/policy/active.bin`, swapping the file in
   atomically.
3. `dw2_bot --policy-file /srv/games/d2/policy/active.bin` (WOTAN `ops/games/systemd/d2-bots.service`) re-reads the file on its next
   match and packs with `core/policy_net.c`. That is the same greedy pack as `d2_train.offline_pack`, on the same `dw2_features`
   with the same reference ship; `test_d2_export.py` checks that C and torch pack identical ships. With no active checkpoint, or no
   file, the bots go back to the pool ships.

Check it is live: `journalctl -u d2-policy-sync -o cat | tail` ("live bots now pack with checkpoint N") and `journalctl -u d2-bots -o
cat | grep policy` ("policy ... loaded: P parts, C credits, W t").

## Gaps the first live run found (2026-11-29)

- **No d2 registry.** IDUNA's `d2` game had no `CheckpointsWritePerm` / `CheckpointBlobDir`, so uploads could not work. Fixed in
  IDUNA `7bce601` (`d2.checkpoints.write`, `./var/d2-checkpoints`, the `D2-RL` agent).
- **Cloudflare blocks Python's default User-Agent.** `urllib`'s default `Python-urllib/x.y` gets 403 at okemily.com, so
  DEADWEIGHT's registry client could never have reached IDUNA from a script. `rl_registry.py` now sends its own User-Agent.
  `DEADWEIGHT/training/rl_registry.py` still has the bug.
- **DEADWEIGHT's registry is empty.** Its README says six smoke checkpoints were pushed in September, but
  `GET /api/v1/game-checkpoints/deadweight` returns `[]` on the current box. The registry data did not survive the move to Vultr.
