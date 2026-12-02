"""Serve the Z100 measurement panel over localhost and own the serial session."""

import argparse
import json
import os
from pathlib import Path
import struct
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic

from radar_capture import read_capture, read_power

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT.parent / "radar_spi_debug_20261112" / ".tool_deps"))
import serial


class SerialLines:
    """Retain partial UART lines across read timeouts."""

    def __init__(self, port):
        self.port = port
        self.pending = b""

    def write(self, data):
        if self.port.write(data) != len(data):
            raise OSError("串口命令未完整发送")

    def flush(self):
        self.port.flush()

    def readline(self):
        self.pending += self.port.readline()
        if not self.pending.endswith(b"\n"):
            return b""
        line, self.pending = self.pending, b""
        return line


def prime(port):
    port.write(b"p\r")
    port.flush()
    deadline = monotonic() + 12
    while monotonic() < deadline:
        line = port.readline().decode("ascii", errors="replace").strip()
        if line.startswith("PRIME COMPLETE flags="):
            return
        if line.startswith("ERROR"):
            raise RuntimeError(line)
    raise TimeoutError("预采集超时")


class Measurement:
    def __init__(self, port_name):
        self.port_name = port_name
        self.lock = threading.Lock()
        self.stop_requested = threading.Event()
        self.state = {"phase": "idle", "running": False, "error": None, "frame_count": 0}
        self.frame = None

    def snapshot(self):
        with self.lock:
            return dict(self.state, port=self.port_name)

    def latest_frame(self):
        with self.lock:
            return self.frame

    def start(self, continuous):
        with self.lock:
            if self.state["running"]:
                return False
            self.stop_requested.clear()
            self.state.update(phase="connecting", running=True, error=None)
            threading.Thread(target=self.run, args=(continuous,), daemon=True).start()
            return True

    def stop(self):
        self.stop_requested.set()

    def phase(self, phase):
        with self.lock:
            self.state["phase"] = phase

    def run(self, continuous):
        ending = "complete"
        error = None
        try:
            uart = serial.Serial(baudrate=115200, timeout=.3, write_timeout=2)
            uart.port = self.port_name
            uart.dtr = uart.rts = False
            with uart:
                port = SerialLines(uart)
                while not self.stop_requested.is_set():
                    start = monotonic()
                    self.phase("capturing")
                    try:
                        frame = read_capture(port)
                    except RuntimeError as exc:
                        if str(exc) != "ERROR prime with p first":
                            raise
                        self.phase("priming")
                        prime(port)
                        if self.stop_requested.is_set():
                            break
                        self.phase("capturing")
                        frame = read_capture(port)
                    seq = frame["frame_seq"]
                    if f"FFT COMPLETE seq={seq} range_bins=512 doppler_bins=32 CRC16_PER_CHUNK=PASS" not in frame["transcript"]:
                        raise ValueError("缺少与当前帧匹配的二维 FFT 完成标记")
                    self.phase("receiving")
                    power = struct.unpack("<16384I", read_power(port, seq))
                    for point in frame["points"]:
                        r, d = point["range_bin"], point["doppler_bin"]
                        if not 0 <= r < 512 or not -16 <= d < 16 or power[(d % 32) * 512 + r] != point["power"]:
                            raise ValueError("CFAR 检测点与功率图不一致")
                    frame.pop("transcript")
                    frame.update(power=power, range_bins=512, doppler_bins=32,
                                 received_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                                 elapsed_s=round(monotonic() - start, 1))
                    with self.lock:
                        self.state["frame_count"] += 1
                        self.frame = dict(frame, revision=self.state["frame_count"])
                    if not continuous:
                        break
                if self.stop_requested.is_set():
                    ending = "stopped"
        except serial.SerialException as exc:
            ending, error = "error", f"{self.port_name} 通信失败。确认串口已连接，并关闭占用该端口的串口助手。({exc})"
        except (OSError, RuntimeError, ValueError) as exc:
            ending, error = "error", str(exc)
        finally:
            with self.lock:
                self.state.update(phase=ending, running=False, error=error)


def handler_for(measurement, origin):
    class Handler(BaseHTTPRequestHandler):
        def response(self, data, mime, status=200):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def json_response(self, data, status=200):
            self.response(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

        def do_GET(self):
            static = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                      "/style.css": ("style.css", "text/css")}
            if self.path == "/api/state":
                self.json_response(measurement.snapshot())
            elif self.path == "/api/frame":
                self.json_response(measurement.latest_frame())
            elif self.path in static:
                name, mime = static[self.path]
                self.response((ROOT / "measurement" / name).read_bytes(), mime + "; charset=utf-8")
            else:
                self.send_error(404)

        def do_POST(self):
            if self.headers.get("Origin") not in (None, origin) or self.headers.get("Host") != origin.split("://")[1]:
                self.send_error(403)
            elif self.path in ("/api/measure", "/api/continuous"):
                if measurement.start(self.path == "/api/continuous"):
                    self.json_response(measurement.snapshot(), 202)
                else:
                    self.json_response({"error": "已有测量正在进行"}, 409)
            elif self.path == "/api/stop":
                measurement.stop()
                self.json_response({"ok": True})
            else:
                self.send_error(404)

        def log_message(self, fmt, *args):
            if os.environ.get("RADAR_HTTP_LOG"):
                super().log_message(fmt, *args)

    return Handler


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--serial", default="COM16")
    cli.add_argument("--port", type=int, default=8770)
    args = cli.parse_args()
    origin = f"http://127.0.0.1:{args.port}"
    measurement = Measurement(args.serial)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(measurement, origin)) as server:
        print(f"Measurement panel: {origin} ({args.serial})", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            measurement.stop()


if __name__ == "__main__":
    main()
