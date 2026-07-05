#include <Arduino.h>
#include <driver/i2s.h>
#include <math.h>

// ESP32-S3 -> two MAX98357 amps.
// Each amp has a fully separate I2S bus, so both SD pins can be driven high
// directly. No 210 kOhm right-channel mode resistor is needed in this layout.
static constexpr int PIN_LEFT_LRC = 4;    // Left MAX98357 LRC / LRCLK / WS
static constexpr int PIN_LEFT_BCLK = 5;   // Left MAX98357 BCLK
static constexpr int PIN_LEFT_DIN = 6;    // Left MAX98357 DIN
static constexpr int PIN_LEFT_SD = 7;     // Left MAX98357 SD / MODE

static constexpr int PIN_RIGHT_LRC = 8;   // Right MAX98357 LRC / LRCLK / WS
static constexpr int PIN_RIGHT_BCLK = 9;  // Right MAX98357 BCLK
static constexpr int PIN_RIGHT_DIN = 10;  // Right MAX98357 DIN
static constexpr int PIN_RIGHT_SD = 11;   // Right MAX98357 SD / MODE
static constexpr bool USE_SD_ENABLE_PINS = true;

static constexpr i2s_port_t I2S_LEFT_PORT = I2S_NUM_0;
static constexpr i2s_port_t I2S_RIGHT_PORT = I2S_NUM_1;
static constexpr uint32_t SAMPLE_RATE = 48000;
static constexpr size_t FRAMES_PER_BUFFER = 256;
static constexpr size_t SINE_TABLE_SIZE = 256;
static constexpr size_t MAX_VOICES = 24;
static constexpr uint32_t MOONLIGHT_STEP_SAMPLES = (SAMPLE_RATE * 185UL) / 1000UL;
static constexpr uint8_t STEPS_PER_BAR = 12;

static int32_t leftBuffer[FRAMES_PER_BUFFER * 2];
static int32_t rightBuffer[FRAMES_PER_BUFFER * 2];
static int32_t sineTable[SINE_TABLE_SIZE];
static uint32_t leftPhase = 0;
static uint32_t rightPhase = 0;
static uint8_t volume = 30;  // 0-255. Keep low for first speaker tests.
static bool muted = false;
static char mode = 'p';      // p=Moonlight piano, a=auto test, l=left, r=right, s=stereo

struct Voice {
  bool active;
  uint32_t phase;
  uint32_t step;
  uint32_t age;
  uint32_t length;
  uint8_t amp;
  uint8_t pan;  // 0=left, 255=right
};

static Voice voices[MAX_VOICES];
static uint32_t moonlightSample = 0;
static uint32_t nextMoonlightEventSample = 0;
static uint16_t moonlightStep = 0;

// A compact public-domain Moonlight Sonata opening progression approximation.
// MIDI note numbers: the right hand is arpeggiated as triplets; bass octaves are
// sustained at each bar. This is a lightweight synth arrangement, not a recording.
static const uint8_t moonlightArps[][3] = {
  {56, 61, 64}, // G#3 C#4 E4
  {56, 61, 64}, // G#3 C#4 E4
  {57, 61, 64}, // A3  C#4 E4
  {57, 62, 66}, // A3  D4  F#4
  {56, 60, 66}, // G#3 C4  F#4
  {56, 61, 64}, // G#3 C#4 E4
  {54, 60, 63}, // F#3 C4  D#4
  {56, 61, 64}, // G#3 C#4 E4
};

static const uint8_t moonlightBass[][2] = {
  {37, 49}, // C#2 C#3
  {35, 47}, // B1  B2
  {33, 45}, // A1  A2
  {30, 42}, // F#1 F#2
  {32, 44}, // G#1 G#2
  {37, 49}, // C#2 C#3
  {32, 44}, // G#1 G#2
  {37, 49}, // C#2 C#3
};

static uint32_t phaseStep(float frequencyHz) {
  return (uint32_t)((frequencyHz * 4294967296.0f) / (float)SAMPLE_RATE);
}

static uint32_t midiToPhaseStep(uint8_t midiNote) {
  const float frequency = 440.0f * powf(2.0f, ((float)midiNote - 69.0f) / 12.0f);
  return phaseStep(frequency);
}

static int32_t tableSin(uint32_t phase) {
  return sineTable[phase >> 24];
}

static int32_t sineSample(uint32_t phase, uint8_t vol) {
  return (int32_t)(((int64_t)tableSin(phase) * vol) / 255);
}

static void setAmplifiersEnabled(bool enabled) {
  if (!USE_SD_ENABLE_PINS) {
    return;
  }

  digitalWrite(PIN_LEFT_SD, enabled ? HIGH : LOW);
  digitalWrite(PIN_RIGHT_SD, enabled ? HIGH : LOW);
}

static char currentRenderMode() {
  if (mode != 'a') {
    return mode;
  }

  const uint32_t phaseMs = millis() % 8000;
  if (phaseMs < 2500) {
    return 'l';
  }
  if (phaseMs < 5000) {
    return 'r';
  }
  return 's';
}

static void triggerVoice(uint8_t midiNote, uint8_t amp, uint8_t pan, uint32_t length) {
  size_t slot = 0;
  uint32_t oldestAge = 0;

  for (size_t i = 0; i < MAX_VOICES; ++i) {
    if (!voices[i].active) {
      slot = i;
      break;
    }
    if (voices[i].age >= oldestAge) {
      oldestAge = voices[i].age;
      slot = i;
    }
  }

  voices[slot] = {
    true,
    0,
    midiToPhaseStep(midiNote),
    0,
    length,
    amp,
    pan,
  };
}

static void triggerMoonlightStep() {
  const size_t barCount = sizeof(moonlightArps) / sizeof(moonlightArps[0]);
  const uint8_t bar = (moonlightStep / STEPS_PER_BAR) % barCount;
  const uint8_t noteInTriplet = moonlightStep % 3;

  if ((moonlightStep % STEPS_PER_BAR) == 0) {
    const uint32_t bassLength = MOONLIGHT_STEP_SAMPLES * STEPS_PER_BAR;
    triggerVoice(moonlightBass[bar][0], 34, 52, bassLength);
    triggerVoice(moonlightBass[bar][1], 24, 72, bassLength);
  }

  const uint32_t arpLength = MOONLIGHT_STEP_SAMPLES * 9;
  const uint8_t pan = 135 + (noteInTriplet * 28);
  triggerVoice(moonlightArps[bar][noteInTriplet], 18, pan, arpLength);

  ++moonlightStep;
  if (moonlightStep >= barCount * STEPS_PER_BAR) {
    moonlightStep = 0;
  }
}

static int32_t voiceEnvelope(const Voice &voice) {
  const uint32_t attack = 360;
  const uint32_t release = min<uint32_t>(voice.length / 3, SAMPLE_RATE / 2);

  if (voice.age >= voice.length) {
    return 0;
  }

  if (voice.age < attack) {
    return (int32_t)((voice.age * 65535UL) / attack);
  }

  if (voice.age > voice.length - release) {
    const uint32_t remaining = voice.length - voice.age;
    return (int32_t)((remaining * 65535UL) / release);
  }

  const uint32_t sustainAge = voice.age - attack;
  const uint32_t sustainLength = max<uint32_t>(1, voice.length - attack - release);
  return 42000 - (int32_t)((sustainAge * 15000UL) / sustainLength);
}

static void renderMoonlightAudio() {
  for (size_t i = 0; i < FRAMES_PER_BUFFER; ++i) {
    while (moonlightSample >= nextMoonlightEventSample) {
      triggerMoonlightStep();
      nextMoonlightEventSample += MOONLIGHT_STEP_SAMPLES;
    }

    int64_t leftMix = 0;
    int64_t rightMix = 0;

    for (size_t v = 0; v < MAX_VOICES; ++v) {
      Voice &voice = voices[v];
      if (!voice.active) {
        continue;
      }

      const int32_t env = voiceEnvelope(voice);
      if (env <= 0) {
        voice.active = false;
        continue;
      }

      const int64_t fundamental = tableSin(voice.phase);
      const int64_t harmonic2 = tableSin(voice.phase * 2) / 5;
      const int64_t harmonic3 = tableSin(voice.phase * 3) / 9;
      const int64_t wave = fundamental + harmonic2 + harmonic3;
      const int64_t sample = (((wave / 2) * voice.amp) / 255 * env) / 65535;

      leftMix += (sample * (255 - voice.pan)) / 255;
      rightMix += (sample * voice.pan) / 255;

      voice.phase += voice.step;
      ++voice.age;
    }

    const uint8_t effectiveVolume = muted ? 0 : volume;
    const int32_t left = (int32_t)((leftMix * effectiveVolume) / 255);
    const int32_t right = (int32_t)((rightMix * effectiveVolume) / 255);

    leftBuffer[(i * 2) + 0] = left;
    leftBuffer[(i * 2) + 1] = 0;
    rightBuffer[(i * 2) + 0] = right;
    rightBuffer[(i * 2) + 1] = 0;

    ++moonlightSample;
  }
}

static void renderTestAudio() {
  static const uint32_t LEFT_STEP = phaseStep(440.0f);
  static const uint32_t RIGHT_STEP = phaseStep(660.0f);

  const char renderMode = currentRenderMode();
  const uint8_t effectiveVolume = muted ? 0 : volume;

  for (size_t i = 0; i < FRAMES_PER_BUFFER; ++i) {
    leftPhase += LEFT_STEP;
    rightPhase += RIGHT_STEP;

    int32_t left = sineSample(leftPhase, effectiveVolume);
    int32_t right = sineSample(rightPhase, effectiveVolume);

    if (renderMode == 'l') {
      right = 0;
    } else if (renderMode == 'r') {
      left = 0;
    }

    leftBuffer[(i * 2) + 0] = left;
    leftBuffer[(i * 2) + 1] = 0;
    rightBuffer[(i * 2) + 0] = right;
    rightBuffer[(i * 2) + 1] = 0;
  }
}

static void renderAudio() {
  if (mode == 'p') {
    renderMoonlightAudio();
  } else {
    renderTestAudio();
  }
}

static bool setupI2S(i2s_port_t port, int bclkPin, int lrcPin, int dinPin, const char *name) {
  const i2s_config_t i2sConfig = {
    .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX),
    .sample_rate = SAMPLE_RATE,
    .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT,
    .channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT,
    .communication_format = I2S_COMM_FORMAT_I2S,
    .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
    .dma_buf_count = 8,
    .dma_buf_len = FRAMES_PER_BUFFER,
    .use_apll = false,
    .tx_desc_auto_clear = true,
    .fixed_mclk = 0,
  };

  esp_err_t err = i2s_driver_install(port, &i2sConfig, 0, nullptr);
  if (err != ESP_OK) {
    Serial.printf("[MAX98357] %s i2s_driver_install failed: %d\n", name, err);
    return false;
  }

  const i2s_pin_config_t pinConfig = {
    .bck_io_num = bclkPin,
    .ws_io_num = lrcPin,
    .data_out_num = dinPin,
    .data_in_num = I2S_PIN_NO_CHANGE,
  };

  err = i2s_set_pin(port, &pinConfig);
  if (err != ESP_OK) {
    Serial.printf("[MAX98357] %s i2s_set_pin failed: %d\n", name, err);
    return false;
  }

  i2s_zero_dma_buffer(port);
  return true;
}

static void printHelp() {
  Serial.println();
  Serial.println("[MAX98357] commands:");
  Serial.println("  p  Moonlight Sonata soft piano loop");
  Serial.println("  a  auto test: left, right, stereo");
  Serial.println("  l  left channel only test tone");
  Serial.println("  r  right channel only test tone");
  Serial.println("  s  stereo test tones");
  Serial.println("  m  mute and shutdown amps");
  Serial.println("  u  unmute and enable amps");
  Serial.println("  +  volume up");
  Serial.println("  -  volume down");
  Serial.println("  ?  help");
  Serial.printf("[MAX98357] mode=%c volume=%u muted=%s\n", mode, volume, muted ? "yes" : "no");
}

static void handleSerial() {
  while (Serial.available() > 0) {
    const char c = (char)Serial.read();
    if (c == 'p' || c == 'a' || c == 'l' || c == 'r' || c == 's') {
      mode = c;
    } else if (c == 'm') {
      muted = true;
      setAmplifiersEnabled(false);
    } else if (c == 'u') {
      muted = false;
      setAmplifiersEnabled(true);
    } else if (c == '+') {
      volume = min<uint8_t>(volume + 8, 160);
    } else if (c == '-') {
      volume = (volume > 8) ? volume - 8 : 0;
    } else if (c == '?') {
      printHelp();
      continue;
    } else {
      continue;
    }

    Serial.printf("[MAX98357] mode=%c volume=%u muted=%s\n", mode, volume, muted ? "yes" : "no");
  }
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("[MAX98357] ESP32-S3 dual I2S Moonlight piano test");
  Serial.println("[MAX98357] source reference: Beethoven Piano Sonata No.14, public domain");

  for (size_t i = 0; i < SINE_TABLE_SIZE; ++i) {
    const float angle = (2.0f * 3.14159265358979323846f * (float)i) / (float)SINE_TABLE_SIZE;
    sineTable[i] = (int32_t)(sinf(angle) * 2147483647.0f);
  }

  if (USE_SD_ENABLE_PINS) {
    pinMode(PIN_LEFT_SD, OUTPUT);
    pinMode(PIN_RIGHT_SD, OUTPUT);
    setAmplifiersEnabled(false);
  }

  if (!setupI2S(I2S_LEFT_PORT, PIN_LEFT_BCLK, PIN_LEFT_LRC, PIN_LEFT_DIN, "left") ||
      !setupI2S(I2S_RIGHT_PORT, PIN_RIGHT_BCLK, PIN_RIGHT_LRC, PIN_RIGHT_DIN, "right")) {
    Serial.println("[MAX98357] I2S setup failed");
    while (true) {
      delay(1000);
    }
  }

  setAmplifiersEnabled(true);
  printHelp();
}

void loop() {
  handleSerial();
  renderAudio();

  size_t bytesWritten = 0;
  const esp_err_t leftErr = i2s_write(
    I2S_LEFT_PORT,
    leftBuffer,
    sizeof(leftBuffer),
    &bytesWritten,
    portMAX_DELAY
  );

  if (leftErr != ESP_OK || bytesWritten != sizeof(leftBuffer)) {
    Serial.printf("[MAX98357] left i2s_write err=%d bytes=%u\n", leftErr, (unsigned)bytesWritten);
  }

  bytesWritten = 0;
  const esp_err_t rightErr = i2s_write(
    I2S_RIGHT_PORT,
    rightBuffer,
    sizeof(rightBuffer),
    &bytesWritten,
    portMAX_DELAY
  );

  if (rightErr != ESP_OK || bytesWritten != sizeof(rightBuffer)) {
    Serial.printf("[MAX98357] right i2s_write err=%d bytes=%u\n", rightErr, (unsigned)bytesWritten);
  }
}
