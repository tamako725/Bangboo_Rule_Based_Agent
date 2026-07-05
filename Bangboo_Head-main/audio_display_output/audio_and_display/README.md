# Bangboo_Head

ESP32-S3 机器人头部显示与音频工程。仓库包含 HUB75 RGB 点阵眼睛动画、双 MAX98357 I2S 功放测试、本地 MP3 样本播放器、原始音频样本、Lottie 动画源文件，以及编译所需的本地 Arduino 库。

远端仓库：

```text
https://github.com/OnanaRobotics-MMAgent/Bangboo_Head.git
```

## 仓库内容总览

| 路径 | 内容 |
| --- | --- |
| `EyeAnimations/` | ESP32-S3 驱动 96x48 HUB75 RGB 点阵屏的眼睛动画工程 |
| `Max98357StereoTest/` | 两块 MAX98357 单声道功放的双 I2S 测试工程 |
| `MoonlightLocalMp3/` | 离线 SPIFFS MP3 播放器，播放 `audio_sample/` 转换后的表情音频 |
| `audio_sample/` | 原始 `.m4a` 音频样本，文件名保留中文语义 |
| `libraries/` | 随仓库保存的 Arduino 依赖库和 ESP32-S3 HUB75 DMA 补丁 |
| `瞳孔放大缩小4秒.json` | 正常眼睛动画的 Lottie 源文件 |
| `委屈眨眼2次.json` | 委屈/眨眼动画的 Lottie 源文件 |

## 硬件目标

- ESP32-S3 开发板，测试串口为 `/dev/ttyACM0`
- 96x48 HUB75 RGB 点阵屏，单屏链路
- 两块 MAX98357 I2S 数字音频功放
- 两只独立扬声器
- 所有 HUB75 GND、ESP32-S3 GND、功放 GND、外部电源 GND 必须共地

## EyeAnimations

路径：

```text
EyeAnimations/EyeAnimations.ino
```

用途：

- 驱动 96x48 HUB75 RGB 点阵屏显示眼睛动画。
- 从仓库根目录的两个 Lottie JSON 提取关键帧后，在 `.ino` 中以轻量绘图代码运行。
- ESP32 运行时不解析 JSON。
- 支持 `auto`、`normal`、`sad`、`sleep` 四种表情模式。
- 使用 4x4 子像素覆盖率抗锯齿绘制圆环眼睛。
- 使用双缓冲和 ESP32-S3 GDMA 帧尾同步翻页，减少撕裂。

编译和烧录：

```sh
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc' \
  --port /dev/ttyACM0 \
  --libraries libraries \
  EyeAnimations
```

HUB75 接线：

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

关键配置：

```cpp
#define PANEL_RES_X 96
#define PANEL_RES_Y 48
#define PANEL_CHAIN 1

mxconfig.double_buff = true;
mxconfig.clkphase = false;
mxconfig.gpio.e = 14;
mxconfig.driver = HUB75_I2S_CFG::FM6124;

display->setBrightness8(40);
```

串口命令，波特率 `115200`：

| 命令 | 作用 |
| --- | --- |
| `state normal` / `expression normal` / `normal` | 正常表情 |
| `state sad` / `expression sad` / `sad` | 委屈表情 |
| `state sleep` / `expression sleep` / `sleep` | 睡眠表情 |
| `state auto` / `expression auto` / `auto` | 自动循环 |
| `?` / `help` | 打印帮助 |

## Max98357StereoTest

路径：

```text
Max98357StereoTest/Max98357StereoTest.ino
```

用途：

- 用另一块 ESP32-S3 N16R8 测试两块 MAX98357 单声道功放。
- 左右功放完全分离，各自使用一组 I2S。
- 不共享 `LRC`、`BCLK`、`DIN`。
- 不需要给右声道 `SD` 串 210kΩ 电阻。
- 默认播放一个轻量的 Moonlight Sonata 钢琴合成循环，也支持左右声道测试音。

编译和烧录：

```sh
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc' \
  --port /dev/ttyACM0 \
  Max98357StereoTest
```

MAX98357 接线：

| 左 MAX98357 引脚 | ESP32-S3 GPIO / 电源 |
| --- | --- |
| LRC | GPIO4 |
| BCLK | GPIO5 |
| DIN | GPIO6 |
| SD | GPIO7，直接接 |
| GAIN | 先悬空 |
| GND | ESP32 GND / 电源 GND |
| Vin | 3.3V 临时低音量测试，正式建议外部 5V |

| 右 MAX98357 引脚 | ESP32-S3 GPIO / 电源 |
| --- | --- |
| LRC | GPIO8 |
| BCLK | GPIO9 |
| DIN | GPIO10 |
| SD | GPIO11，直接接 |
| GAIN | 先悬空 |
| GND | ESP32 GND / 电源 GND |
| Vin | 3.3V 临时低音量测试，正式建议外部 5V |

串口命令，波特率 `115200`：

| 命令 | 作用 |
| --- | --- |
| `p` | Moonlight Sonata 软钢琴循环 |
| `a` | 自动测试：左、右、立体声 |
| `l` | 只播放左声道测试音 |
| `r` | 只播放右声道测试音 |
| `s` | 左右声道测试音 |
| `m` | 静音并关断功放 |
| `u` | 取消静音并启用功放 |
| `+` | 增大音量 |
| `-` | 减小音量 |
| `?` | 打印帮助 |

## MoonlightLocalMp3

路径：

```text
MoonlightLocalMp3/MoonlightLocalMp3.ino
```

用途：

- 不使用 WiFi。
- 把 `audio_sample/` 的 `.m4a` 原始样本转换成 MP3。
- 把 MP3 放入 `MoonlightLocalMp3/data/` 并烧进 ESP32-S3 SPIFFS。
- ESP32 离线播放 SPIFFS 中的表情音频。
- 左右功放继续使用完全分离的两组 MAX98357 I2S 引脚。

安装工具和库：

```sh
sudo apt update
sudo apt install -y ffmpeg python3
arduino-cli lib install ESP8266Audio@1.9.9
```

转换音频：

```sh
cd MoonlightLocalMp3
bash convert_audio_sample.sh
```

也可以手动指定输入目录和输出目录：

```sh
cd MoonlightLocalMp3
bash convert_audio_sample.sh ../audio_sample data
```

编译和烧录程序：

```sh
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi' \
  --build-property build.partitions=large_spiffs_16MB \
  --build-property upload.maximum_size=4718592 \
  --port /dev/ttyACM0 \
  MoonlightLocalMp3
```

制作并烧录 SPIFFS 音频镜像：

```sh
cd MoonlightLocalMp3

/home/mytheo/snap/arduino-cli/62/.arduino15/packages/esp32/tools/mkspiffs/0.2.3/mkspiffs \
  -c data -p 256 -b 4096 -s 0x6E0000 spiffs.bin

python3 /home/mytheo/snap/arduino-cli/62/.arduino15/packages/esp32/tools/esptool_py/4.2.1/esptool.py \
  --chip esp32s3 --port /dev/ttyACM0 --baud 921600 \
  write_flash 0x910000 spiffs.bin
```

串口命令，波特率 `115200`：

| 命令 | 作用 |
| --- | --- |
| `play <sample_name>` | 按样本名播放一个 SPIFFS MP3 |
| `sample <sample_name>` | 同上 |
| `state idle` | 播放 idle/normal 对应样本 |
| `state attentive` | 播放 attentive 对应样本 |
| `state curious` | 播放 curious 对应样本 |
| `state startled` | 播放 startled 对应样本 |
| `state sleepy` | 播放 sleepy 对应样本 |
| `stop` | 停止播放并关断功放 |
| `volume <0-100>` | 设置音量 |
| `a` | 从当前样本开始自动循环 |
| `p` | 播放/重播当前样本一次 |
| `n` | 播放下一首样本一次 |
| 空格 | 暂停/恢复功放输出 |
| `+` | 增大音量 |
| `-` | 减小音量 |
| `?` | 打印帮助 |

## 音频样本映射

| 原始文件 | SPIFFS MP3 文件 | 样本名 |
| --- | --- | --- |
| `audio_sample/轻微不悦.m4a` | `MoonlightLocalMp3/data/slightly_displeased.mp3` | `slightly_displeased` |
| `audio_sample/温柔.m4a` | `MoonlightLocalMp3/data/gentle.mp3` | `gentle` |
| `audio_sample/困.m4a` | `MoonlightLocalMp3/data/sleepy.mp3` | `sleepy` |
| `audio_sample/兴奋.m4a` | `MoonlightLocalMp3/data/excited.mp3` | `excited` |
| `audio_sample/友好.m4a` | `MoonlightLocalMp3/data/friendly.mp3` | `friendly` |
| `audio_sample/惬意.m4a` | `MoonlightLocalMp3/data/content.mp3` | `content` |
| `audio_sample/积极回应.m4a` | `MoonlightLocalMp3/data/positive_response.mp3` | `positive_response` |
| `audio_sample/探索.m4a` | `MoonlightLocalMp3/data/exploring.mp3` | `exploring` |
| `audio_sample/非常惬意.m4a` | `MoonlightLocalMp3/data/very_content.mp3` | `very_content` |
| `audio_sample/难过.m4a` | `MoonlightLocalMp3/data/sad.mp3` | `sad` |
| `audio_sample/欢呼雀跃.m4a` | `MoonlightLocalMp3/data/jubilant.mp3` | `jubilant` |
| `audio_sample/疑惑.m4a` | `MoonlightLocalMp3/data/confused.mp3` | `confused` |
| `audio_sample/搭讪.m4a` | `MoonlightLocalMp3/data/chat_up.mp3` | `chat_up` |
| `audio_sample/得意v2.m4a` | `MoonlightLocalMp3/data/proud_v2.mp3` | `proud_v2` |
| `audio_sample/寻求安慰.m4a` | `MoonlightLocalMp3/data/seeking_comfort.mp3` | `seeking_comfort` |
| `audio_sample/撒娇.m4a` | `MoonlightLocalMp3/data/acting_cute.mp3` | `acting_cute` |
| `audio_sample/开心.m4a` | `MoonlightLocalMp3/data/happy.mp3` | `happy` |
| `audio_sample/鼓励.m4a` | `MoonlightLocalMp3/data/encouraging.mp3` | `encouraging` |
| `audio_sample/沮丧.m4a` | `MoonlightLocalMp3/data/discouraged.mp3` | `discouraged` |
| `audio_sample/反对.m4a` | `MoonlightLocalMp3/data/disagree.mp3` | `disagree` |
| `audio_sample/ONANA.m4a` | `MoonlightLocalMp3/data/onana.mp3` | `onana` |
| `audio_sample/惊吓.m4a` | `MoonlightLocalMp3/data/startled.mp3` | `startled` |
| `audio_sample/惊喜.m4a` | `MoonlightLocalMp3/data/pleasantly_surprised.mp3` | `pleasantly_surprised` |
| `audio_sample/得逞.m4a` | `MoonlightLocalMp3/data/triumphant.mp3` | `triumphant` |
| `audio_sample/强烈好奇.m4a` | `MoonlightLocalMp3/data/intensely_curious.mp3` | `intensely_curious` |
| `audio_sample/得意.m4a` | `MoonlightLocalMp3/data/proud.mp3` | `proud` |
| `audio_sample/雀跃.m4a` | `MoonlightLocalMp3/data/elated.mp3` | `elated` |

## 本地库和补丁

`libraries/Adafruit-GFX-Library/` 随仓库保存 Adafruit GFX 依赖。`libraries/ESP32-HUB75-MatrixPanel-DMA/` 随仓库保存 HUB75 DMA 依赖，并包含 ESP32-S3 GDMA 帧尾同步翻页补丁。

补丁重点文件：

```text
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32s3/gdma_lcd_parallel16.cpp
```

补丁目的：

1. 给每个 DMA 描述符链的最后一个描述符设置 `suc_eof = 1`。
2. 注册 GDMA TX EOF 回调。
3. 在回调里递增 EOF 计数器。
4. `flip_dma_output_buffer()` 等待下一次 EOF 后再闭合目标缓冲循环链路。

这样双缓冲翻页发生在 DMA 一帧刷新结束处，而不是屏幕扫描中途。

## 完整文件索引

```text
README.md
EyeAnimations/README.md
EyeAnimations/EyeAnimations.ino
Max98357StereoTest/README.md
Max98357StereoTest/Max98357StereoTest.ino
MoonlightLocalMp3/README.md
MoonlightLocalMp3/MoonlightLocalMp3.ino
MoonlightLocalMp3/convert_audio_sample.sh
MoonlightLocalMp3/data/acting_cute.mp3
MoonlightLocalMp3/data/chat_up.mp3
MoonlightLocalMp3/data/confused.mp3
MoonlightLocalMp3/data/content.mp3
MoonlightLocalMp3/data/disagree.mp3
MoonlightLocalMp3/data/discouraged.mp3
MoonlightLocalMp3/data/elated.mp3
MoonlightLocalMp3/data/encouraging.mp3
MoonlightLocalMp3/data/excited.mp3
MoonlightLocalMp3/data/exploring.mp3
MoonlightLocalMp3/data/friendly.mp3
MoonlightLocalMp3/data/gentle.mp3
MoonlightLocalMp3/data/happy.mp3
MoonlightLocalMp3/data/intensely_curious.mp3
MoonlightLocalMp3/data/jubilant.mp3
MoonlightLocalMp3/data/moonlight.mp3
MoonlightLocalMp3/data/onana.mp3
MoonlightLocalMp3/data/pleasantly_surprised.mp3
MoonlightLocalMp3/data/positive_response.mp3
MoonlightLocalMp3/data/proud.mp3
MoonlightLocalMp3/data/proud_v2.mp3
MoonlightLocalMp3/data/sad.mp3
MoonlightLocalMp3/data/seeking_comfort.mp3
MoonlightLocalMp3/data/sleepy.mp3
MoonlightLocalMp3/data/slightly_displeased.mp3
MoonlightLocalMp3/data/startled.mp3
MoonlightLocalMp3/data/triumphant.mp3
MoonlightLocalMp3/data/very_content.mp3
MoonlightLocalMp3/source/moonlight_original.ogg
audio_sample/ONANA.m4a
audio_sample/兴奋.m4a
audio_sample/友好.m4a
audio_sample/反对.m4a
audio_sample/困.m4a
audio_sample/寻求安慰.m4a
audio_sample/开心.m4a
audio_sample/强烈好奇.m4a
audio_sample/得意.m4a
audio_sample/得意v2.m4a
audio_sample/得逞.m4a
audio_sample/惊吓.m4a
audio_sample/惊喜.m4a
audio_sample/惬意.m4a
audio_sample/探索.m4a
audio_sample/搭讪.m4a
audio_sample/撒娇.m4a
audio_sample/欢呼雀跃.m4a
audio_sample/沮丧.m4a
audio_sample/温柔.m4a
audio_sample/疑惑.m4a
audio_sample/积极回应.m4a
audio_sample/轻微不悦.m4a
audio_sample/难过.m4a
audio_sample/雀跃.m4a
audio_sample/非常惬意.m4a
audio_sample/鼓励.m4a
libraries/Adafruit-GFX-Library/Adafruit_GFX.cpp
libraries/Adafruit-GFX-Library/Adafruit_GFX.h
libraries/Adafruit-GFX-Library/README.md
libraries/Adafruit-GFX-Library/gfxfont.h
libraries/Adafruit-GFX-Library/glcdfont.c
libraries/Adafruit-GFX-Library/library.properties
libraries/Adafruit-GFX-Library/license.txt
libraries/ESP32-HUB75-MatrixPanel-DMA/CMakeLists.txt
libraries/ESP32-HUB75-MatrixPanel-DMA/LICENSE.txt
libraries/ESP32-HUB75-MatrixPanel-DMA/README.md
libraries/ESP32-HUB75-MatrixPanel-DMA/component.mk
libraries/ESP32-HUB75-MatrixPanel-DMA/keywords.txt
libraries/ESP32-HUB75-MatrixPanel-DMA/library.json
libraries/ESP32-HUB75-MatrixPanel-DMA/library.properties
libraries/ESP32-HUB75-MatrixPanel-DMA/src/ESP32-HUB75-MatrixPanel-I2S-DMA.cpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/ESP32-HUB75-MatrixPanel-I2S-DMA.h
libraries/ESP32-HUB75-MatrixPanel-DMA/src/ESP32-HUB75-MatrixPanel-leddrivers.cpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/ESP32-VirtualMatrixPanel-I2S-DMA.h
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32/esp32-default-pins.hpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32/esp32_i2s_parallel_dma.cpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32/esp32_i2s_parallel_dma.hpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32s2/esp32s2-default-pins.hpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32s3/Readme.md
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32s3/esp32s3-default-pins.hpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32s3/gdma_lcd_parallel16.cpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/esp32s3/gdma_lcd_parallel16.hpp
libraries/ESP32-HUB75-MatrixPanel-DMA/src/platforms/platform_detect.hpp
委屈眨眼2次.json
瞳孔放大缩小4秒.json
```

## 常见排查

- 点阵屏全黑：检查 HUB75 引脚、屏幕供电、共地、`CDCOnBoot=cdc` 和面板驱动 `FM6124`。
- 点阵屏闪烁：确认 `mxconfig.double_buff = true`。
- 有自上而下亮线：确认 ESP32-S3 GDMA EOF 同步补丁仍在。
- 眼睛边缘发方：确认 `drawEllipseRing()` 仍使用 4x4 子像素覆盖率。
- 功放无声：先只接左功放，确认 `LRC=GPIO4`、`BCLK=GPIO5`、`DIN=GPIO6`、`SD=GPIO7`。
- 两块功放同时工作不稳定：使用独立 5V 电源，并与 ESP32 共地。
- MoonlightLocalMp3 找不到音频：确认已经烧录 SPIFFS 镜像，且 `data/` 中存在对应 `.mp3`。
