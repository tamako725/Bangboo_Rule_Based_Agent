# Camera And Microphone Input

这个分区包含摄像头、麦克风和语音/事件输入链路。

## 内容

| 路径 | 内容 |
| --- | --- |
| `camera/` | WHEELTEC C100/C70 相机资料、标定资料、采集脚本、HK-MIC 录音脚本 |

## 部署要求

摄像头和麦克风采集建议安装：

```sh
sudo apt update
sudo apt install -y python3 python3-opencv alsa-utils ffmpeg zenity \
  gstreamer1.0-tools gstreamer1.0-plugins-base \
  gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav
```

## 接线方式

- 摄像头通过 USB 接入 Linux 主机，比较插入前后的 `ls /dev/video*` 结果确认设备号。
- HK-MIC 通过 USB 接入 Linux 主机，默认 ALSA 设备为 `plughw:CARD=HKMIC,DEV=0`。
- 本分区不直接使用 ESP32 GPIO。声音、显示和触觉硬件见对应输出/传感器分区。

## 使用方式

摄像头预览：

```sh
cd /home/mytheo/project/HEAD/camera_microphone_input/camera
bash 5.Python例程/preview_camera_gst.sh /dev/video0
```

摄像头录制：

```sh
cd /home/mytheo/project/HEAD/camera_microphone_input/camera
bash 5.Python例程/record_camera_gst.sh /dev/video0 10 recordings/test.avi
```

HK-MIC 录音：

```sh
cd /home/mytheo/project/HEAD/camera_microphone_input/camera
bash 5.Python例程/capture_hkmic_alsa.sh 5 recordings/hkmic_test.wav
```
