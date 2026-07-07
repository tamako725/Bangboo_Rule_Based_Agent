# ESP32-S3 三路压敏 + MPU6050 姿态测试工程

这个工程同时读取三片压敏电阻和一个 MPU6050。压敏电阻只判断是否有压力；MPU6050 通过 I2C 读取加速度计和陀螺仪，并用互补滤波输出姿态角。

## 接线

这里假设你说的 `4,5`、`6,7`、`8,9` 是开发板丝印上的 GPIO 编号，不是排针物理序号。

### 压敏电阻

| 传感器 | 驱动端 | 检测端 |
| --- | --- | --- |
| `1` | GPIO4 | GPIO5 |
| `2` | GPIO6 | GPIO7 |
| `3` | GPIO8 | GPIO9 |

每片压敏电阻只跨接对应的两个 GPIO。不要接 5V。

代码会把驱动端设为 `OUTPUT HIGH`，检测端设为 `INPUT_PULLDOWN`。按压后，压敏电阻阻值下降，检测端被拉高，串口输出对应通道为 `1`；松开后内部下拉把检测端拉回 `0`。

### MPU6050

| MPU6050 | ESP32-S3 |
| --- | --- |
| `VCC` | `3V3` |
| `GND` | `GND` |
| `SDA` | `GPIO10` |
| `SCL` | `GPIO11` |
| `AD0` | 不接或接 `GND`，地址为 `0x68`；接 `3V3` 则地址为 `0x69` |
| `INT` | 先不接 |
| `XDA` / `XCL` | 不接 |

代码显式调用 `Wire.begin(10, 11)`，所以不会使用 ESP32-S3 默认 I2C 引脚，也不会和 GPIO8/GPIO9 的压敏通道冲突。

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

查看串口输出并交互：

```sh
arduino-cli monitor -p /dev/ttyACM0 --config baudrate=115200,dtr=on,rts=on --raw --quiet
```

进入串口监视后直接输入命令并回车。常用交互流程：

```text
imu              # 打印一次姿态
state            # 打印压敏状态和姿态
raw              # 打印一次压敏原始读数
imu stream off   # 停止默认姿态连续输出
imu cal          # 重新校准陀螺仪，执行时保持 MPU6050 静止
imu stream on    # 恢复每 500 ms 姿态连续输出
```

退出串口监视按 `Ctrl-C`。

当前这块 ESP32-S3 N16R8 实测需要使用 `CDCOnBoot=default`。如果使用 `CDCOnBoot=cdc`，烧录可以成功，但应用层 `Serial` 输出不会从当前 `/dev/ttyACM0` 正常读出。

启动后保持 MPU6050 静止约 1 秒，程序会自动采样 500 次校准陀螺仪零偏。默认开启姿态连续输出，每 500 ms 输出一次。当前固件的串口输出已按安装方向将 `roll` 和 `pitch` 字段互换，并已反转 `roll` 的正方向。校准成功后会输出类似：

```text
IMU_FOUND address=0x68 who=0x68 sda=GPIO10 scl=GPIO11
IMU_CAL keep sensor still
IMU_CAL_OK samples=500 bias_gx=-40.12 bias_gy=18.45 bias_gz=7.30
```

姿态输出类似：

```text
IMU t=2345 roll=1.23 pitch=-0.46 yaw=0.08 ax=0.012 ay=0.021 az=1.004 gx=0.01 gy=-0.02 gz=0.03
```

`roll` / `pitch` 由加速度计和陀螺仪融合，静止时会比较稳定。MPU6050 没有磁力计，所以 `yaw` 只能靠陀螺仪积分，长时间会缓慢漂移，这是硬件限制。

压敏状态变化时仍会输出：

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
| `state` | 打印当前压敏去抖状态和当前姿态 |
| `raw` | 打印当前压敏原始读数 |
| `stream on` | 连续打印压敏原始读数，方便排查阈值和抖动 |
| `stream off` | 停止连续打印压敏原始读数 |
| `imu` | 打印一次当前姿态 |
| `imu stream on` | 每 500 ms 连续打印姿态 |
| `imu stream off` | 停止连续打印姿态 |
| `imu cal` | 重新校准陀螺仪；执行时保持 MPU6050 静止 |

## 排查

- 串口出现 `IMU_NOT_FOUND`：检查 `VCC/GND/SDA/SCL`，确认 `SDA=GPIO10`、`SCL=GPIO11`，不要接到 `XDA/XCL`。
- `IMU_CAL_FAIL`：校准期间 I2C 读数失败过多，优先检查供电和 I2C 线；也可以复位后再试。
- 静止时 `roll` / `pitch` 抖动很大：确认模块固定牢靠，线不要松动，启动和执行 `imu cal` 时保持静止。
- `yaw` 慢慢漂移：这是 MPU6050 没有磁力计导致的正常现象，不能靠代码完全消除。
- 某一路压敏一直是 `0`：先确认 GPIO 编号不是排针物理序号；然后输入 `stream on`，按压时看 `raw` 是否变化。
- 某一路压敏悬空也偶尔变 `1`：在检测端和 GND 之间外接一个 `47kΩ` 到 `100kΩ` 下拉电阻。
- 轻压不触发：这是压敏阻值和 ESP32 数字输入阈值共同决定的。可以把检测端改成外部分压后用 ADC 读数，再按实际数值设阈值。
