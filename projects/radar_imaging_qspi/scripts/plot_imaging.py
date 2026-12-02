"""Plot captured range-Doppler maps and optional calibrated XY detections."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("power", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--detections", type=Path, help="Matching capture JSON")
    cli.add_argument("--xy", type=Path, help="Point CSV with a calibrated range scale")
    cli.add_argument("--reference-frame", type=int, help="Index in reference hex")
    args = cli.parse_args()
    title = "Range-Doppler power"
    if args.reference_frame is None:
        power = np.fromfile(args.power, dtype="<u4")
    else:
        offset = args.reference_frame*16384
        lines = args.power.read_text().splitlines()
        power = np.array([int(line, 16) for line in lines[offset:offset+16384]])
        title += " (offline replay)"
    view = np.fft.fftshift(power.reshape(32, 512), axes=0)
    fig, axes = plt.subplots(1, 2 if args.xy else 1, figsize=(11 if args.xy else 8, 4.6),
                             squeeze=False, constrained_layout=True)
    ax = axes[0,0]
    image = ax.imshow(10*np.log10(np.maximum(view,1)), origin="lower", aspect="auto",
                      extent=(-0.5,511.5,-16.5,15.5), cmap="magma")
    ax.set(title=title, xlabel="Range bin", ylabel="Doppler bin")
    fig.colorbar(image, ax=ax, label="Power (dB re 1 code squared)")
    if args.detections:
        points = json.loads(args.detections.read_text(encoding="utf-8"))["points"]
        ax.scatter([p["range_bin"] for p in points], [p["doppler_bin"] for p in points],
                   facecolors="none", edgecolors="cyan", s=25)
    if args.xy:
        with args.xy.open(newline="", encoding="utf-8") as stream:
            rows = [row for row in csv.DictReader(stream) if row["x_m"] and row["y_m"]]
        if not rows:
            raise ValueError("XY plot requires a calibrated range step and detections")
        xy = axes[0,1]
        xy.scatter([float(p["x_m"]) for p in rows], [float(p["y_m"]) for p in rows],
                   c=[10*np.log10(max(1,int(p["power"]))) for p in rows],s=14)
        xy.set(title="Planar detections by beam bearing", xlabel="X (m)", ylabel="Y (m)",aspect="equal")
        xy.grid(alpha=.25)
    fig.savefig(args.output, dpi=150)


if __name__ == "__main__":
    main()
