"""Build the packaged bright-star subset of the HEASARC Hipparcos catalogue."""

import argparse
import csv
import gzip
import hashlib
import io
from pathlib import Path

SOURCE = "https://heasarc.gsfc.nasa.gov/FTP/heasarc/dbase/tdat_files/heasarc_hipparcos.tdat.gz"
SOURCE_SHA256 = "e0e1e94344ada0010a1843c03cd4fc0e5276d28c5e2770bd86b7361ecc0fe10d"
COLUMNS = (
    "hip_number",
    "ra_deg",
    "dec_deg",
    "pm_ra",
    "pm_dec",
    "parallax",
    "vmag",
    "bv_color",
)


def bright_entries(payload):
    if hashlib.sha256(payload).hexdigest() != SOURCE_SHA256:
        raise ValueError(f"unexpected HEASARC source digest for {SOURCE}")
    with (
        gzip.GzipFile(fileobj=io.BytesIO(payload)) as compressed,
        io.TextIOWrapper(compressed, encoding="ascii") as lines,
    ):
        for line in lines:
            if line.startswith("line[1] = "):
                columns = line.split(" = ", 1)[1].split()
            if line.rstrip() == "<DATA>":
                break
        indices = tuple(columns.index(key) for key in COLUMNS)
        rows = []
        for line in lines:
            if line.startswith("<"):
                break
            fields = line.rstrip().split("|")
            if len(fields) <= max(indices):
                continue
            hip, ra, dec, pmra, pmdec, parallax, vmag, bv = (
                fields[index].strip() for index in indices
            )
            if ra and dec and vmag and float(vmag) <= 7.5:
                rows.append(
                    (
                        hip,
                        ra,
                        dec,
                        pmra or "0",
                        pmdec or "0",
                        parallax or "0",
                        vmag,
                        bv or "0.65",
                    )
                )
    rows.sort(key=lambda row: int(row[0]))
    if len(rows) != len({row[0] for row in rows}):
        raise ValueError("duplicate Hipparcos identifier")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = bright_entries(args.source.read_bytes())
    with (
        args.output.open("wb") as destination,
        gzip.GzipFile(
            filename="", fileobj=destination, mode="wb", mtime=0
        ) as compressed,
        io.TextIOWrapper(compressed, encoding="ascii", newline="") as output,
    ):
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    print(f"{len(rows)} Hipparcos stars with valid astrometry and Johnson V ≤ 7.5")


if __name__ == "__main__":
    main()
