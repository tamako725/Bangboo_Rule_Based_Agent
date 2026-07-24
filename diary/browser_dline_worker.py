"""让原 imu_touch_process_worker 从浏览器 Web Serial 转发的 UDP 行读取数据。"""

import os
import runpy
import socket
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UDP_HOST = "127.0.0.1"
UDP_PORT = int(os.environ.get("BOMBU_BROWSER_DLINE_PORT", "6010"))


class BrowserSerial:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((UDP_HOST, UDP_PORT))
        self.sock.settimeout(1.0)
        self.closed = False

    def readline(self):
        if self.closed:
            return b""
        try:
            payload, _ = self.sock.recvfrom(65535)
        except socket.timeout:
            return b""
        return payload if payload.endswith(b"\n") else payload + b"\n"

    def close(self):
        self.closed = True
        self.sock.close()


sys.path.insert(0, ROOT)
import line_d_dev as ld


def _open_browser_serial(_port=None):
    return BrowserSerial()


ld.open_serial_connection = _open_browser_serial
ld.reconnect_serial_with_retry = _open_browser_serial

if __name__ == "__main__":
    runpy.run_path(os.path.join(ROOT, "imu_touch_process_worker.py"), run_name="__main__")
