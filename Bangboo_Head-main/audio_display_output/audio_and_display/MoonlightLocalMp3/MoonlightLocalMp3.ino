#include <Arduino.h>
#include <SPIFFS.h>

#include "AudioFileSourceSPIFFS.h"
#include "AudioFileSourceID3.h"
#include "AudioGeneratorMP3.h"
#include "AudioOutput.h"
#include "AudioOutputI2S.h"

// Left MAX98357, fully separated pins.
static constexpr int PIN_LEFT_LRC = 4;
static constexpr int PIN_LEFT_BCLK = 5;
static constexpr int PIN_LEFT_DIN = 6;
static constexpr int PIN_LEFT_SD = 7;

// Right MAX98357, fully separated pins.
static constexpr int PIN_RIGHT_LRC = 8;
static constexpr int PIN_RIGHT_BCLK = 9;
static constexpr int PIN_RIGHT_DIN = 10;
static constexpr int PIN_RIGHT_SD = 11;

struct AudioSample {
  const char *path;
  const char *name;
};

static constexpr AudioSample AUDIO_SAMPLES[] = {
  {"/slightly_displeased.mp3", "slightly_displeased"},
  {"/gentle.mp3", "gentle"},
  {"/sleepy.mp3", "sleepy"},
  {"/excited.mp3", "excited"},
  {"/friendly.mp3", "friendly"},
  {"/content.mp3", "content"},
  {"/positive_response.mp3", "positive_response"},
  {"/exploring.mp3", "exploring"},
  {"/very_content.mp3", "very_content"},
  {"/sad.mp3", "sad"},
  {"/jubilant.mp3", "jubilant"},
  {"/confused.mp3", "confused"},
  {"/chat_up.mp3", "chat_up"},
  {"/proud_v2.mp3", "proud_v2"},
  {"/seeking_comfort.mp3", "seeking_comfort"},
  {"/acting_cute.mp3", "acting_cute"},
  {"/happy.mp3", "happy"},
  {"/encouraging.mp3", "encouraging"},
  {"/discouraged.mp3", "discouraged"},
  {"/disagree.mp3", "disagree"},
  {"/onana.mp3", "onana"},
  {"/startled.mp3", "startled"},
  {"/pleasantly_surprised.mp3", "pleasantly_surprised"},
  {"/triumphant.mp3", "triumphant"},
  {"/intensely_curious.mp3", "intensely_curious"},
  {"/proud.mp3", "proud"},
  {"/elated.mp3", "elated"},
};

static constexpr size_t AUDIO_SAMPLE_COUNT = sizeof(AUDIO_SAMPLES) / sizeof(AUDIO_SAMPLES[0]);

class AudioOutputDualI2S : public AudioOutput {
public:
  AudioOutputDualI2S()
      : left(0, AudioOutputI2S::EXTERNAL_I2S),
        right(1, AudioOutputI2S::EXTERNAL_I2S) {}

  bool begin() override {
    left.SetPinout(PIN_LEFT_BCLK, PIN_LEFT_LRC, PIN_LEFT_DIN);
    right.SetPinout(PIN_RIGHT_BCLK, PIN_RIGHT_LRC, PIN_RIGHT_DIN);
    left.SetOutputModeMono(false);
    right.SetOutputModeMono(false);
    left.SetGain(1.0f);
    right.SetGain(1.0f);
    return left.begin() && right.begin();
  }

  bool SetRate(int hz) override {
    bool okLeft = left.SetRate(hz);
    bool okRight = right.SetRate(hz);
    return okLeft && okRight;
  }

  bool SetBitsPerSample(int bits) override {
    bool okLeft = left.SetBitsPerSample(bits);
    bool okRight = right.SetBitsPerSample(bits);
    return okLeft && okRight;
  }

  bool SetChannels(int channels) override {
    sourceChannels = channels;
    left.SetChannels(2);
    right.SetChannels(2);
    return true;
  }

  bool SetGain(float f) override {
    gain = f;
    return true;
  }


  bool ConsumeSample(int16_t sample[2]) override {
    int16_t stereo[2] = {sample[0], sample[1]};
    MakeSampleStereo16(stereo);

    int16_t leftSample = applyGain(stereo[0]);
    int16_t rightSample = applyGain(sourceChannels == 1 ? stereo[0] : stereo[1]);

    int16_t leftFrame[2] = {leftSample, 0};
    int16_t rightFrame[2] = {rightSample, 0};

    while (!left.ConsumeSample(leftFrame)) {
      delay(0);
    }
    while (!right.ConsumeSample(rightFrame)) {
      delay(0);
    }
    return true;
  }

  bool stop() override {
    bool okLeft = left.stop();
    bool okRight = right.stop();
    return okLeft && okRight;
  }

  void flush() override {
    left.flush();
    right.flush();
  }

private:
  AudioOutputI2S left;
  AudioOutputI2S right;
  float gain = 0.35f;
  int sourceChannels = 2;

  int16_t applyGain(int16_t s) const {
    int32_t v = (int32_t)((float)s * gain);
    if (v > 32767) {
      return 32767;
    }
    if (v < -32768) {
      return -32768;
    }
    return (int16_t)v;
  }
};

static AudioGeneratorMP3 *mp3 = nullptr;
static AudioFileSourceSPIFFS *file = nullptr;
static AudioFileSourceID3 *id3 = nullptr;
static AudioOutputDualI2S *out = nullptr;
static size_t currentSample = 0;
static uint8_t volumePercent = 35;
static bool paused = false;
static bool autoAdvance = false;

static void setAmplifiersEnabled(bool enabled) {
  digitalWrite(PIN_LEFT_SD, enabled ? HIGH : LOW);
  digitalWrite(PIN_RIGHT_SD, enabled ? HIGH : LOW);
}

static float volumeToGain(uint8_t percent) {
  return (float)percent / 100.0f;
}

static void destroyPlayer() {
  if (mp3) {
    mp3->stop();
    delete mp3;
    mp3 = nullptr;
  }
  if (id3) {
    delete id3;
    id3 = nullptr;
  }
  if (file) {
    delete file;
    file = nullptr;
  }
  if (out) {
    out->stop();
    delete out;
    out = nullptr;
  }
}

static bool startPlayer(size_t startIndex) {
  destroyPlayer();

  for (size_t attempt = 0; attempt < AUDIO_SAMPLE_COUNT; ++attempt) {
    const size_t index = (startIndex + attempt) % AUDIO_SAMPLE_COUNT;
    const AudioSample &sample = AUDIO_SAMPLES[index];

    if (!SPIFFS.exists(sample.path)) {
      Serial.printf("[Samples] missing %s in SPIFFS\n", sample.path);
      continue;
    }

    file = new AudioFileSourceSPIFFS(sample.path);
    id3 = new AudioFileSourceID3(file);
    out = new AudioOutputDualI2S();
    out->SetGain(volumeToGain(volumePercent));
    mp3 = new AudioGeneratorMP3();

    if (!mp3->begin(id3, out)) {
      Serial.printf("[Samples] MP3 decoder start failed: %s\n", sample.path);
      destroyPlayer();
      continue;
    }

    currentSample = index;
    paused = false;
    setAmplifiersEnabled(true);
    Serial.printf("[Samples] playing %s %s volume=%u%%\n", sample.name, sample.path, volumePercent);
    return true;
  }

  setAmplifiersEnabled(false);
  Serial.println("[Samples] no playable sample MP3 files found in SPIFFS");
  return false;
}

static bool startCurrentSample() {
  return startPlayer(currentSample);
}

static bool startNextSample() {
  currentSample = (currentSample + 1) % AUDIO_SAMPLE_COUNT;
  return startPlayer(currentSample);
}

static String normalizeSampleName(String name) {
  name.trim();
  name.toLowerCase();
  if (name.startsWith("/")) {
    name = name.substring(1);
  }
  if (name.endsWith(".mp3")) {
    name = name.substring(0, name.length() - 4);
  }
  return name;
}

static int findSampleIndexByName(String name) {
  name = normalizeSampleName(name);
  for (size_t i = 0; i < AUDIO_SAMPLE_COUNT; ++i) {
    if (name == AUDIO_SAMPLES[i].name) {
      return (int)i;
    }

    String path = normalizeSampleName(AUDIO_SAMPLES[i].path);
    if (name == path) {
      return (int)i;
    }
  }
  return -1;
}

static bool startSampleByName(String name) {
  const int index = findSampleIndexByName(name);
  if (index < 0) {
    Serial.printf("[Samples] unknown sample: %s\n", name.c_str());
    return false;
  }

  currentSample = (size_t)index;
  autoAdvance = false;
  return startPlayer(currentSample);
}

static void stopPlayback() {
  destroyPlayer();
  paused = false;
  autoAdvance = false;
  setAmplifiersEnabled(false);
  Serial.println("[Samples] stopped");
}

static void togglePause() {
  paused = !paused;
  setAmplifiersEnabled(!paused && mp3 && mp3->isRunning());
  Serial.printf("[Samples] paused=%s\n", paused ? "yes" : "no");
}

static bool playBehaviorState(String state) {
  state.trim();
  state.toLowerCase();

  if (state == "idle" || state == "normal") {
    stopPlayback();
    return true;
  }
  if (state == "attentive") {
    return startSampleByName("friendly");
  }
  if (state == "curious") {
    return startSampleByName("intensely_curious");
  }
  if (state == "startled") {
    return startSampleByName("startled");
  }
  if (state == "sleepy" || state == "sleep") {
    return startSampleByName("sleepy");
  }

  Serial.printf("[Samples] unknown state: %s\n", state.c_str());
  return false;
}

static void setVolumePercent(uint8_t percent) {
  volumePercent = min<uint8_t>(percent, 100);
  if (out) {
    out->SetGain(volumeToGain(volumePercent));
  }
  Serial.printf("[Samples] volume=%u%%\n", volumePercent);
}

static void printHelp() {
  Serial.println();
  Serial.println("[Samples] commands:");
  Serial.println("  play <sample_name>  play one SPIFFS MP3 sample by name");
  Serial.println("  state idle|attentive|curious|startled|sleepy");
  Serial.println("  stop  stop playback and shut down amplifiers");
  Serial.println("  volume <0-100>");
  Serial.println("  a  autoplay loop from current sample");
  Serial.println("  p  play/restart current sample once");
  Serial.println("  n  next sample once");
  Serial.println("  space  pause/resume amplifiers");
  Serial.println("  +  volume up");
  Serial.println("  -  volume down");
  Serial.println("  ?  help");
  Serial.printf(
    "[Samples] current=%s volume=%u%% paused=%s auto=%s\n",
    AUDIO_SAMPLES[currentSample].name,
    volumePercent,
    paused ? "yes" : "no",
    autoAdvance ? "yes" : "no"
  );
}

static void handleCommand(String command) {
  String lower = command;
  lower.trim();
  lower.toLowerCase();

  if (lower.length() == 0) {
    return;
  }

  if (lower == "?" || lower == "help") {
    printHelp();
  } else if (lower == "stop" || lower == "m") {
    stopPlayback();
  } else if (lower == "auto" || lower == "autoplay" || lower == "a") {
    autoAdvance = true;
    startCurrentSample();
  } else if (lower.startsWith("play ")) {
    startSampleByName(command.substring(5));
  } else if (lower.startsWith("sample ")) {
    startSampleByName(command.substring(7));
  } else if (lower.startsWith("state ")) {
    playBehaviorState(command.substring(6));
  } else if (lower.startsWith("volume ")) {
    const int requested = command.substring(7).toInt();
    setVolumePercent((uint8_t)constrain(requested, 0, 100));
  } else if (lower == "p") {
    autoAdvance = false;
    startCurrentSample();
  } else if (lower == "n") {
    autoAdvance = false;
    startNextSample();
  } else if (lower == "+") {
    setVolumePercent(min<uint8_t>(volumePercent + 5, 100));
  } else if (lower == "-") {
    setVolumePercent((volumePercent > 5) ? volumePercent - 5 : 0);
  } else {
    Serial.printf("[Samples] unknown command: %s\n", command.c_str());
    printHelp();
  }
}

static void handleSerial() {
  while (Serial.available() > 0) {
    String command = Serial.readStringUntil('\n');
    if (command == " ") {
      togglePause();
      continue;
    }

    command.trim();
    handleCommand(command);
  }
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(20);
  delay(1000);
  Serial.println("[Samples] local audio_sample MP3 loop, dual separated I2S outputs");

  pinMode(PIN_LEFT_SD, OUTPUT);
  pinMode(PIN_RIGHT_SD, OUTPUT);
  setAmplifiersEnabled(false);

  if (!SPIFFS.begin(false)) {
    Serial.println("[Samples] SPIFFS mount failed. Upload the SPIFFS image first.");
    while (true) {
      delay(1000);
    }
  }

  File root = SPIFFS.open("/");
  File entry = root.openNextFile();
  while (entry) {
    Serial.printf("[SPIFFS] %s %u bytes\n", entry.name(), (unsigned)entry.size());
    entry = root.openNextFile();
  }

  printHelp();
  Serial.println("[Samples] waiting for play command");
}

void loop() {
  handleSerial();

  if (!paused && mp3 && mp3->isRunning()) {
    if (!mp3->loop()) {
      if (autoAdvance) {
        Serial.println("[Samples] playback finished, moving to next sample");
        startNextSample();
      } else {
        Serial.println("[Samples] playback finished");
        stopPlayback();
      }
    }
  } else {
    delay(1);
  }
}
