/* DEADWEIGHT_2 learned packer: a trained policy's MLP, run in C on core/policy_features.h, so a bot packs exactly as the policy was trained.
 *
 * The weights blob is DEADWEIGHT's BPMW v1 (training/d2_train.py export_weights, uploaded as the checkpoint's weights_file to
 * IDUNA /api/v1/game-checkpoints/d2): "BPMW" u32 version=1 u32 n_layers, then per layer u32 in, u32 out, u8 act (1 tanh, 0 linear),
 * then per layer out x in float32 weights (row-major) and out float32 biases, little-endian. The first layer takes DW2_FEAT_DIM inputs
 * and the last gives DW2_ACT_DIM logits (MaskablePPO's actor: policy_net + action_net). */
#ifndef DW2_POLICY_NET_H
#define DW2_POLICY_NET_H
#include <stddef.h>
#include "policy_features.h"

#define DW2_NET_MAX_LAYERS 8
#define DW2_NET_MAX_WIDTH 4096

typedef struct {
    int n;
    int in[DW2_NET_MAX_LAYERS], out[DW2_NET_MAX_LAYERS];
    unsigned char act[DW2_NET_MAX_LAYERS];
    float *w[DW2_NET_MAX_LAYERS], *b[DW2_NET_MAX_LAYERS];
    float *store;
} Dw2PolicyNet;

/* 0 on success; -1 on a malformed blob or dimensions that do not fit the D2 features / actions. */
int dw2_policy_load(Dw2PolicyNet *net, const unsigned char *blob, size_t len);
int dw2_policy_load_file(Dw2PolicyNet *net, const char *path);
void dw2_policy_free(Dw2PolicyNet *net);
/* the legal action with the highest logit (DW2_ACT_READY if nothing else is legal) */
int dw2_policy_act(const Dw2PolicyNet *net, const float *obs, const unsigned char *mask);
/* packs a fresh ship with the policy (greedy, deterministic): features against `ref`, mask, act, until READY or nothing fits */
void dw2_policy_pack(const Dw2PolicyNet *net, const Dw2Ship *ref, Dw2Ship *out);
#endif
