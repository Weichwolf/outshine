"""Resident std140 buffers for reference surface variants."""

import re
import struct

# Bed parameters use binding zero and the surface atlas uses one.
MATERIAL_BINDING = 2


class MaterialBlock:
    """Derive the shared vertex/fragment layout from the scalar uniform list."""

    def __init__(self, ctx, resources, source):
        self.ctx = ctx
        self.resources = resources
        self.fields = {}
        declarations = []
        offset = 0
        for line in source.splitlines():
            line = line.partition("//")[0].strip()
            if not line:
                continue
            match = re.fullmatch(r"uniform (bool|int|float|[bi]?vec[234]) (\w+)(?: = [^;]+)?;", line)
            if not match:
                raise ValueError(f"Unsupported surface uniform {line!r}")
            kind, name = match.groups()
            count = int(kind[-1]) if kind[-1].isdigit() else 1
            alignment = (4, 8, 16, 16)[count - 1]
            offset = (offset + alignment - 1) // alignment * alignment
            fmt = struct.Struct(f"{count}f" if kind.startswith(("vec", "float")) else f"{count}i")
            self.fields[name] = offset, fmt
            declarations.append(f"    {kind} {name};")
            offset += fmt.size
        self.size = (offset + 15) // 16 * 16
        self.declaration = "layout(std140) uniform SurfaceParameters {\n" + "\n".join(declarations) + "\n};"

    def bind_program(self, program):
        block = program["SurfaceParameters"]
        if block.size != self.size:
            raise ValueError(f"Material layout needs {self.size} bytes, GL reports {block.size}")
        block.binding = MATERIAL_BINDING

    def upload(self, values):
        # Optional fields belong to disabled branches. Zero them so they
        # never inherit state from a previously drawn material.
        block = bytearray(self.size)
        for name, value in values.items():
            offset, fmt = self.fields[name]
            if fmt.size == 4:
                fmt.pack_into(block, offset, value)
            else:
                fmt.pack_into(block, offset, *value)
        buffer = self.ctx.buffer(block)
        self.resources.callback(buffer.release)
        return buffer
