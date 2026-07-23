"""Standalone Ultralytics worker used by ``bombu_live_demo.py``.

It intentionally imports no project module: the worker must not load
MediaPipe/TensorFlow before running PyTorch inference.
"""

import pickle
import struct
import sys


def _read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


def _read_message(stream):
    header = _read_exact(stream, 4)
    if header is None:
        return None
    (size,) = struct.unpack("!I", header)
    payload = _read_exact(stream, size)
    if payload is None:
        return None
    return pickle.loads(payload)


def _write_message(stream, value):
    payload = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(struct.pack("!I", len(payload)))
    stream.write(payload)
    stream.flush()


def run_stdio_worker(model_name, confidence, inference_imgsz):
    from ultralytics import YOLO

    model = YOLO(model_name)
    while True:
        frame = _read_message(sys.stdin.buffer)
        if frame is None:
            return
        results = model(
            frame,
            classes=[0],
            conf=confidence,
            verbose=False,
            device="cpu",
            imgsz=inference_imgsz,
        )
        persons = []
        for box in results[0].boxes:
            x1, y1, x2, y2 = box.xyxy[0].tolist()
            persons.append({
                "bbox": (x1, y1, x2, y2),
                "conf": float(box.conf[0].item()),
            })
        _write_message(sys.stdout.buffer, persons)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(
            "usage: yolo_process_worker.py MODEL_NAME CONFIDENCE INFERENCE_IMGSZ"
        )
    run_stdio_worker(sys.argv[1], float(sys.argv[2]), int(sys.argv[3]))
