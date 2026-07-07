# Bangboo Head Workspace

这个仓库按机器人头部系统的职责整理为资产、输入、输出、触觉传感器和舵机控制工程。顶层只保留可部署工程、硬件资料和运行所需资产；临时生成目录、录制输出和调试缓存已移除。

## 目录结构

| 路径 | 内容 |
| --- | --- |
| `assets/motion/` | 头部动作 BVH 资产 |
| `assets/emotion/` | 面部表情 Lottie/HTML 资产 |
| `assets/urdf/` | 颈部结构 URDF、mesh、ROS launch 资产 |
| `camera_microphone_input/camera/` | WHEELTEC USB 摄像头资料、标定资料、采集脚本、HK-MIC 录音脚本 |
| `audio_display_output/audio_and_display/` | ESP32-S3 HUB75 眼睛显示、MAX98357 音频输出、离线 MP3 播放 |
| `audio_display_output/raspberry_pi_rgb_matrix/` | Raspberry Pi HUB75 RGB 点阵输出库 |
| `tactile_sensors/PressureSensors/` | ESP32-S3 三路压敏电阻数字输入测试 |
| `servo/` | 德晟 SY 系列串口总线舵机 Python 驱动、CLI 和协议资料 |

## 部署要求

通用开发机建议使用 Ubuntu/Linux。需要按实际子工程安装：

- 摄像头/麦克风：`python3`、`python3-opencv`、GStreamer、ALSA 工具、`ffmpeg`。
- ESP32-S3 输出/触觉：`arduino-cli`、Espressif Arduino core，目标板为 ESP32-S3 N16R8。
- Raspberry Pi HUB75 输出：Raspberry Pi OS Lite/DietPi、`make`、`g++`，运行显示程序通常需要 `sudo`。
- 舵机控制：`python3`、`pyserial`、USB-TTL/RS-485 串口适配器和独立舵机电源。
- URDF 资产：如需查看或仿真，使用 ROS/RViz/Gazebo；作为资产引用时无需部署。

## 接线总览

- 摄像头：WHEELTEC C100/C70 通过 USB 接入 Linux 主机，通常枚举为 `/dev/video0`。
- 麦克风：HK-MIC 通过 USB 接入 Linux 主机，默认 ALSA 设备为 `plughw:CARD=HKMIC,DEV=0`。
- ESP32-S3 显示：HUB75 RGB 点阵接 `GPIO4~17`，屏幕使用独立 5V 电源并与 ESP32 共地。
- ESP32-S3 音频：两块 MAX98357 分别接 `GPIO4~7` 和 `GPIO8~11`，正式使用建议外部 5V 供电并共地。
- ESP32-S3 触觉：三片压敏电阻跨接 `GPIO4-GPIO5`、`GPIO6-GPIO7`、`GPIO8-GPIO9`，读取端使用内部下拉。
- Raspberry Pi HUB75：按 `audio_display_output/raspberry_pi_rgb_matrix/wiring.md` 的 regular mapping 接线，点阵屏独立 5V 供电。
- 舵机：USB-TTL/RS-485 适配器接舵机总线 `TX`、`RX`、`GND`，舵机使用独立电源，串口适配器 GND 与舵机电源 GND 共地。

显示/音频/触觉示例会复用部分 GPIO，它们是独立测试工程，不应在同一块 ESP32-S3 上按默认引脚同时接入。

## 使用入口

摄像头预览：

```sh
cd /home/mytheo/project/HEAD/camera_microphone_input/camera
bash 5.Python例程/preview_camera_gst.sh /dev/video0
```

麦克风电平监测：

```sh
cd /home/mytheo/project/HEAD/camera_microphone_input/camera
bash 5.Python例程/monitor_hkmic_level.sh
```

ESP32-S3 眼睛显示：

```sh
cd /home/mytheo/project/HEAD/audio_display_output/audio_and_display
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc' \
  --port /dev/ttyACM0 \
  --libraries libraries \
  EyeAnimations
```

ESP32-S3 压敏电阻输入：

```sh
cd /home/mytheo/project/HEAD/tactile_sensors/PressureSensors
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=default,FlashSize=16M' \
  --port /dev/ttyACM0 \
  .
```

德晟串口总线舵机扫描：

```sh
cd /home/mytheo/project/HEAD/servo
python3 -m pip install --user pyserial
python3 servo_cli.py scan --port /dev/ttyUSB0
```

每个分区和主要子工程都有独立 README，部署、接线和使用细节以对应目录中的说明为准。
