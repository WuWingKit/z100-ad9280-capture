"""Acquire one settled Z100 range-Doppler frame at each turntable angle."""

import argparse
import csv
import json
import math
import re
import struct
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from pathlib import Path

from radar_capture import read_capture, read_power, save_capture, save_power

TABLE_COMMIT = "9d17f658698accb2089f942dd5e7ff5c25890ae3"
ANGLE = r"[+-]?\d+\.\d"
TABLE_STATUS = re.compile(
    rf"ST=(READY|MOVE|HOME|FAULT) POS=({ANGLE}) TGT=({ANGLE}) V=({ANGLE}) "
    r"SPR=(\d+) LIM=([01])/([01]) RX=(\d+)(?: FLT=(\d+))?"
)
SPI_STATUS = re.compile(r"SPI STATUS flags=([0-9a-fA-F]{4})")
PRIME = re.compile(r"PRIME COMPLETE flags=([0-9a-fA-F]{4})")
SPI_BUSY, SPI_FRAME, SPI_FAULT = 1, 2, 4
MAX_ANGLE_TENTHS = 999999  # Largest decimal angle accepted by the table CLI.
MAX_MOTOR_STEPS = 100_000_000
GEAR_RATIO = 90


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def tenths(value):
    """Use the firmware's exact 0.1-unit command and status precision."""
    try:
        units = Decimal(value) * 10
        if units.is_finite() and units == units.to_integral_value():
            return int(units)
    except DecimalException:
        pass
    raise argparse.ArgumentTypeError("Use a finite number with at most one decimal place")


def format_tenths(units):
    return f"{'-' if units < 0 else ''}{abs(units) // 10}.{abs(units) % 10}"


def plan_angles(start, stop, step, minimum, maximum):
    if not -MAX_ANGLE_TENTHS <= minimum <= maximum <= MAX_ANGLE_TENTHS:
        raise ValueError("Travel bounds exceed the turntable protocol's angle range")
    if minimum > maximum or not all(minimum <= v <= maximum for v in (start, stop)):
        raise ValueError("Both scan endpoints must be within the configured travel bounds")
    if step <= 0:
        raise ValueError("Step must be positive, including for a descending scan")
    delta = stop - start
    if abs(delta) % step:
        raise ValueError("The angle interval must be divisible by the step")
    count = abs(delta) // step + 1
    if count > 3601:
        raise ValueError("A scan can contain at most 3601 positions")
    direction = 1 if delta >= 0 else -1
    return [start + i * step * direction for i in range(count)]


def send(port, command):
    raw = command.encode("ascii")
    if port.write(raw) != len(raw):
        raise OSError("Incomplete serial command")
    port.flush()


class Turntable:
    def __init__(self, port, deadline_seconds):
        self.port = port
        self.deadline_seconds = deadline_seconds

    def _await(self, pattern, deadline):
        while time.monotonic() < deadline:
            line = self.port.readline().decode("ascii", errors="replace").strip()
            if line.startswith(("!", "ERR")):
                raise RuntimeError(f"Turntable: {line}")
            match = pattern.fullmatch(line)
            if match:
                return match
        raise TimeoutError(f"Turntable timed out waiting for {pattern.pattern}")

    def status(self):
        send(self.port, "?")
        state, position, target, rpm, steps, near, far, rx, fault = self._await(
            TABLE_STATUS, time.monotonic() + 3
        ).groups()
        if state != "READY" or near != "0" or far != "0" or int(fault or 0):
            raise RuntimeError(f"Turntable is not ready (ST={state} LIM={near}/{far} FLT={fault or 0})")
        return {
            "position": tenths(position), "target": tenths(target),
            "rpm": tenths(rpm), "steps_per_motor_rev": int(steps), "rx": int(rx),
        }

    def set_speed(self, rpm):
        send(self.port, f"V{format_tenths(rpm)}\r")
        reply = self._await(re.compile(rf"OK V=({ANGLE})rpm"), time.monotonic() + 3)
        if tenths(reply[1]) != rpm:
            raise RuntimeError("Turntable acknowledged a different speed")

    def move_to(self, angle, current):
        if current == angle:
            return
        send(self.port, f"A{format_tenths(angle)}\r")
        deadline = time.monotonic() + self.deadline_seconds
        ack = self._await(re.compile(rf"OK A({ANGLE})"), deadline)
        if tenths(ack[1]) != angle:
            raise RuntimeError("Turntable acknowledged a different angle")
        done = self._await(re.compile(rf"DONE POS ({ANGLE})"), deadline)
        if tenths(done[1]) != angle:
            raise RuntimeError("Turntable finished at a different angle")

    def at_angle(self, target):
        state = self.status()
        if state["position"] != target or state["target"] != target:
            raise RuntimeError("Turntable POS/TGT do not match the scan angle")
        return state

    def stop(self):
        send(self.port, "S")
        self._await(re.compile("OK STOP"), time.monotonic() + 2)


class Radar:
    def __init__(self, port, timeout):
        self.port = port
        self.timeout = timeout
        self.last_seq = None

    def _request(self, command, pattern, timeout, recognized_error=None):
        send(self.port, command + "\r")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.port.readline().decode("ascii", errors="replace").strip()
            if line == recognized_error:
                return None
            if line.startswith("ERROR"):
                raise RuntimeError(f"Z100: {line}")
            match = pattern.fullmatch(line)
            if match:
                return int(match[1], 16)
        raise TimeoutError(f"Z100 did not answer {command}")

    def status(self):
        flags = self._request("s", SPI_STATUS, min(5.0, self.timeout))
        if flags & (SPI_BUSY | SPI_FAULT) or flags & ~7:
            raise RuntimeError(f"Z100 SPI is not idle (flags={flags:04x})")
        return flags

    def capture(self):
        frame = read_capture(self.port, self.timeout)
        seq = frame["frame_seq"]
        expected = f"FFT COMPLETE seq={seq} range_bins=512 doppler_bins=32 CRC16_PER_CHUNK=PASS"
        if not 0 <= seq <= 65535 or frame["transcript"].count(expected) != 1:
            raise ValueError("Missing FFT completion and chunk CRC confirmation")
        if self.last_seq is not None and seq != (self.last_seq + 1) % 65536:
            raise ValueError(f"Nonconsecutive radar sequence {self.last_seq} -> {seq}")
        if any(not 0 <= p["range_bin"] < 512 or not -16 <= p["doppler_bin"] < 16
               or not 0 <= p["power"] <= 0xffffffff or not 0 <= p["noise"] <= 0xffffffff
               for p in frame["points"]):
            raise ValueError("CFAR detection outside the power-map bounds")
        self.last_seq = seq
        return frame

    def seed_pose(self, first):
        """Leave exactly one unpublished capture from the current angle."""
        discarded = []
        flags = self.status()
        if first:
            if flags & SPI_FRAME:
                # A leased frame on entry belongs to an unknown angle.
                discarded.append(self.capture()["frame_seq"])
                if self.status() != 0:
                    raise RuntimeError("Unexpected frame still leased after initial drain")
            primed = self._request(
                "p", PRIME, self.timeout,
                recognized_error="ERROR use c to retrieve the next frame",
            )
            if primed is None:
                # PS was already primed. c both discards the pending capture
                # and seeds a fresh capture now that the table has settled.
                if self.status() != 0:
                    raise RuntimeError("Unexpected lease while re-seeding the radar")
                discarded.append(self.capture()["frame_seq"])
            elif primed == SPI_FRAME:
                # PS restarted while the MCU still held an unpublished
                # capture. p moved it into the lease and seeded this angle.
                discarded.append(self.capture()["frame_seq"])
            elif primed != 0:
                raise RuntimeError(f"Unexpected prime flags {primed:04x}")
        else:
            if flags != 0:
                raise RuntimeError("Unexpected pending lease after a completed pose")
            # c currently returns the old angle while sampling the new one.
            discarded.append(self.capture()["frame_seq"])
        if self.status() != 0:
            raise RuntimeError("Pose is seeded only when no previous frame is leased")
        return discarded

    def power(self, frame):
        power = read_power(self.port, frame["frame_seq"], self.timeout)
        for point in frame["points"]:
            cell = (point["doppler_bin"] % 32) * 512 + point["range_bin"]
            value, = struct.unpack_from("<I", power, 4 * cell)
            if value != point["power"]:
                raise ValueError("CFAR point and power map differ")
        return power


def atomic_json(path, obj):
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def run_scan(table, radar, angles, bounds, rpm, settle, output):
    """Advance the table only after position, frame and power have been persisted."""
    minimum, maximum = bounds
    manifest = {
        "turntable_firmware_commit": TABLE_COMMIT,
        "started_at_utc": utc_now(), "result": "in_progress", "poses": [],
        "requested_angles_deg": [angle / 10 for angle in angles],
        "travel_bounds_deg": [minimum / 10, maximum / 10], "rpm": rpm / 10,
        "settle_s": settle,
    }
    output.mkdir(parents=True, exist_ok=False)
    manifest_path = output / "scan.json"
    atomic_json(manifest_path, manifest)
    try:
        current = table.status()
        radar.status()
        if not minimum <= current["position"] <= maximum:
            raise ValueError("Starting turntable position is outside the configured travel bounds")
        steps = current["steps_per_motor_rev"]
        if not 200 <= steps <= 12800:
            raise ValueError("Turntable reported an invalid SPR")
        furthest_step = (max(abs(a) for a in angles) * GEAR_RATIO * steps + 1800) // 3600
        if furthest_step > MAX_MOTOR_STEPS:
            raise ValueError("Scan exceeds the turntable firmware's motor-step limit")
        table.set_speed(rpm)

        with (output / "detections.csv").open("x", newline="", encoding="utf-8") as stream:
            points_csv = csv.writer(stream)
            points_csv.writerow([
                "pose", "frame_seq", "turntable_angle_deg", "beam",
                "nominal_beam_deg", "range_bin", "doppler_bin", "power", "noise",
            ])
            for index, angle in enumerate(angles):
                try:
                    table.move_to(angle, current["position"])
                except (RuntimeError, ValueError, OSError, KeyboardInterrupt):
                    try:
                        table.stop()
                    except (RuntimeError, OSError) as stop_error:
                        message = f"Turntable STOP was not confirmed: {stop_error}"
                        manifest["stop_error"] = message
                        print(message, file=sys.stderr)
                    raise
                time.sleep(settle)
                before = table.at_angle(angle)
                discarded = radar.seed_pose(index == 0)
                frame = radar.capture()
                power = radar.power(frame)
                current = table.at_angle(angle)
                frame["radar_pose_id"] = frame["pose_id"]
                frame["pose_id"] = index
                frame["target_angle_deg"] = angle / 10
                frame["turntable_angle_deg"] = current["position"] / 10
                frame["turntable_status_before"] = before
                frame["turntable_status_after"] = current
                frame["discarded_frame_seqs"] = discarded
                frame["recorded_at_utc"] = utc_now()
                frame["power_file"] = save_power(output, index, power)
                save_capture(output, frame)
                for point in frame["points"]:
                    points_csv.writerow([
                        index, frame["frame_seq"], frame["turntable_angle_deg"], frame["beam_id"],
                        frame["nominal_beam_deg"], point["range_bin"], point["doppler_bin"],
                        point["power"], point["noise"],
                    ])
                stream.flush()
                manifest["poses"].append({
                    "pose": index, "angle_deg": frame["turntable_angle_deg"],
                    "frame_seq": frame["frame_seq"], "beam": frame["beam_id"], "hits": frame["hits"],
                })
                atomic_json(manifest_path, manifest)
                print(f"Pose {index + 1}/{len(angles)}: {angle / 10:.1f} deg, "
                      f"seq={frame['frame_seq']}, beam={frame['beam_id']}, detections={frame['hits']}",
                      flush=True)
        manifest["result"] = "complete"
    except (KeyboardInterrupt, Exception) as error:
        manifest["result"] = "aborted"
        manifest["error"] = str(error) or type(error).__name__
        raise
    finally:
        manifest["finished_at_utc"] = utc_now()
        atomic_json(manifest_path, manifest)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--start", required=True, type=tenths)
    cli.add_argument("--stop", required=True, type=tenths)
    cli.add_argument("--step", default=10, type=tenths, help="degrees, default 1.0")
    cli.add_argument("--min-angle", required=True, type=tenths)
    cli.add_argument("--max-angle", required=True, type=tenths)
    cli.add_argument("--rpm", default=5, type=tenths, help="table rpm, default 0.5")
    cli.add_argument("--settle", default=0.5, type=float, help="seconds after move")
    cli.add_argument("--move-timeout", default=90.0, type=float)
    cli.add_argument("--radar-timeout", default=90.0, type=float)
    cli.add_argument("--table-port", help="STM32 USART3 USB-TTL port")
    cli.add_argument("--radar-port", help="Z100 PS_UART port")
    cli.add_argument("--output", type=Path, help="new directory for the scan")
    cli.add_argument("--execute", action="store_true", help="open both serial ports and move the table")
    args = cli.parse_args()

    try:
        angles = plan_angles(args.start, args.stop, args.step, args.min_angle, args.max_angle)
        if not all(math.isfinite(x) for x in (args.settle, args.move_timeout, args.radar_timeout)):
            raise ValueError("Settle time and timeouts must be finite")
        if not 1 <= args.rpm <= 80 or args.settle < 0 or min(args.move_timeout, args.radar_timeout) <= 0:
            raise ValueError("Speed must be 0.1–8.0 rpm and timeouts must be positive")
        if not args.execute:
            print("Plan only: " + ", ".join(format_tenths(angle) for angle in angles) + " deg")
            return 0
        if not all((args.table_port, args.radar_port, args.output)):
            raise ValueError("Live scans require --table-port, --radar-port and --output")
        if args.table_port.casefold() == args.radar_port.casefold():
            raise ValueError("The turntable and Z100 require different serial ports")
        if args.output.exists():
            raise FileExistsError(args.output)

        import serial
        with serial.Serial(args.table_port, 115200, timeout=0.3, write_timeout=1) as motion, \
             serial.Serial(args.radar_port, 115200, timeout=0.3, write_timeout=1) as acquisition:
            motion.reset_input_buffer()
            acquisition.reset_input_buffer()
            run_scan(Turntable(motion, args.move_timeout), Radar(acquisition, args.radar_timeout),
                     angles, (args.min_angle, args.max_angle), args.rpm, args.settle, args.output)
        return 0
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        print(f"Scan failed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Scan interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
