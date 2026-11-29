#!/usr/bin/env python3
"""MaskablePPO checkpoint -> BPMW v1 weights blob (core/policy_net.h), the file a D2 bot packs with.

The actor is exported as is: mlp_extractor.policy_net (Linear+Tanh ...) then action_net (Linear). The value net is not needed to act.
  python3 d2_export.py CHECKPOINT.zip OUT.bin [--check]   # --check: C pack (libdw2.so) == torch greedy pack"""
import struct
import sys


def actor_layers(model):
    import torch.nn as nn
    mods = list(model.policy.mlp_extractor.policy_net)
    layers = []
    for i, m in enumerate(mods):
        if isinstance(m, nn.Linear):
            act = 1 if i + 1 < len(mods) and isinstance(mods[i + 1], nn.Tanh) else 0
            if act == 0 and i + 1 < len(mods): raise ValueError(f"unsupported activation {type(mods[i + 1]).__name__}")
            layers.append((m, act))
    layers.append((model.policy.action_net, 0))
    return layers


def export_weights(model, path):
    layers = actor_layers(model)
    out = bytearray(b"BPMW" + struct.pack("<II", 1, len(layers)))
    for lin, act in layers: out += struct.pack("<IIB", lin.in_features, lin.out_features, act)
    for lin, _ in layers:
        w = lin.weight.detach().cpu().float().numpy(); b = lin.bias.detach().cpu().float().numpy()
        out += w.astype("<f4").tobytes(order="C") + b.astype("<f4").tobytes()
    with open(path, "wb") as f: f.write(out)
    return bytes(out)


def check(model, blob):
    """the C pack and the torch greedy pack place the same parts"""
    import d2_native as N
    import d2_train as T
    c = N.policy_pack(blob)
    p = T.offline_pack(T.model_policy(model, deterministic=True))
    return c.parts == p.parts, c.parts, p.parts


if __name__ == "__main__":
    from sb3_contrib import MaskablePPO
    m = MaskablePPO.load(sys.argv[1], device="cpu")
    blob = export_weights(m, sys.argv[2])
    print(f"wrote {len(blob)} bytes")
    if "--check" in sys.argv:
        ok, c, p = check(m, blob)
        print("C == torch:", ok, len(c), "parts")
        sys.exit(0 if ok else 1)
