"""Plot measured and modeled light over the fixed-camera Cajas replay."""

import argparse
import csv
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    combined = args.root / "hourly.csv"
    source = combined if combined.is_file() else args.root / "hourly-glsl.csv"
    with source.open(newline="") as stream:
        records = list(csv.DictReader(stream))
    if len(records) != 24:
        raise ValueError(f"Expected 24 timed records, found {len(records)}")
    hours = np.arange(len(records))
    columns = {
        key: np.array([float(record[key]) for record in records])
        for key in records[0]
        if key not in ("utc", "local_time")
    }

    figure, axes = plt.subplots(
        3, 1, sharex=True, figsize=(8.6, 6.7), layout="constrained"
    )
    axes[0].set_title("Laguna Toreadora · 21 August 2023 · fixed exposure", loc="left")
    axes[0].plot(hours, columns["solar_elevation_deg"], label="Sun", color="#a95a11")
    axes[0].plot(hours, columns["lunar_elevation_deg"], label="Moon", color="#38538a")
    axes[0].axhline(0, color="#777777", lw=0.8)
    axes[0].set_ylabel("Elevation (°)")
    axes[0].legend(loc="upper right", ncol=2)
    axes[1].plot(
        hours, columns["upper_sky_mean"], color="#38538a", marker=".", label="Sky"
    )
    axes[1].set_yscale("symlog", linthresh=1e-9)
    axes[1].set_ylabel("Scene-linear sky mean (Y)")
    axes[2].set_ylabel("PNG median (Y′)")
    for backend, label, style in (("glsl", "GLSL", "-"), ("blender", "EEVEE", "--")):
        for key, region, color in (
            ("upper_median", "Upper patch", "#38538a"),
            ("lake_median", "Lake", "#478479"),
            ("ground_median", "Foreground", "#a95a11"),
        ):
            if f"{backend}_{key}" in columns:
                axes[2].plot(
                    hours,
                    columns[f"{backend}_{key}"],
                    label=f"{label} {region}",
                    color=color,
                    linestyle=style,
                    marker=".",
                    markersize=3,
                )
    axes[2].legend(loc="upper right", fontsize="small", ncol=2)
    axes[2].set_xlabel("Local hour (UTC−05:00)")
    axes[2].set_xticks(range(0, 24, 2))
    for axis in axes:
        axis.set_xlim(0, 23)
        axis.grid(alpha=0.18)
    figure.savefig(args.root / "hourly-luminance.png", dpi=160)


if __name__ == "__main__":
    main()
