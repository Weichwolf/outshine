"""Plot the scene-linear sweep of clear and overcast illumination."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent


def samples(file, weather):
    records = json.loads((ROOT / file).read_text())
    return [
        (row["solar_elevation_deg"], row["upper_mean"])
        for row in records
        if row["weather"] == weather
        and row["eye_m"] == 5.338
        and -18 <= row["solar_elevation_deg"]
    ]


def main():
    fig, ax = plt.subplots(figsize=(7.2, 4.1), layout="constrained")
    for file, weather, label, color, style in (
        ("solar-before.json", "overcast", "Overcast, previous", "#a95018", "--"),
        ("solar-after.json", "overcast", "Overcast, corrected", "#245188", "-"),
        ("solar-after.json", "clear", "Clear", "#4d7957", ":"),
    ):
        x, y = zip(*samples(file, weather), strict=True)
        ax.semilogy(
            x, y, linestyle=style, marker="o", markersize=4, label=label, color=color
        )
    ax.axvline(0, color="#777777", alpha=0.55, linewidth=1)
    ax.set(
        ylabel="Mean upper-hemisphere scene-linear luma",
        xlabel="Solar elevation (degrees)",
        title="Reference cloud lighting at 5.338 m",
    )
    ax.grid(axis="y", alpha=0.2)
    ax.legend(loc="lower right")
    fig.savefig(ROOT / "cloud-solar-sweep.png", dpi=180)


if __name__ == "__main__":
    main()
