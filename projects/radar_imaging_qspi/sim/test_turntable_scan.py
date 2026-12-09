"""Protocol regressions using in-memory serial endpoints. No hardware I/O."""

from collections import deque
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from turntable_scan import Radar, Turntable, plan_angles, run_scan, tenths


class SerialModel:
    def __init__(self):
        self.lines = deque()

    def reply(self, *lines):
        self.lines.extend(line.encode("ascii") + b"\r\n" for line in lines)

    def readline(self):
        return self.lines.popleft() if self.lines else b""

    def flush(self):
        pass


class TableModel(SerialModel):
    def __init__(self, fault_at=None):
        super().__init__()
        self.angle = 0
        self.target = 0
        self.rpm = 6
        self.moving = False
        self.fault_at = fault_at
        self.stopped = False
        self.moves = []

    def write(self, packet):
        command = packet.decode("ascii")
        if command == "?":
            state = "MOVE" if self.moving else "READY"
            self.reply(f"ST={state} POS={self.angle:+06.1f} TGT={self.target:+06.1f} "
                       f"V={self.rpm:.1f} SPR=3200 LIM=0/0 RX=100")
        elif command.startswith("V"):
            self.rpm = float(command[1:])
            self.reply(f"OK V={self.rpm:+06.1f}rpm")
        elif command.startswith("A"):
            self.target = float(command[1:])
            self.moves.append(self.target)
            self.moving = True
            self.reply(f"OK A{self.target:+06.1f}")
            self.reply("!LIMIT FAR (PB1)" if self.target == self.fault_at
                       else f"DONE POS {self.target:+06.1f}")
        elif command == "S":
            self.stopped = True
            self.moving = False
            self.reply("OK STOP")
        else:
            raise AssertionError(command)
        return len(packet)

    def readline(self):
        line = super().readline()
        if line.startswith(b"DONE POS"):
            self.angle = self.target
            self.moving = False
        return line


class RadarModel(SerialModel):
    def __init__(self, table, initial="clean", bad_power=False):
        super().__init__()
        self.table = table
        self.commands = []
        self.primed = initial in {"primed", "leased"}
        self.pending = None if initial == "clean" else (65535, -9)
        self.lease = (65534, -8) if initial == "leased" else None
        self.next_seq = 0
        self.last = None
        self.bad_power = bad_power

    def sample(self):
        assert not self.table.moving
        self.lease = self.pending
        self.pending = (self.next_seq, self.table.angle)
        self.next_seq = (self.next_seq + 1) % 65536

    def write(self, packet):
        command = packet.decode("ascii").strip()
        self.commands.append(command)
        if command == "s":
            self.reply(f"SPI STATUS flags={2 if self.lease else 0:04x}")
        elif command == "p":
            if self.primed or self.lease:
                self.reply("ERROR use c to retrieve the next frame")
            else:
                self.sample()
                self.primed = True
                self.reply(f"PRIME COMPLETE flags={2 if self.lease else 0:04x}")
        elif command == "c":
            if not self.lease:
                assert self.primed
                self.sample()
            seq, angle = self.lease
            self.lease = None
            self.last = seq, 100 + int(angle * 10)
            self.reply(f"FFT COMPLETE seq={seq} range_bins=512 doppler_bins=32 CRC16_PER_CHUNK=PASS",
                       f"BEGIN DET pose=44 seq={seq} beam=9 hits=1 exported=1",
                       f"DET {self.last[1]} 0 123 5", "END DET")
        elif command == "h":
            seq, cell = self.last
            words = ["0"] * 16384
            words[cell] = "7C" if self.bad_power else "7B"
            self.reply(f"BEGIN POWER seq={seq} count=16384")
            self.reply(*(" ".join(words[i:i+16]) for i in range(0, len(words), 16)))
            self.reply("END POWER")
        else:
            raise AssertionError(command)
        return len(packet)


class TurntableScanTests(unittest.TestCase):
    def test_exact_angle_schedule(self):
        self.assertEqual(plan_angles(10, -10, 10, -15, 15), [10, 0, -10])
        self.assertEqual(tenths("0.1"), 1)
        with self.assertRaises(ValueError):
            plan_angles(0, 11, 10, 0, 20)
        with self.assertRaises(ValueError):
            plan_angles(0, 20, 10, 0, 10)

    def execute_model(self, out, motion, acquisition, angles):
        with contextlib.redirect_stdout(io.StringIO()):
            run_scan(Turntable(motion, 1), Radar(acquisition, 1), angles, (-20, 30), 5, 0, out)

    def test_keeps_only_frames_captured_at_each_settled_angle(self):
        for initial in ("clean", "primed", "leased", "ps_restart"):
            with self.subTest(initial=initial), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / "capture"
                table = TableModel()
                radar = RadarModel(table, initial)
                self.execute_model(out, table, radar, [10, 20, 30])
                self.assertEqual(table.moves, [1, 2, 3])
                summary = json.loads((out / "scan.json").read_text(encoding="utf-8"))
                self.assertEqual(summary["result"], "complete")
                for i in range(3):
                    frame = json.loads((out / f"pose_{i:05d}.json").read_text(encoding="utf-8"))
                    self.assertEqual(frame["turntable_angle_deg"], i + 1)
                    self.assertEqual(frame["points"][0]["range_bin"], 100 + (i + 1) * 10)
                    self.assertEqual(len((out / frame["power_file"]).read_bytes()), 65536)
                    if i:
                        self.assertEqual(len(frame["discarded_frame_seqs"]), 1)
                if initial == "leased":
                    self.assertEqual(json.loads((out / "pose_00000.json").read_text())["discarded_frame_seqs"],
                                     [65534, 65535])

    def test_limit_aborts_motion_without_acquiring_the_failed_pose(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "capture"
            table = TableModel(fault_at=2)
            radar = RadarModel(table)
            with self.assertRaisesRegex(RuntimeError, "LIMIT FAR"):
                self.execute_model(out, table, radar, [10, 20, 30])
            self.assertTrue(table.stopped)
            self.assertEqual(table.moves, [1, 2])
            self.assertEqual(len(list(out.glob("pose_*.json"))), 1)

    def test_corrupt_power_aborts_before_moving_again(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "capture"
            table = TableModel()
            radar = RadarModel(table, bad_power=True)
            with self.assertRaisesRegex(ValueError, "power map differ"):
                self.execute_model(out, table, radar, [10, 20, 30])
            self.assertEqual(table.moves, [1])
            self.assertEqual(list(out.glob("pose_*.json")), [])


if __name__ == "__main__":
    unittest.main()
