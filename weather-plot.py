"""Plot the sampled Cajas light and weather trajectories."""

import csv
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

root = Path(sys.argv[1])
with (root / "five-minute-controls.csv").open() as source:
    records = list(csv.DictReader(source))
hours = np.arange(len(records)) / 12
column = {
    key: np.array([float(record[key]) for record in records])
    for key in records[0]
    if key != "local_time"
}
figure, axes = plt.subplots(4, 1, sharex=True, figsize=(9, 8), layout="constrained")
axes[0].set_title("Laguna Toreadora · 21 August 2023 · ERA5 weather replay", loc="left")
axes[0].plot(hours, column["sun_deg"], label="Sun", color="#a95a11")
axes[0].plot(hours, column["moon_deg"], label="Moon", color="#38538a")
axes[0].axhline(0, color="#777777", lw=0.8)
axes[0].set_ylabel("Elevation (°)")
axes[0].legend(loc="upper left", ncol=2)
for name, color in (("low", "#254c6f"), ("mid", "#4a806c"), ("high", "#986f8a")):
    axes[1].plot(hours, column[f"cloud_{name}"] * 100, label=name.title(), color=color)
axes[1].set_ylabel("ERA5 cover (%)")
axes[1].legend(loc="lower left", ncol=3)
axes[2].fill_between(
    hours,
    column["modeled_base_km"],
    column["modeled_top_km"],
    color="#597793",
    alpha=0.32,
    label="Modeled deck",
)
axes[2].plot(hours, column["modeled_base_km"], color="#38538a", lw=1)
axes[2].set_ylabel("Altitude (km)")
axes[2].legend(loc="upper left")
axes[3].plot(hours, column["rain_mm_h"], color="#3b6952")
axes[3].set_ylabel("Rain (mm/h)")
axes[3].set_xlabel("Local time (UTC−05:00)")
axes[3].set_xticks(range(0, 25, 3))
for ax in axes:
    ax.set_xlim(0, 24)
    ax.grid(alpha=0.18)
figure.savefig(root / "five-minute-controls.png", dpi=140)
