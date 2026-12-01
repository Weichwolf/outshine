"""Pinned detail tile requests for the supported elevation providers."""

from .tiles import acquire, pinned_snapshot, tile_tuple

VICMAP_TILE_URL = (
    "https://tiles-ap1.arcgis.com/P744lA0wf4LlBZ84/arcgis/rest/services/"
    "Vicmap_10m_DEM/ImageServer/tile/{z}/{y}/{x}"
)


def terrain_detail_sources(tiles, cache, pins, provider="mapterhorn"):
    if not isinstance(tiles, (list, tuple)) or len(tiles) > 64:
        raise ValueError("expected up to 64 explicitly selected terrain detail tiles")
    if provider not in ("mapterhorn", "vicmap-10m"):
        raise ValueError("unknown terrain detail provider")
    if not tiles:
        return []
    tiles = sorted({tile_tuple(tile) for tile in tiles})
    if tiles[0][0] <= 12 or tiles[0][0] != tiles[-1][0]:
        raise ValueError("terrain detail requires one zoom above local terrain zoom 12")
    if provider == "vicmap-10m":
        return [vicmap_elevation_receipt(tile, cache, pins) for tile in tiles]
    receipts = []
    for tile in tiles:
        url = "https://tiles.mapterhorn.com/" + "/".join(map(str, tile)) + ".webp"
        if pins is not None and url not in pins:
            raise ValueError(f"Unpinned terrain detail source: {url}")
        receipt = acquire(("elevation", tile, url), cache, fetch=True, pins=pins)
        if pins is not None and receipt.get("sha256") != pins[url]:
            raise ValueError(f"Changed terrain detail source: {url}")
        receipts.append(receipt)
    return receipts


def vicmap_elevation_receipt(tile, cache, pins):
    z, x, y = tile
    url = VICMAP_TILE_URL.format(z=z, x=x, y=y)
    digest = pins.get(url) if pins is not None else None
    if digest is None:
        raise ValueError(f"Unpinned terrain detail source: {url}")
    data = pinned_snapshot({"url": url, "sha256": digest}, cache, max_bytes=1024**2)
    return {
        "kind": "elevation",
        "tile": list(tile),
        "url": url,
        "path": str(cache / "surveys" / digest),
        "bytes": len(data),
        "sha256": digest,
        "vertical_datum": "AHD",
    }
