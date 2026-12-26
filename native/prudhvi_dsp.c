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

static void biquad_identity(Biquad *bq) {
    bq->b0 = 1.0f; bq->b1 = 0.0f; bq->b2 = 0.0f;
    bq->a1 = 0.0f; bq->a2 = 0.0f;
    bq->z1_l = bq->z2_l = bq->z1_r = bq->z2_r = 0.0f;
}

static void biquad_low_shelf(Biquad *bq, float sr, float freq, float gain_db, float slope) {
    double g = clampd(gain_db, -18.0, 18.0);
    if (fabs(g) < 0.01) {
        bq->b0 = 1.0f; bq->b1 = 0.0f; bq->b2 = 0.0f;
        bq->a1 = 0.0f; bq->a2 = 0.0f;
        return;
    }
    double safe_sr = sr < 8000.0 ? 8000.0 : sr;
    double safe_freq = clampd(freq, 20.0, safe_sr * 0.45);
    double A = pow(10.0, g / 40.0);
    double w0 = 2.0 * M_PI * safe_freq / safe_sr;
    double cosw = cos(w0);
    double sinw = sin(w0);
    double inner = (A + 1.0 / A) * (1.0 / slope - 1.0) + 2.0;
    double alpha = sinw / 2.0 * sqrt(inner > 0.0 ? inner : 0.0);
    double two_sqrtA_alpha = 2.0 * sqrt(A) * alpha;

    double b0 = A * ((A + 1.0) - (A - 1.0) * cosw + two_sqrtA_alpha);
    double b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cosw);
    double b2 = A * ((A + 1.0) - (A - 1.0) * cosw - two_sqrtA_alpha);
    double a0 = (A + 1.0) + (A - 1.0) * cosw + two_sqrtA_alpha;
    double a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cosw);
    double a2 = (A + 1.0) + (A - 1.0) * cosw - two_sqrtA_alpha;

    bq->b0 = (float)(b0 / a0);
    bq->b1 = (float)(b1 / a0);
    bq->b2 = (float)(b2 / a0);
    bq->a1 = (float)(a1 / a0);
    bq->a2 = (float)(a2 / a0);
}

static void biquad_high_shelf(Biquad *bq, float sr, float freq, float gain_db, float slope) {
    double g = clampd(gain_db, -18.0, 18.0);
    if (fabs(g) < 0.01) {
        bq->b0 = 1.0f; bq->b1 = 0.0f; bq->b2 = 0.0f;
        bq->a1 = 0.0f; bq->a2 = 0.0f;
        return;
    }
    double safe_sr = sr < 8000.0 ? 8000.0 : sr;
    double safe_freq = clampd(freq, 20.0, safe_sr * 0.45);
    double A = pow(10.0, g / 40.0);
    double w0 = 2.0 * M_PI * safe_freq / safe_sr;
    double cosw = cos(w0);
    double sinw = sin(w0);
    double inner = (A + 1.0 / A) * (1.0 / slope - 1.0) + 2.0;
    double alpha = sinw / 2.0 * sqrt(inner > 0.0 ? inner : 0.0);
    double two_sqrtA_alpha = 2.0 * sqrt(A) * alpha;

    double b0 = A * ((A + 1.0) + (A - 1.0) * cosw + two_sqrtA_alpha);
    double b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cosw);
    double b2 = A * ((A + 1.0) + (A - 1.0) * cosw - two_sqrtA_alpha);
    double a0 = (A + 1.0) - (A - 1.0) * cosw + two_sqrtA_alpha;
    double a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cosw);
    double a2 = (A + 1.0) - (A - 1.0) * cosw - two_sqrtA_alpha;

    bq->b0 = (float)(b0 / a0);
    bq->b1 = (float)(b1 / a0);
    bq->b2 = (float)(b2 / a0);
    bq->a1 = (float)(a1 / a0);
    bq->a2 = (float)(a2 / a0);
}

static void biquad_peaking(Biquad *bq, float sr, float freq, float gain_db, float q) {
    double g = clampd(gain_db, -18.0, 18.0);
    if (fabs(g) < 0.01) {
        bq->b0 = 1.0f; bq->b1 = 0.0f; bq->b2 = 0.0f;
        bq->a1 = 0.0f; bq->a2 = 0.0f;
        return;
    }
    double safe_sr = sr < 8000.0 ? 8000.0 : sr;
    double safe_freq = clampd(freq, 20.0, safe_sr * 0.45);
    double A = pow(10.0, g / 40.0);
    double w0 = 2.0 * M_PI * safe_freq / safe_sr;
    double cosw = cos(w0);
    double sinw = sin(w0);
    double alpha = sinw / (2.0 * q);

    double b0 = 1.0 + alpha * A;
    double b1 = -2.0 * cosw;
    double b2 = 1.0 - alpha * A;
    double a0 = 1.0 + alpha / A;
    double a1 = -2.0 * cosw;
    double a2 = 1.0 - alpha / A;

    bq->b0 = (float)(b0 / a0);
    bq->b1 = (float)(b1 / a0);
    bq->b2 = (float)(b2 / a0);
    bq->a1 = (float)(a1 / a0);
    bq->a2 = (float)(a2 / a0);
}

static inline void biquad_process_stereo(Biquad *bq, float *l, float *r) {
    float xl = *l;
    float yl = bq->b0 * xl + bq->z1_l;
    bq->z1_l = bq->b1 * xl - bq->a1 * yl + bq->z2_l;
    bq->z2_l = bq->b2 * xl - bq->a2 * yl;
    *l = isfinite(yl) ? yl : 0.0f;

    float xr = *r;
    float yr = bq->b0 * xr + bq->z1_r;
    bq->z1_r = bq->b1 * xr - bq->a1 * yr + bq->z2_r;
    bq->z2_r = bq->b2 * xr - bq->a2 * yr;
    *r = isfinite(yr) ? yr : 0.0f;
}

static inline float read_interpolated(const float *buf, int write_idx, double delay_samples) {
    double safe_delay = clampd(delay_samples, 0.0, (double)(GRAIN_SIZE - 2));
    double pos = (double)write_idx - safe_delay;
    if (pos < 0.0) pos += (double)GRAIN_SIZE;
    int i0 = ((int)pos) & GRAIN_MASK;
    int i1 = (i0 + 1) & GRAIN_MASK;
    float frac = (float)(pos - (double)((int)pos));
    return buf[i0] + (buf[i1] - buf[i0]) * frac;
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
    if (x > 0.92f) {
        return 0.92f + 0.075f * tanhf((x - 0.92f) * 8.0f);
    }
    if (x < -0.92f) {
        return -0.92f + 0.075f * tanhf((x + 0.92f) * 8.0f);
    }
    return x;
}

DSP_EXPORT DspContext *dsp_create(int sample_rate) {
    if (sample_rate < 8000) sample_rate = 8000;
    if (sample_rate > 192000) sample_rate = 192000;

    DspContext *ctx = (DspContext *)calloc(1, sizeof(DspContext));
    if (!ctx) return NULL;

    ctx->sample_rate = sample_rate;
    ctx->sr_scale = (float)sample_rate / 44100.0f;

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
    memset(ctx->pitch_buf_l, 0, sizeof(ctx->pitch_buf_l));
    memset(ctx->pitch_buf_r, 0, sizeof(ctx->pitch_buf_r));
    ctx->pitch_write_idx = 0;
    ctx->pitch_phase = 0.0;
    ctx->orbit_phase = 0.0;

    ctx->eq_low.z1_l = ctx->eq_low.z2_l = ctx->eq_low.z1_r = ctx->eq_low.z2_r = 0.0f;
    ctx->eq_mid.z1_l = ctx->eq_mid.z2_l = ctx->eq_mid.z1_r = ctx->eq_mid.z2_r = 0.0f;
    ctx->eq_high.z1_l = ctx->eq_high.z2_l = ctx->eq_high.z1_r = ctx->eq_high.z2_r = 0.0f;

    for (int c = 0; c < NUM_COMBS; c++) {
        if (ctx->comb_l[c]) memset(ctx->comb_l[c], 0, (size_t)ctx->max_delays_l[c] * sizeof(float));
        if (ctx->comb_r[c]) memset(ctx->comb_r[c], 0, (size_t)ctx->max_delays_r[c] * sizeof(float));
        ctx->comb_idx_l[c] = 0;
        ctx->comb_idx_r[c] = 0;
        ctx->damp_store_l[c] = 0.0f;
        ctx->damp_store_r[c] = 0.0f;
    }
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
    if (!ctx || !interleaved || !params || frames <= 0) return;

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

    const int pitch_active = enabled && (fabsf(speed - 1.0f) >= 0.01f);
    const int reverb_active = enabled && (wet > 0.01f);
    const int spatial_active = enabled && (surround_3d > 0);
    const int eight_d_active = enabled && (eight_d != 0);
    const float loud_gain = (enabled && loudness_mb > 0) ? powf(10.0f, (float)loudness_mb / 2000.0f) : 1.0f;

    const double dp = pitch_active ? (1.0 - (double)speed) / (double)GRAIN_SIZE : 0.0;
    const double orbit_step = eight_d_active
        ? (2.0 * M_PI * (double)eight_d_rate) / (double)ctx->sample_rate
        : 0.0;
    const float stereo_width = 1.0f + ((float)surround_3d / 1000.0f) * 1.2f;

    if (enabled) {
        update_eq_if_needed(ctx, bass_db, mid_db, treble_db);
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

    /* Logarithmic cutoff coefficients for real-time 24-bar spectrum envelope */
    float band_accum[NUM_SPECTRUM_BANDS];
    memset(band_accum, 0, sizeof(band_accum));
    float prev_lp = 0.0f;

    for (int i = 0; i < frames; i++) {
        float left = finite_or(interleaved[i * 2], 0.0f);
        float right = finite_or(interleaved[i * 2 + 1], 0.0f);

        if (enabled) {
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
                ctx->pitch_buf_l[ctx->pitch_write_idx] = left;
                ctx->pitch_buf_r[ctx->pitch_write_idx] = right;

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

            /* 4) 4-comb damped stereo reverb */
            if (reverb_active) {
                float acc_l = 0.0f;
                float acc_r = 0.0f;
                float in_l = left * 0.28f;
                float in_r = right * 0.28f;

                for (int c = 0; c < NUM_COMBS; c++) {
                    int idx_l = ctx->comb_idx_l[c] % comb_len_l[c];
                    float out_l = ctx->comb_l[c][idx_l];
                    ctx->damp_store_l[c] = out_l * damp2 + ctx->damp_store_l[c] * damp1;
                    ctx->comb_l[c][idx_l] = in_l + ctx->damp_store_l[c] * feedback;
                    ctx->comb_idx_l[c] = (idx_l + 1) % comb_len_l[c];
                    acc_l += out_l;

                    int idx_r = ctx->comb_idx_r[c] % comb_len_r[c];
                    float out_r = ctx->comb_r[c][idx_r];
                    ctx->damp_store_r[c] = out_r * damp2 + ctx->damp_store_r[c] * damp1;
                    ctx->comb_r[c][idx_r] = in_r + ctx->damp_store_r[c] * feedback;
                    ctx->comb_idx_r[c] = (idx_r + 1) % comb_len_r[c];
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
                ctx->band_lp_state[b] += alpha * (mono - ctx->band_lp_state[b]);
                float band_val = fabsf(ctx->band_lp_state[b] - prev_lp);
                prev_lp = ctx->band_lp_state[b];
                if (band_val > band_accum[b]) band_accum[b] = band_val;
            }
        }
    }

    float inv_n = 1.0f / (float)frames;
    float rms_l = (float)sqrt(sum_sq_l * inv_n);
    float rms_r = (float)sqrt(sum_sq_r * inv_n);
    ctx->rms_left = ctx->rms_left * 0.55f + rms_l * 0.45f;
    ctx->rms_right = ctx->rms_right * 0.55f + rms_r * 0.45f;
    ctx->peak_level = block_peak > ctx->peak_level ? block_peak : ctx->peak_level * 0.85f;

    for (int b = 0; b < NUM_SPECTRUM_BANDS; b++) {
        float gain = 1.6f + (float)b * 0.09f;
        float target = clampf(band_accum[b] * gain, 0.0f, 1.0f);
        if (target > ctx->band_peaks[b]) {
            ctx->band_peaks[b] = ctx->band_peaks[b] * 0.35f + target * 0.65f;
        } else {
            ctx->band_peaks[b] = ctx->band_peaks[b] * 0.80f + target * 0.20f;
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
