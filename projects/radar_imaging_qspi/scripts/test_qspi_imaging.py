"""Verify live SPI, FPGA FFT and PS CFAR after autonomous QSPI boot."""
from pathlib import Path
import datetime
import json
import struct
import sys
import time

from radar_capture import read_capture, read_power, save_capture, save_power

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent/'radar_spi_debug_20261112/.tool_deps'))
import serial

out = ROOT/'evidence'/datetime.datetime.now().strftime('qspi_board_%Y%m%d_%H%M%S')
out.mkdir()
port_name = sys.argv[1] if len(sys.argv) > 1 else 'COM16'
wait_for_boot = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
result = {'port': port_name, 'frames': [], 'passed': False}

class LoggedPort:
    def __init__(self, device, log):
        self.device = device
        self.log = log

    def write(self, data):
        self.log.write(b'>>> ' + data + b'\n')
        self.log.flush()
        return self.device.write(data)

    def flush(self):
        self.device.flush()

    def readline(self):
        data = self.device.readline()
        self.log.write(data)
        self.log.flush()
        return data


def expect(port, expected, timeout=5):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        line = port.readline().strip()
        if line.startswith(b'ERROR'):
            raise RuntimeError(line.decode())
        if expected in line:
            return line.decode()
    raise TimeoutError(f'Missing {expected!r}')


def raw_frame(dev, seq):
    dev.write(b'r\r')
    dev.flush()
    expect(dev, f'BEGIN RAW seq={seq} count=47136'.encode())
    deadline = time.monotonic()+60
    data = bytearray()
    while time.monotonic()<deadline:
        line = dev.readline().strip()
        if line==b'END RAW':
            if len(data)!=47136:
                raise ValueError(f'Short raw frame ({len(data)} bytes)')
            return bytes(data)
        if line:
            data.extend(bytes.fromhex(line.decode()))
            if len(data)>47136:
                raise ValueError('Oversized raw frame')
    raise TimeoutError('Raw export did not finish')


def run():
    with serial.Serial(port_name, 115200, timeout=.3) as port, (out/'uart.txt').open('wb') as log:
        dev = LoggedPort(port, log)
        deadline = time.monotonic() + wait_for_boot
        while time.monotonic() < deadline:
            try:
                result['banner'] = expect(dev, b'Z100 QSPI 2D FFT / PS CFAR / MCU v0.7.0', 1)
                break
            except TimeoutError:
                continue
        if wait_for_boot and 'banner' not in result:
            raise TimeoutError('No QSPI startup banner captured')
        for _ in range(3):
            dev.write(b's\r')
            expect(dev, b'SPI STATUS flags=0000')
        result['status_queries_ok'] = 3
        dev.write(b'p\r')
        result['prime'] = expect(dev, b'PRIME COMPLETE flags=', 12)
        print(result['prime'],flush=True)
        for pose in range(2):
            frame = read_capture(dev)
            seq = frame['frame_seq']
            beam = frame['beam_id']
            assert frame['pose_id'] == pose
            assert f'FFT COMPLETE seq={seq} range_bins=512 doppler_bins=32 CRC16_PER_CHUNK=PASS' in frame['transcript']
            if result['frames']:
                assert seq == (result['frames'][-1]['seq'] + 1) & 0xffff
            raw = raw_frame(dev,seq)
            power = read_power(dev,seq)
            values = struct.unpack('<16384I',power)
            words = struct.unpack_from('<16H',raw)
            xor = 0
            for word in words:
                xor ^= word
            assert not xor and words[0] == 0xa610 and words[3] == beam and words[14] == seq
            assert any(raw[32:]) and max(values)
            for point in frame['points']:
                assert point['power'] == values[(point['doppler_bin'] % 32) * 512 + point['range_bin']]
            frame['power_file'] = save_power(out,pose,power)
            frame['raw_file'] = f'pose_{pose:05d}_raw.bin'
            (out/frame['raw_file']).write_bytes(raw)
            save_capture(out,frame)
            item = dict(seq=seq,beam=beam,raw_bytes=len(raw),fft_cells=len(values),
                        power_max=max(values),hits=frame['hits'],exported=frame['exported'])
            result['frames'].append(item)
            print(json.dumps(item),flush=True)

try:
    run()
    result['passed'] = True
except (OSError, RuntimeError, ValueError, AssertionError) as error:
    result['error'] = str(error) or repr(error)
    print(result['error'],flush=True)
finally:
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(f'EVIDENCE {out}',flush=True)
sys.exit(0 if result['passed'] else 1)
