"""Read and save QSPI imaging results over the Z100 serial port."""
import csv
import json
import math
import re
import struct
import time
from pathlib import Path

HEADER = re.compile(r"BEGIN DET pose=(\d+) seq=(\d+) beam=(\d+) hits=(\d+) exported=(\d+)")


def read_capture(port, timeout: float = 90.0) -> dict:
    port.write(b"c\r")
    port.flush()
    deadline = time.monotonic() + timeout
    transcript = []
    points = []
    frame = None
    while time.monotonic() < deadline:
        raw = port.readline()
        if not raw:
            continue
        line = raw.decode("ascii", errors="replace").strip()
        if not line:
            continue
        transcript.append(line)
        if line.startswith(("ERROR", "PRIME COMPLETE")):
            raise RuntimeError(line)
        match = HEADER.fullmatch(line)
        if match:
            if frame is not None:
                raise ValueError("Multiple frame headers in one transaction")
            pose_rx, seq, beam_rx, hits, exported = map(int, match.groups())
            if not 0 <= beam_rx < 19 or exported != min(hits, 256):
                raise ValueError("Frame metadata mismatch")
            frame = dict(pose_id=pose_rx, frame_seq=seq, beam_id=beam_rx,
                         nominal_beam_deg=beam_rx*5-45, hits=hits, exported=exported)
        elif frame is not None and line.startswith("DET "):
            _, r, d, p, n = line.split()
            points.append(dict(range_bin=int(r), doppler_bin=int(d),
                               power=int(p), noise=int(n)))
        elif frame is not None and line == "END DET":
            if len(points) != frame["exported"]:
                raise ValueError("Truncated detection list")
            return dict(**frame, points=points, transcript=transcript)
    raise TimeoutError("Radar did not return a complete detection frame")


def read_power(port, frame_seq: int, timeout: float = 50.0) -> bytes:
    """Read the PS power map for the same frame, in natural Doppler row order."""
    port.write(b"h\r")
    port.flush()
    deadline = time.monotonic() + timeout
    values = []
    started = False
    while time.monotonic() < deadline:
        line = port.readline().decode("ascii", errors="replace").strip()
        if line.startswith("ERROR"):
            raise RuntimeError(line)
        if line == f"BEGIN POWER seq={frame_seq} count=16384":
            started = True
        elif line.startswith("BEGIN POWER"):
            raise ValueError("Power response has mismatched frame or dimensions")
        elif started and line == "END POWER":
            if len(values) != 16384:
                raise ValueError("Truncated power map")
            return struct.pack("<16384I", *values)
        elif started and line:
            values.extend(int(token, 16) for token in line.split())
            if len(values) > 16384:
                raise ValueError("Too many power cells")
    raise TimeoutError("Power response timed out")


def save_capture(output: Path, frame: dict) -> None:
    output.mkdir(parents=True, exist_ok=True)
    name = f'pose_{frame["pose_id"]:05d}'
    target = output / (name + ".json")
    if target.exists():
        raise FileExistsError(target)
    temporary = output / (name + ".json.tmp")
    temporary.write_text(json.dumps(frame, indent=2), encoding="utf-8")
    temporary.replace(target)


def save_power(output: Path, pose: int, power: bytes) -> str:
    output.mkdir(parents=True, exist_ok=True)
    filename = f"pose_{pose:05d}_power.u32le"
    with (output / filename).open("xb") as stream:
        stream.write(power)
    return filename


def export_points(source: Path, output: Path, range_step_m: float | None) -> None:
    """Named bins always remain available; XY is emitted only with a distance scale."""
    with output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["pose","seq","beam","angle_deg","range_bin","doppler_bin",
                         "power","noise","x_m","y_m"])
        for path in sorted(source.glob("pose_*.json")):
            frame = json.loads(path.read_text(encoding="utf-8"))
            angle = frame["nominal_beam_deg"] + (frame.get("actual_angle_deg") or 0)
            bearing = math.radians(angle)
            for point in frame["points"]:
                distance = None if range_step_m is None else point["range_bin"]*range_step_m
                x = "" if distance is None else distance*math.sin(bearing)
                y = "" if distance is None else distance*math.cos(bearing)
                writer.writerow([frame["pose_id"],frame["frame_seq"],frame["beam_id"],
                                 angle,point["range_bin"],point["doppler_bin"],
                                 point["power"],point["noise"],x,y])
