/* DEADWEIGHT_2 hand-written policy features + the packing action space -- what a learned packer sees and what it may do.
 *
 * A D2 player makes one kind of decision: where to put the next part (packing is secret; the fight then plays itself). So a policy is a packer:
 * one step = one PLACE (item x anchor row x anchor col x rotation) or READY. The observation is the ship packed so far, described by hand-written
 * features computed with the real combat core (no learned encoder, no Python port of the rules to drift out of parity):
 *
 *   GLOBAL (16)   budget left (credits, tons), free cells, parts, dodge, weapon count, the share of weapons that actually get power, three probe
 *                 fights (see below), heat, Back-EMF burn, Titanium-boosted weapons, structure, and whether a reference ship was given
 *   ROLES  (17)   how many cells of each Dw2Role the ship carries
 *   LANES  (6x9)  per column: lasers / rails / cannons, lasers with a clear lane, shots it takes a laser / rail / cannon to open it, cells, HP
 *   CELLS  (36x6) per cell: occupied, then its class (power / weapon / armor / support) and whether power reaches it in the probe fight
 *
 * The probes are real fights on copies of the ship: 30 s against an empty ship (raw firepower: how much hull it takes off, and how soon the
 * first shot lands) and, when `ref` is given, a full match against that ship (its own hull at the end and the result), so the features carry
 * what the circuit really does rather than what it looks like.
 *
 * Same features, same order, in the trainer (training/d2_native.py, through build/libdw2.so) and in any C bot that runs a learned policy. */
#ifndef DW2_POLICY_FEATURES_H
#define DW2_POLICY_FEATURES_H
#include "combat.h"

#define DW2_FEAT_GLOBAL 16
#define DW2_FEAT_ROLES 17
#define DW2_FEAT_LANE 9
#define DW2_FEAT_CELL 6
#define DW2_FEAT_DIM (DW2_FEAT_GLOBAL + DW2_FEAT_ROLES + DW2_GRID_W * DW2_FEAT_LANE + DW2_GRID_CELLS * DW2_FEAT_CELL)   /* 303 */

/* action a < DW2_ACT_PLACES: PLACE item = a / 144, anchor row = a / 24 % 6, anchor col = a / 4 % 6, rotation = a % 4; a == DW2_ACT_READY: READY */
#define DW2_ACT_PLACES (DW2_ITEM_COUNT * DW2_GRID_H * DW2_GRID_W * 4)   /* 3456 */
#define DW2_ACT_READY DW2_ACT_PLACES
#define DW2_ACT_DIM (DW2_ACT_PLACES + 1)

typedef struct { int item, row, col, rot; } Dw2Action;
Dw2Action dw2_action_decode(int a);
int dw2_action_encode(int item, int row, int col, int rot);

/* out[DW2_FEAT_DIM], every value in [0, 1]. `s` is a ship being packed (not started); ref may be NULL. */
void dw2_features(const Dw2Ship *s, const Dw2Ship *ref, float *out);
/* mask[DW2_ACT_DIM]: 1 where the action is legal now. READY is always legal. Returns how many PLACE actions are legal. */
int dw2_action_mask(const Dw2Ship *s, unsigned char *mask);

#endif
