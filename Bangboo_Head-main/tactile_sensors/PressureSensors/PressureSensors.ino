#include <Arduino.h>
#include <Wire.h>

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

struct ImuRaw {
  int16_t ax;
  int16_t ay;
  int16_t az;
  int16_t temperature;
  int16_t gx;
  int16_t gy;
  int16_t gz;
};

struct ImuState {
  bool available;
  bool initialized;
  uint8_t address;
  float gyroBiasX;
  float gyroBiasY;
  float gyroBiasZ;
  float rollDeg;
  float pitchDeg;
  float yawDeg;
  float accelG[3];
  float gyroDps[3];
  uint32_t lastUpdateUs;
  uint32_t lastPrintMs;
  uint16_t readErrors;
};

static constexpr uint32_t SERIAL_BAUD = 115200;
static constexpr uint32_t SAMPLE_INTERVAL_MS = 5;
static constexpr uint32_t HEARTBEAT_INTERVAL_MS = 1000;
static constexpr uint8_t DEBOUNCE_SAMPLES = 5;

static constexpr uint8_t MPU_SDA_PIN = 10;
static constexpr uint8_t MPU_SCL_PIN = 11;
static constexpr uint8_t MPU_ADDR_LOW = 0x68;
static constexpr uint8_t MPU_ADDR_HIGH = 0x69;
static constexpr uint8_t MPU_REG_SMPLRT_DIV = 0x19;
static constexpr uint8_t MPU_REG_CONFIG = 0x1A;
static constexpr uint8_t MPU_REG_GYRO_CONFIG = 0x1B;
static constexpr uint8_t MPU_REG_ACCEL_CONFIG = 0x1C;
static constexpr uint8_t MPU_REG_ACCEL_XOUT_H = 0x3B;
static constexpr uint8_t MPU_REG_PWR_MGMT_1 = 0x6B;
static constexpr uint8_t MPU_REG_PWR_MGMT_2 = 0x6C;
static constexpr uint8_t MPU_REG_WHO_AM_I = 0x75;
static constexpr uint32_t IMU_SAMPLE_INTERVAL_MS = 10;
static constexpr uint32_t IMU_PRINT_INTERVAL_MS = 500;
static constexpr uint16_t IMU_CALIBRATION_SAMPLES = 500;
static constexpr float ACCEL_LSB_PER_G = 16384.0f;
static constexpr float GYRO_LSB_PER_DPS = 131.0f;
static constexpr float RAD_TO_DEG_F = 57.2957795f;
static constexpr float COMPLEMENTARY_ALPHA = 0.98f;

static PressureInput pads[] = {
  {"1", 4, 5, false, false, false, 0, 0},
  {"2", 6, 7, false, false, false, 0, 0},
  {"3", 8, 9, false, false, false, 0, 0},
};

static constexpr size_t PAD_COUNT = sizeof(pads) / sizeof(pads[0]);

static bool streamRaw = false;
static bool streamImu = true;
static uint32_t lastSampleAtMs = 0;
static uint32_t lastHeartbeatAtMs = 0;
static uint32_t lastImuSampleAtMs = 0;
static uint8_t lastStableMask = 0xff;
static ImuState imu = {
  false,
  false,
  MPU_ADDR_LOW,
  0.0f,
  0.0f,
  0.0f,
  0.0f,
  0.0f,
  0.0f,
  {0.0f, 0.0f, 0.0f},
  {0.0f, 0.0f, 0.0f},
  0,
  0,
  0,
};

static bool mpuWriteByte(uint8_t reg, uint8_t value) {
  Wire.beginTransmission(imu.address);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

static bool mpuReadBytes(uint8_t reg, uint8_t *buffer, size_t length) {
  Wire.beginTransmission(imu.address);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) {
    return false;
  }

  const uint8_t received =
      Wire.requestFrom(static_cast<int>(imu.address), static_cast<int>(length));
  if (received != length) {
    while (Wire.available() > 0) {
      Wire.read();
    }
    return false;
  }

  for (size_t i = 0; i < length; ++i) {
    buffer[i] = static_cast<uint8_t>(Wire.read());
  }
  return true;
}

static bool mpuReadByte(uint8_t address, uint8_t reg, uint8_t &value) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) {
    return false;
  }

  if (Wire.requestFrom(static_cast<int>(address), 1) != 1) {
    return false;
  }

  value = static_cast<uint8_t>(Wire.read());
  return true;
}

static bool mpuProbeAddress(uint8_t address, uint8_t &whoAmI) {
  Wire.beginTransmission(address);
  if (Wire.endTransmission() != 0) {
    return false;
  }
  if (!mpuReadByte(address, MPU_REG_WHO_AM_I, whoAmI)) {
    return false;
  }
  return whoAmI == 0x68 || whoAmI == 0x70;
}

static int16_t readI16(const uint8_t *buffer, size_t offset) {
  return static_cast<int16_t>(
      (static_cast<uint16_t>(buffer[offset]) << 8) | buffer[offset + 1]);
}

static bool readMpuRaw(ImuRaw &raw) {
  uint8_t buffer[14];
  if (!mpuReadBytes(MPU_REG_ACCEL_XOUT_H, buffer, sizeof(buffer))) {
    return false;
  }

  raw.ax = readI16(buffer, 0);
  raw.ay = readI16(buffer, 2);
  raw.az = readI16(buffer, 4);
  raw.temperature = readI16(buffer, 6);
  raw.gx = readI16(buffer, 8);
  raw.gy = readI16(buffer, 10);
  raw.gz = readI16(buffer, 12);
  return true;
}

static bool configureMpu() {
  if (!mpuWriteByte(MPU_REG_PWR_MGMT_1, 0x80)) {
    return false;
  }
  delay(100);

  if (!mpuWriteByte(MPU_REG_PWR_MGMT_1, 0x01)) {
    return false;
  }
  delay(10);

  return mpuWriteByte(MPU_REG_PWR_MGMT_2, 0x00) &&
         mpuWriteByte(MPU_REG_CONFIG, 0x03) &&
         mpuWriteByte(MPU_REG_SMPLRT_DIV, 0x09) &&
         mpuWriteByte(MPU_REG_GYRO_CONFIG, 0x00) &&
         mpuWriteByte(MPU_REG_ACCEL_CONFIG, 0x00);
}

static float accelRollDeg(float ax, float ay, float az) {
  return atan2f(ay, az) * RAD_TO_DEG_F;
}

static float accelPitchDeg(float ax, float ay, float az) {
  return atan2f(-ax, sqrtf((ay * ay) + (az * az))) * RAD_TO_DEG_F;
}

static bool calibrateGyro() {
  Serial.println("IMU_CAL keep sensor still");

  int64_t sumX = 0;
  int64_t sumY = 0;
  int64_t sumZ = 0;
  uint16_t samples = 0;

  for (uint16_t i = 0; i < IMU_CALIBRATION_SAMPLES; ++i) {
    ImuRaw raw;
    if (readMpuRaw(raw)) {
      sumX += raw.gx;
      sumY += raw.gy;
      sumZ += raw.gz;
      ++samples;
    }
    delay(2);
  }

  if (samples < IMU_CALIBRATION_SAMPLES / 2) {
    Serial.printf("IMU_CAL_FAIL samples=%u\r\n", samples);
    return false;
  }

  imu.gyroBiasX = static_cast<float>(sumX) / samples;
  imu.gyroBiasY = static_cast<float>(sumY) / samples;
  imu.gyroBiasZ = static_cast<float>(sumZ) / samples;

  ImuRaw raw;
  if (readMpuRaw(raw)) {
    const float ax = static_cast<float>(raw.ax) / ACCEL_LSB_PER_G;
    const float ay = static_cast<float>(raw.ay) / ACCEL_LSB_PER_G;
    const float az = static_cast<float>(raw.az) / ACCEL_LSB_PER_G;
    imu.rollDeg = accelRollDeg(ax, ay, az);
    imu.pitchDeg = accelPitchDeg(ax, ay, az);
    imu.yawDeg = 0.0f;
  }

  imu.lastUpdateUs = micros();
  imu.initialized = true;
  imu.readErrors = 0;

  Serial.printf(
      "IMU_CAL_OK samples=%u bias_gx=%.2f bias_gy=%.2f bias_gz=%.2f\r\n",
      samples,
      imu.gyroBiasX,
      imu.gyroBiasY,
      imu.gyroBiasZ);
  return true;
}

static bool setupMpu() {
  Wire.begin(MPU_SDA_PIN, MPU_SCL_PIN);
  Wire.setClock(400000);
  Wire.setTimeOut(50);
  delay(20);

  uint8_t whoAmI = 0;
  imu.address = MPU_ADDR_LOW;
  if (!mpuProbeAddress(MPU_ADDR_LOW, whoAmI)) {
    imu.address = MPU_ADDR_HIGH;
    if (!mpuProbeAddress(MPU_ADDR_HIGH, whoAmI)) {
      Serial.printf(
          "IMU_NOT_FOUND sda=GPIO%u scl=GPIO%u tried=0x68,0x69\r\n",
          MPU_SDA_PIN,
          MPU_SCL_PIN);
      return false;
    }
  }

  if (!configureMpu()) {
    Serial.printf("IMU_CONFIG_FAIL address=0x%02x\r\n", imu.address);
    return false;
  }

  imu.available = true;
  Serial.printf(
      "IMU_FOUND address=0x%02x who=0x%02x sda=GPIO%u scl=GPIO%u\r\n",
      imu.address,
      whoAmI,
      MPU_SDA_PIN,
      MPU_SCL_PIN);

  return calibrateGyro();
}

static bool updateImu(uint32_t nowMs) {
  if (!imu.available || nowMs - lastImuSampleAtMs < IMU_SAMPLE_INTERVAL_MS) {
    return false;
  }
  lastImuSampleAtMs = nowMs;

  ImuRaw raw;
  if (!readMpuRaw(raw)) {
    if (imu.readErrors < 0xffff) {
      ++imu.readErrors;
    }
    if (imu.readErrors == 1 || imu.readErrors % 50 == 0) {
      Serial.printf("IMU_READ_FAIL errors=%u\r\n", imu.readErrors);
    }
    return false;
  }

  imu.readErrors = 0;

  const uint32_t nowUs = micros();
  float dt = 0.0f;
  if (imu.lastUpdateUs != 0) {
    dt = static_cast<float>(nowUs - imu.lastUpdateUs) / 1000000.0f;
  }
  imu.lastUpdateUs = nowUs;

  if (dt <= 0.0f || dt > 0.2f) {
    dt = static_cast<float>(IMU_SAMPLE_INTERVAL_MS) / 1000.0f;
  }

  const float ax = static_cast<float>(raw.ax) / ACCEL_LSB_PER_G;
  const float ay = static_cast<float>(raw.ay) / ACCEL_LSB_PER_G;
  const float az = static_cast<float>(raw.az) / ACCEL_LSB_PER_G;
  const float gx = (static_cast<float>(raw.gx) - imu.gyroBiasX) /
                   GYRO_LSB_PER_DPS;
  const float gy = (static_cast<float>(raw.gy) - imu.gyroBiasY) /
                   GYRO_LSB_PER_DPS;
  const float gz = (static_cast<float>(raw.gz) - imu.gyroBiasZ) /
                   GYRO_LSB_PER_DPS;

  imu.accelG[0] = ax;
  imu.accelG[1] = ay;
  imu.accelG[2] = az;
  imu.gyroDps[0] = gx;
  imu.gyroDps[1] = gy;
  imu.gyroDps[2] = gz;

  const float rollFromGyro = imu.rollDeg + (gx * dt);
  const float pitchFromGyro = imu.pitchDeg + (gy * dt);
  const float rollFromAccel = accelRollDeg(ax, ay, az);
  const float pitchFromAccel = accelPitchDeg(ax, ay, az);

  imu.rollDeg = (COMPLEMENTARY_ALPHA * rollFromGyro) +
                ((1.0f - COMPLEMENTARY_ALPHA) * rollFromAccel);
  imu.pitchDeg = (COMPLEMENTARY_ALPHA * pitchFromGyro) +
                 ((1.0f - COMPLEMENTARY_ALPHA) * pitchFromAccel);
  imu.yawDeg += gz * dt;

  return true;
}

static void printImu(uint32_t nowMs, const char *prefix) {
  if (!imu.available || !imu.initialized) {
    Serial.println("IMU unavailable");
    return;
  }

  Serial.printf(
      "%s t=%lu roll=%.2f pitch=%.2f yaw=%.2f ax=%.3f ay=%.3f az=%.3f "
      "gx=%.2f gy=%.2f gz=%.2f\r\n",
      prefix,
      static_cast<unsigned long>(nowMs),
      -imu.pitchDeg,
      imu.rollDeg,
      imu.yawDeg,
      imu.accelG[0],
      imu.accelG[1],
      imu.accelG[2],
      imu.gyroDps[0],
      imu.gyroDps[1],
      imu.gyroDps[2]);
}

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
  Serial.printf(
      "  MPU6050: SDA=GPIO%u, SCL=GPIO%u, address=0x%02x\r\n",
      MPU_SDA_PIN,
      MPU_SCL_PIN,
      imu.address);
}

static void printHelp() {
  Serial.println("ESP32-S3 pressure + MPU6050 attitude test");
  Serial.println("Commands:");
  Serial.println("  ?           print help");
  Serial.println("  pins        print pin map");
  Serial.println("  state       print current debounced state");
  Serial.println("  raw         print current raw state once");
  Serial.println("  stream on   print raw state every sample");
  Serial.println("  stream off  stop raw stream");
  Serial.println("  imu         print current attitude once");
  Serial.println("  imu stream on   print attitude every 500 ms");
  Serial.println("  imu stream off  stop attitude stream");
  Serial.println("  imu cal     recalibrate gyro; keep sensor still");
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
    printImu(nowMs, "IMU");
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
  if (command == "imu") {
    printImu(nowMs, "IMU");
    return;
  }
  if (command == "imu stream on") {
    streamImu = true;
    Serial.println("OK imu_stream=on");
    return;
  }
  if (command == "imu stream off") {
    streamImu = false;
    Serial.println("OK imu_stream=off");
    return;
  }
  if (command == "imu cal") {
    if (imu.available && calibrateGyro()) {
      Serial.println("OK imu_cal=done");
    } else {
      Serial.println("ERR imu_cal=failed");
    }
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

  setupMpu();

  printHelp();
  printPins();
  printState("BOOT", millis());
  printImu(millis(), "IMU");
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

  if (updateImu(nowMs) && streamImu &&
      nowMs - imu.lastPrintMs >= IMU_PRINT_INTERVAL_MS) {
    imu.lastPrintMs = nowMs;
    printImu(nowMs, "IMU");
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
