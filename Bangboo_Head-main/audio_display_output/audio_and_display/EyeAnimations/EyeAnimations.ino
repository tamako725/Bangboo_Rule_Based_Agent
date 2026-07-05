#include "ESP32-HUB75-MatrixPanel-I2S-DMA.h"
#include <math.h>

/*--------------------- MATRIX PANEL CONFIG -------------------------*/
#define PANEL_RES_X 96
#define PANEL_RES_Y 48
#define PANEL_CHAIN 1

// Rewire-friendly ESP32-S3 HUB75 pin map.
// Avoids boot strapping pins, native USB pins, UART0, and common Flash/PSRAM pins.
static const HUB75_I2S_CFG::i2s_pins CUSTOM_S3_PINS = {
  4, 5, 6, 7, 8, 9,
  10, 11, 12, 13, 14,
  15, 16, 17
};

static constexpr uint8_t FPS = 25;
static constexpr uint16_t FRAME_MS = 1000 / FPS;
static constexpr uint16_t ANIM_FRAMES = 100;

// The source Lottie files are 2200x900. Scale to panel height and crop sides,
// matching the original wide composition on a 96x48 matrix.
static constexpr float SRC_W = 2200.0f;
static constexpr float SRC_H = 900.0f;
static constexpr float SRC_TO_PANEL = PANEL_RES_Y / SRC_H;
static constexpr float SRC_X_OFFSET = (PANEL_RES_X - (SRC_W * SRC_TO_PANEL)) * 0.5f;

static constexpr float EYE_GROUP_X = -436.0f;
static constexpr float EYE_GROUP_Y = 2.0f;
static constexpr float EYE_BASE_SIZE = 554.0f;
static constexpr float EYE_STROKE_W = 121.0f;
static constexpr float RIGHT_GROUP_SCALE = 82.759f;
static constexpr float LEFT_GROUP_SCALE = 83.062f;

MatrixPanel_I2S_DMA *display = nullptr;
uint16_t BLACK;
uint16_t EYE_GREEN;
static constexpr uint8_t EYE_GREEN_R = 178;
static constexpr uint8_t EYE_GREEN_G = 239;
static constexpr uint8_t EYE_GREEN_B = 76;

enum class ExpressionMode : uint8_t {
  AUTO,
  NORMAL,
  SAD,
  SLEEP,
};

static ExpressionMode expressionMode = ExpressionMode::AUTO;

struct Key2 {
  uint16_t frame;
  float x;
  float y;
};

struct Key1 {
  uint16_t frame;
  float value;
};

struct EyeKeys {
  const Key2 *pos;
  uint8_t posCount;
  const Key2 *scale;
  uint8_t scaleCount;
  float groupScale;
};

static const Key2 normalRightPos[] = {
  {0, 1977, 453}, {25, 1977, 453}, {31, 1977, 453}, {37, 2016, 453},
  {43, 1962, 453}, {50, 1977, 453}, {56, 1977, 453}, {62, 1984, 453},
  {68, 1977, 453}, {75, 1977, 453}, {100, 1977, 453},
};

static const Key2 normalLeftPos[] = {
  {0, 1097, 453}, {25, 1097, 453}, {31, 1097, 453}, {37, 1136, 453},
  {43, 1082, 453}, {50, 1097, 453}, {56, 1097, 453}, {62, 1104, 453},
  {68, 1097, 453}, {75, 1097, 453}, {100, 1097, 453},
};

static const Key2 normalScale[] = {
  {0, 100, 100}, {25, 100, 100}, {31, 100, 111.973f}, {37, 108.587f, 98.944f},
  {43, 95.845f, 100}, {50, 100, 100}, {56, 100, 100}, {62, 102, 102},
  {68, 100, 95.833f}, {75, 100, 100}, {100, 100, 100},
};

static const Key2 sadRightPos[] = {
  {0, 2001, 388}, {25, 2001, 388}, {31, 2001, 388}, {33, 2001, 388},
  {40, 2001, 388}, {45, 2001, 388}, {48, 2001, 388}, {55, 2001, 388},
  {59, 2001, 388}, {86, 1977, 453}, {100, 2001, 388},
};

static const Key2 sadLeftPos[] = {
  {0, 1071, 391}, {25, 1071, 391}, {31, 1071, 391}, {33, 1071, 391},
  {40, 1071, 391}, {45, 1071, 391}, {48, 1071, 391}, {55, 1071, 391},
  {59, 1071, 391}, {86, 1097, 453}, {100, 1071, 391},
};

static const Key2 sadScale[] = {
  {0, 100, 100}, {25, 100, 100}, {28, 100, 82.765f}, {31, 100, 110.341f},
  {33, 100, 100}, {40, 100, 100}, {43, 100, 82.765f}, {45, 100, 110.341f},
  {48, 100, 100}, {55, 100, 100}, {59, 100, 65.529f}, {86, 100, 100},
  {100, 100, 100},
};

static const Key2 blinkNormalScale[] = {
  {0, 100, 100}, {18, 100, 100}, {22, 100, 114.907f}, {23, 100, 102.48f},
  {25, 100, 114.907f}, {63, 100, 100}, {64, 100, 114.907f},
  {68, 100, 100}, {86, 100, 100},
};

static const Key2 blinkNormalRightPos[] = {
  {0, 1977, 453}, {18, 1977, 453}, {63, 1977, 453}, {86, 1977, 453},
};

static const Key2 blinkNormalLeftPos[] = {
  {0, 1097, 453}, {18, 1097, 453}, {63, 1097, 453}, {86, 1097, 453},
};

static const Key1 blinkNormalOpacity[] = {
  {0, 100}, {22, 100}, {23, 100}, {24, 0}, {25, 0},
  {60, 0}, {62, 0}, {63, 100}, {64, 100}, {100, 100},
};

static const Key1 sadOpacity[] = {
  {0, 0}, {24, 0}, {25, 100}, {59, 100}, {60, 0},
  {85, 0}, {100, 32},
};

static const Key1 sleepOpacity[] = {
  {0, 0}, {59, 0}, {60, 100}, {62, 100}, {63, 0}, {100, 0},
};

static const EyeKeys normalRight = {
  normalRightPos, sizeof(normalRightPos) / sizeof(normalRightPos[0]),
  normalScale, sizeof(normalScale) / sizeof(normalScale[0]),
  RIGHT_GROUP_SCALE,
};

static const EyeKeys normalLeft = {
  normalLeftPos, sizeof(normalLeftPos) / sizeof(normalLeftPos[0]),
  normalScale, sizeof(normalScale) / sizeof(normalScale[0]),
  LEFT_GROUP_SCALE,
};

static const EyeKeys sadRight = {
  sadRightPos, sizeof(sadRightPos) / sizeof(sadRightPos[0]),
  sadScale, sizeof(sadScale) / sizeof(sadScale[0]),
  RIGHT_GROUP_SCALE,
};

static const EyeKeys sadLeft = {
  sadLeftPos, sizeof(sadLeftPos) / sizeof(sadLeftPos[0]),
  sadScale, sizeof(sadScale) / sizeof(sadScale[0]),
  LEFT_GROUP_SCALE,
};

static const EyeKeys blinkNormalRight = {
  blinkNormalRightPos, sizeof(blinkNormalRightPos) / sizeof(blinkNormalRightPos[0]),
  blinkNormalScale, sizeof(blinkNormalScale) / sizeof(blinkNormalScale[0]),
  RIGHT_GROUP_SCALE,
};

static const EyeKeys blinkNormalLeft = {
  blinkNormalLeftPos, sizeof(blinkNormalLeftPos) / sizeof(blinkNormalLeftPos[0]),
  blinkNormalScale, sizeof(blinkNormalScale) / sizeof(blinkNormalScale[0]),
  LEFT_GROUP_SCALE,
};

static float easeAmount(float t) {
  t = constrain(t, 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

static Key2 sampleKey2(const Key2 *keys, uint8_t count, uint16_t frame) {
  if (frame <= keys[0].frame) {
    return keys[0];
  }

  for (uint8_t i = 1; i < count; ++i) {
    if (frame <= keys[i].frame) {
      const Key2 &a = keys[i - 1];
      const Key2 &b = keys[i];
      const float span = max(1, (int)b.frame - (int)a.frame);
      const float t = easeAmount((frame - a.frame) / span);
      return {frame, a.x + ((b.x - a.x) * t), a.y + ((b.y - a.y) * t)};
    }
  }

  return keys[count - 1];
}

static float sampleKey1(const Key1 *keys, uint8_t count, uint16_t frame) {
  if (frame <= keys[0].frame) {
    return keys[0].value;
  }

  for (uint8_t i = 1; i < count; ++i) {
    if (frame <= keys[i].frame) {
      const Key1 &a = keys[i - 1];
      const Key1 &b = keys[i];
      const float span = max(1, (int)b.frame - (int)a.frame);
      const float t = easeAmount((frame - a.frame) / span);
      return a.value + ((b.value - a.value) * t);
    }
  }

  return keys[count - 1].value;
}

static int16_t mapX(float x) {
  return (int16_t)lroundf((x * SRC_TO_PANEL) + SRC_X_OFFSET);
}

static int16_t mapY(float y) {
  return (int16_t)lroundf(y * SRC_TO_PANEL);
}

static uint16_t scaleEyeGreen(float coverage) {
  coverage = constrain(coverage, 0.0f, 1.0f);
  return display->color565(
    (uint8_t)lroundf(EYE_GREEN_R * coverage),
    (uint8_t)lroundf(EYE_GREEN_G * coverage),
    (uint8_t)lroundf(EYE_GREEN_B * coverage)
  );
}

static float ellipseCoverage(int16_t px, int16_t py, float cx, float cy, float rx, float ry) {
  static constexpr uint8_t SUBPIXELS = 4;
  uint8_t covered = 0;

  for (uint8_t sy = 0; sy < SUBPIXELS; ++sy) {
    const float sampleY = py + ((sy + 0.5f) / SUBPIXELS);
    const float dy = (sampleY - cy) / ry;

    for (uint8_t sx = 0; sx < SUBPIXELS; ++sx) {
      const float sampleX = px + ((sx + 0.5f) / SUBPIXELS);
      const float dx = (sampleX - cx) / rx;
      if ((dx * dx) + (dy * dy) <= 1.0f) {
        ++covered;
      }
    }
  }

  return (float)covered / (float)(SUBPIXELS * SUBPIXELS);
}

static void drawEllipseRing(int16_t cx, int16_t cy, int16_t rx, int16_t ry, int16_t stroke, uint16_t color) {
  if (rx <= 0 || ry <= 0 || stroke <= 0) {
    return;
  }

  const float outerCx = cx + 0.5f;
  const float outerCy = cy + 0.5f;
  const float outerRx = rx;
  const float outerRy = ry;
  const float innerRx = max(0.0f, (float)(rx - stroke));
  const float innerRy = max(0.0f, (float)(ry - stroke));

  for (int16_t y = cy - ry - 1; y <= cy + ry; ++y) {
    for (int16_t x = cx - rx - 1; x <= cx + rx; ++x) {
      float coverage = ellipseCoverage(x, y, outerCx, outerCy, outerRx, outerRy);

      if (innerRx > 0.0f && innerRy > 0.0f) {
        coverage -= ellipseCoverage(x, y, outerCx, outerCy, innerRx, innerRy);
      }

      if (coverage <= 0.0f) {
        continue;
      }

      display->drawPixel(x, y, scaleEyeGreen(coverage));
    }
  }
}

static void drawEye(const EyeKeys &eye, uint16_t frame) {
  const Key2 pos = sampleKey2(eye.pos, eye.posCount, frame);
  const Key2 scale = sampleKey2(eye.scale, eye.scaleCount, frame);

  const float sx = scale.x * 0.01f;
  const float sy = scale.y * 0.01f;
  const float groupScale = eye.groupScale * 0.01f;
  const float centerX = pos.x + (EYE_GROUP_X * sx);
  const float centerY = pos.y + (EYE_GROUP_Y * sy);
  const float baseRadius = EYE_BASE_SIZE * 0.5f * groupScale * SRC_TO_PANEL;
  const int16_t rx = max(2, (int)lroundf(baseRadius * sx));
  const int16_t ry = max(2, (int)lroundf(baseRadius * sy));
  const int16_t stroke = max(2, (int)lroundf(EYE_STROKE_W * groupScale * SRC_TO_PANEL));

  drawEllipseRing(mapX(centerX), mapY(centerY), rx, ry, stroke, EYE_GREEN);
}

static void fillMappedQuad(float x1, float y1, float x2, float y2, float x3, float y3,
                           float x4, float y4, uint16_t color) {
  const int16_t px1 = mapX(x1);
  const int16_t py1 = mapY(y1);
  const int16_t px2 = mapX(x2);
  const int16_t py2 = mapY(y2);
  const int16_t px3 = mapX(x3);
  const int16_t py3 = mapY(y3);
  const int16_t px4 = mapX(x4);
  const int16_t py4 = mapY(y4);

  display->fillTriangle(px1, py1, px2, py2, px3, py3, color);
  display->fillTriangle(px1, py1, px3, py3, px4, py4, color);
}

static void drawSleepEyes() {
  fillMappedQuad(1287, 393, 1286, 494, 1850, 516, 1852, 413, EYE_GREEN);
  fillMappedQuad(917, 390, 352, 412, 352, 515, 917, 495, EYE_GREEN);
}

static void drawSleepPose() {
  display->fillScreen(BLACK);
  drawSleepEyes();
}

static void drawPupilScaleAnimation(uint16_t frame) {
  display->fillScreen(BLACK);
  drawEye(normalRight, frame);
  drawEye(normalLeft, frame);
}

static void drawSadBlinkAnimation(uint16_t frame) {
  display->fillScreen(BLACK);

  const bool drawNormal =
    sampleKey1(blinkNormalOpacity, sizeof(blinkNormalOpacity) / sizeof(blinkNormalOpacity[0]), frame) >= 50.0f;
  const bool drawSad =
    sampleKey1(sadOpacity, sizeof(sadOpacity) / sizeof(sadOpacity[0]), frame) >= 50.0f;
  const bool drawSleep =
    sampleKey1(sleepOpacity, sizeof(sleepOpacity) / sizeof(sleepOpacity[0]), frame) >= 50.0f;

  if (drawNormal) {
    drawEye(blinkNormalRight, frame);
    drawEye(blinkNormalLeft, frame);
  }

  if (drawSad) {
    drawEye(sadRight, frame);
    drawEye(sadLeft, frame);
  }

  if (drawSleep) {
    drawSleepEyes();
  }
}

static const char *modeName(ExpressionMode mode) {
  switch (mode) {
    case ExpressionMode::AUTO:
      return "auto";
    case ExpressionMode::NORMAL:
      return "normal";
    case ExpressionMode::SAD:
      return "sad";
    case ExpressionMode::SLEEP:
      return "sleep";
  }
  return "unknown";
}

static void printCommandHelp() {
  Serial.println();
  Serial.println("[EyeAnimations] commands:");
  Serial.println("  state normal|sad|sleep|auto");
  Serial.println("  expression normal|sad|sleep|auto");
  Serial.println("  normal / sad / sleep / auto");
  Serial.println("  ?  help");
  Serial.printf("[EyeAnimations] mode=%s\n", modeName(expressionMode));
}

static bool setExpressionModeByName(String name) {
  name.trim();
  name.toLowerCase();

  if (name == "idle" || name == "attentive" || name == "curious" ||
      name == "happy" || name == "excited" || name == "normal") {
    expressionMode = ExpressionMode::NORMAL;
  } else if (name == "sad" || name == "startled" || name == "scared") {
    expressionMode = ExpressionMode::SAD;
  } else if (name == "sleep" || name == "sleepy") {
    expressionMode = ExpressionMode::SLEEP;
  } else if (name == "auto" || name == "demo") {
    expressionMode = ExpressionMode::AUTO;
  } else {
    return false;
  }

  Serial.printf("[EyeAnimations] mode=%s\n", modeName(expressionMode));
  return true;
}

static void handleSerial() {
  while (Serial.available() > 0) {
    String command = Serial.readStringUntil('\n');
    command.trim();
    if (command.length() == 0) {
      continue;
    }

    String lower = command;
    lower.toLowerCase();
    if (lower == "?" || lower == "help") {
      printCommandHelp();
      continue;
    }

    if (lower.startsWith("state ")) {
      command = command.substring(6);
    } else if (lower.startsWith("expression ")) {
      command = command.substring(11);
    }

    if (!setExpressionModeByName(command)) {
      Serial.printf("[EyeAnimations] unknown command: %s\n", command.c_str());
      printCommandHelp();
    }
  }
}


void setup() {
  Serial.begin(115200);
  Serial.setTimeout(20);
  delay(1000);
  Serial.println("[EyeAnimations] boot");
  Serial.println("[EyeAnimations] panel=96x48 chain=1 pins=custom-s3 driver=FM6124");

  HUB75_I2S_CFG mxconfig(PANEL_RES_X, PANEL_RES_Y, PANEL_CHAIN, CUSTOM_S3_PINS);
  mxconfig.double_buff = true;
  mxconfig.clkphase = false;
  mxconfig.gpio.e = 14;
  mxconfig.driver = HUB75_I2S_CFG::FM6124;

  display = new MatrixPanel_I2S_DMA(mxconfig);

  if (!display->begin()) {
    Serial.println("[EyeAnimations] Matrix begin failed");
    while (true) {
      delay(1000);
    }
  }

  Serial.println("[EyeAnimations] Matrix begin ok");
  display->setBrightness8(40);
  BLACK = display->color565(0, 0, 0);
  EYE_GREEN = display->color565(EYE_GREEN_R, EYE_GREEN_G, EYE_GREEN_B);
  display->clearScreen();
  drawPupilScaleAnimation(0);
  printCommandHelp();
  Serial.println("[EyeAnimations] animation start");
}

void loop() {
  static uint8_t animationIndex = 0;
  static uint16_t frame = 0;
  static uint32_t nextFrameAt = 0;

  handleSerial();

  const uint32_t now = millis();
  if ((int32_t)(now - nextFrameAt) < 0) {
    delay(1);
    return;
  }
  nextFrameAt = now + FRAME_MS;

  display->flipDMABuffer();

  ++frame;
  if (frame >= ANIM_FRAMES) {
    frame = 0;
    if (expressionMode == ExpressionMode::AUTO) {
      animationIndex = (animationIndex + 1) % 2;
    }
  }

  switch (expressionMode) {
    case ExpressionMode::AUTO:
      if (animationIndex == 0) {
        drawPupilScaleAnimation(frame);
      } else {
        drawSadBlinkAnimation(frame);
      }
      break;
    case ExpressionMode::NORMAL:
      drawPupilScaleAnimation(frame);
      break;
    case ExpressionMode::SAD:
      drawSadBlinkAnimation(frame);
      break;
    case ExpressionMode::SLEEP:
      drawSleepPose();
      break;
  }
}
