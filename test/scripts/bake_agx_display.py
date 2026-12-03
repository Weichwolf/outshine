"""Bake the pinned Blender AgX SDR view to Outshine's display texture."""

import argparse
from hashlib import file_digest
from pathlib import Path

import numpy as np
import PyOpenColorIO as ocio

SIDE = 64
COLUMNS = 8
SOURCE = {
    "config.ocio": "066a440ed1c02551fa3cacbb3af5d22d2efde7e4da5f2c14dffcca00c47751a0",
    "luts/AgX_Base_sRGB.cube": "e707a36f3e90ee79bc342332febf91334c02ce3974cac700ece00ca9d4507491",
    "luts/luminance_compensation_bt2020.cube": "e3f5adcd8c08f77a96be141e8d504d58125cc80216a7a641abc970c85840cfd2",
}


def processor(colour_management):
    for relative, digest in SOURCE.items():
        with (colour_management / relative).open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != digest:
                raise ValueError(f"Unexpected AgX source revision: {relative}")
    config = ocio.Config.CreateFromFile(str(colour_management / "config.ocio"))
    pipeline = ocio.LegacyViewingPipeline()
    pipeline.setDisplayViewTransform(
        ocio.DisplayViewTransform(src="Linear Rec.709", display="sRGB", view="AgX")
    )
    pipeline.setLooksOverride("AgX - Medium High Contrast")
    pipeline.setLooksOverrideEnabled(True)
    return pipeline.getProcessor(config).getDefaultCPUProcessor()


def bake(colour_management):
    # Invert the HDR input encoding in AgxDisplay.glsl. Blue selects the tile,
    # green selects the row and red selects the column within a tile.
    levels = np.expm1(np.linspace(0, 20, SIDE) * np.log(2)) / 256
    b, g, r = np.meshgrid(levels, levels, levels, indexing="ij")
    rgb = np.stack((r, g, b), axis=-1).astype("f4")
    processor(colour_management).applyRGB(rgb)
    rgba = np.ones((SIDE, SIDE, SIDE, 4), dtype="<f2")
    rgba[..., :3] = rgb.clip(0, 1)
    return rgba.reshape(SIDE // COLUMNS, COLUMNS, SIDE, SIDE, 4).transpose(
        0, 2, 1, 3, 4
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("colour_management", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if ocio.__version__ != "2.5.2":
        parser.error("regenerating this LUT requires OpenColorIO 2.5.2")
    args.output.write_bytes(bake(args.colour_management).tobytes())
