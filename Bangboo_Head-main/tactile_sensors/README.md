# Tactile Sensors

这个分区保存触觉/压力输入相关工程。

## 内容

| 路径 | 内容 |
| --- | --- |
| `PressureSensors/` | ESP32-S3 三路压敏电阻 0/1 数字输入测试 |

## 部署要求

- ESP32-S3 N16R8 开发板。
- `arduino-cli`。
- Espressif Arduino core。
- 三片 FSR/薄膜压敏电阻。

## 接线方式

默认每片压敏电阻跨接一对 GPIO：

| 传感器 | 驱动端 | 检测端 |
| --- | --- | --- |
| 1 | GPIO4 | GPIO5 |
| 2 | GPIO6 | GPIO7 |
| 3 | GPIO8 | GPIO9 |

代码会把驱动端设为 `OUTPUT HIGH`，检测端设为 `INPUT_PULLDOWN`。只接 3.3V 逻辑，不要把 ESP32-S3 GPIO 接 5V。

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

串口命令：

| 命令 | 作用 |
| --- | --- |
| `pins` | 打印引脚映射 |
| `state` | 打印去抖后的状态 |
| `raw` | 打印当前原始数字读数 |
| `stream on` | 连续打印原始读数 |
| `stream off` | 停止连续打印 |

