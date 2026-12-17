"""Retain geographic render parameters without re-encoding PNG image data."""

import json
import os
import struct
import zlib
from collections.abc import Mapping
from dataclasses import asdict
from hashlib import file_digest
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile

import numpy as np

PNG_KEYWORD = "Outshine.Render"
SCHEMA = "outshine.render.v1"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_TEXT_PREFIX = PNG_KEYWORD.encode("ascii") + b"\0"


def file_receipt(path):
    path = Path(path)
    with path.open("rb") as source:
        return {"name": path.name, "sha256": file_digest(source, "sha256").hexdigest()}


def render_parameters(world, place, config, *, renderer, sky_path):
    coverage = world.source_coverage
    eye_x, eye_y, eye_z = map(float, world.eye)
    latitude = world.source.lat + eye_y / world.source.metres[1]
    longitude = (world.source.lon + eye_x / world.source.metres[0] + 180) % 360 - 180
    parameters = {
        "schema": SCHEMA,
        "place": dict(place),
        "config": {
            key: value
            for key, value in config.items()
            if key not in ("source_cache", "vegetation_atlas")
        },
        "renderer": renderer,
        "resolved": {
            "utc": world.utc.isoformat(),
            "seed": world.canopy_seed,
            "natural_terrain_relief": config.get("natural_terrain_relief", True),
            "regional_ground_transitions": config.get(
                "regional_ground_transitions", True
            ),
            "camera": {
                "latitude": latitude,
                "longitude": longitude,
                "absolute_eye_m": eye_z + world.frame.datum,
                "support": world.support,
                "heading_deg": place["heading_deg"],
                "pitch_deg": place["pitch_deg"],
                "vertical_fov_deg": world.fov,
                "clip_near_m": world.clip_near_m,
                "exposure_ev": world.exposure_ev,
            },
            "weather": world.weather,
            "observed_weather": asdict(world.weather_state)
            if world.weather_state is not None
            else None,
        },
        "sources": {
            "snapshot": coverage.snapshot,
            "receipts": coverage.receipts,
        },
    }
    if hasattr(world, "sun"):
        parameters["resolved"]["camera"]["sun_up"] = float(world.sun[2])
    for layer in ("local", "regional"):
        if (terrain := getattr(world, f"{layer}_terrain_projection", None)) is not None:
            parameters["resolved"][f"{layer}_terrain_camera"] = {
                "eye_m": terrain.eye.tolist(),
                "look_enu": terrain.basis[2].tolist(),
                "focal_pixels": terrain.focal,
            }
    if (fetch := getattr(world, "water_wave_fetch", None)) is not None:
        parameters["resolved"]["water_wave_fetch"] = asdict(fetch) | {
            "mean_whitecap_coverage": world.water_whitecaps[0],
        }
    if hasattr(world, "deciduous_leaf_area"):
        parameters["resolved"]["deciduous_leaf_area"] = world.deciduous_leaf_area
    if overlaps := getattr(world.source, "source_level_overlaps", ()):
        parameters["sources"]["source_level_overlaps"] = overlaps
    if (atlas := config.get("vegetation_atlas")) is not None:
        parameters["sources"]["vegetation_atlas"] = file_receipt(
            Path(atlas) / "atlas.json"
        )
    if sky_path is not None:
        parameters["sources"]["sky_archive"] = file_receipt(sky_path)
    return parameters


def json_default(value):
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"Not a render parameter: {type(value).__name__}")


def encode(parameters):
    return json.dumps(
        parameters,
        default=json_default,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


def atomic_write(path, parts):
    mode = S_IMODE(path.stat().st_mode) if path.exists() else None
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.writelines(parts)
            stream.close()
            if mode is not None:
                temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def png_chunks_with_parameters(original, parameters):
    if not original.startswith(_PNG_SIGNATURE):
        raise ValueError("PNG signature required")
    yield _PNG_SIGNATURE
    position = len(_PNG_SIGNATURE)
    first = True
    while position + 12 <= len(original):
        length, kind = struct.unpack_from(">I4s", original, position)
        end = position + 12 + length
        if end > len(original):
            break
        data = memoryview(original)[position + 8 : end - 4]
        if first and (kind != b"IHDR" or length != 13):
            raise ValueError("PNG header required")
        if not (kind == b"iTXt" and data[: len(_TEXT_PREFIX)] == _TEXT_PREFIX):
            yield memoryview(original)[position:end]
        if first:
            width, height, bit_depth = struct.unpack_from(">IIB", data)
            document = parameters | {
                "image": {"width": width, "height": height, "bit_depth": bit_depth}
            }
            # iTXt fields are keyword, compression flag and method, language,
            # translated keyword, and UTF-8 text. Preserve every other chunk.
            payload = (
                _TEXT_PREFIX + b"\x01\x00\x00\x00" + zlib.compress(encode(document))
            )
            chunk = b"iTXt" + payload
            yield (
                struct.pack(">I", len(payload))
                + chunk
                + struct.pack(">I", zlib.crc32(chunk))
            )
            first = False
        if kind == b"IEND":
            yield memoryview(original)[end:]
            return
        position = end
    raise ValueError("PNG end chunk required")


def write_png_parameters(path, parameters):
    path = Path(path)
    atomic_write(path, png_chunks_with_parameters(path.read_bytes(), parameters))


def record_render(path, parameters, *, linear):
    path = Path(path)
    if not linear:
        write_png_parameters(path, parameters)
        return
    document = {"render": parameters, "linear_source": file_receipt(path)}
    atomic_write(path.with_suffix(".npy.json"), (encode(document) + b"\n",))


def read_linear_parameters(path, source):
    receipt = path.with_suffix(".npy.json")
    if not receipt.is_file():
        return None
    document = json.loads(receipt.read_bytes())
    digest = file_digest(source, "sha256").hexdigest()
    source.seek(0)
    if document["linear_source"]["sha256"] != digest:
        raise ValueError(
            f"Render parameters do not match the scene-linear image {path}"
        )
    return document["render"]
