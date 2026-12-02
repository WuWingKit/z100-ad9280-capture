"""Cross-check captured board power maps and detections from raw serial exports."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent/'radar_spi_header_only_20261119/report_20261119/_deps'))
import numpy as np


def reverse_order(n):
    bits = n.bit_length()-1
    return [int(f'{i:0{bits}b}'[::-1], 2) for i in range(n)]


def fixed_fft(real, imag):
    length = real.shape[1]
    for stage in range(length.bit_length()-1):
        h = 1 << stage
        a = (np.arange(0, length, 2*h)[:, None] + np.arange(h)).ravel()
        b = a+h
        w = np.tile(np.exp(-2j*np.pi*np.arange(h)/(2*h)), length//(2*h))
        wr = np.rint(w.real*32767).astype(np.int64)
        wi = np.rint(w.imag*32767).astype(np.int64)
        ar, ai = real[:, a].copy(), imag[:, a].copy()
        tr = (real[:, b]*wr - imag[:, b]*wi) >> 15
        ti = (real[:, b]*wi + imag[:, b]*wr) >> 15
        real[:, a] = np.clip((ar+tr)>>1, -32768, 32767)
        real[:, b] = np.clip((ar-tr)>>1, -32768, 32767)
        imag[:, a] = np.clip((ai+ti)>>1, -32768, 32767)
        imag[:, b] = np.clip((ai-ti)>>1, -32768, 32767)


def reference_power(raw):
    iq = np.frombuffer(raw[32:], dtype='<i2').astype(np.int64).reshape(23, 512, 2)
    fast = np.rint(32767*np.hanning(512)).astype(np.int64)
    slow = np.rint(32767*np.hanning(23)).astype(np.int64)
    window = (slow[:, None]*fast) >> 15
    padded = np.zeros((32, 512, 2), dtype=np.int64)
    padded[:23] = (iq*window[:, :, None]) >> 15
    data = padded[np.ix_(reverse_order(32), reverse_order(512))]
    real, imag = data[:, :, 0].copy(), data[:, :, 1].copy()
    fixed_fft(real, imag)
    fixed_fft(real.T, imag.T)
    return real*real + imag*imag


def reference_points(power):
    points = []
    for d in range(32):
        for r in range(5, 507):
            cell = int(power[d,r])
            if not cell:
                continue
            neighbors = [((d+y)%32,r+x) for y in range(-1,2) for x in range(-1,2)
                         if x or y]
            if any((int(power[row,col]), -row*512-col) > (cell,-d*512-r)
                   for row,col in neighbors):
                continue
            window = power[np.ix_([(d+y)%32 for y in range(-4,5)], range(r-5,r+6))]
            training = int(window.sum()-window[3:6,4:7].sum())
            if cell*90 > training*10:
                points.append(dict(range_bin=r,doppler_bin=d if d<16 else d-32,
                                   power=cell,noise=training//90))
    return points


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    args=parser.parse_args()
    report=[]
    for path in sorted(args.directory.glob('pose_*.json')):
        frame=json.loads(path.read_text(encoding='utf-8'))
        raw=(args.directory/frame['raw_file']).read_bytes()
        actual=np.fromfile(args.directory/frame['power_file'],dtype='<u4').reshape(32,512)
        expected=reference_power(raw)
        points=reference_points(actual)
        item=dict(frame_seq=frame['frame_seq'],beam=frame['beam_id'],
                  fft_cells=int(actual.size),fft_differences=int(np.count_nonzero(actual!=expected)),
                  cfar_match=points[:256]==frame['points'] and len(points)==frame['hits'])
        report.append(item)
    (args.directory/'offline_crosscheck.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
    if not report or any(item['fft_differences'] or not item['cfar_match'] for item in report):
        raise SystemExit('Board results differ from reference or no captured frames are present')


if __name__=='__main__':
    main()
