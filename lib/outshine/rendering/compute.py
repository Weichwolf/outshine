"""Load compute programs in the current offscreen OpenGL context."""

from pathlib import Path

COMPUTE_EXTENSIONS = ("GL_ARB_compute_shader", "GL_ARB_shader_storage_buffer_object", "GL_ARB_shading_language_420pack")


def supports_compute(ctx):
    # A 4.1 reference context may expose compute and SSBOs via extensions.
    version = getattr(ctx, "version_code", 0)
    return version >= 430 or (version >= 410 and set(COMPUTE_EXTENSIONS).issubset(getattr(ctx, "extensions", ())))


def compute_program(ctx, resources, name):
    source = (Path(__file__).with_name("shaders") / name).read_text()
    if ctx.version_code < 430:
        extensions = "\n".join(f"#extension {ext} : require" for ext in COMPUTE_EXTENSIONS)
        source = source.replace("#version 430", f"#version 410\n{extensions}")
    program = ctx.compute_shader(source)
    resources.callback(program.release)
    return program
