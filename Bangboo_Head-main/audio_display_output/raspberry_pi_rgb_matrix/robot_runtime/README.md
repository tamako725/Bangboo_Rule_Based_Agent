# Raspberry Pi Robot Runtime

`robot_companion.py` is a low-level fallback runtime:

```text
camera + microphone energy
  -> simple state engine
  -> ESP32 expression + ESP32 audio + head command
```

Use it when you want hardware bring-up without a higher-level ASR or planning pipeline.

## Dry Run

```bash
python3 audio_display_output/raspberry_pi_rgb_matrix/robot_runtime/robot_companion.py \
  --no-camera \
  --no-mic \
  --demo-state startled \
  --dry-run
```

## Hardware Run

```bash
python3 audio_display_output/raspberry_pi_rgb_matrix/robot_runtime/robot_companion.py \
  --camera 0 \
  --audio-device plughw:CARD=HKMIC,DEV=0 \
  --expression-port /dev/ttyACM0 \
  --audio-port /dev/ttyACM1 \
  --head-port /dev/ttyUSB0
```

The output protocols are:

```text
expression: state normal|sad|sleep
audio:      play <sample_name> / stop
head:       head <pan_deg> <tilt_deg>
```
