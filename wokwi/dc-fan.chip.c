/*
 * AirGuard IoT - Custom Wokwi Chip: 5V/12V Brushless DC Exhaust Fan
 * =================================================================
 * Phan tich nguyen ly dien & co hoc:
 *  - Quat hut DC 2 day (VCC, GND) duoc dong/ngat qua tiep diem thuong mo (NO)
 *    cua module Relay 1 kenh (GPIO26, Active-HIGH), cap tu nguon 5V rieng
 *    va noi chung GND tren breadboard.
 *  - Chan VCC dung INPUT_PULLDOWN: khi tiep diem Relay NO mo (ho mach),
 *    VCC tu keo xuong LOW -> quat ngat dien. Khi Relay dong COM->NO,
 *    VCC nhan +5V (HIGH).
 *  - Chan GND dung INPUT_PULLUP: bat buoc phai khep kin mach ve GND (LOW)
 *    thi dong dien moi chay qua cuon day quat. Neu dut day mass khi VCC=HIGH,
 *    man hinh quat se bao loi "ERR: NO GND".
 *  - Co quan tinh co hoc: tang toc muot 0 -> 2400 RPM (~0.5s) khi bat,
 *    va giam toc theo quan tinh 2400 -> 0 RPM (~0.8s) khi ngat dien.
 */

#include "wokwi-api.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>

#define FAN_W               96
#define FAN_H               112
#define FAN_CX              48
#define FAN_CY              46
#define FAN_MAX_RPM         2400
#define FAN_RAMP_UP_STEP    240   // +240 RPM / 50ms -> 0.5s ramp-up
#define FAN_COAST_DOWN_STEP 150   // -150 RPM / 50ms -> 0.8s coast-down
#define FRAME_INTERVAL_US   50000 // 20 FPS animation

// Wokwi Framebuffer RGBA little-endian: byte0=R, byte1=G, byte2=B, byte3=A
#define RGBA(r, g, b, a) \
  (((uint32_t)(a) << 24) | ((uint32_t)(b) << 16) | ((uint32_t)(g) << 8) | (uint32_t)(r))

// Quarter-wave sine table: SIN_Q[i] = round(sin(i * pi / 128) * 1024), i = 0..64
static const int16_t SIN_Q[65] = {
     0,   25,   50,   75,  100,  125,  150,  175,
   200,  224,  249,  273,  297,  321,  345,  369,
   392,  415,  438,  460,  482,  504,  526,  547,
   568,  589,  609,  629,  648,  667,  686,  704,
   724,  742,  759,  776,  792,  808,  823,  838,
   852,  866,  879,  891,  903,  915,  926,  936,
   946,  955,  964,  972,  980,  987,  993,  999,
  1004, 1009, 1013, 1016, 1019, 1021, 1023, 1024,
  1024
};

static int32_t fast_sin(int32_t idx) {
  idx &= 255;
  if (idx < 64)  return  SIN_Q[idx];
  if (idx < 128) return  SIN_Q[128 - idx];
  if (idx < 192) return -SIN_Q[idx - 128];
  return -SIN_Q[256 - idx];
}

static int32_t fast_cos(int32_t idx) {
  return fast_sin(idx + 64);
}

// Compact 5x7 pixel font for status bar characters
typedef struct {
  char ch;
  uint8_t cols[5];
} glyph_t;

static const glyph_t FONT5X7[] = {
  {' ', {0x00, 0x00, 0x00, 0x00, 0x00}},
  {'0', {0x3E, 0x51, 0x49, 0x45, 0x3E}},
  {'1', {0x00, 0x42, 0x7F, 0x40, 0x00}},
  {'2', {0x42, 0x61, 0x51, 0x49, 0x46}},
  {'3', {0x21, 0x41, 0x45, 0x4B, 0x31}},
  {'4', {0x18, 0x14, 0x12, 0x7F, 0x10}},
  {'5', {0x27, 0x45, 0x45, 0x45, 0x39}},
  {'6', {0x3C, 0x4A, 0x49, 0x49, 0x30}},
  {'7', {0x01, 0x71, 0x09, 0x05, 0x03}},
  {'8', {0x36, 0x49, 0x49, 0x49, 0x36}},
  {'9', {0x06, 0x49, 0x49, 0x29, 0x1E}},
  {'D', {0x7F, 0x41, 0x41, 0x22, 0x1C}},
  {'E', {0x7F, 0x49, 0x49, 0x49, 0x41}},
  {'F', {0x7F, 0x09, 0x09, 0x09, 0x01}},
  {'G', {0x3E, 0x41, 0x49, 0x49, 0x7A}},
  {'M', {0x7F, 0x02, 0x0C, 0x02, 0x7F}},
  {'N', {0x7F, 0x04, 0x08, 0x10, 0x7F}},
  {'O', {0x3E, 0x41, 0x41, 0x41, 0x3E}},
  {'P', {0x7F, 0x09, 0x09, 0x09, 0x06}},
  {'R', {0x7F, 0x09, 0x19, 0x29, 0x46}},
  {':', {0x00, 0x36, 0x36, 0x00, 0x00}},
  {'!', {0x00, 0x00, 0x5F, 0x00, 0x00}},
};

typedef struct {
  pin_t pin_vcc;
  pin_t pin_gnd;
  buffer_t fb;
  uint32_t width;
  uint32_t height;
  uint32_t *pixels;
  timer_t timer;
  int32_t rpm;
  int32_t angle;
  bool prev_powered;
  bool prev_gnd_fault;
  bool dirty;
} chip_state_t;

static inline void put_px(chip_state_t *chip, int x, int y, uint32_t col) {
  if (x >= 0 && x < (int)chip->width && y >= 0 && y < (int)chip->height) {
    chip->pixels[(uint32_t)y * chip->width + (uint32_t)x] = col;
  }
}

static void fill_rect(chip_state_t *chip, int x0, int y0, int w, int h, uint32_t col) {
  for (int y = y0; y < y0 + h; ++y) {
    for (int x = x0; x < x0 + w; ++x) {
      put_px(chip, x, y, col);
    }
  }
}

static void fill_circle(chip_state_t *chip, int cx, int cy, int r, uint32_t col) {
  int r2 = r * r;
  for (int dy = -r; dy <= r; ++dy) {
    for (int dx = -r; dx <= r; ++dx) {
      if (dx * dx + dy * dy <= r2) {
        put_px(chip, cx + dx, cy + dy, col);
      }
    }
  }
}

static void draw_ring(chip_state_t *chip, int cx, int cy, int r_in, int r_out, uint32_t col) {
  int ri2 = r_in * r_in;
  int ro2 = r_out * r_out;
  for (int dy = -r_out; dy <= r_out; ++dy) {
    for (int dx = -r_out; dx <= r_out; ++dx) {
      int d2 = dx * dx + dy * dy;
      if (d2 >= ri2 && d2 <= ro2) {
        put_px(chip, cx + dx, cy + dy, col);
      }
    }
  }
}

static void draw_char(chip_state_t *chip, int x, int y, char c, uint32_t col) {
  const uint8_t *cols = NULL;
  size_t count = sizeof(FONT5X7) / sizeof(FONT5X7[0]);
  for (size_t i = 0; i < count; ++i) {
    if (FONT5X7[i].ch == c) {
      cols = FONT5X7[i].cols;
      break;
    }
  }
  if (!cols) return;
  for (int cx = 0; cx < 5; ++cx) {
    uint8_t bits = cols[cx];
    for (int cy = 0; cy < 7; ++cy) {
      if (bits & (1u << cy)) {
        put_px(chip, x + cx, y + cy, col);
      }
    }
  }
}

static void draw_text(chip_state_t *chip, int x, int y, const char *s, uint32_t col) {
  while (*s) {
    draw_char(chip, x, y, *s++, col);
    x += 6;
  }
}

static void render_fan(chip_state_t *chip, bool powered, bool gnd_fault) {
  // Color palette
  const uint32_t COL_FRAME     = RGBA(24, 30, 42, 255);
  const uint32_t COL_BORDER    = RGBA(51, 65, 85, 255);
  const uint32_t COL_CAVITY    = RGBA(11, 15, 25, 255);
  const uint32_t COL_SCREW     = RGBA(100, 116, 139, 255);
  const uint32_t COL_SCREW_IN  = RGBA(30, 41, 59, 255);
  const uint32_t COL_RING      = gnd_fault ? RGBA(245, 158, 11, 255)
                               : (powered  ? RGBA(34, 197, 94, 255)
                                           : RGBA(71, 85, 105, 255));
  const uint32_t COL_BLADE     = (chip->rpm > 0) ? RGBA(56, 189, 248, 255) : RGBA(100, 116, 139, 255);
  const uint32_t COL_BLADE_HI  = (chip->rpm > 0) ? RGBA(186, 230, 253, 255) : RGBA(148, 163, 184, 255);
  const uint32_t COL_HUB       = RGBA(51, 65, 85, 255);
  const uint32_t COL_HUB_CAP   = RGBA(203, 213, 225, 255);
  const uint32_t COL_BAR_BG    = gnd_fault ? RGBA(120, 53, 15, 255)
                               : (powered  ? RGBA(20, 83, 45, 255)
                                           : RGBA(30, 41, 59, 255));
  const uint32_t COL_TXT       = gnd_fault ? RGBA(254, 243, 199, 255)
                               : (powered  ? RGBA(240, 253, 244, 255)
                                           : RGBA(148, 163, 184, 255));

  // 1. Square fan housing + 1px bezel
  fill_rect(chip, 0, 0, FAN_W, FAN_H, COL_FRAME);
  fill_rect(chip, 0, 0, FAN_W, 1, COL_BORDER);
  fill_rect(chip, 0, 91, FAN_W, 1, COL_BORDER);
  fill_rect(chip, 0, 0, 1, FAN_H, COL_BORDER);
  fill_rect(chip, FAN_W - 1, 0, 1, FAN_H, COL_BORDER);

  // 2. Four corner mounting screw holes (brushless DC fan frame)
  const int sx[4] = {9, FAN_W - 10, 9, FAN_W - 10};
  const int sy[4] = {9, 9, 82, 82};
  for (int i = 0; i < 4; ++i) {
    fill_circle(chip, sx[i], sy[i], 4, COL_SCREW);
    fill_circle(chip, sx[i], sy[i], 2, COL_SCREW_IN);
  }

  // 3. Circular shroud cavity + glowing status ring
  fill_circle(chip, FAN_CX, FAN_CY, 39, COL_CAVITY);
  draw_ring(chip, FAN_CX, FAN_CY, 37, 40, COL_RING);

  // 4. Five curved aerodynamic fan blades (swept circles with leading-edge highlight)
  for (int b = 0; b < 5; ++b) {
    int32_t base_ang = (chip->angle + (b * 256) / 5) & 255;
    for (int r = 12; r <= 32; r += 2) {
      int32_t curve = (r - 12) / 2; // subtle backward aerodynamic sweep
      int32_t ang = (base_ang + curve) & 255;
      int bx = FAN_CX + (int)((r * fast_cos(ang)) >> 10);
      int by = FAN_CY + (int)((r * fast_sin(ang)) >> 10);
      int rad = 3 + (r - 10) / 7; // widens from 3px near hub to 6px at tip
      fill_circle(chip, bx, by, rad, COL_BLADE);

      // Leading-edge highlight for 3D motion clarity
      int32_t ang_hi = (ang - 5) & 255;
      int hx = FAN_CX + (int)((r * fast_cos(ang_hi)) >> 10);
      int hy = FAN_CY + (int)((r * fast_sin(ang_hi)) >> 10);
      fill_circle(chip, hx, hy, (rad > 2) ? (rad - 2) : 1, COL_BLADE_HI);
    }
  }

  // Re-clip inner shroud edge cleanly so blades stay inside housing
  draw_ring(chip, FAN_CX, FAN_CY, 37, 40, COL_RING);

  // 5. Center motor hub + rotating shaft marker dot
  fill_circle(chip, FAN_CX, FAN_CY, 11, COL_HUB);
  fill_circle(chip, FAN_CX, FAN_CY, 8, COL_HUB_CAP);
  int mx = FAN_CX + (int)((5 * fast_cos(chip->angle)) >> 10);
  int my = FAN_CY + (int)((5 * fast_sin(chip->angle)) >> 10);
  fill_circle(chip, mx, my, 2, COL_FRAME);

  // 6. Bottom telemetry status bar (y = 92..111)
  fill_rect(chip, 1, 92, FAN_W - 2, 19, COL_BAR_BG);

  // Mini RPM progress bar along top of status bar
  int bar_w = (chip->rpm * (FAN_W - 4)) / FAN_MAX_RPM;
  if (bar_w > 0) {
    fill_rect(chip, 2, 93, bar_w, 2, RGBA(56, 189, 248, 255));
  }

  // Status text centered cleanly
  char label[20];
  if (gnd_fault) {
    snprintf(label, sizeof(label), "ERR: NO GND!");
  } else if (powered) {
    snprintf(label, sizeof(label), "ON  %4d RPM", (int)chip->rpm);
  } else {
    snprintf(label, sizeof(label), "OFF %4d RPM", (int)chip->rpm);
  }
  draw_text(chip, 12, 100, label, COL_TXT);

  // Push entire RGBA frame to Wokwi framebuffer in one transfer
  buffer_write(chip->fb, 0, chip->pixels, chip->width * chip->height * sizeof(uint32_t));
}

static void evaluate_power(chip_state_t *chip, bool *powered_out, bool *gnd_fault_out) {
  bool vcc_high = (pin_read(chip->pin_vcc) == HIGH);
  bool gnd_low  = (pin_read(chip->pin_gnd) == LOW);
  bool powered  = vcc_high && gnd_low;
  bool fault    = vcc_high && !gnd_low;

  if (powered != chip->prev_powered || fault != chip->prev_gnd_fault) {
    chip->prev_powered = powered;
    chip->prev_gnd_fault = fault;
    chip->dirty = true;
    if (fault) {
      printf("[DC-FAN] WARNING: VCC=HIGH nhung GND chua noi mass (ho mach)!\n");
    } else if (powered) {
      printf("[DC-FAN] Power ON (Relay NO closed) -> ramping up to %d RPM\n", FAN_MAX_RPM);
    } else {
      printf("[DC-FAN] Power OFF (Relay NO open) -> coasting down to 0 RPM\n");
    }
  }

  *powered_out = powered;
  *gnd_fault_out = fault;
}

static void on_pin_change(void *user_data, pin_t pin, uint32_t value) {
  (void)pin;
  (void)value;
  chip_state_t *chip = (chip_state_t *)user_data;
  bool powered = false, gnd_fault = false;
  evaluate_power(chip, &powered, &gnd_fault);
  if (chip->dirty) {
    render_fan(chip, powered, gnd_fault);
    chip->dirty = false;
  }
}

static void on_frame_tick(void *user_data) {
  chip_state_t *chip = (chip_state_t *)user_data;
  bool powered = false, gnd_fault = false;
  evaluate_power(chip, &powered, &gnd_fault);

  int32_t prev_rpm = chip->rpm;
  if (powered) {
    if (chip->rpm < FAN_MAX_RPM) {
      chip->rpm += FAN_RAMP_UP_STEP;
      if (chip->rpm > FAN_MAX_RPM) chip->rpm = FAN_MAX_RPM;
    }
  } else {
    if (chip->rpm > 0) {
      chip->rpm -= FAN_COAST_DOWN_STEP;
      if (chip->rpm < 0) chip->rpm = 0;
    }
  }

  if (chip->rpm > 0) {
    // Advance angle proportionally to RPM (at 2400 RPM: +22/256 rev per 50ms -> crisp visible spin)
    int32_t step = (chip->rpm * 22) / FAN_MAX_RPM;
    if (step < 1) step = 1;
    chip->angle = (chip->angle + step) & 255;
    chip->dirty = true;
  } else if (prev_rpm != 0) {
    chip->dirty = true;
  }

  if (chip->dirty) {
    render_fan(chip, powered, gnd_fault);
    chip->dirty = false;
  }
}

void chip_init(void) {
  chip_state_t *chip = (chip_state_t *)calloc(1, sizeof(chip_state_t));
  chip->pin_vcc = pin_init("VCC", INPUT_PULLDOWN);
  chip->pin_gnd = pin_init("GND", INPUT_PULLUP);
  chip->fb = framebuffer_init(&chip->width, &chip->height);
  chip->pixels = (uint32_t *)calloc(chip->width * chip->height, sizeof(uint32_t));
  chip->dirty = true;

  const pin_watch_config_t watch_cfg = {
    .edge = BOTH,
    .pin_change = on_pin_change,
    .user_data = chip,
  };
  pin_watch(chip->pin_vcc, &watch_cfg);
  pin_watch(chip->pin_gnd, &watch_cfg);

  const timer_config_t timer_cfg = {
    .callback = on_frame_tick,
    .user_data = chip,
  };
  chip->timer = timer_init(&timer_cfg);
  timer_start(chip->timer, FRAME_INTERVAL_US, true);

  bool powered = false, gnd_fault = false;
  evaluate_power(chip, &powered, &gnd_fault);
  render_fan(chip, powered, gnd_fault);
  chip->dirty = false;

  printf("[DC-FAN] Initialized (%ux%u display, max %d RPM)\n",
         chip->width, chip->height, FAN_MAX_RPM);
}
