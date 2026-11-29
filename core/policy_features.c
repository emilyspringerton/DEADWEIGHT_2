/* DEADWEIGHT_2 hand-written policy features + packing action mask (policy_features.h). */
#include "policy_features.h"
#include <string.h>

Dw2Action dw2_action_decode(int a) {
    Dw2Action r = { a / 144, a / 24 % 6, a / 4 % 6, a % 4 };
    return r;
}
int dw2_action_encode(int item, int row, int col, int rot) { return ((item * 6 + row) * 6 + col) * 4 + rot; }

static float clamp01(float v) { return v < 0.0f ? 0.0f : v > 1.0f ? 1.0f : v; }
static int popcount64(dw2_mask m) { int n = 0; while (m) { m &= m - 1; n++; } return n; }

enum { CLS_POWER = 0, CLS_WEAPON, CLS_ARMOR, CLS_SUPPORT };
static int role_class(int role) {
    switch (role) {
    case DW2_ROLE_GENERATOR: case DW2_ROLE_CONDUCTOR: case DW2_ROLE_SPLITTER: case DW2_ROLE_AMPLIFIER: case DW2_ROLE_RESISTOR:
    case DW2_ROLE_CAPACITOR: case DW2_ROLE_BATTERY: case DW2_ROLE_TRANSISTOR: case DW2_ROLE_DELAYER: return CLS_POWER;
    case DW2_ROLE_WEAPON: return CLS_WEAPON;
    case DW2_ROLE_MENDER: case DW2_ROLE_AEGIS: case DW2_ROLE_COOLANT: case DW2_ROLE_BIOMASS: return CLS_SUPPORT;
    default: return CLS_ARMOR;   /* armor plates and plain bodies (Titanium, Aether Ore, ...) */
    }
}

static float max_part_hp(void) {
    static float m = 0.0f;
    if (m <= 0.0f) for (int i = 0; i < DW2_ITEM_COUNT; i++) if ((float)dw2_catalog[i].hp > m) m = (float)dw2_catalog[i].hp;
    return m;
}

/* the cell a weapon placement fires from (its WEAPON-role cell), -1 if it is not a weapon */
static int weapon_cell(const Dw2Placement *pl) {
    if (pl->item_id < 0 || dw2_weapon_stats(pl->item_id).threshold <= 0.0f) return -1;
    for (int c = 0; c < pl->cell_n; c++)
        if (pl->cells[c].in_bounds && pl->cells[c].role == DW2_ROLE_WEAPON) return dw2_cell(pl->cells[c].row, pl->cells[c].col);
    for (int c = 0; c < pl->cell_n; c++) if (pl->cells[c].in_bounds) return dw2_cell(pl->cells[c].row, pl->cells[c].col);
    return -1;
}

void dw2_features(const Dw2Ship *s, const Dw2Ship *ref, float *out) {
    memset(out, 0, sizeof(float) * DW2_FEAT_DIM);
    float *g = out, *roles = out + DW2_FEAT_GLOBAL, *lanes = roles + DW2_FEAT_ROLES, *cells = lanes + DW2_GRID_W * DW2_FEAT_LANE;
    const float hpmax = max_part_hp();

    Dw2Ship st = *s;                       /* the ship as it would go into a fight */
    st.idx = 0;
    dw2_ship_start_combat(&st);

    /* probe 1: 30 s against an empty ship -- which weapons really fire, how soon, how hard, what power reaches, what burns */
    Dw2Ship pr = st, empty;
    dw2_ship_init(&empty); empty.idx = 1; dw2_ship_start_combat(&empty);
    int fired[DW2_MAX_PLACEMENTS] = { 0 }, first_shot = -1;
    dw2_mask powered = 0;
    for (int t = 0; t < DW2_MATCH_TIMEOUT_TICKS; t++) {
        dw2_match_tick(&pr, &empty, t, NULL);
        for (int p = 0; p < pr.placement_n; p++) if (pr.shots[p] > 0) { fired[p] = 1; if (first_shot < 0) first_shot = t; }
        if (t < 3) for (int c = 0; c < DW2_GRID_CELLS; c++) if (pr.pin[c] > 0.0f) powered |= dw2_bit(c);
        if (dw2_match_result(&pr, &empty, t + 1) != DW2_RESULT_ONGOING) break;
    }

    int weapons = 0, fed = 0, boosted = 0;
    float lane_w[DW2_GRID_W][3] = { { 0 } }, lane_clear[DW2_GRID_W] = { 0 };
    for (int p = 0; p < st.placement_n; p++) {
        const Dw2Placement *pl = &st.placements[p];
        int wc = weapon_cell(pl);
        if (wc < 0) continue;
        int kind = dw2_weapon_stats(pl->item_id).kind, lane = wc % DW2_GRID_W;
        weapons++; fed += fired[p];
        if (dw2_weapon_boost(&st, p) > 1.0f) boosted++;
        if (kind >= DW2_SHOT_LASER && kind <= DW2_SHOT_CANNON) lane_w[lane][kind - 1] += 1.0f;
        if (kind == DW2_SHOT_LASER && dw2_lane_clear_ahead(&st, wc)) lane_clear[lane] += 1.0f;
    }

    int heat = 0;
    for (int c = 0; c < DW2_GRID_CELLS; c++) if (st.cell_max[c] > 0.0f && dw2_cell_heat(&st, c) > 0) heat++;

    g[0] = clamp01((float)(DW2_BUDGET_CREDITS - s->cost) / DW2_BUDGET_CREDITS);
    g[1] = clamp01((float)(DW2_BUDGET_WEIGHT - s->weight) / DW2_BUDGET_WEIGHT);
    g[2] = clamp01((float)(DW2_GRID_CELLS - popcount64(s->grid.occupied)) / DW2_GRID_CELLS);
    g[3] = clamp01((float)s->placement_n / DW2_MAX_PLACEMENTS);
    g[4] = clamp01(st.evade_pct / DW2_EVADE_MAX);
    g[5] = clamp01((float)weapons / 12.0f);
    g[6] = weapons ? (float)fed / (float)weapons : 0.0f;
    g[7] = clamp01((100.0f - empty.hull_pct) / 100.0f);
    g[8] = first_shot < 0 ? 1.0f : clamp01((float)first_shot / DW2_MATCH_TIMEOUT_TICKS);
    g[11] = (float)heat / DW2_GRID_CELLS;
    g[12] = (float)popcount64(pr.burned) / DW2_GRID_CELLS;
    g[13] = weapons ? (float)boosted / (float)weapons : 0.0f;
    g[14] = clamp01(dw2_ship_structure_max(&st) / (hpmax * DW2_GRID_CELLS));

    /* probe 2: a full match against the reference ship, when there is one */
    if (ref) {
        Dw2Ship a = st, b = *ref;
        b.idx = 1; dw2_ship_start_combat(&b);
        int t = 0; Dw2MatchResult r = DW2_RESULT_ONGOING;
        while (r == DW2_RESULT_ONGOING) { dw2_match_tick(&a, &b, t, NULL); t++; r = dw2_match_result(&a, &b, t); }
        g[9] = clamp01(a.hull_pct / 100.0f);
        g[10] = r == DW2_RESULT_SELF_WIN ? 1.0f : r == DW2_RESULT_TIE ? 0.5f : 0.0f;
        g[15] = 1.0f;
    }

    for (int p = 0; p < st.placement_n; p++) {
        const Dw2Placement *pl = &st.placements[p];
        if (pl->item_id < 0) continue;
        for (int c = 0; c < pl->cell_n; c++) {
            if (!pl->cells[c].in_bounds) continue;
            int role = pl->cells[c].role, cell = dw2_cell(pl->cells[c].row, pl->cells[c].col);
            if (role >= 0 && role < DW2_FEAT_ROLES) roles[role] += 1.0f;
            float *f = cells + cell * DW2_FEAT_CELL;
            f[0] = 1.0f;
            f[1 + role_class(role)] = 1.0f;
        }
    }
    for (int r = 0; r < DW2_FEAT_ROLES; r++) roles[r] = clamp01(roles[r] / 8.0f);
    for (int c = 0; c < DW2_GRID_CELLS; c++) if (powered & dw2_bit(c)) cells[c * DW2_FEAT_CELL + 5] = 1.0f;

    for (int l = 0; l < DW2_GRID_W; l++) {
        float *f = lanes + l * DW2_FEAT_LANE, hp = 0.0f; int n = 0;
        for (int r = 0; r < DW2_GRID_H; r++) { int c = dw2_cell(r, l); if (st.cell_max[c] > 0.0f) { n++; hp += st.cell_max[c]; } }
        for (int k = 0; k < 3; k++) f[k] = clamp01(lane_w[l][k] / 3.0f);
        f[3] = clamp01(lane_clear[l] / 3.0f);
        for (int k = 0; k < 3; k++) f[4 + k] = clamp01((float)dw2_lane_shots_to_open(&st, l, DW2_SHOT_LASER + k) / DW2_LANE_SHOTS_MAX);
        f[7] = (float)n / DW2_GRID_H;
        f[8] = clamp01(hp / (hpmax * DW2_GRID_H));
    }
}

int dw2_action_mask(const Dw2Ship *s, unsigned char *mask) {
    int legal = 0;
    for (int a = 0; a < DW2_ACT_PLACES; a++) {
        Dw2Action x = dw2_action_decode(a);
        const Dw2ItemDef *d = &dw2_catalog[x.item];
        mask[a] = 0;
        if (s->placement_n >= DW2_MAX_PLACEMENTS || s->cost + d->cost > DW2_BUDGET_CREDITS || s->weight + d->weight > DW2_BUDGET_WEIGHT) continue;
        Dw2PlacedCell pc[DW2_MAX_ITEM_CELLS];
        dw2_mask shape = dw2_shape_cells(d->base, d->base_n, x.rot, x.row, x.col, pc);
        int inb = 1;
        for (int c = 0; c < d->base_n; c++) if (!pc[c].in_bounds) inb = 0;
        if (!inb || !dw2_grid_legal(&s->grid, shape)) continue;
        Dw2Ship t = *s;   /* the core decides the rest */
        if (dw2_ship_place(&t, x.item, x.row, x.col, x.rot) >= 0) { mask[a] = 1; legal++; }
    }
    mask[DW2_ACT_READY] = 1;
    return legal;
}
