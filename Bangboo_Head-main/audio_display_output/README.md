# Audio And Display Output

这个分区包含声音输出和显示输出工程。

## 内容

| 路径 | 内容 |
| --- | --- |
| `audio_and_display/` | ESP32-S3 HUB75 眼睛显示、MAX98357 音频测试、离线 MP3 播放 |
| `raspberry_pi_rgb_matrix/` | Raspberry Pi HUB75 RGB 点阵输出库 |

## 部署要求

ESP32-S3 工程：

- `arduino-cli`
- Espressif Arduino core
- ESP32-S3 N16R8 开发板
- `audio_and_display/libraries/` 中随仓库保存的显示依赖库
- MP3 播放工程额外需要 `ffmpeg`、`python3`、`ESP8266Audio@1.9.9`

Raspberry Pi HUB75 工程：

- Raspberry Pi OS Lite 或 DietPi
- `make`、`g++`
- HUB75 点阵屏和独立 5V 电源

## 接线方式

ESP32-S3 HUB75 默认接线：

| HUB75 信号 | ESP32-S3 GPIO |
| --- | --- |
| R1 | 4 |
| G1 | 5 |
| B1 | 6 |
| R2 | 7 |
| G2 | 8 |
| B2 | 9 |
| A | 10 |
| B | 11 |
| C | 12 |
| D | 13 |
| E | 14 |
| LAT / STB | 15 |
| OE | 16 |
| CLK | 17 |

MAX98357 默认接线：

| 模块 | LRC | BCLK | DIN | SD |
| --- | --- | --- | --- | --- |
| 左功放 | GPIO4 | GPIO5 | GPIO6 | GPIO7 |
| 右功放 | GPIO8 | GPIO9 | GPIO10 | GPIO11 |

所有外部电源 GND、ESP32-S3 GND、功放 GND、HUB75 GND 必须共地。HUB75 和功放正式运行建议使用独立 5V 电源。

Raspberry Pi HUB75 的完整接线见 `raspberry_pi_rgb_matrix/wiring.md`。

## 使用方式

ESP32-S3 眼睛显示：

```sh
cd /home/mytheo/project/HEAD/audio_display_output/audio_and_display
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc' \
  --port /dev/ttyACM0 \
  --libraries libraries \
  EyeAnimations
```

ESP32-S3 MAX98357 音频测试：

```sh
cd /home/mytheo/project/HEAD/audio_display_output/audio_and_display
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc' \
  --port /dev/ttyACM0 \
  Max98357StereoTest
```

Raspberry Pi HUB75 demo：

```sh
cd /home/mytheo/project/HEAD/audio_display_output/raspberry_pi_rgb_matrix
make -C examples-api-use
sudo examples-api-use/demo -D0 --led-rows=64 --led-cols=64 --led-chain=1
```

具体命令和串口交互见各子工程 README。

