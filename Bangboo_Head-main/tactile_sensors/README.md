# Tactile Sensors

这个分区保存触觉/压力输入相关工程。

## 内容

| 路径 | 内容 |
| --- | --- |
| `PressureSensors/` | ESP32-S3 三路压敏电阻数字输入 + MPU6050 姿态读取测试 |

## 部署要求

- ESP32-S3 N16R8 开发板。
- `arduino-cli`。
- Espressif Arduino core。
- 三片 FSR/薄膜压敏电阻。
- 一个 MPU6050 模块。

## 接线方式

### 压敏电阻

默认每片压敏电阻跨接一对 GPIO：

| 传感器 | 驱动端 | 检测端 |
| --- | --- | --- |
| 1 | GPIO4 | GPIO5 |
| 2 | GPIO6 | GPIO7 |
| 3 | GPIO8 | GPIO9 |

代码会把驱动端设为 `OUTPUT HIGH`，检测端设为 `INPUT_PULLDOWN`。只接 3.3V 逻辑，不要把 ESP32-S3 GPIO 接 5V。

### MPU6050

| MPU6050 | ESP32-S3 |
| --- | --- |
| VCC | 3V3 |
| GND | GND |
| SDA | GPIO10 |
| SCL | GPIO11 |
| AD0 | 不接或接 GND，地址为 `0x68`；接 3V3 则地址为 `0x69` |
| INT | 可不接 |
| XDA / XCL | 不接 |

代码会显式使用 `Wire.begin(10, 11)`，避免占用 GPIO8/GPIO9。

## 使用方式

```sh
cd /home/mytheo/project/HEAD/tactile_sensors/PressureSensors
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=default,FlashSize=16M' \
  --port /dev/ttyACM0 \
  .
```

串口监视：

```sh
arduino-cli monitor -p /dev/ttyACM0 --config baudrate=115200,dtr=on,rts=on --raw --quiet
```

进入串口监视后直接输入命令并回车，例如：

```text
imu
state
imu stream off
imu cal
imu stream on
```

默认会每 500 ms 自动输出一次 `IMU`。如果只想手动查询，先输入 `imu stream off`；退出串口监视按 `Ctrl-C`。

启动后请让 MPU6050 保持静止约 1 秒，程序会自动校准陀螺仪零偏。默认开启姿态连续输出，每 500 ms 输出一次。当前固件的串口输出已按安装方向将 `roll` 和 `pitch` 字段互换，并已反转 `roll` 的正方向。输出中的 `roll` / `pitch` 比较稳定；`yaw` 只由陀螺仪积分得到，没有磁力计校正，会缓慢漂移。

串口命令：

| 命令 | 作用 |
| --- | --- |
| `pins` | 打印引脚映射 |
| `state` | 打印压敏去抖状态和当前姿态 |
| `raw` | 打印当前压敏原始数字读数 |
| `stream on` | 连续打印压敏原始读数 |
| `stream off` | 停止连续打印压敏读数 |
| `imu` | 打印一次当前姿态 |
| `imu stream on` | 每 500 ms 连续打印姿态 |
| `imu stream off` | 停止连续打印姿态 |
| `imu cal` | 重新校准陀螺仪，执行时保持传感器静止 |
