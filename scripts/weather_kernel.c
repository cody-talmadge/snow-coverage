/* Experimental single-thread CPU kernel. No fast-math or GPU is required. */
#include <math.h>
#include <stdint.h>
#include <stddef.h>

#ifdef PRECISE_WEIGHTS
typedef double weight_t;
#else
typedef float weight_t;
#endif

static float interpolate(const float *field, int width, int top, int left,
                         weight_t fx, weight_t fy) {
    const float *a = field + top * width + left;
    weight_t first = a[0] * (1.0f - fx) + a[1] * fx;
    weight_t second = a[width] * (1.0f - fx) + a[width + 1] * fx;
    return first * (1.0f - fy) + second * fy;
}

void forecast_kernel(
    int height, int width, int source_width, int step_count,
    const int64_t *left, const int64_t *top, const weight_t *fx, const weight_t *fy,
    const float *initial, const float *elevation, const uint8_t *valid,
    const float *factor, const float *const *temperature,
    const float *const *reference, const float *const *precipitation,
    const float *days, const uint8_t *dry, const uint8_t *emit,
    float lapse, float ratio, float rate,
    float *depth, float *local, float *frames) {
    size_t cells = (size_t)height * width;
#ifdef TIME_INNER
    /* Keep one cell's state in registers for the entire weather sequence. */
    for (int row = 0; row < height; ++row) {
        for (int col = 0; col < width; ++col) {
            size_t k = (size_t)row * width + col;
            float value = initial[k];
            float local_temperature = 0.0f;
            frames[k] = value;
            int frame_index = 1;
            for (int step = 0; step < step_count; ++step) {
                if (!valid[k]) {
                    value = -9999.0f;
                } else {
                    if (step == 0 || temperature[step] != temperature[step - 1] ||
                        reference[step] != reference[step - 1]) {
                        float t = interpolate(temperature[step], source_width,
                                              top[row], left[col], fx[col], fy[row]);
                        float z = interpolate(reference[step], source_width,
                                              top[row], left[col], fx[col], fy[row]);
                        local_temperature = t - lapse * (elevation[k] - z) / 1000.0f;
                    }
                    if (!dry[step] && local_temperature <= 0.0f) {
                        float p = interpolate(precipitation[step], source_width,
                                              top[row], left[col], fx[col], fy[row]);
                        value += p / 10.0f * ratio;
                    }
                    float melt = fmaxf(local_temperature, 0.0f) * rate;
                    melt *= factor[k];
                    melt *= days[step];
                    melt /= 10.0f;
                    value -= melt * ratio;
                    value = fminf(1000.0f, fmaxf(0.0f, value));
                }
                if (emit[step]) {
                    frames[(size_t)frame_index * cells + k] = value;
                    ++frame_index;
                }
            }
        }
    }
#else
    for (size_t k = 0; k < cells; ++k) {
        depth[k] = initial[k];
        frames[k] = initial[k];
    }
    int frame_index = 1;
    for (int step = 0; step < step_count; ++step) {
        int refresh = step == 0 || temperature[step] != temperature[step - 1] ||
                      reference[step] != reference[step - 1];
        for (int row = 0; row < height; ++row) {
            for (int col = 0; col < width; ++col) {
                size_t k = (size_t)row * width + col;
                if (!valid[k]) {
                    depth[k] = -9999.0f;
                    continue;
                }
                if (refresh) {
                    float t = interpolate(temperature[step], source_width,
                                          top[row], left[col], fx[col], fy[row]);
                    float z = interpolate(reference[step], source_width,
                                          top[row], left[col], fx[col], fy[row]);
                    local[k] = t - lapse * (elevation[k] - z) / 1000.0f;
                }
                float value = depth[k];
                if (!dry[step] && local[k] <= 0.0f) {
                    float p = interpolate(precipitation[step], source_width,
                                          top[row], left[col], fx[col], fy[row]);
                    value += p / 10.0f * ratio;
                }
                float melt = fmaxf(local[k], 0.0f) * rate;
                melt *= factor[k];
                melt *= days[step];
                melt /= 10.0f;
                value -= melt * ratio;
                depth[k] = fminf(1000.0f, fmaxf(0.0f, value));
            }
        }
        if (emit[step]) {
            for (size_t k = 0; k < cells; ++k) {
                frames[(size_t)frame_index * cells + k] = depth[k];
            }
            ++frame_index;
        }
    }
#endif
}
