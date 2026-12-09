"""Plot a saved turntable scan as range bin versus reported mechanical angle."""

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def plot_scan(source, output, doppler_bin=None):
    manifest = json.loads((source / "scan.json").read_text(encoding="utf-8"))
    poses = sorted(manifest["poses"], key=lambda pose: pose["angle_deg"])
    if not poses:
        raise ValueError("The scan contains no saved poses")

    rows, hits, angles, beams = [], [], [], []
    for pose in poses:
        frame = json.loads((source / f"pose_{pose['pose']:05d}.json").read_text(encoding="utf-8"))
        if (frame["turntable_angle_deg"], frame["frame_seq"], frame["beam_id"]) != (
            pose["angle_deg"], pose["frame_seq"], pose["beam"],
        ):
            raise ValueError(f"Scan metadata differs for pose {pose['pose']}")
        power_path = source / f"pose_{pose['pose']:05d}_power.u32le"
        power = np.fromfile(power_path, dtype="<u4").reshape(32, 512)
        rows.append(power.max(axis=0) if doppler_bin is None else power[doppler_bin % 32])
        angles.append(frame["turntable_angle_deg"])
        beams.append(frame["nominal_beam_deg"])
        hits.extend(
            (p["range_bin"], frame["turntable_angle_deg"]) for p in frame["points"]
            if doppler_bin is None or p["doppler_bin"] == doppler_bin
        )

    if len(angles) == 1:
        edges = [angles[0] - 0.5, angles[0] + 0.5]
    else:
        angles = np.asarray(angles)
        gaps = np.diff(angles)
        if np.any(gaps <= 0):
            raise ValueError("Scan angles must be distinct")
        edges = np.r_[angles[0] - gaps[0] / 2, angles[:-1] + gaps / 2, angles[-1] + gaps[-1] / 2]

    fig, ax = plt.subplots(figsize=(9, 5.4), layout="constrained")
    heatmap = ax.pcolormesh(np.arange(513) - 0.5, edges,
                            10 * np.log10(np.maximum(rows, 1)), cmap="magma")
    fig.colorbar(heatmap, ax=ax, label="Power (dB re 1 code squared)")
    if hits:
        range_bins, angles_hit = zip(*hits)
        ax.scatter(range_bins, angles_hit, facecolors="none", edgecolors="cyan",
                   linewidths=0.6, s=14, label="CFAR")
        ax.legend(loc="upper right")
    mode = "Doppler peak" if doppler_bin is None else f"Doppler bin {doppler_bin}"
    beam = f"beam {beams[0]:+d}°" if len(set(beams)) == 1 else "beam varies by pose"
    ax.set(title=f"Turntable scan · {mode} · {beam}", xlabel="Range bin",
           ylabel="Reported mechanical angle (deg)")
    if len(angles) == 1:
        ax.set_yticks(angles)
    fig.savefig(output, dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scan", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--doppler-bin", type=int, choices=range(-16, 16))
    args = parser.parse_args()
    plot_scan(args.scan, args.output, args.doppler_bin)


if __name__ == "__main__":
    main()
