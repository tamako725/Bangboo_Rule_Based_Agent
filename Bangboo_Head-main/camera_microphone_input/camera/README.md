# WHEELTEC Camera And HK-MIC Input

这个目录保存 WHEELTEC C100/C70 USB 摄像头资料、标定资料、固件工具、Python/OpenCV 示例、GStreamer 采集脚本，以及 HK-MIC 麦克风阵列采集脚本。

## 部署要求

Linux 推荐安装：

```sh
sudo apt update
sudo apt install -y python3 python3-opencv alsa-utils ffmpeg zenity \
  gstreamer1.0-tools gstreamer1.0-plugins-base \
  gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav
```

OpenCV 示例要求 OpenCV 3.2 以上。GStreamer 脚本不依赖 OpenCV。

## 接线方式

- 摄像头：USB 接入 Linux 主机。
- 麦克风：HK-MIC USB 接入 Linux 主机。
- 默认视频设备：`/dev/video0`。
- 默认音频设备：`plughw:CARD=HKMIC,DEV=0`。

确认摄像头设备：

```sh
ls /dev/video*
```

插拔摄像头后比较新增的 `/dev/videoN`，通常选择新增设备中编号较小的一个。

确认麦克风设备：

```sh
arecord -l
```

## 使用方式

OpenCV 预览：

```sh
python3 5.Python例程/camera.py -i 0
```

GStreamer 高画质预览，默认 1920x1080@30fps 并旋转 180 度：

```sh
bash 5.Python例程/preview_camera_gst.sh /dev/video0
```

降低到 720p：

```sh
WIDTH=1280 HEIGHT=720 FPS=30 bash 5.Python例程/preview_camera_gst.sh /dev/video0
```

录制摄像头：

```sh
bash 5.Python例程/record_camera_gst.sh /dev/video0 10 recordings/test.avi
```

录制 HK-MIC：

```sh
bash 5.Python例程/capture_hkmic_alsa.sh 5 recordings/hkmic_test.wav
```

监测 HK-MIC 输入电平：

```sh
bash 5.Python例程/monitor_hkmic_level.sh
```

同步预览并录制摄像头和 HK-MIC：

```sh
bash 5.Python例程/record_av_preview_gst.sh recordings/av_test.mp4
```

`recordings/` 是运行时输出目录，脚本会自动创建。

## 资料说明

- `1.产品技术规格书/`：C100/C70 产品资料。
- `2.相机标定、内参获取与畸变矫正/`：标定教程、内参示例和矫正代码。
- `3.三维模型/`：相机 STEP 模型。
- `4.C100暗处曝光闪白问题更新固件/`：C100 固件更新工具。
- `6.CMOS传感器规格手册/`：CMOS 传感器资料。

Windows OpenCV/MinGW 环境请按教程自行安装；超大安装包不随 Git 仓库保存。
