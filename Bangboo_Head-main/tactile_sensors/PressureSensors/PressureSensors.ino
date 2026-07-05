#include <Arduino.h>

struct PressureInput {
  const char *name;
  uint8_t drivePin;
  uint8_t sensePin;
  bool rawPressed;
  bool lastRawPressed;
  bool stablePressed;
  uint8_t sameRawSamples;
  uint32_t changedAtMs;
};

static constexpr uint32_t SERIAL_BAUD = 115200;
static constexpr uint32_t SAMPLE_INTERVAL_MS = 5;
static constexpr uint32_t HEARTBEAT_INTERVAL_MS = 1000;
static constexpr uint8_t DEBOUNCE_SAMPLES = 5;

static PressureInput pads[] = {
  {"1", 4, 5, false, false, false, 0, 0},
  {"2", 6, 7, false, false, false, 0, 0},
  {"3", 8, 9, false, false, false, 0, 0},
};

static constexpr size_t PAD_COUNT = sizeof(pads) / sizeof(pads[0]);

static bool streamRaw = false;
static uint32_t lastSampleAtMs = 0;
static uint32_t lastHeartbeatAtMs = 0;
static uint8_t lastStableMask = 0xff;

static uint8_t stableMask() {
  uint8_t mask = 0;
  for (size_t i = 0; i < PAD_COUNT; ++i) {
    if (pads[i].stablePressed) {
      mask |= (1U << i);
    }
  }
  return mask;
}

static uint8_t rawMask() {
  uint8_t mask = 0;
  for (size_t i = 0; i < PAD_COUNT; ++i) {
    if (pads[i].rawPressed) {
      mask |= (1U << i);
    }
  }
  return mask;
}

static void printState(const char *prefix, uint32_t nowMs) {
  Serial.printf(
      "%s t=%lu stable_mask=%u raw_mask=%u %s=%u %s=%u %s=%u\r\n",
      prefix,
      static_cast<unsigned long>(nowMs),
      stableMask(),
      rawMask(),
      pads[0].name,
      pads[0].stablePressed ? 1 : 0,
      pads[1].name,
      pads[1].stablePressed ? 1 : 0,
      pads[2].name,
      pads[2].stablePressed ? 1 : 0);
}

static void printRaw(uint32_t nowMs) {
  Serial.printf(
      "RAW t=%lu raw_mask=%u %s=%u %s=%u %s=%u\r\n",
      static_cast<unsigned long>(nowMs),
      rawMask(),
      pads[0].name,
      pads[0].rawPressed ? 1 : 0,
      pads[1].name,
      pads[1].rawPressed ? 1 : 0,
      pads[2].name,
      pads[2].rawPressed ? 1 : 0);
}

static void printPins() {
  Serial.println("PINS");
  for (size_t i = 0; i < PAD_COUNT; ++i) {
    Serial.printf(
        "  %s: drive=GPIO%u HIGH, sense=GPIO%u INPUT_PULLDOWN\r\n",
        pads[i].name,
        pads[i].drivePin,
        pads[i].sensePin);
  }
}

static void printHelp() {
  Serial.println("ESP32-S3 pressure input test");
  Serial.println("Commands:");
  Serial.println("  ?           print help");
  Serial.println("  pins        print pin map");
  Serial.println("  state       print current debounced state");
  Serial.println("  raw         print current raw state once");
  Serial.println("  stream on   print raw state every sample");
  Serial.println("  stream off  stop raw stream");
}

static bool updatePad(PressureInput &pad, uint32_t nowMs) {
  pad.rawPressed = digitalRead(pad.sensePin) == HIGH;

  if (pad.rawPressed == pad.lastRawPressed) {
    if (pad.sameRawSamples < DEBOUNCE_SAMPLES) {
      ++pad.sameRawSamples;
    }
  } else {
    pad.lastRawPressed = pad.rawPressed;
    pad.sameRawSamples = 1;
  }

  if (pad.sameRawSamples < DEBOUNCE_SAMPLES ||
      pad.stablePressed == pad.rawPressed) {
    return false;
  }

  pad.stablePressed = pad.rawPressed;
  pad.changedAtMs = nowMs;
  return true;
}

static void handleCommand(String command) {
  command.trim();
  command.toLowerCase();

  const uint32_t nowMs = millis();

  if (command.length() == 0) {
    return;
  }
  if (command == "?" || command == "help") {
    printHelp();
    return;
  }
  if (command == "pins") {
    printPins();
    return;
  }
  if (command == "state") {
    printState("STATE", nowMs);
    return;
  }
  if (command == "raw") {
    printRaw(nowMs);
    return;
  }
  if (command == "stream on") {
    streamRaw = true;
    Serial.println("OK stream=on");
    return;
  }
  if (command == "stream off") {
    streamRaw = false;
    Serial.println("OK stream=off");
    return;
  }

  Serial.print("ERR unknown command: ");
  Serial.println(command);
}

static void readSerialCommands() {
  static String line;

  while (Serial.available() > 0) {
    const char c = static_cast<char>(Serial.read());
    if (c == '\r') {
      continue;
    }
    if (c == '\n') {
      handleCommand(line);
      line = "";
      continue;
    }
    if (line.length() < 80) {
      line += c;
    }
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(300);

  for (size_t i = 0; i < PAD_COUNT; ++i) {
    pinMode(pads[i].drivePin, OUTPUT);
    digitalWrite(pads[i].drivePin, HIGH);
    pinMode(pads[i].sensePin, INPUT_PULLDOWN);
  }

  printHelp();
  printPins();
  printState("BOOT", millis());
}

void loop() {
  readSerialCommands();

  const uint32_t nowMs = millis();
  if (nowMs - lastSampleAtMs < SAMPLE_INTERVAL_MS) {
    return;
  }
  lastSampleAtMs = nowMs;

  bool anyChanged = false;
  for (size_t i = 0; i < PAD_COUNT; ++i) {
    anyChanged = updatePad(pads[i], nowMs) || anyChanged;
  }

  if (streamRaw) {
    printRaw(nowMs);
  }

  const uint8_t mask = stableMask();
  if (anyChanged || mask != lastStableMask) {
    lastStableMask = mask;
    printState("PRESSURE", nowMs);
  }

  if (nowMs - lastHeartbeatAtMs >= HEARTBEAT_INTERVAL_MS) {
    lastHeartbeatAtMs = nowMs;
    printState("STATE", nowMs);
  }
}
