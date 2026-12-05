/*
 * AirGuard IoT - Custom Wokwi DC Exhaust Fan Chip (5V / 12V)
 * ==========================================================
 * Mo phong quat hut DC 2 chan (VCC, GND) dieu khien qua tiep diem NO cua Relay:
 *  - Kiem tra mach kin thuc te: quat CHI quay khi VCC = HIGH (tu Relay NO -> nguon 5V)
 *    VA GND = LOW (noi chung mass GND).
 *  - Co quan tinh dong co: tang toc muot 0 -> 2400 RPM (~0.5s) khi dong Relay,
 *    giam toc theo quan tinh 2400 -> 0 RPM (~0.75s) khi ngat Relay.
 *  - Hien thi truc quan 5 canh quat xoay dong tren Framebuffer 96x112 cung toc do RPM.
 *
 * Huong dan nap tren Wokwi Web:
 *  1. Nhan F1 -> "Add Custom Chip" (hoac bam nut "+" -> Custom Chip)
 *  2. Dat ten: dc-fan, chon ngon ngu: C
 *  3. Dan file nay vao `dc-fan.chip.c` va file JSON vao `dc-fan.chip.json`.
 */

#include "wokwi-api.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>

#define FAN_W           96
#define FAN_H           112
#define FAN_CX          48
#define FAN_CY          48
#define MAX_RPM         2400
#define RAMP_UP_STEP    240
#define RAMP_DOWN_STEP  160
#define FRAME_US        50000  /* 20 FPS */

/* Little-endian 32-bit RGBA pixel packing for Wokwi Framebuffer */
#define RGBA(r, g, b, a) \
  (((uint32_t)(a) << 24) | ((uint32_t)(b) << 16) | ((uint32_t)(g) << 8) | (uint32_t)(r))

/* Quarter-wave sine table: sin(i * pi / 128) * 1024 for i = 0..64 */
static const int16_t SIN_Q[65] = {
     0,   25,   50,   75,  100,  125,  150,  175,
   200,  224,  249,  273,  297,  321,  345,  369,
   392,  415,  438,  461,  483,  505,  527,  548,
   569,  590,  610,  630,  650,  669,  688,  706,
   724,  742,  759,  776,  792,  808,  823,  838,
   852,  866,  879,  892,  904,  916,  927,  937,
   947,  956,  965,  973,  981,  988,  994, 1000,
  1005, 1009, 1013, 1016, 1019, 1021, 1023, 1024,
  1024
};

static int16_t fast_sin256(uint8_t a) {
  if (a < 64)  return SIN_Q[a];
  if (a < 128) return SIN_Q[128 - a];
  if (a < 192) return -SIN_Q[a - 128];
  return -SIN_Q[256 - a];
}

static int16_t fast_cos256(uint8_t a) {
  return fast_sin256((uint8_t)(a + 64));
}

/* Compact 5x7 font (each char = 5 columns, LSB = top row) */
static const uint8_t* get_glyph(char c) {
  static const uint8_t G_SPACE[5] = {0x00, 0x00, 0x00, 0x00, 0x00};
  static const uint8_t G_COLON[5] = {0x00, 0x36, 0x36, 0x00, 0x00};
  static const uint8_t G_EXCL[5]  = {0x00, 0x00, 0x5F, 0x00, 0x00};
  static const uint8_t G_DASH[5]  = {0x08, 0x08, 0x08, 0x08, 0x08};
  static const uint8_t G_DIGITS[10][5] = {
    {0x3E, 0x51, 0x49, 0x45, 0x3E}, /* 0 */
    {0x00, 0x42, 0x7F, 0x40, 0x00}, /* 1 */
    {0x42, 0x61, 0x51, 0x49, 0x46}, /* 2 */
    {0x21, 0x41, 0x45, 0x4B, 0x31}, /* 3 */
    {0x18, 0x14, 0x12, 0x7F, 0x10}, /* 4 */
    {0x27, 0x45, 0x45, 0x45, 0x39}, /* 5 */
    {0x3C, 0x4A, 0x49, 0x49, 0x30}, /* 6 */
    {0x01, 0x71, 0x09, 0x05, 0x03}, /* 7 */
    {0x36, 0x49, 0x49, 0x49, 0x36}, /* 8 */
    {0x06, 0x49, 0x49, 0x29, 0x1E}, /* 9 */
  };
  static const uint8_t G_A[5] = {0x7E, 0x11, 0x11, 0x11, 0x7E};
  static const uint8_t G_D[5] = {0x7F, 0x41, 0x41, 0x22, 0x1C};
  static const uint8_t G_E[5] = {0x7F, 0x49, 0x49, 0x49, 0x41};
  static const uint8_t G_F[5] = {0x7F, 0x09, 0x09, 0x09, 0x01};
  static const uint8_t G_G[5] = {0x3E, 0x41, 0x49, 0x49, 0x7A};
  static const uint8_t G_M[5] = {0x7F, 0x02, 0x0C, 0x02, 0x7F};
  static const uint8_t G_N[5] = {0x7F, 0x04, 0x08, 0x10, 0x7F};
  static const uint8_t G_O[5] = {0x3E, 0x41, 0x41, 0x41, 0x3E};
  static const uint8_t G_P[5] = {0x7F, 0x09, 0x09, 0x09, 0x06};
  static const uint8_t G_R[5] = {0x7F, 0x09, 0x19, 0x29, 0x46};

  if (c >= '0' && c <= '9') return G_DIGITS[c - '0'];
  switch (c) {
    case 'A': return G_A;
    case 'D': return G_D;
    case 'E': return G_E;
    case 'F': return G_F;
    case 'G': return G_G;
    case 'M': return G_M;
    case 'N': return G_N;
    case 'O': return G_O;
    case 'P': return G_P;
    case 'R': return G_R;
    case ':': return G_COLON;
    case '!': return G_EXCL;
    case '-': return G_DASH;
    default:  return G_SPACE;
  }
}

typedef struct {
  pin_t pin_vcc;
  pin_t pin_gnd;
  buffer_t fb;
  uint32_t width;
  uint32_t height;
  uint32_t *pixels;
  timer_t timer;

  bool vcc_high;
  bool gnd_low;
  bool powered;
  int32_t rpm;
  uint8_t angle;
  bool dirty;
} chip_state_t;

static inline void put_px(chip_state_t *chip, int x, int y, uint32_t col) {
  if (x >= 0 && x < (int)chip->width && y >= 0 && y < (int)chip->height) {
    chip->pixels[y * chip->width + x] = col;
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

static void draw_text(chip_state_t *chip, int x, int y, const char *str, uint32_t col) {
  while (*str) {
    const uint8_t *g = get_glyph(*str++);
    for (int cx = 0; cx < 5; ++cx) {
      uint8_t bits = g[cx];
      for (int cy = 0; cy < 7; ++cy) {
        if (bits & (1u << cy)) {
          put_px(chip, x + cx, y + cy, col);
        }
      }
    }
    x += 6;
  }
}

static void render_fan(chip_state_t *chip) {
  const uint32_t C_CASING    = RGBA(28, 33, 44, 255);
  const uint32_t C_BORDER    = RGBA(68, 78, 96, 255);
  const uint32_t C_CAVITY    = RGBA(12, 16, 24, 255);
  const uint32_t C_SCREW     = RGBA(120, 132, 150, 255);
  const uint32_t C_SCREW_IN  = RGBA(45, 52, 65, 255);
  const uint32_t C_RING_ON   = RGBA(34, 211, 136, 255);
  const uint32_t C_RING_OFF  = RGBA(72, 82, 98, 255);
  const uint32_t C_RING_ERR  = RGBA(245, 158, 11, 255);
  const uint32_t C_BLADE_ON  = RGBA(56, 189, 248, 255);
  const uint32_t C_BLADE_HI  = RGBA(165, 243, 252, 255);
  const uint32_t C_BLADE_OFF = RGBA(100, 116, 139, 255);
  const uint32_t C_BLADE_LO  = RGBA(148, 163, 184, 255);
  const uint32_t C_HUB       = RGBA(30, 41, 59, 255);
  const uint32_t C_HUB_RING  = RGBA(148, 163, 184, 255);
  const uint32_t C_FOOTER_BG = RGBA(15, 23, 42, 255);
  const uint32_t C_TXT_ON    = RGBA(74, 222, 128, 255);
  const uint32_t C_TXT_OFF   = RGBA(148, 163, 184, 255);
  const uint32_t C_TXT_ERR   = RGBA(251, 191, 36, 255);

  /* 1. Square fan housing (top 96x96) */
  fill_rect(chip, 0, 0, FAN_W, 96, C_CASING);
  fill_rect(chip, 0, 0, FAN_W, 2, C_BORDER);
  fill_rect(chip, 0, 94, FAN_W, 2, C_BORDER);
  fill_rect(chip, 0, 0, 2, 96, C_BORDER);
  fill_rect(chip, FAN_W - 2, 0, 2, 96, C_BORDER);

  /* 4 corner mounting screws */
  const int sx[4] = {9, 86, 9, 86};
  const int sy[4] = {9, 9, 86, 86};
  for (int i = 0; i < 4; ++i) {
    fill_circle(chip, sx[i], sy[i], 4, C_SCREW);
    fill_circle(chip, sx[i], sy[i], 2, C_SCREW_IN);
  }

  /* 2. Fan circular shroud cavity */
  fill_circle(chip, FAN_CX, FAN_CY, 40, C_CAVITY);

  bool fault_no_gnd = (chip->vcc_high && !chip->gnd_low);
  uint32_t ring_col = fault_no_gnd ? C_RING_ERR : (chip->rpm > 0 ? C_RING_ON : C_RING_OFF);
  draw_ring(chip, FAN_CX, FAN_CY, 38, 41, ring_col);

  /* Subtle motion blur halo at high RPM */
  if (chip->rpm >= 1200) {
    draw_ring(chip, FAN_CX, FAN_CY, 22, 35, RGBA(18, 46, 62, 255));
  }

  /* 3. Draw 5 aerodynamic curved fan blades */
  uint32_t b_main = (chip->rpm > 0) ? C_BLADE_ON : C_BLADE_OFF;
  uint32_t b_edge = (chip->rpm > 0) ? C_BLADE_HI : C_BLADE_LO;

  for (int blade = 0; blade < 5; ++blade) {
    uint8_t base_a = (uint8_t)(chip->angle + (blade * 256) / 5);
    for (int r = 13; r <= 34; r += 2) {
      /* Slight aerodynamic sweep backward with radius */
      uint8_t a = (uint8_t)(base_a + (r - 13) / 2);
      int bx = FAN_CX + ((r * (int)fast_cos256(a)) >> 10);
      int by = FAN_CY + ((r * (int)fast_sin256(a)) >> 10);
      int rad = 3 + (r - 13) / 6; /* widens from 3px at root to 6px at tip */
      fill_circle(chip, bx, by, rad, b_main);

      /* Leading-edge highlight */
      uint8_t ah = (uint8_t)(a - 4);
      int hx = FAN_CX + ((r * (int)fast_cos256(ah)) >> 10);
      int hy = FAN_CY + ((r * (int)fast_sin256(ah)) >> 10);
      fill_circle(chip, hx, hy, rad > 4 ? 2 : 1, b_edge);
    }
  }

  /* 4. Center motor hub + rotation marker dot */
  fill_circle(chip, FAN_CX, FAN_CY, 11, C_HUB_RING);
  fill_circle(chip, FAN_CX, FAN_CY, 9, C_HUB);
  int dx = FAN_CX + ((5 * (int)fast_cos256(chip->angle)) >> 10);
  int dy = FAN_CY + ((5 * (int)fast_sin256(chip->angle)) >> 10);
  fill_circle(chip, dx, dy, 2, chip->rpm > 0 ? C_RING_ON : C_BORDER);

  /* 5. Status footer bar (y = 96..111) */
  fill_rect(chip, 0, 96, FAN_W, 16, C_FOOTER_BG);
  fill_rect(chip, 0, 96, FAN_W, 1, ring_col);

  if (fault_no_gnd) {
    draw_text(chip, 9, 101, "NO GND ERR!", C_TXT_ERR);
  } else {
    char line[20];
    if (chip->powered) {
      snprintf(line, sizeof(line), "ON %4d RPM", (int)chip->rpm);
      draw_text(chip, 6, 101, line, C_TXT_ON);
    } else if (chip->rpm > 0) {
      snprintf(line, sizeof(line), "OFF%4d RPM", (int)chip->rpm);
      draw_text(chip, 6, 101, line, C_TXT_OFF);
    } else {
      draw_text(chip, 6, 101, "FAN:OFF 0RPM", C_TXT_OFF);
    }
  }

  buffer_write(chip->fb, 0, chip->pixels, chip->width * chip->height * sizeof(uint32_t));
}

static void update_power_state(chip_state_t *chip) {
  bool prev_powered = chip->powered;
  bool prev_vcc = chip->vcc_high;
  bool prev_gnd = chip->gnd_low;

  chip->vcc_high = (pin_read(chip->pin_vcc) == HIGH);
  chip->gnd_low  = (pin_read(chip->pin_gnd) == LOW);
  chip->powered  = (chip->vcc_high && chip->gnd_low);

  if (chip->powered != prev_powered) {
    if (chip->powered) {
      printf("[DC-FAN] Power ON (VCC=HIGH, GND=LOW) -> Spinning UP to %d RPM\n", MAX_RPM);
    } else {
      printf("[DC-FAN] Power OFF -> Coasting down to 0 RPM\n");
    }
    chip->dirty = true;
  } else if (chip->vcc_high != prev_vcc || chip->gnd_low != prev_gnd) {
    if (chip->vcc_high && !chip->gnd_low) {
      printf("[DC-FAN] WARNING: VCC=HIGH nhung thieu ket noi GND!\n");
    }
    chip->dirty = true;
  }
}

static void on_pin_change(void *user_data, pin_t pin, uint32_t value) {
  (void)pin;
  (void)value;
  chip_state_t *chip = (chip_state_t *)user_data;
  update_power_state(chip);
}

static void on_timer(void *user_data) {
  chip_state_t *chip = (chip_state_t *)user_data;
  update_power_state(chip);

  int32_t prev_rpm = chip->rpm;
  if (chip->powered) {
    if (chip->rpm < MAX_RPM) {
      chip->rpm += RAMP_UP_STEP;
      if (chip->rpm > MAX_RPM) chip->rpm = MAX_RPM;
    }
  } else {
    if (chip->rpm > 0) {
      chip->rpm -= RAMP_DOWN_STEP;
      if (chip->rpm < 0) chip->rpm = 0;
    }
  }

  if (chip->rpm > 0) {
    /* Smooth visual rotation proportional to RPM (2400 RPM -> +26/256 rev per 50ms frame) */
    int32_t step = (chip->rpm * 26) / MAX_RPM;
    if (step < 2) step = 2;
    chip->angle = (uint8_t)(chip->angle + step);
    chip->dirty = true;
  } else if (prev_rpm > 0) {
    chip->dirty = true;
  }

  if (chip->dirty) {
    render_fan(chip);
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

  update_power_state(chip);
  render_fan(chip);
  chip->dirty = false;

  const timer_config_t timer_cfg = {
    .callback = on_timer,
    .user_data = chip,
  };
  chip->timer = timer_init(&timer_cfg);
  timer_start(chip->timer, FRAME_US, true);

  printf("[DC-FAN] AirGuard DC Exhaust Fan initialized (%lux%lu)\n",
         (unsigned long)chip->width, (unsigned long)chip->height);
}
