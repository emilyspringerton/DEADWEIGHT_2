/* DEADWEIGHT_2 learned packer (policy_net.h). */
#include "policy_net.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t rd32(const unsigned char *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }

int dw2_policy_load(Dw2PolicyNet *net, const unsigned char *blob, size_t len) {
    memset(net, 0, sizeof *net);
    if (len < 12 || memcmp(blob, "BPMW", 4) != 0 || rd32(blob + 4) != 1) return -1;
    uint32_t n = rd32(blob + 8);
    if (n < 1 || n > DW2_NET_MAX_LAYERS || len < 12 + 9 * (size_t)n) return -1;
    size_t cur = 12, floats = 0;
    for (uint32_t i = 0; i < n; i++, cur += 9) {
        uint32_t in = rd32(blob + cur), out = rd32(blob + cur + 4); unsigned char act = blob[cur + 8];
        if (in < 1 || out < 1 || in > DW2_NET_MAX_WIDTH || out > DW2_NET_MAX_WIDTH || act > 1) return -1;
        if (i > 0 && (int)in != net->out[i - 1]) return -1;
        net->in[i] = (int)in; net->out[i] = (int)out; net->act[i] = act;
        floats += (size_t)in * out + out;
    }
    if (net->in[0] != DW2_FEAT_DIM || net->out[n - 1] != DW2_ACT_DIM || net->act[n - 1] != 0) return -1;
    if (len != cur + 4 * floats) return -1;
    net->store = (float *)malloc(4 * floats);
    if (!net->store) return -1;
    for (size_t k = 0; k < floats; k++) { uint32_t u = rd32(blob + cur + 4 * k); memcpy(&net->store[k], &u, 4); }
    float *p = net->store;
    for (uint32_t i = 0; i < n; i++) { net->w[i] = p; p += (size_t)net->in[i] * net->out[i]; net->b[i] = p; p += net->out[i]; }
    net->n = (int)n;
    return 0;
}

int dw2_policy_load_file(Dw2PolicyNet *net, const char *path) {
    memset(net, 0, sizeof *net);
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return -1; }
    long sz = ftell(f);
    if (sz <= 0 || sz > 64L * 1024 * 1024) { fclose(f); return -1; }
    rewind(f);
    unsigned char *buf = (unsigned char *)malloc((size_t)sz);
    if (!buf) { fclose(f); return -1; }
    size_t got = fread(buf, 1, (size_t)sz, f);
    fclose(f);
    int rc = got == (size_t)sz ? dw2_policy_load(net, buf, got) : -1;
    free(buf);
    return rc;
}

void dw2_policy_free(Dw2PolicyNet *net) { free(net->store); memset(net, 0, sizeof *net); }

int dw2_policy_act(const Dw2PolicyNet *net, const float *obs, const unsigned char *mask) {
    static float a[DW2_NET_MAX_WIDTH], b[DW2_NET_MAX_WIDTH];
    const float *x = obs; float *y = a;
    for (int l = 0; l < net->n; l++) {
        const float *w = net->w[l];
        for (int o = 0; o < net->out[l]; o++) {
            float s = net->b[l][o];
            const float *row = w + (size_t)o * net->in[l];
            for (int i = 0; i < net->in[l]; i++) s += row[i] * x[i];
            y[o] = net->act[l] ? tanhf(s) : s;
        }
        x = y; y = (y == a) ? b : a;
    }
    int best = DW2_ACT_READY; float bv = -INFINITY;
    for (int k = 0; k < DW2_ACT_DIM; k++) if (mask[k] && x[k] > bv) { bv = x[k]; best = k; }
    return best;
}

void dw2_policy_pack(const Dw2PolicyNet *net, const Dw2Ship *ref, Dw2Ship *out) {
    static float obs[DW2_FEAT_DIM];
    static unsigned char mask[DW2_ACT_DIM];
    dw2_ship_init(out);
    for (int step = 0; step < DW2_MAX_PLACEMENTS; step++) {
        if (dw2_action_mask(out, mask) == 0) break;
        dw2_features(out, ref, obs);
        int a = dw2_policy_act(net, obs, mask);
        if (a == DW2_ACT_READY) break;
        Dw2Action x = dw2_action_decode(a);
        if (dw2_ship_place(out, x.item, x.row, x.col, x.rot) < 0) break;
    }
}
