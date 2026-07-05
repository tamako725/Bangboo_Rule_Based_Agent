# ESP32-S3 三路压敏电阻 0/1 测试工程

这个工程单独测试三片压敏电阻，只判断是否有压力，不标定压力大小。

## 接线

这里假设你说的 `4,5`、`6,7`、`8,9` 是开发板丝印上的 GPIO 编号，不是排针物理序号。

| 传感器 | 驱动端 | 检测端 |
| --- | --- | --- |
| `1` | GPIO4 | GPIO5 |
| `2` | GPIO6 | GPIO7 |
| `3` | GPIO8 | GPIO9 |

每片压敏电阻只跨接对应的两个 GPIO。不要接 5V。

代码会把驱动端设为 `OUTPUT HIGH`，检测端设为 `INPUT_PULLDOWN`。按压后，压敏电阻阻值下降，检测端被拉高，串口输出对应通道为 `1`；松开后内部下拉把检测端拉回 `0`。

## 部署要求

- ESP32-S3 N16R8 开发板。
- `arduino-cli`。
- Espressif Arduino core。

## 烧录

在当前工程目录执行：

```sh
cd /home/mytheo/project/HEAD/tactile_sensors/PressureSensors
arduino-cli compile --upload \
  --fqbn 'esp32:esp32:esp32s3:CDCOnBoot=default,FlashSize=16M' \
  --port /dev/ttyACM0 \
  .
```

如果端口不是 `/dev/ttyACM0`，先查看：

```sh
arduino-cli board list
```

## 串口输出

串口波特率为 `115200`。

查看串口输出：

```sh
arduino-cli monitor -p /dev/ttyACM0 --config baudrate=115200,dtr=on,rts=on --raw --quiet
```

当前这块 ESP32-S3 N16R8 实测需要使用 `CDCOnBoot=default`。如果使用 `CDCOnBoot=cdc`，烧录可以成功，但应用层 `Serial` 输出不会从当前 `/dev/ttyACM0` 正常读出。

状态变化时会输出：

```text
PRESSURE t=1234 stable_mask=5 raw_mask=5 1=1 2=0 3=1
```

`stable_mask` 是三路稳定状态的 bit mask：

| bit | 通道 |
| --- | --- |
| bit0 / `1` | 传感器 `1` |
| bit1 / `2` | 传感器 `2` |
| bit2 / `4` | 传感器 `3` |

例如 `stable_mask=5` 表示传感器 `1` 和传感器 `3` 有压力。

## 串口命令

| 命令 | 作用 |
| --- | --- |
| `?` / `help` | 打印帮助 |
| `pins` | 打印当前引脚映射 |
| `state` | 打印当前去抖后的 0/1 状态 |
| `raw` | 打印当前原始读数 |
| `stream on` | 连续打印原始读数，方便排查阈值和抖动 |
| `stream off` | 停止连续打印原始读数 |

## 排查

- 某一路一直是 `0`：先确认 GPIO 编号不是排针物理序号；然后输入 `stream on`，按压时看 `raw` 是否变化。
- 某一路悬空也偶尔变 `1`：在检测端和 GND 之间外接一个 `47kΩ` 到 `100kΩ` 下拉电阻。
- 轻压不触发：这是压敏阻值和 ESP32 数字输入阈值共同决定的。可以把检测端改成外部分压后用 ADC 读数，再按实际数值设阈值。
- 如果某一路读数异常，优先确认板卡丝印 GPIO 编号和实际接线，不要按排针物理序号理解。
