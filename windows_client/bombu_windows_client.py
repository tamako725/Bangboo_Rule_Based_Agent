"""Windows audio client: native microphone, cloud-side VAD/ASR."""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

import numpy as np
import sounddevice as sd
import websocket

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "client_config.json"
RATE = 16000


class BombuClient:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("邦布 Windows 采集端")
        self.root.geometry("760x480")
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.audio_queue: queue.Queue[bytes] = queue.Queue(maxsize=80)
        self.stop_event = threading.Event()
        self.video_ws = self.audio_ws = None
        self.audio_stream = None
        self.running = False
        self._build_ui()
        self.root.after(50, self._drain_events)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_ui(self):
        frame = ttk.Frame(self.root, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="邦布 Windows 采集端", font=("Microsoft YaHei UI", 20, "bold")).pack(anchor="w")
        ttk.Label(frame, text="本机只采集麦克风，VAD、ASR 和关键词检测在云机运行。", foreground="#555").pack(anchor="w", pady=(4, 16))
        self.button = ttk.Button(frame, text="启动麦克风", command=self.toggle)
        self.button.pack(anchor="w")
        self.connection = tk.StringVar(value="尚未启动")
        ttk.Label(frame, textvariable=self.connection, font=("Microsoft YaHei UI", 11)).pack(anchor="w", pady=12)
        meter = ttk.LabelFrame(frame, text="实时 VAD", padding=12)
        meter.pack(fill="x", pady=8)
        self.rms = tk.DoubleVar(); self.vad = tk.DoubleVar()
        ttk.Label(meter, text="麦克风音量 RMS").grid(row=0, column=0, sticky="w")
        ttk.Progressbar(meter, variable=self.rms, maximum=0.04).grid(row=1, column=0, sticky="ew", padx=(0, 12))
        ttk.Label(meter, text="Silero 人声概率").grid(row=0, column=1, sticky="w")
        ttk.Progressbar(meter, variable=self.vad, maximum=1).grid(row=1, column=1, sticky="ew")
        meter.columnconfigure((0, 1), weight=1)
        self.guide = tk.StringVar(value="启动后请先安静 2.5 秒。")
        ttk.Label(frame, textvariable=self.guide, wraplength=700, font=("Microsoft YaHei UI", 12)).pack(fill="x", pady=12)
        ttk.Label(frame, text="ASR 字幕", font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w")
        self.subtitle = tk.StringVar(value="等待说话……")
        ttk.Label(frame, textvariable=self.subtitle, wraplength=700, font=("Microsoft YaHei UI", 17)).pack(fill="x", pady=8)
        ttk.Label(frame, text="运行日志").pack(anchor="w", pady=(12, 2))
        self.logbox = tk.Text(frame, height=10, state="disabled")
        self.logbox.pack(fill="both", expand=True)

    def config(self):
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"无法读取 {CONFIG_PATH.name}: {exc}") from exc
        for key in ("audio_ws_url",):
            if not str(data.get(key, "")).startswith(("ws://", "wss://")):
                raise RuntimeError(f"请先在 client_config.json 填写 {key}")
        return data

    def toggle(self):
        if self.running:
            self.stop()
        else:
            try: cfg = self.config()
            except Exception as exc:
                messagebox.showerror("配置错误", str(exc)); return
            self.running = True; self.stop_event.clear()
            self.button.configure(text="停止麦克风")
            self.connection.set("正在连接云机……")
            threading.Thread(target=self._run, args=(cfg,), daemon=True).start()

    def _connect(self, url, name):
        ws = websocket.create_connection(url, timeout=8, enable_multithread=True)
        ws.settimeout(1)
        self.events.put(("log", f"{name}已连接：{url}"))
        return ws

    def _run(self, cfg):
        try:
            # Audio is the primary path and must never depend on 6008 video health.
            self.audio_ws = self._connect(cfg["audio_ws_url"], "音频链路")
            self.events.put(("connection", "麦克风已连接，关键词测试运行中"))
            threading.Thread(target=self._audio_receiver, daemon=True).start()
            threading.Thread(target=self._audio_sender, daemon=True).start()
            device = cfg.get("microphone_device")
            self.audio_stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                               blocksize=512, device=device, callback=self._audio_callback)
            self.audio_stream.start()
            while not self.stop_event.wait(.2): pass
        except Exception as exc:
            self.events.put(("error", f"启动失败：{type(exc).__name__}: {exc}"))
        finally:
            self._close_resources()
            self.events.put(("stopped", None))

    def _audio_callback(self, data, _frames, _when, status):
        if status: self.events.put(("log", f"麦克风警告：{status}"))
        try: self.audio_queue.put_nowait(np.asarray(data[:, 0], dtype="<f4").tobytes())
        except queue.Full:
            try: self.audio_queue.get_nowait()
            except queue.Empty: pass

    def _audio_sender(self):
        while not self.stop_event.is_set():
            try: payload = self.audio_queue.get(timeout=.2)
            except queue.Empty: continue
            try: self.audio_ws.send_binary(payload)
            except Exception as exc:
                self.events.put(("error", f"音频发送中断：{exc}")); self.stop_event.set()

    def _audio_receiver(self):
        while not self.stop_event.is_set():
            try: raw = self.audio_ws.recv()
            except websocket.WebSocketTimeoutException: continue
            except Exception as exc:
                self.events.put(("error", f"音频连接断开：{exc}")); self.stop_event.set(); return
            if not raw: continue
            try: message = json.loads(raw)
            except (TypeError, json.JSONDecodeError): continue
            self.events.put(("vad", message))
            if message.get("type") == "result":
                self.audio_ws.send(json.dumps({"type": "continue"}))

    def _drain_events(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log": self._log(str(value))
                elif kind == "connection": self.connection.set(str(value))
                elif kind == "error": self._log(str(value)); self.connection.set(str(value))
                elif kind == "stopped":
                    self.running = False; self.button.configure(text="启动麦克风")
                elif kind == "vad": self._show_vad(value)
        except queue.Empty: pass
        self.root.after(50, self._drain_events)

    def _show_vad(self, m):
        kind = m.get("type")
        if kind == "meter": self.rms.set(m.get("rms", 0)); self.vad.set(m.get("vad", 0))
        elif kind in ("ready", "guide"): self.guide.set(m.get("text", ""))
        elif kind == "partial":
            self.subtitle.set("实时：" + (m.get("text") or ""))
        elif kind == "result":
            self.subtitle.set(m.get("text") or "（没有识别出文字）")
            self.guide.set("识别完成，已自动继续聆听下一句话。")

    def _log(self, text):
        self.logbox.configure(state="normal")
        self.logbox.insert("end", time.strftime("%H:%M:%S ") + text + "\n")
        self.logbox.see("end"); self.logbox.configure(state="disabled")

    def stop(self): self.stop_event.set()

    def _close_resources(self):
        if self.audio_stream:
            try: self.audio_stream.stop(); self.audio_stream.close()
            except Exception: pass
        for ws in (self.audio_ws,):
            if ws:
                try: ws.close()
                except Exception: pass

    def close(self):
        self.stop(); self.root.after(250, self.root.destroy)


if __name__ == "__main__":
    app = tk.Tk()
    BombuClient(app)
    app.mainloop()
