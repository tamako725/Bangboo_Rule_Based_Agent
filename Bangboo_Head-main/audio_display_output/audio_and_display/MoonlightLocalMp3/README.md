# ESP32-S3 audio_sample 循环播放器

这个工程不使用 WiFi。流程是：把仓库根目录 `audio_sample/` 里的 `.m4a` 样本转换成 MP3，烧进 ESP32-S3 的 SPIFFS 分区；ESP32 离线循环播放这些样本，并输出到左右完全分离的两组 MAX98357 I2S 引脚。

SPIFFS 里的文件名使用中文含义的英文翻译，不使用序号名。代码会按清单顺序播放，播完一首自动切到下一首，最后回到第一首。

## 针脚保持左右分离

左功放：GPIO4=LRC，GPIO5=BCLK，GPIO6=DIN，GPIO7=SD。

右功放：GPIO8=LRC，GPIO9=BCLK，GPIO10=DIN，GPIO11=SD。

不需要右声道 `SD` 的 210kΩ 电阻，因为这个工程不是共享一条 I2S 总线。

## 1. 安装工具和库

```sh
sudo apt update
sudo apt install -y ffmpeg python3
arduino-cli lib install ESP8266Audio@1.9.9
```

## 2. 转换 audio_sample 音频

```sh
cd /home/mytheo/project/RGB-Matrix-P2.5-96x48-F-Demo/ESP32/MoonlightLocalMp3
bash convert_audio_sample.sh
```

脚本默认使用系统 `ffmpeg`；如果没装系统 `ffmpeg`，会尝试使用本机 Python 环境里已有的 `imageio_ffmpeg` binary。也可以手动指定：

```sh
FFMPEG_BIN=/path/to/ffmpeg bash convert_audio_sample.sh
```

输出会写入 `MoonlightLocalMp3/data/`。文件名映射如下：

| 原文件 | SPIFFS MP3 文件 |
| --- | --- |
| 轻微不悦.m4a | slightly_displeased.mp3 |
| 温柔.m4a | gentle.mp3 |
| 困.m4a | sleepy.mp3 |
| 兴奋.m4a | excited.mp3 |
| 友好.m4a | friendly.mp3 |
| 惬意.m4a | content.mp3 |
| 积极回应.m4a | positive_response.mp3 |
| 探索.m4a | exploring.mp3 |
| 非常惬意.m4a | very_content.mp3 |
| 难过.m4a | sad.mp3 |
| 欢呼雀跃.m4a | jubilant.mp3 |
| 疑惑.m4a | confused.mp3 |
| 搭讪.m4a | chat_up.mp3 |
| 得意v2.m4a | proud_v2.mp3 |
| 寻求安慰.m4a | seeking_comfort.mp3 |
| 撒娇.m4a | acting_cute.mp3 |
| 开心.m4a | happy.mp3 |
| 鼓励.m4a | encouraging.mp3 |
| 沮丧.m4a | discouraged.mp3 |
| 反对.m4a | disagree.mp3 |
| ONANA.m4a | onana.mp3 |
| 惊吓.m4a | startled.mp3 |
| 惊喜.m4a | pleasantly_surprised.mp3 |
| 得逞.m4a | triumphant.mp3 |
| 强烈好奇.m4a | intensely_curious.mp3 |
| 得意.m4a | proud.mp3 |
| 雀跃.m4a | elated.mp3 |

## 3. 编译并烧录程序

```sh
cd /home/mytheo/project/RGB-Matrix-P2.5-96x48-F-Demo/ESP32
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=16M,PSRAM=opi' \
  --build-property build.partitions=large_spiffs_16MB \
  --build-property upload.maximum_size=4718592 \
  --port /dev/ttyACM0 \
  MoonlightLocalMp3
```

如果你的 N16R8 板子不是 OPI PSRAM，改用 `PSRAM=enabled`。

## 4. 制作并烧录 SPIFFS 音频镜像

```sh
cd /home/mytheo/project/RGB-Matrix-P2.5-96x48-F-Demo/ESP32/MoonlightLocalMp3

/home/mytheo/snap/arduino-cli/62/.arduino15/packages/esp32/tools/mkspiffs/0.2.3/mkspiffs \
  -c data -p 256 -b 4096 -s 0x6E0000 spiffs.bin

python3 /home/mytheo/snap/arduino-cli/62/.arduino15/packages/esp32/tools/esptool_py/4.2.1/esptool.py \
  --chip esp32s3 --port /dev/ttyACM0 --baud 921600 \
  write_flash 0x910000 spiffs.bin
```

## 5. 串口控制

打开 115200 串口监视器。命令：

| 命令 | 作用 |
| --- | --- |
| `p` | 重新播放当前样本 |
| `n` | 切到下一首样本 |
| 空格 | 暂停/恢复功放输出 |
| `+` | 增大音量 |
| `-` | 减小音量 |
| `?` | 打印帮助 |

默认音量是 35%。如果你还在用 ESP32 的 `3.3V` 给功放供电，先低音量测试。
