#include <limits.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define DSP_EXPORT __declspec(dllexport)
#else
#define DSP_EXPORT
#endif

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define GRAIN_SIZE 4096
#define GRAIN_MASK (GRAIN_SIZE - 1)
#define NUM_COMBS 4
#define NUM_SPECTRUM_BANDS 24
#define DENORMAL_EPS 1.0e-20f
#define STFT_SIZE 2048
#define STFT_HALF (STFT_SIZE / 2)
#define STFT_HOP 512
#define STFT_BINS (STFT_HALF + 1)

typedef struct {
    int enabled;
    float bass_db;
    float mid_db;
    float treble_db;
    int surround_3d;
    int eight_d;
    float eight_d_rate;
    int loudness_mb;
    int reverb_mode;       /* 0=Off, 1=Room, 2=Hall, 3=Cathedral, 4=Plate */
    float reverb_amount;
    float reverb_feedback;
    float reverb_damping;
    float reverb_scale;
    float playback_speed;
    float master_volume;
    int focus_mode;        /* 0=Full, 1=Only Voice, 2=Only Instruments, 3=Only Music */
} DspParams;

typedef struct {
    float b0, b1, b2, a1, a2;
    float z1_l, z2_l;
    float z1_r, z2_r;
} Biquad;

typedef struct {
    int sample_rate;
    float sr_scale;

    /* 3-band EQ + sub-bass boost */
    Biquad eq_low;
    Biquad eq_mid;
    Biquad eq_high;
    float last_bass_db;
    float last_mid_db;
    float last_treble_db;

    /* Hann-windowed dual-tap pitch/speed shifter */
    float pitch_buf_l[GRAIN_SIZE];
    float pitch_buf_r[GRAIN_SIZE];
    int pitch_write_idx;
    double pitch_phase;
    int pitch_was_active;

    /* 4-comb damped stereo reverb (Schroeder / Freeverb primes) */
    int base_delays_l[NUM_COMBS];
    int base_delays_r[NUM_COMBS];
    int max_delays_l[NUM_COMBS];
    int max_delays_r[NUM_COMBS];
    float *comb_l[NUM_COMBS];
    float *comb_r[NUM_COMBS];
    int comb_idx_l[NUM_COMBS];
    int comb_idx_r[NUM_COMBS];
    float damp_store_l[NUM_COMBS];
    float damp_store_r[NUM_COMBS];
    int reverb_was_active;

    /* Real-time 2048-pt STFT Spectral Panning Mask (75% overlap Hann OLA) */
    float stft_win[STFT_SIZE];
    float stft_in_l[STFT_SIZE];
    float stft_in_r[STFT_SIZE];
    float stft_out_l[STFT_SIZE];
    float stft_out_r[STFT_SIZE];
    float stft_re_l[STFT_SIZE];
    float stft_im_l[STFT_SIZE];
    float stft_re_r[STFT_SIZE];
    float stft_im_r[STFT_SIZE];
    float stft_mask_m[STFT_BINS];
    float stft_mask_s[STFT_BINS];
    int stft_pos;
    int stft_last_mode;
    int focus_was_active;

    /* 8D orbit phase */
    double orbit_phase;

    /* Lightweight 1-pole crossover bank for real-time spectrum metering */
    float band_lp_state[NUM_SPECTRUM_BANDS];
    float band_peaks[NUM_SPECTRUM_BANDS];
    float rms_left;
    float rms_right;
    float peak_level;
} DspContext;

static inline float finite_or(float v, float fallback) {
    return isfinite(v) ? v : fallback;
}

static inline double finite_or_d(double v, double fallback) {
    return isfinite(v) ? v : fallback;
}

static inline float flush_denormal(float v) {
    if (!isfinite(v)) return 0.0f;
    return (fabsf(v) < DENORMAL_EPS) ? 0.0f : v;
}

static inline float clampf(float v, float lo, float hi) {
    if (!isfinite(v)) return 0.0f;
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static inline double clampd(double v, double lo, double hi) {
    if (!isfinite(v)) return 0.0;
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void clear_reverb_buffers(DspContext *ctx) {
    for (int c = 0; c < NUM_COMBS; c++) {
        if (ctx->comb_l[c]) {
            memset(ctx->comb_l[c], 0, (size_t)ctx->max_delays_l[c] * sizeof(float));
        }
        if (ctx->comb_r[c]) {
            memset(ctx->comb_r[c], 0, (size_t)ctx->max_delays_r[c] * sizeof(float));
        }
        ctx->comb_idx_l[c] = 0;
        ctx->comb_idx_r[c] = 0;
        ctx->damp_store_l[c] = 0.0f;
        ctx->damp_store_r[c] = 0.0f;
    }
}

static void clear_pitch_buffers(DspContext *ctx) {
    memset(ctx->pitch_buf_l, 0, sizeof(ctx->pitch_buf_l));
    memset(ctx->pitch_buf_r, 0, sizeof(ctx->pitch_buf_r));
    ctx->pitch_write_idx = 0;
    ctx->pitch_phase = 0.0;
}

static void clear_focus_states(DspContext *ctx) {
    memset(ctx->stft_in_l, 0, sizeof(ctx->stft_in_l));
    memset(ctx->stft_in_r, 0, sizeof(ctx->stft_in_r));
    memset(ctx->stft_out_l, 0, sizeof(ctx->stft_out_l));
    memset(ctx->stft_out_r, 0, sizeof(ctx->stft_out_r));
    for (int k = 0; k < STFT_BINS; k++) {
        ctx->stft_mask_m[k] = 1.0f;
        ctx->stft_mask_s[k] = 1.0f;
    }
    ctx->stft_pos = 0;
    ctx->stft_last_mode = 0;
}

/* Iterative radix-2 Cooley-Tukey FFT (in-place, zero allocations) */
static void fft_radix2(float *re, float *im, int n, int inverse) {
    int j = 0;
    for (int i = 1; i < n; i++) {
        int bit = n >> 1;
        while (j & bit) {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if (i < j) {
            float tr = re[i]; re[i] = re[j]; re[j] = tr;
            float ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
    }
    for (int len = 2; len <= n; len <<= 1) {
        double ang = (inverse ? 2.0 : -2.0) * M_PI / (double)len;
        float wlen_r = (float)cos(ang);
        float wlen_i = (float)sin(ang);
        int half = len >> 1;
        for (int i = 0; i < n; i += len) {
            float wr = 1.0f;
            float wi = 0.0f;
            for (int k = 0; k < half; k++) {
                float ur = re[i + k];
                float ui = im[i + k];
                float vr = re[i + k + half] * wr - im[i + k + half] * wi;
                float vi = re[i + k + half] * wi + im[i + k + half] * wr;
                re[i + k] = ur + vr;
                im[i + k] = ui + vi;
                re[i + k + half] = ur - vr;
                im[i + k + half] = ui - vi;
                float nwr = wr * wlen_r - wi * wlen_i;
                wi = wr * wlen_i + wi * wlen_r;
                wr = nwr;
            }
        }
    }
    if (inverse) {
        float inv_n = 1.0f / (float)n;
        for (int i = 0; i < n; i++) {
            re[i] *= inv_n;
            im[i] *= inv_n;
        }
    }
}

static inline float smooth_ramp(float x, float edge0, float edge1) {
    if (edge1 <= edge0) return x >= edge1 ? 1.0f : 0.0f;
    float t = clampf((x - edge0) / (edge1 - edge0), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

static void process_stft_frame(DspContext *ctx, int focus_mode) {
    const float sr = (float)(ctx->sample_rate < 8000 ? 8000 : ctx->sample_rate);
    const float bin_hz = sr / (float)STFT_SIZE;

    for (int i = 0; i < STFT_SIZE; i++) {
        float w = ctx->stft_win[i];
        ctx->stft_re_l[i] = flush_denormal(ctx->stft_in_l[i]) * w;
        ctx->stft_im_l[i] = 0.0f;
        ctx->stft_re_r[i] = flush_denormal(ctx->stft_in_r[i]) * w;
        ctx->stft_im_r[i] = 0.0f;
    }

    fft_radix2(ctx->stft_re_l, ctx->stft_im_l, STFT_SIZE, 0);
    fft_radix2(ctx->stft_re_r, ctx->stft_im_r, STFT_SIZE, 0);

    for (int k = 0; k < STFT_BINS; k++) {
        float f = (float)k * bin_hz;
        float lr = ctx->stft_re_l[k];
        float li = ctx->stft_im_l[k];
        float rr = ctx->stft_re_r[k];
        float ri = ctx->stft_im_r[k];

        float mr = 0.5f * (lr + rr);
        float mi = 0.5f * (li + ri);
        float sr_re = 0.5f * (lr - rr);
        float sr_im = 0.5f * (li - ri);

        float mid_e = mr * mr + mi * mi;
        float side_e = sr_re * sr_re + sr_im * sr_im;
        float c = mid_e / (mid_e + side_e + 1.0e-12f);

        float target_m = 1.0f;
        float target_s = 1.0f;

        if (focus_mode == 1) {
            /* Only Voice: isolate strictly center-panned vocal bins (95-7800 Hz), cut side & bass heavily */
            float low_in = smooth_ramp(f, 95.0f, 185.0f);
            float high_out = 1.0f - smooth_ramp(f, 4800.0f, 8200.0f);
            float v_env = low_in * high_out;
            float c_sharp = c * c;
            c_sharp = c_sharp * c_sharp; /* c^4 sharp center gate */
            target_m = 0.012f + 1.32f * v_env * c_sharp;
            target_s = 0.015f; /* ~-36.5 dB stereo instrument suppression */
        } else if (focus_mode == 2) {
            /* Only Instruments: aggressive center vocal bin removal (85-10500 Hz), keep bass/air/stereo */
            float v_env = smooth_ramp(f, 85.0f, 160.0f) * (1.0f - smooth_ramp(f, 7500.0f, 10500.0f));
            float kill = (c > 0.30f) ? powf(clampf((c - 0.30f) / 0.70f, 0.0f, 1.0f), 0.70f) : 0.0f;
            float bass_keep = 1.06f - 0.06f * smooth_ramp(f, 120.0f, 220.0f);
            target_m = bass_keep * (1.0f - v_env * 0.992f * kill);
            if (target_m < 0.008f) target_m = 0.008f; /* up to -42 dB vocal notch */
            target_s = 1.20f;
        } else if (focus_mode == 3) {
            /* Only Music: rich bass + wide stereo music, strong lead vocal suppression (150-6500 Hz) */
            float v_env = smooth_ramp(f, 145.0f, 260.0f) * (1.0f - smooth_ramp(f, 5200.0f, 7800.0f));
            float kill = (c > 0.38f) ? powf(clampf((c - 0.38f) / 0.62f, 0.0f, 1.0f), 0.85f) : 0.0f;
            float bass_warm = 1.15f - 0.15f * smooth_ramp(f, 130.0f, 260.0f);
            float air_lift = 1.0f + 0.08f * smooth_ramp(f, 7000.0f, 12000.0f);
            target_m = bass_warm * air_lift * (1.0f - v_env * 0.955f * kill);
            if (target_m < 0.035f) target_m = 0.035f; /* ~-29 dB lead vocal cut */
            target_s = 1.26f;
        }

        /* Temporal smoothing prevents watery musical noise while staying snappy */
        float gm = flush_denormal(ctx->stft_mask_m[k] * 0.42f + target_m * 0.58f);
        float gs = flush_denormal(ctx->stft_mask_s[k] * 0.42f + target_s * 0.58f);
        ctx->stft_mask_m[k] = gm;
        ctx->stft_mask_s[k] = gs;

        float omr = mr * gm;
        float omi = mi * gm;
        float osr = sr_re * gs;
        float osi = sr_im * gs;

        float olr = omr + osr;
        float oli = omi + osi;
        float orr = omr - osr;
        float ori = omi - osi;

        ctx->stft_re_l[k] = olr;
        ctx->stft_im_l[k] = oli;
        ctx->stft_re_r[k] = orr;
        ctx->stft_im_r[k] = ori;
        if (k > 0 && k < STFT_HALF) {
            int mk = STFT_SIZE - k;
            ctx->stft_re_l[mk] = olr;
            ctx->stft_im_l[mk] = -oli;
            ctx->stft_re_r[mk] = orr;
            ctx->stft_im_r[mk] = -ori;
        }
    }

    fft_radix2(ctx->stft_re_l, ctx->stft_im_l, STFT_SIZE, 1);
    fft_radix2(ctx->stft_re_r, ctx->stft_im_r, STFT_SIZE, 1);

    /* Overlap-add with 75%-overlap Hann normalization (1 / 1.5 = 2/3) */
    const float ola_norm = 2.0f / 3.0f;
    for (int i = 0; i < STFT_SIZE; i++) {
        float w = ctx->stft_win[i] * ola_norm;
        ctx->stft_out_l[i] = flush_denormal(ctx->stft_out_l[i] + ctx->stft_re_l[i] * w);
        ctx->stft_out_r[i] = flush_denormal(ctx->stft_out_r[i] + ctx->stft_re_r[i] * w);
    }
}

static void biquad_identity(Biquad *bq) {
    bq->b0 = 1.0f; bq->b1 = 0.0f; bq->b2 = 0.0f;
    bq->a1 = 0.0f; bq->a2 = 0.0f;
    bq->z1_l = bq->z2_l = bq->z1_r = bq->z2_r = 0.0f;
}

static void biquad_assign_safe(Biquad *bq, double b0, double b1, double b2, double a0, double a1, double a2) {
    if (!isfinite(a0) || fabs(a0) < 1.0e-9) {
        biquad_identity(bq);
        return;
    }
    float nb0 = (float)(b0 / a0);
    float nb1 = (float)(b1 / a0);
    float nb2 = (float)(b2 / a0);
    float na1 = (float)(a1 / a0);
    float na2 = (float)(a2 / a0);
    if (!isfinite(nb0) || !isfinite(nb1) || !isfinite(nb2) || !isfinite(na1) || !isfinite(na2)) {
        biquad_identity(bq);
        return;
    }
    bq->b0 = nb0;
    bq->b1 = nb1;
    bq->b2 = nb2;
    bq->a1 = na1;
    bq->a2 = na2;
}

static void biquad_low_shelf(Biquad *bq, float sr, float freq, float gain_db, float slope) {
    double g = clampd(gain_db, -18.0, 18.0);
    if (fabs(g) < 0.01) {
        biquad_identity(bq);
        return;
    }
    double safe_sr = sr < 8000.0 ? 8000.0 : sr;
    double safe_freq = clampd(freq, 20.0, safe_sr * 0.45);
    double safe_slope = clampd(slope, 0.1, 1.5);
    double A = pow(10.0, g / 40.0);
    double w0 = 2.0 * M_PI * safe_freq / safe_sr;
    double cosw = cos(w0);
    double sinw = sin(w0);
    double inner = (A + 1.0 / A) * (1.0 / safe_slope - 1.0) + 2.0;
    double alpha = sinw / 2.0 * sqrt(inner > 0.0 ? inner : 0.0);
    double two_sqrtA_alpha = 2.0 * sqrt(A) * alpha;

    double b0 = A * ((A + 1.0) - (A - 1.0) * cosw + two_sqrtA_alpha);
    double b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cosw);
    double b2 = A * ((A + 1.0) - (A - 1.0) * cosw - two_sqrtA_alpha);
    double a0 = (A + 1.0) + (A - 1.0) * cosw + two_sqrtA_alpha;
    double a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cosw);
    double a2 = (A + 1.0) + (A - 1.0) * cosw - two_sqrtA_alpha;

    biquad_assign_safe(bq, b0, b1, b2, a0, a1, a2);
}

static void biquad_high_shelf(Biquad *bq, float sr, float freq, float gain_db, float slope) {
    double g = clampd(gain_db, -18.0, 18.0);
    if (fabs(g) < 0.01) {
        biquad_identity(bq);
        return;
    }
    double safe_sr = sr < 8000.0 ? 8000.0 : sr;
    double safe_freq = clampd(freq, 20.0, safe_sr * 0.45);
    double safe_slope = clampd(slope, 0.1, 1.5);
    double A = pow(10.0, g / 40.0);
    double w0 = 2.0 * M_PI * safe_freq / safe_sr;
    double cosw = cos(w0);
    double sinw = sin(w0);
    double inner = (A + 1.0 / A) * (1.0 / safe_slope - 1.0) + 2.0;
    double alpha = sinw / 2.0 * sqrt(inner > 0.0 ? inner : 0.0);
    double two_sqrtA_alpha = 2.0 * sqrt(A) * alpha;

    double b0 = A * ((A + 1.0) + (A - 1.0) * cosw + two_sqrtA_alpha);
    double b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cosw);
    double b2 = A * ((A + 1.0) + (A - 1.0) * cosw - two_sqrtA_alpha);
    double a0 = (A + 1.0) - (A - 1.0) * cosw + two_sqrtA_alpha;
    double a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cosw);
    double a2 = (A + 1.0) - (A - 1.0) * cosw - two_sqrtA_alpha;

    biquad_assign_safe(bq, b0, b1, b2, a0, a1, a2);
}

static void biquad_peaking(Biquad *bq, float sr, float freq, float gain_db, float q) {
    double g = clampd(gain_db, -18.0, 18.0);
    if (fabs(g) < 0.01) {
        biquad_identity(bq);
        return;
    }
    double safe_sr = sr < 8000.0 ? 8000.0 : sr;
    double safe_freq = clampd(freq, 20.0, safe_sr * 0.45);
    double safe_q = clampd(q, 0.1, 10.0);
    double A = pow(10.0, g / 40.0);
    double w0 = 2.0 * M_PI * safe_freq / safe_sr;
    double cosw = cos(w0);
    double sinw = sin(w0);
    double alpha = sinw / (2.0 * safe_q);

    double b0 = 1.0 + alpha * A;
    double b1 = -2.0 * cosw;
    double b2 = 1.0 - alpha * A;
    double a0 = 1.0 + alpha / A;
    double a1 = -2.0 * cosw;
    double a2 = 1.0 - alpha / A;

    biquad_assign_safe(bq, b0, b1, b2, a0, a1, a2);
}

static inline void biquad_process_stereo(Biquad *bq, float *l, float *r) {
    float xl = finite_or(*l, 0.0f);
    float yl = bq->b0 * xl + bq->z1_l;
    float z1l = bq->b1 * xl - bq->a1 * yl + bq->z2_l;
    float z2l = bq->b2 * xl - bq->a2 * yl;
    if (!isfinite(yl) || !isfinite(z1l) || !isfinite(z2l)) {
        bq->z1_l = 0.0f;
        bq->z2_l = 0.0f;
        *l = 0.0f;
    } else {
        bq->z1_l = flush_denormal(z1l);
        bq->z2_l = flush_denormal(z2l);
        *l = yl;
    }

    float xr = finite_or(*r, 0.0f);
    float yr = bq->b0 * xr + bq->z1_r;
    float z1r = bq->b1 * xr - bq->a1 * yr + bq->z2_r;
    float z2r = bq->b2 * xr - bq->a2 * yr;
    if (!isfinite(yr) || !isfinite(z1r) || !isfinite(z2r)) {
        bq->z1_r = 0.0f;
        bq->z2_r = 0.0f;
        *r = 0.0f;
    } else {
        bq->z1_r = flush_denormal(z1r);
        bq->z2_r = flush_denormal(z2r);
        *r = yr;
    }
}

static inline float read_interpolated(const float *buf, int write_idx, double delay_samples) {
    double safe_delay = clampd(delay_samples, 0.0, (double)(GRAIN_SIZE - 2));
    double pos = (double)write_idx - safe_delay;
    if (pos < 0.0) pos += (double)GRAIN_SIZE;
    int i0 = ((int)pos) & GRAIN_MASK;
    int i1 = (i0 + 1) & GRAIN_MASK;
    float frac = (float)(pos - floor(pos));
    float s0 = finite_or(buf[i0], 0.0f);
    float s1 = finite_or(buf[i1], 0.0f);
    return s0 + (s1 - s0) * frac;
}

static void update_eq_if_needed(DspContext *ctx, float bass_db, float mid_db, float treble_db) {
    if (fabsf(bass_db - ctx->last_bass_db) > 0.02f) {
        biquad_low_shelf(&ctx->eq_low, (float)ctx->sample_rate, 160.0f, bass_db, 0.85f);
        ctx->last_bass_db = bass_db;
    }
    if (fabsf(mid_db - ctx->last_mid_db) > 0.02f) {
        biquad_peaking(&ctx->eq_mid, (float)ctx->sample_rate, 1100.0f, mid_db, 0.72f);
        ctx->last_mid_db = mid_db;
    }
    if (fabsf(treble_db - ctx->last_treble_db) > 0.02f) {
        biquad_high_shelf(&ctx->eq_high, (float)ctx->sample_rate, 5200.0f, treble_db, 0.85f);
        ctx->last_treble_db = treble_db;
    }
}

/* Soft-clipping limiter to keep loudness/bass boosts punchy and distortion-free */
static inline float soft_limit(float x) {
    if (!isfinite(x)) return 0.0f;
    float out = x;
    if (x > 0.92f) {
        out = 0.92f + 0.075f * tanhf((x - 0.92f) * 8.0f);
    } else if (x < -0.92f) {
        out = -0.92f + 0.075f * tanhf((x + 0.92f) * 8.0f);
    }
    return clampf(out, -0.995f, 0.995f);
}

DSP_EXPORT DspContext *dsp_create(int sample_rate) {
    if (sample_rate < 8000) sample_rate = 8000;
    if (sample_rate > 192000) sample_rate = 192000;

    DspContext *ctx = (DspContext *)calloc(1, sizeof(DspContext));
    if (!ctx) return NULL;

    ctx->sample_rate = sample_rate;
    ctx->sr_scale = (float)sample_rate / 44100.0f;

    /* Exact periodic Hann window for 75%-overlap STFT perfect reconstruction */
    for (int i = 0; i < STFT_SIZE; i++) {
        ctx->stft_win[i] = 0.5f * (1.0f - cosf(2.0f * (float)M_PI * (float)i / (float)STFT_SIZE));
    }
    for (int k = 0; k < STFT_BINS; k++) {
        ctx->stft_mask_m[k] = 1.0f;
        ctx->stft_mask_s[k] = 1.0f;
    }

    biquad_identity(&ctx->eq_low);
    biquad_identity(&ctx->eq_mid);
    biquad_identity(&ctx->eq_high);
    ctx->last_bass_db = 0.0f;
    ctx->last_mid_db = 0.0f;
    ctx->last_treble_db = 0.0f;

    const int bl[NUM_COMBS] = {1557, 1617, 1491, 1422};
    const int br[NUM_COMBS] = {1580, 1640, 1514, 1445};

    for (int c = 0; c < NUM_COMBS; c++) {
        ctx->base_delays_l[c] = bl[c];
        ctx->base_delays_r[c] = br[c];
        int ml = (int)(bl[c] * 1.25f * ctx->sr_scale);
        int mr = (int)(br[c] * 1.25f * ctx->sr_scale);
        if (ml < 64) ml = 64;
        if (mr < 64) mr = 64;
        ctx->max_delays_l[c] = ml;
        ctx->max_delays_r[c] = mr;
        ctx->comb_l[c] = (float *)calloc((size_t)ml, sizeof(float));
        ctx->comb_r[c] = (float *)calloc((size_t)mr, sizeof(float));
        if (!ctx->comb_l[c] || !ctx->comb_r[c]) {
            for (int k = 0; k <= c; k++) {
                free(ctx->comb_l[k]);
                free(ctx->comb_r[k]);
            }
            free(ctx);
            return NULL;
        }
    }
    return ctx;
}

DSP_EXPORT void dsp_reset(DspContext *ctx) {
    if (!ctx) return;
    clear_pitch_buffers(ctx);
    ctx->pitch_was_active = 0;
    ctx->orbit_phase = 0.0;

    ctx->eq_low.z1_l = ctx->eq_low.z2_l = ctx->eq_low.z1_r = ctx->eq_low.z2_r = 0.0f;
    ctx->eq_mid.z1_l = ctx->eq_mid.z2_l = ctx->eq_mid.z1_r = ctx->eq_mid.z2_r = 0.0f;
    ctx->eq_high.z1_l = ctx->eq_high.z2_l = ctx->eq_high.z1_r = ctx->eq_high.z2_r = 0.0f;

    clear_reverb_buffers(ctx);
    ctx->reverb_was_active = 0;

    clear_focus_states(ctx);
    ctx->focus_was_active = 0;

    memset(ctx->band_lp_state, 0, sizeof(ctx->band_lp_state));
    memset(ctx->band_peaks, 0, sizeof(ctx->band_peaks));
    ctx->rms_left = 0.0f;
    ctx->rms_right = 0.0f;
    ctx->peak_level = 0.0f;
}

DSP_EXPORT void dsp_destroy(DspContext *ctx) {
    if (!ctx) return;
    for (int c = 0; c < NUM_COMBS; c++) {
        free(ctx->comb_l[c]);
        free(ctx->comb_r[c]);
    }
    free(ctx);
}

DSP_EXPORT void dsp_process_stereo_f32(
    DspContext *ctx,
    float *interleaved,
    int frames,
    const DspParams *params
) {
    if (!ctx || !interleaved || !params || frames <= 0 || frames > (INT_MAX / 2)) return;

    const int enabled = params->enabled;
    const float bass_db = clampf(params->bass_db, -12.0f, 15.0f);
    const float mid_db = clampf(params->mid_db, -12.0f, 12.0f);
    const float treble_db = clampf(params->treble_db, -12.0f, 12.0f);
    const int surround_3d = params->surround_3d < 0 ? 0 : (params->surround_3d > 1000 ? 1000 : params->surround_3d);
    const int eight_d = params->eight_d;
    const float eight_d_rate = clampf(params->eight_d_rate, 0.1f, 1.5f);
    const int loudness_mb = params->loudness_mb < 0 ? 0 : (params->loudness_mb > 1500 ? 1500 : params->loudness_mb);
    const int reverb_mode = params->reverb_mode;
    const float wet = (reverb_mode <= 0) ? 0.0f : clampf(params->reverb_amount, 0.0f, 1.0f);
    const float feedback = clampf(params->reverb_feedback, 0.0f, 0.90f);
    const float damp1 = clampf(params->reverb_damping, 0.0f, 1.0f);
    const float damp2 = 1.0f - damp1;
    const float scale = clampf(params->reverb_scale, 0.25f, 1.25f);
    const float dry = 1.0f - (wet * 0.45f);
    const float speed = clampf(params->playback_speed, 0.65f, 1.35f);
    const float master_vol = clampf(params->master_volume, 0.0f, 1.5f);
    const int focus_mode = (params->focus_mode >= 1 && params->focus_mode <= 3) ? params->focus_mode : 0;

    const int pitch_active = enabled && (fabsf(speed - 1.0f) >= 0.01f);
    const int reverb_active = enabled && (wet > 0.01f);
    const int spatial_active = enabled && (surround_3d > 0);
    const int eight_d_active = enabled && (eight_d != 0);
    const int focus_active = enabled && (focus_mode != 0);
    const float loud_gain = (enabled && loudness_mb > 0) ? powf(10.0f, (float)loudness_mb / 2000.0f) : 1.0f;

    /* Flush stale delay buffers when effects toggle on/off so old audio never pops back in */
    if (!pitch_active && ctx->pitch_was_active) {
        clear_pitch_buffers(ctx);
    }
    ctx->pitch_was_active = pitch_active;

    if (!reverb_active && ctx->reverb_was_active) {
        clear_reverb_buffers(ctx);
    }
    ctx->reverb_was_active = reverb_active;

    if (!focus_active && ctx->focus_was_active) {
        clear_focus_states(ctx);
    } else if (focus_active && focus_mode != ctx->stft_last_mode) {
        /* Reset mask smoothing on mode change so new separation engages immediately */
        for (int k = 0; k < STFT_BINS; k++) {
            ctx->stft_mask_m[k] = 1.0f;
            ctx->stft_mask_s[k] = 1.0f;
        }
        ctx->stft_last_mode = focus_mode;
    }
    ctx->focus_was_active = focus_active;

    const double dp = pitch_active ? (1.0 - (double)speed) / (double)GRAIN_SIZE : 0.0;
    const double orbit_step = eight_d_active
        ? (2.0 * M_PI * (double)eight_d_rate) / (double)ctx->sample_rate
        : 0.0;
    const float stereo_width = 1.0f + ((float)surround_3d / 1000.0f) * 1.2f;

    if (enabled) {
        update_eq_if_needed(ctx, bass_db, mid_db, treble_db);
    } else {
        /* Keep biquad states clean during bypass so re-enabling doesn't thump */
        ctx->eq_low.z1_l = ctx->eq_low.z2_l = ctx->eq_low.z1_r = ctx->eq_low.z2_r = 0.0f;
        ctx->eq_mid.z1_l = ctx->eq_mid.z2_l = ctx->eq_mid.z1_r = ctx->eq_mid.z2_r = 0.0f;
        ctx->eq_high.z1_l = ctx->eq_high.z2_l = ctx->eq_high.z1_r = ctx->eq_high.z2_r = 0.0f;
    }

    int comb_len_l[NUM_COMBS];
    int comb_len_r[NUM_COMBS];
    for (int c = 0; c < NUM_COMBS; c++) {
        int ll = (int)((float)ctx->base_delays_l[c] * scale * ctx->sr_scale);
        int lr = (int)((float)ctx->base_delays_r[c] * scale * ctx->sr_scale);
        if (ll < 32) ll = 32;
        if (ll > ctx->max_delays_l[c]) ll = ctx->max_delays_l[c];
        if (lr < 32) lr = 32;
        if (lr > ctx->max_delays_r[c]) lr = ctx->max_delays_r[c];
        comb_len_l[c] = ll;
        comb_len_r[c] = lr;
    }

    double sum_sq_l = 0.0;
    double sum_sq_r = 0.0;
    float block_peak = 0.0f;

    float band_accum[NUM_SPECTRUM_BANDS];
    memset(band_accum, 0, sizeof(band_accum));
    float prev_lp = 0.0f;

    for (int i = 0; i < frames; i++) {
        float left = finite_or(interleaved[i * 2], 0.0f);
        float right = finite_or(interleaved[i * 2 + 1], 0.0f);

        if (enabled) {
            /* 0) Audio Focus: Real-time 2048-pt STFT Spectral Panning Mask */
            if (focus_active) {
                int p = ctx->stft_pos;
                ctx->stft_in_l[STFT_SIZE - STFT_HOP + p] = finite_or(left, 0.0f);
                ctx->stft_in_r[STFT_SIZE - STFT_HOP + p] = finite_or(right, 0.0f);
                left = ctx->stft_out_l[p];
                right = ctx->stft_out_r[p];
                p++;
                if (p >= STFT_HOP) {
                    /* Shift output buffer first, then overlap-add completed frame so [0..511] has all 4 overlaps */
                    memmove(ctx->stft_out_l, ctx->stft_out_l + STFT_HOP, (STFT_SIZE - STFT_HOP) * sizeof(float));
                    memmove(ctx->stft_out_r, ctx->stft_out_r + STFT_HOP, (STFT_SIZE - STFT_HOP) * sizeof(float));
                    memset(ctx->stft_out_l + (STFT_SIZE - STFT_HOP), 0, STFT_HOP * sizeof(float));
                    memset(ctx->stft_out_r + (STFT_SIZE - STFT_HOP), 0, STFT_HOP * sizeof(float));
                    process_stft_frame(ctx, focus_mode);
                    memmove(ctx->stft_in_l, ctx->stft_in_l + STFT_HOP, (STFT_SIZE - STFT_HOP) * sizeof(float));
                    memmove(ctx->stft_in_r, ctx->stft_in_r + STFT_HOP, (STFT_SIZE - STFT_HOP) * sizeof(float));
                    p = 0;
                }
                ctx->stft_pos = p;
            }

            /* 1) 3-band EQ (Bass low-shelf, Mid peak, Treble high-shelf) */
            biquad_process_stereo(&ctx->eq_low, &left, &right);
            biquad_process_stereo(&ctx->eq_mid, &left, &right);
            biquad_process_stereo(&ctx->eq_high, &left, &right);

            /* 2) Loudness enhancer */
            if (loud_gain != 1.0f) {
                left *= loud_gain;
                right *= loud_gain;
            }

            /* 3) Hann-windowed dual-tap pitch/speed shifter (Slowed + Reverb & Nightcore) */
            if (pitch_active) {
                ctx->pitch_buf_l[ctx->pitch_write_idx] = finite_or(left, 0.0f);
                ctx->pitch_buf_r[ctx->pitch_write_idx] = finite_or(right, 0.0f);

                double p1 = clampd(ctx->pitch_phase, 0.0, 0.999999);
                double p2 = (p1 + 0.5 >= 1.0) ? (p1 - 0.5) : (p1 + 0.5);

                double s1 = sin(M_PI * p1);
                float w1 = (float)(s1 * s1);
                float w2 = 1.0f - w1;

                double d1 = p1 * (double)(GRAIN_SIZE - 2);
                double d2 = p2 * (double)(GRAIN_SIZE - 2);

                left = w1 * read_interpolated(ctx->pitch_buf_l, ctx->pitch_write_idx, d1) +
                       w2 * read_interpolated(ctx->pitch_buf_l, ctx->pitch_write_idx, d2);
                right = w1 * read_interpolated(ctx->pitch_buf_r, ctx->pitch_write_idx, d1) +
                        w2 * read_interpolated(ctx->pitch_buf_r, ctx->pitch_write_idx, d2);

                ctx->pitch_write_idx = (ctx->pitch_write_idx + 1) & GRAIN_MASK;
                ctx->pitch_phase += dp;
                if (!isfinite(ctx->pitch_phase)) ctx->pitch_phase = 0.0;
                if (ctx->pitch_phase >= 1.0) ctx->pitch_phase -= 1.0;
                if (ctx->pitch_phase < 0.0) ctx->pitch_phase += 1.0;
            }

            /* 4) 4-comb damped stereo reverb (denormal- & NaN-poison-proof) */
            if (reverb_active) {
                float acc_l = 0.0f;
                float acc_r = 0.0f;
                float in_l = finite_or(left, 0.0f) * 0.28f;
                float in_r = finite_or(right, 0.0f) * 0.28f;

                for (int c = 0; c < NUM_COMBS; c++) {
                    int idx_l = ctx->comb_idx_l[c];
                    if (idx_l < 0 || idx_l >= comb_len_l[c]) idx_l = 0;
                    float out_l = flush_denormal(ctx->comb_l[c][idx_l]);
                    float ds_l = flush_denormal(out_l * damp2 + ctx->damp_store_l[c] * damp1);
                    ctx->damp_store_l[c] = ds_l;
                    ctx->comb_l[c][idx_l] = flush_denormal(in_l + ds_l * feedback);
                    idx_l++;
                    ctx->comb_idx_l[c] = (idx_l >= comb_len_l[c]) ? 0 : idx_l;
                    acc_l += out_l;

                    int idx_r = ctx->comb_idx_r[c];
                    if (idx_r < 0 || idx_r >= comb_len_r[c]) idx_r = 0;
                    float out_r = flush_denormal(ctx->comb_r[c][idx_r]);
                    float ds_r = flush_denormal(out_r * damp2 + ctx->damp_store_r[c] * damp1);
                    ctx->damp_store_r[c] = ds_r;
                    ctx->comb_r[c][idx_r] = flush_denormal(in_r + ds_r * feedback);
                    idx_r++;
                    ctx->comb_idx_r[c] = (idx_r >= comb_len_r[c]) ? 0 : idx_r;
                    acc_r += out_r;
                }

                left = left * dry + acc_l * wet * 0.55f;
                right = right * dry + acc_r * wet * 0.55f;
            }

            /* 5) 3D Stereo Width */
            if (spatial_active) {
                float mid = 0.5f * (left + right);
                float side = 0.5f * (left - right) * stereo_width;
                left = mid + side;
                right = mid - side;
            }

            /* 6) 8D Orbit Rotating Soundfield */
            if (eight_d_active) {
                double angle = (sin(ctx->orbit_phase) + 1.0) * (M_PI / 4.0);
                left *= (float)cos(angle);
                right *= (float)sin(angle);
                ctx->orbit_phase += orbit_step;
                if (!isfinite(ctx->orbit_phase)) ctx->orbit_phase = 0.0;
                if (ctx->orbit_phase >= 2.0 * M_PI) ctx->orbit_phase -= 2.0 * M_PI;
                if (ctx->orbit_phase < 0.0) ctx->orbit_phase += 2.0 * M_PI;
            }
        }

        left = soft_limit(left * master_vol);
        right = soft_limit(right * master_vol);

        interleaved[i * 2] = left;
        interleaved[i * 2 + 1] = right;

        sum_sq_l += (double)left * (double)left;
        sum_sq_r += (double)right * (double)right;
        float al = fabsf(left);
        float ar = fabsf(right);
        if (al > block_peak) block_peak = al;
        if (ar > block_peak) block_peak = ar;

        /* Cheap 1-pole pseudo-band splitter every 4th sample for zero-overhead UI meters */
        if ((i & 3) == 0) {
            float mono = 0.5f * (left + right);
            prev_lp = 0.0f;
            for (int b = 0; b < NUM_SPECTRUM_BANDS; b++) {
                float alpha = 0.008f + (float)(b * b) * 0.0014f;
                if (alpha > 0.85f) alpha = 0.85f;
                float s = flush_denormal(ctx->band_lp_state[b] + alpha * (mono - ctx->band_lp_state[b]));
                ctx->band_lp_state[b] = s;
                float band_val = fabsf(s - prev_lp);
                prev_lp = s;
                if (band_val > band_accum[b]) band_accum[b] = band_val;
            }
        }
    }

    float inv_n = 1.0f / (float)frames;
    float rms_l = (float)sqrt(sum_sq_l * inv_n);
    float rms_r = (float)sqrt(sum_sq_r * inv_n);
    ctx->rms_left = flush_denormal(ctx->rms_left * 0.55f + rms_l * 0.45f);
    ctx->rms_right = flush_denormal(ctx->rms_right * 0.55f + rms_r * 0.45f);
    ctx->peak_level = flush_denormal(block_peak > ctx->peak_level ? block_peak : ctx->peak_level * 0.85f);

    for (int b = 0; b < NUM_SPECTRUM_BANDS; b++) {
        float gain = 1.6f + (float)b * 0.09f;
        float target = clampf(band_accum[b] * gain, 0.0f, 1.0f);
        if (target > ctx->band_peaks[b]) {
            ctx->band_peaks[b] = flush_denormal(ctx->band_peaks[b] * 0.35f + target * 0.65f);
        } else {
            ctx->band_peaks[b] = flush_denormal(ctx->band_peaks[b] * 0.80f + target * 0.20f);
        }
    }
}

DSP_EXPORT void dsp_get_meters(
    const DspContext *ctx,
    float *out_bands,
    int num_bands,
    float *out_rms_l,
    float *out_rms_r,
    float *out_peak,
    double *out_orbit_phase
) {
    if (!ctx) return;
    if (out_bands && num_bands > 0) {
        int n = num_bands < NUM_SPECTRUM_BANDS ? num_bands : NUM_SPECTRUM_BANDS;
        for (int i = 0; i < n; i++) {
            out_bands[i] = clampf(ctx->band_peaks[i], 0.0f, 1.0f);
        }
    }
    if (out_rms_l) *out_rms_l = clampf(ctx->rms_left, 0.0f, 1.0f);
    if (out_rms_r) *out_rms_r = clampf(ctx->rms_right, 0.0f, 1.0f);
    if (out_peak) *out_peak = clampf(ctx->peak_level, 0.0f, 1.0f);
    if (out_orbit_phase) *out_orbit_phase = finite_or_d(ctx->orbit_phase, 0.0);
}
