#!/usr/bin/env bash
# Clean build + test for DEADWEIGHT_2. Usage: scripts/build.sh [--windows]
# Needs libsdl2-dev (pkg-config sdl2) for the debug shell; the headless core-loop tests and
# dw2_server have no SDL dependency at all. Anything that fails stops the script (set -e),
# matching DEADWEIGHT's own scripts/build.sh convention.
# DW2_VERSION (env var, default 0.0.0-dev) stamps into every binary via -DDW2_VERSION; only
# apps/server/main.c (version.h) actually reads it today (dw2_server --version), same "define it
# globally, only some binaries consume it" convention as DEADWEIGHT's own DW_VERSION.
# --windows: cross-builds dw2_client.exe via mingw (x86_64-w64-mingw32-gcc), matching DEADWEIGHT's
# own scripts/build.sh --windows convention (EMILY/BACKLOG.md SECTION 551 follow-up, founder
# real-time 2026-09-25: "can we add windows client to deadweight 2 artifact releases"). Needs
# mingw-w64 and an SDL2-mingw dev tree at $SDL2_MINGW (default ./sdl2_mingw) -- see docs/
# WINDOWS_CLIENT_BUILD.md. Unlike DEADWEIGHT's own dw_gui.exe, no mbedTLS/TLS cross-build is
# needed: D2's core/http.h is plain-HTTP-only (no PARENA_WITH_TLS anywhere in this repo), so the
# Windows client links only -lws2_32 (winsock, via core/net.h's existing _WIN32 shim -- ported
# from DEADWEIGHT already Windows-ready) and SDL2 itself.
set -euo pipefail
cd "$(dirname "$0")/.."
ARGS=" $* "
VERSION="${DW2_VERSION:-0.0.0-dev}"
CFLAGS_BASE="-std=c99 -Wall -Wextra -Werror -Icore -DPARENA_NO_GRAPHICS -DDW2_VERSION=\"$VERSION\""
# PARENA_NO_GRAPHICS: core/parena_runtime.h's own documented escape hatch (see docs/
# LO_CANNON_PROGRAMMING.md) -- D2's cannon decision functions are pure base4 I32 logic with zero
# graphics surface, so this skips the SDL2/SDL2_ttf include core/combat.c would otherwise pull in
# via core/cannon.c, keeping dw2_server/test_core_loop genuinely SDL-free.
CANNON_SRC="core/cannon.c core/parena_runtime.c cannon/cannon_decision_gen.c"
rm -rf build && mkdir -p build

echo "== C: core-loop tests (ASan+UBSan) =="
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    tests/test_core_loop.c core/items.c core/combat.c core/dummy.c core/round.c core/protocol.c $CANNON_SRC -o build/test_core_loop
./build/test_core_loop

echo "== GUI: local debug shell (SDL2) + headless selftest =="
command -v pkg-config >/dev/null && pkg-config --exists sdl2 || { echo "needs libsdl2-dev (pkg-config sdl2)"; exit 1; }
gcc $CFLAGS_BASE -O2 $(pkg-config --cflags sdl2) \
    apps/local/main.c core/items.c core/combat.c core/dummy.c $CANNON_SRC $(pkg-config --libs sdl2) \
    -o build/dw2_local
./build/dw2_local --selftest

echo "== D2: dw2_server + headless wire-protocol smoke test (ASan+UBSan) =="
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all -Iapps/server \
    core/items.c core/combat.c core/round.c core/protocol.c core/http.c core/iduna.c apps/server/main.c $CANNON_SRC \
    -o build/dw2_server -lpthread -lm
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    core/protocol.c core/round.c core/combat.c core/items.c tools/dw2_test_client.c $CANNON_SRC -o build/dw2_test_client

DW2_TEST_PORT=17800
./build/dw2_server --port "$DW2_TEST_PORT" --human-wait-ms 0 --no-auth --fast-forward --pack-ms 3000 --tick-ms 20 --verbose \
    > build/dw2_server_smoketest.log 2>&1 &
DW2_SRV_PID=$!
trap 'kill "$DW2_SRV_PID" 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do ss -ltn 2>/dev/null | grep -q ":$DW2_TEST_PORT " && break; sleep 0.1; done

# A Generator feeding a Pulse Laser (a laser cannot be dodged, and an empty ship is the lightest there is, so it would dodge half of any slugs) vs an
# empty grid -- proves a real, full server-authoritative match resolves through the actual TCP wire
# protocol (not a shortcut), same "run it for real" discipline --selftest already established for
# the local core loop. Neither client scripts a --round-call, so every round-break (core/round.h,
# EMILY/BACKLOG.md SECTION 548) now happening mid-match grades DW2_GRADE_NONE for both sides --
# fully neutral (dmg_mult stays 1.0 throughout) -- so the ORIGINAL hand-derived 21-tick result is
# byte-identical to before the round-break redesign; --timeout-ms is bumped (15000 -> 20000) purely
# because each of the 4 round-breaks before tick 21 now adds a real ~1200ms wall-clock wait with no
# caller (DW2_ROUND_BUDGET_MS), not because the combat math itself changed.
./build/dw2_test_client --port "$DW2_TEST_PORT" --name SmokeA --timeout-ms 30000 \
    --place 0,0,0,0 --place 7,0,1,0 > build/dw2_smoke_a.log &
CLIENT_A_PID=$!
./build/dw2_test_client --port "$DW2_TEST_PORT" --name SmokeB --timeout-ms 30000 > build/dw2_smoke_b.log &
CLIENT_B_PID=$!
wait "$CLIENT_A_PID"; wait "$CLIENT_B_PID"
kill "$DW2_SRV_PID" 2>/dev/null || true; trap - EXIT

grep -q "^MATCH_END result=1 reason=0" build/dw2_smoke_a.log || { echo "smoke test FAILED: expected loadout (A) to win on hull, see build/dw2_smoke_a.log"; cat build/dw2_smoke_a.log; exit 1; }
grep -q "^MATCH_END result=0 reason=0" build/dw2_smoke_b.log || { echo "smoke test FAILED: expected empty grid (B) to lose on hull, see build/dw2_smoke_b.log"; cat build/dw2_smoke_b.log; exit 1; }
echo "dw2_server smoke test: A (real loadout) beat B (empty grid) on hull, as hand-derived"

echo "== D2: round-break mini-game -- comeback smoke test (ASan+UBSan) =="
# Proves the actual claim of EMILY/BACKLOG.md SECTION 548 end to end over the real wire protocol, not just in the pure-logic unit tests above:
# a single well-timed Overcharge call changes the outcome of a real match. A (Generator -> Pulse Laser) is fed 10 W, so its laser fires every second
# for 7 x DW2_HULL_FACTOR = 3.5 hull into B's empty lane; B is an empty ship that never fires back. Left alone that is 29 shots and B is dead at tick 29
# (the smoke test above). Scripting A to call Overcharge at round-break #2 (after tick 10) and sleeping for the server-given target_ms grades it
# PERFECT. A is AHEAD at the break (core/round.h's catch-up lever: a win by the leader is worth only 40% of its bonus), so its next round of ticks
# (11-15) deals x1.2, not x1.5, and the hand-derived timeline is:
#   ticks 1-10     3.5 each             B 100 -> 65
#   ticks 11-15    4.2 each (x1.2)      B 44
#   ticks 16-25    3.5 each (neutral)   B 9
#   ticks 26, 27   3.5 each             B 2
#   tick 28        3.5                  B dead
# -> A wins on hull at tick 28, one tick earlier than the untouched baseline (tick 29).
# The duel is off in the shipped server (DW2_ROUND_BREAKS 0, core/round.h); this test builds its own
# server with it switched back on so the mini-game code stays covered.
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all -Iapps/server -DDW2_ROUND_BREAKS=1 \
    core/items.c core/combat.c core/round.c core/protocol.c core/http.c core/iduna.c apps/server/main.c $CANNON_SRC \
    -o build/dw2_server_rb -lpthread -lm
DW2_TEST_PORT3=17802
./build/dw2_server_rb --port "$DW2_TEST_PORT3" --human-wait-ms 0 --no-auth --fast-forward --pack-ms 3000 --tick-ms 20 --verbose \
    > build/dw2_server_round_smoketest.log 2>&1 &
DW2_SRV3_PID=$!
trap 'kill "$DW2_SRV3_PID" 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do ss -ltn 2>/dev/null | grep -q ":$DW2_TEST_PORT3 " && break; sleep 0.1; done

./build/dw2_test_client --port "$DW2_TEST_PORT3" --name RoundA --timeout-ms 30000 \
    --place 0,0,0,0 --place 7,0,1,0 --round-call 2:overcharge > build/dw2_round_a.log &
ROUND_A_PID=$!
./build/dw2_test_client --port "$DW2_TEST_PORT3" --name RoundB --timeout-ms 30000 > build/dw2_round_b.log &
ROUND_B_PID=$!
wait "$ROUND_A_PID"; wait "$ROUND_B_PID"
kill "$DW2_SRV3_PID" 2>/dev/null || true; trap - EXIT

grep -q "^ROUND_CALL round=2 call=overcharge" build/dw2_round_a.log || { echo "round smoke test FAILED: A never sent its scripted round-2 Overcharge call, see build/dw2_round_a.log"; cat build/dw2_round_a.log; exit 1; }
grep -q "^ROUND_RESULT your_call=0 your_grade=3" build/dw2_round_a.log || { echo "round smoke test FAILED: A's round-2 Overcharge call wasn't graded PERFECT (timing landed outside the window), see build/dw2_round_a.log"; cat build/dw2_round_a.log; exit 1; }
grep -q "^MATCH_END result=1 reason=0 ticks=28" build/dw2_round_a.log || { echo "round smoke test FAILED: expected A to win on hull at tick 28 (see comment above for the hand-derived math), see build/dw2_round_a.log"; cat build/dw2_round_a.log; exit 1; }
grep -q "^MATCH_END result=0 reason=0 ticks=28" build/dw2_round_b.log || { echo "round smoke test FAILED: expected B to lose on hull at tick 28, see build/dw2_round_b.log"; cat build/dw2_round_b.log; exit 1; }
echo "round-break smoke test: A's single well-timed Overcharge call won the match at tick 28 instead of 29, as hand-derived"

echo "== D2: dw2_client (real interactive client) + headless wire-protocol smoke test (ASan+UBSan) =="
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all $(pkg-config --cflags sdl2) \
    core/items.c core/combat.c core/round.c core/protocol.c core/http.c core/iduna.c apps/client/main.c $CANNON_SRC \
    $(pkg-config --libs sdl2) -o build/dw2_client

DW2_TEST_PORT2=17801
./build/dw2_server --port "$DW2_TEST_PORT2" --human-wait-ms 0 --no-auth --fast-forward --pack-ms 3000 --tick-ms 20 --verbose \
    > build/dw2_server_d3_smoketest.log 2>&1 &
DW2_SRV2_PID=$!
trap 'kill "$DW2_SRV2_PID" 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do ss -ltn 2>/dev/null | grep -q ":$DW2_TEST_PORT2 " && break; sleep 0.1; done

# --selftest drives the exact same try_place/try_cut/send_ready code paths interactive play uses,
# just auto-scripted, through the real SDL render path (SDL_VIDEODRIVER=dummy, set internally by
# the binary itself -- same convention as apps/local/main.c's own --selftest). Same A-beats-empty-
# grid shape as the D2 smoke test above, but this time proving the real client binary itself (not
# tools/dw2_test_client.c) can complete a full match end to end. --selftest never presses O/B during
# a round-break (see apps/client/main.c's own comment), same neutral no-op default as the smoke
# test above, so the 21-tick result is unaffected; --timeout-ms bumped for the same real added
# round-break wall-clock time (DW2_ROUND_BUDGET_MS x 4 breaks before tick 21).
./build/dw2_client --host 127.0.0.1 --port "$DW2_TEST_PORT2" --name ClientA --selftest --timeout-ms 30000 > build/dw2_client_a.log &
CLIENT2_A_PID=$!
./build/dw2_client --host 127.0.0.1 --port "$DW2_TEST_PORT2" --name ClientB --selftest --empty-grid --timeout-ms 30000 > build/dw2_client_b.log &
CLIENT2_B_PID=$!
wait "$CLIENT2_A_PID"; wait "$CLIENT2_B_PID"
kill "$DW2_SRV2_PID" 2>/dev/null || true; trap - EXIT

grep -q "^MATCH_END result=1 reason=0" build/dw2_client_a.log || { echo "D2 client smoke test FAILED: expected dw2_client A (real loadout) to win on hull, see build/dw2_client_a.log"; cat build/dw2_client_a.log; exit 1; }
grep -q "^MATCH_END result=0 reason=0" build/dw2_client_b.log || { echo "D2 client smoke test FAILED: expected dw2_client B (empty grid) to lose on hull, see build/dw2_client_b.log"; cat build/dw2_client_b.log; exit 1; }
echo "dw2_client smoke test: a real interactive-client-shaped binary completed a full match over the actual wire protocol"

echo "== D2: dw2_bot (the bot pool) + a human-vs-bot match over the real wire protocol (ASan+UBSan) =="
# The bots are protocol clients (kind=BOT) of the same dw2_server: pairing is the server's own rule (a human always gets the
# oldest waiting bot). tools/dw2_loadout_search.c generated apps/bot/loadouts.h from the real combat core; the first run here
# also re-checks that every committed loadout is legal against that core, so a rules change can't leave the bot a broken ship.
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    apps/bot/main.c core/protocol.c core/items.c core/combat.c core/round.c core/policy_features.c core/policy_net.c core/cannon.c core/parena_runtime.c cannon/cannon_decision_gen.c -o build/dw2_bot -lm
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    tests/test_bot_loadouts.c core/items.c core/combat.c core/round.c $CANNON_SRC -o build/test_bot_loadouts
./build/test_bot_loadouts
DW2_TEST_PORT4=17803
./build/dw2_server --port "$DW2_TEST_PORT4" --human-wait-ms 0 --no-auth --fast-forward --pack-ms 6000 --tick-ms 20 --verbose \
    > build/dw2_server_bot_smoketest.log 2>&1 &
DW2_SRV4_PID=$!
trap 'kill "$DW2_SRV4_PID" "${DW2_BOT_PID:-}" 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do ss -ltn 2>/dev/null | grep -q ":$DW2_TEST_PORT4 " && break; sleep 0.1; done
./build/dw2_bot --port "$DW2_TEST_PORT4" --count 2 --verbose > build/dw2_bot.log 2>&1 &
DW2_BOT_PID=$!
sleep 1
# a human with a real loadout is paired with the oldest waiting bot and a full match resolves
./build/dw2_test_client --port "$DW2_TEST_PORT4" --name HumanVsBot --timeout-ms 30000 \
    --place 0,0,0,0 --place 7,0,1,0 > build/dw2_human_vs_bot.log
kill "$DW2_BOT_PID" "$DW2_SRV4_PID" 2>/dev/null || true; trap - EXIT
grep -q "^MATCH_FOUND .* opp=.* Bot pack_ms" build/dw2_human_vs_bot.log || { echo "bot smoke test FAILED: the human was not paired with a bot, see build/dw2_human_vs_bot.log"; cat build/dw2_human_vs_bot.log; exit 1; }
grep -q "^MATCH_END" build/dw2_human_vs_bot.log || { echo "bot smoke test FAILED: no MATCH_END, see build/dw2_human_vs_bot.log"; cat build/dw2_human_vs_bot.log; exit 1; }
grep -q "round [0-9]*: \(overcharge\|brace\)" build/dw2_bot.log && { echo "bot smoke test FAILED: a round break opened, but the duel is off (DW2_ROUND_BREAKS 0)"; cat build/dw2_bot.log; exit 1; }
echo "dw2_bot smoke test: a human was paired with a bot and the match resolved straight through, no round breaks"

# --policy-file: the learned packer (core/policy_net.h). A tiny deterministic test blob; the human must meet that ship, not a pool ship.
gcc $CFLAGS_BASE -O2 -shared -fPIC core/items.c core/combat.c core/round.c core/policy_features.c core/policy_net.c training/d2_native.c $CANNON_SRC \
    -o build/libdw2.so -lm
python3 training/make_test_policy.py build/test_policy.bin
EXPECT_PARTS=$(python3 -c "import sys; sys.path.insert(0, 'training'); import d2_native as N; print(len(N.policy_pack(open('build/test_policy.bin','rb').read()).parts))")
./build/dw2_server --port "$DW2_TEST_PORT4" --human-wait-ms 0 --no-auth --fast-forward --pack-ms 6000 --tick-ms 20 > build/dw2_server_policy.log 2>&1 &
DW2_SRV4_PID=$!
trap 'kill "$DW2_SRV4_PID" "${DW2_BOT_PID:-}" 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do ss -ltn 2>/dev/null | grep -q ":$DW2_TEST_PORT4 " && break; sleep 0.1; done
./build/dw2_bot --port "$DW2_TEST_PORT4" --count 1 --policy-file build/test_policy.bin > build/dw2_bot_policy.log 2>&1 &
DW2_BOT_PID=$!
sleep 1
./build/dw2_test_client --port "$DW2_TEST_PORT4" --name HumanVsPolicy --timeout-ms 30000 --place 0,0,0,0 > build/dw2_human_vs_policy.log
kill "$DW2_BOT_PID" "$DW2_SRV4_PID" 2>/dev/null || true; trap - EXIT
grep -q "policy build/test_policy.bin loaded: $EXPECT_PARTS parts" build/dw2_bot_policy.log || { echo "policy bot FAILED to load the blob"; cat build/dw2_bot_policy.log; exit 1; }
grep -q "^OPP_SHIP n=$EXPECT_PARTS\$" build/dw2_human_vs_policy.log || { echo "policy bot FAILED: the human did not meet the policy's $EXPECT_PARTS-part ship"; cat build/dw2_human_vs_policy.log; exit 1; }
grep -q "^MATCH_END" build/dw2_human_vs_policy.log || { echo "policy bot FAILED: no MATCH_END"; exit 1; }
echo "dw2_bot --policy-file: the human met the policy's $EXPECT_PARTS-part ship and the match resolved"

echo "== D2: cannon programming -- HOLD branch, live dw2_ship_tick integration (ASan+UBSan) =="
# Standalone from test_core_loop: only one compiled LO decision program can be linked into a given
# binary at a time (both cannon/*_gen.c files define the real `lo_program` symbol) -- this binary
# links cannon_bank_on_safe_lead_gen.c specifically to exercise DW2_CANNON_HOLD for real, live,
# through the actual dw2_ship_tick call path (not the shipped, always-fire default). See
# tests/test_cannon_hold.c and docs/LO_CANNON_PROGRAMMING.md.
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    tests/test_cannon_hold.c core/items.c core/combat.c core/cannon.c core/parena_runtime.c \
    cannon/cannon_bank_on_safe_lead_gen.c -o build/test_cannon_hold
./build/test_cannon_hold

echo "== D2: cannon programming -- a second, real LO decision program (ASan+UBSan) =="
# Proves the LO->.prn->PARENA->C pipeline isn't a one-off: cannon_bank_on_safe_lead.llll is a
# genuinely different compiled program from the live cannon_decision.llll (docs/
# LO_CANNON_PROGRAMMING.md), not wired into any real match -- see tools/dw2_cannon_demo.c.
gcc $CFLAGS_BASE -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    tools/dw2_cannon_demo.c core/parena_runtime.c cannon/cannon_bank_on_safe_lead_gen.c \
    -o build/dw2_cannon_demo
./build/dw2_cannon_demo

echo "== D2: training pipeline -- libdw2.so (hand-written policy features) + league/env tests against the real server =="
(cd training && python3 -m unittest discover -p "test_*.py")

if [[ "$ARGS" == *" --windows "* ]]; then
  echo "== D2: Windows cross-build (mingw) -- dw2_client.exe =="
  SDLW="${SDL2_MINGW:-./sdl2_mingw}"
  if [ ! -d "$SDLW/include/SDL2" ]; then
    echo "needs an SDL2-mingw dev tree at $SDLW (or set SDL2_MINGW); see docs/WINDOWS_CLIENT_BUILD.md"
    exit 1
  fi
  x86_64-w64-mingw32-gcc $CFLAGS_BASE -O2 -I"$SDLW/include" -I"$SDLW/include/SDL2" \
      apps/client/main.c core/items.c core/combat.c core/round.c core/protocol.c core/http.c core/iduna.c $CANNON_SRC \
      -o build/dw2_client.exe \
      -L"$SDLW/lib" -lmingw32 -lSDL2 -lws2_32 -mwindows
  file build/dw2_client.exe | grep -q PE32
  echo "dw2_client.exe: $(file build/dw2_client.exe)"
fi

echo "BUILD CLEAN"
