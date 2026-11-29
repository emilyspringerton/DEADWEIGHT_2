#!/usr/bin/env bash
# Installs (or updates) the D2 training league on the games box as the systemd service d2-train. Run from a DEADWEIGHT_2 checkout:
#   git archive HEAD | ssh root@play.okemily.com 'rm -rf /srv/d2-train/src && mkdir -p /srv/d2-train/src && tar -x -C /srv/d2-train/src'
#   ssh root@play.okemily.com 'bash /srv/d2-train/src/ops/training/install.sh'
# Idempotent. The league (/srv/d2-train/league) and the venv survive updates; the service restarts on the new code and resumes
# from the IDUNA registry. See training/README.md "Running on the games box".
set -euo pipefail
R=/srv/d2-train
cd "$R/src"
CF='-std=c99 -Wall -Wextra -Werror -Icore -DPARENA_NO_GRAPHICS -DDW2_VERSION="train"'
CS="core/cannon.c core/parena_runtime.c cannon/cannon_decision_gen.c"
mkdir -p build
gcc $CF -O2 -Iapps/server core/items.c core/combat.c core/round.c core/protocol.c core/http.c core/iduna.c apps/server/main.c $CS \
    -o build/dw2_server -lpthread -lm
gcc $CF -O2 -shared -fPIC core/items.c core/combat.c core/round.c core/policy_features.c core/policy_net.c training/d2_native.c $CS -o build/libdw2.so -lm
command -v python3 >/dev/null
dpkg -s python3-venv >/dev/null 2>&1 || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv; }
[ -x "$R/venv/bin/python" ] || python3 -m venv "$R/venv"
"$R/venv/bin/pip" install -q --upgrade pip
"$R/venv/bin/pip" install -q torch --index-url https://download.pytorch.org/whl/cpu
"$R/venv/bin/pip" install -q sb3-contrib gymnasium numpy
(cd training && "$R/venv/bin/python" -m unittest discover -p "test_*.py")
mkdir -p "$R/league"
install -m 644 ops/training/d2-train.service /etc/systemd/system/d2-train.service
systemctl daemon-reload
systemctl enable d2-train >/dev/null
systemctl restart d2-train
systemctl --no-pager --lines=0 status d2-train | head -3
