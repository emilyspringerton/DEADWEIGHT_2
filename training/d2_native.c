/* build/libdw2.so -- the real D2 core for the trainer (training/d2_native.py, ctypes): a local mirror of the ship being packed, the hand-written
 * features and action mask of core/policy_features.h, and the bot pool's ships (default + heuristic) as league opponents. The server stays the
 * authority on every PLACE; this mirror only lets the policy see and mask without a round trip. */
#include "../core/policy_net.h"
#include "../apps/bot/loadouts.h"
#include "../apps/bot/heuristic_loadouts.h"
#include <stddef.h>

int d2n_ship_size(void) { return (int)sizeof(Dw2Ship); }
int d2n_feat_dim(void) { return DW2_FEAT_DIM; }
int d2n_act_dim(void) { return DW2_ACT_DIM; }
void d2n_ship_init(Dw2Ship *s) { dw2_ship_init(s); }
int d2n_place(Dw2Ship *s, int item, int row, int col, int rot) { return dw2_ship_place(s, item, row, col, rot); }
void d2n_features(const Dw2Ship *s, const Dw2Ship *ref, float *out) { dw2_features(s, ref, out); }
int d2n_mask(const Dw2Ship *s, unsigned char *mask) { return dw2_action_mask(s, mask); }
int d2n_ship_parts(const Dw2Ship *s) { return s->placement_n; }
void d2n_ship_part(const Dw2Ship *s, int i, int *o) { const Dw2Placement *p = &s->placements[i]; o[0] = p->item_id; o[1] = p->anchor_row; o[2] = p->anchor_col; o[3] = p->rotation; }
int d2n_cost(const Dw2Ship *s) { return s->cost; }
int d2n_weight(const Dw2Ship *s) { return s->weight; }

int d2n_pool_count(void) { return DW2_BOT_LOADOUT_COUNT + DW2_BOT_HEURISTIC_COUNT; }
static const Dw2BotLoadout *pool(int k) { return k < DW2_BOT_LOADOUT_COUNT ? &dw2_bot_loadouts[k] : &dw2_bot_heuristic_loadouts[k - DW2_BOT_LOADOUT_COUNT]; }
int d2n_pool_n(int k) { return pool(k)->n; }
void d2n_pool_op(int k, int i, int *out4) { const Dw2BotOp *o = &pool(k)->op[i]; out4[0] = o->item; out4[1] = o->row; out4[2] = o->col; out4[3] = o->rot; }

/* the fight, offline: 1 a wins, 0 b wins, 2 tie (the same encoding as MATCH_END's result, from a's side); *hull_a / *hull_b at the end */
int d2n_duel(const Dw2Ship *a0, const Dw2Ship *b0, float *hull_a, float *hull_b) {
    Dw2Ship a = *a0, b = *b0;
    a.idx = 0; b.idx = 1;
    dw2_ship_start_combat(&a); dw2_ship_start_combat(&b);
    int t = 0; Dw2MatchResult r = DW2_RESULT_ONGOING;
    while (r == DW2_RESULT_ONGOING) { dw2_match_tick(&a, &b, t, NULL); t++; r = dw2_match_result(&a, &b, t); }
    if (hull_a) *hull_a = a.hull_pct;
    if (hull_b) *hull_b = b.hull_pct;
    return r == DW2_RESULT_SELF_WIN ? 1 : r == DW2_RESULT_TIE ? 2 : 0;
}

/* packs with a BPMW policy blob (core/policy_net.h) against the reference heuristic build; returns parts placed, -1 on a bad blob */
int d2n_policy_pack(const unsigned char *blob, int len, Dw2Ship *out) {
    Dw2PolicyNet net;
    if (dw2_policy_load(&net, blob, (size_t)len) != 0) return -1;
    Dw2Ship ref; dw2_ship_init(&ref);
    const Dw2BotLoadout *lo = pool(DW2_BOT_LOADOUT_COUNT);
    for (int i = 0; i < lo->n; i++) dw2_ship_place(&ref, lo->op[i].item, lo->op[i].row, lo->op[i].col, lo->op[i].rot);
    dw2_policy_pack(&net, &ref, out);
    dw2_policy_free(&net);
    return out->placement_n;
}
