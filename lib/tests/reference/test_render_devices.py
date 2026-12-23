import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from outshine.rendering.blender_render import configure_gpu, cycles_backend
from outshine.rendering.image import gl_context


class RenderDevices(unittest.TestCase):
    def test_cycles_factory_startup_selects_gpu_only(self):
        for backend in ("CUDA", "METAL"):
            with self.subTest(backend=backend):
                preferences = Mock(compute_device_type="NONE")
                gpu = SimpleNamespace(type=backend, name="GPU", use=False)
                cpu = SimpleNamespace(type="CPU", name="CPU", use=True)
                preferences.devices = [gpu, cpu]
                bpy = Mock()
                bpy.context.preferences.addons = {
                    "cycles": Mock(preferences=preferences)
                }
                scene = Mock()
                with patch.dict("sys.modules", {"bpy": bpy, "gpu": None}):
                    selected = configure_gpu(scene, "cycles")
                preferences.refresh_devices.assert_called_once()
                self.assertEqual(preferences.compute_device_type, backend)
                self.assertEqual(selected, {"backend": backend, "device": ["GPU"]})
                self.assertTrue(gpu.use)
                self.assertFalse(cpu.use)
                self.assertEqual(scene.cycles.device, "GPU")

    def test_cycles_preserves_configured_compute_and_rejects_cpu_only(self):
        self.assertEqual(cycles_backend("OPTIX", {"CUDA", "OPTIX"}), "OPTIX")
        with self.assertRaises(RuntimeError):
            cycles_backend("NONE", {"CPU"})

    def test_nvidia_cache_is_scoped_to_linux_context_creation(self):
        key = "__GL_SHADER_DISK_CACHE_PATH"
        gl = Mock()
        gl.create_standalone_context.side_effect = lambda **kw: os.environ.get(key)
        with (
            TemporaryDirectory() as root,
            patch.dict("sys.modules", {"moderngl": gl}),
            patch("sys.platform", "linux"),
            patch("outshine.rendering.image._nvidia_driver", Path(root)),
            patch.dict(os.environ, {"XDG_CACHE_HOME": root, "GLCONTEXT_DEVICE_INDEX": "0"}, clear=True),
        ):
            directory = Path(root) / "outshine"
            self.assertEqual(gl_context(), str(directory))
            self.assertTrue(directory.is_dir())
            self.assertNotIn(key, os.environ)
            with patch.dict(os.environ, {key: "custom"}):
                self.assertEqual(gl_context(), "custom")
                self.assertEqual(os.environ[key], "custom")
            with patch.dict(os.environ, {"__GL_SHADER_DISK_CACHE": "0"}):
                self.assertIsNone(gl_context())
            with patch.object(Path, "mkdir", side_effect=PermissionError):
                self.assertIsNone(gl_context())
            gl.create_standalone_context.side_effect = RuntimeError("no device")
            with self.assertRaisesRegex(RuntimeError, "no device"):
                gl_context()
            self.assertNotIn(key, os.environ)

    def test_linux_prefers_egl_even_with_display(self):
        gl = Mock()
        gl.create_standalone_context.return_value.info = {"GL_RENDERER": "GPU"}
        with (
            patch.dict("sys.modules", {"moderngl": gl}),
            patch("sys.platform", "linux"),
            patch.dict("os.environ", {"DISPLAY": ":0"}, clear=True),
        ):
            gl_context()
            gl.create_standalone_context.assert_called_once_with(
                require=410, backend="egl", device_index=0
            )
            gl.create_standalone_context.side_effect = [RuntimeError(), "desktop"]
            self.assertEqual(gl_context(), "desktop")
            gl.create_standalone_context.assert_called_with(require=410)

    def test_linux_skips_software_egl_before_using_the_desktop(self):
        gl = Mock()
        cpu = Mock(info={"GL_RENDERER": "llvmpipe (LLVM)"})
        gpu = Mock(info={"GL_RENDERER": "GPU"})
        with (
            patch.dict("sys.modules", {"moderngl": gl}),
            patch("sys.platform", "linux"),
            patch.dict("os.environ", {"DISPLAY": ":0"}, clear=True),
        ):
            gl.create_standalone_context.side_effect = [cpu, gpu]
            self.assertIs(gl_context(), gpu)
            cpu.release.assert_called_once()
            gl.create_standalone_context.assert_called_with(
                require=410, backend="egl", device_index=1
            )
            gl.create_standalone_context.side_effect = [cpu, RuntimeError(), gpu]
            self.assertIs(gl_context(), gpu)
            gl.create_standalone_context.assert_called_with(require=410)

    def test_headless_linux_skips_unavailable_devices_and_retains_software_fallback(
        self,
    ):
        gl = Mock()
        cpu = Mock(info={"GL_RENDERER": "llvmpipe"})
        gpu = Mock(info={"GL_RENDERER": "GPU"})
        unavailable = RuntimeError("eglInitialize failed (0x3001)")
        with (
            patch.dict("sys.modules", {"moderngl": gl}),
            patch("sys.platform", "linux"),
            patch.dict("os.environ", {}, clear=True),
        ):
            gl.create_standalone_context.side_effect = [unavailable, gpu]
            self.assertIs(gl_context(), gpu)
            gl.create_standalone_context.side_effect = [
                unavailable,
                cpu,
                RuntimeError(),
                cpu,
            ]
            self.assertIs(gl_context(), cpu)
            gl.create_standalone_context.assert_called_with(
                require=410, backend="egl", device_index=1
            )

    def test_macos_uses_native_opengl_context(self):
        gl = Mock()
        with (
            patch.dict("sys.modules", {"moderngl": gl}),
            patch("sys.platform", "darwin"),
        ):
            gl_context()
            gl.create_standalone_context.assert_called_once_with(require=410)

    def test_cycles_water_capture_initializes_offscreen_drawing(self):
        try:
            import bpy
            import gpu
        except ImportError:
            self.skipTest("Requires Blender")
        if not hasattr(gpu, "init"):
            self.skipTest("Requires Blender offscreen GPU initialization")

        import numpy as np
        from outshine.rendering import blender_transmission
        from outshine.rendering.water_transmission import ApertureBatch

        # Start without an EEVEE render or an existing drawing context.
        sides = np.array([[-1, -1], [1, -1], [-1, 1], [1, 1]], dtype="f4")
        batch = ApertureBatch(
            clip=np.column_stack((sides, np.zeros(4, "f4"), np.ones(4, "f4"))),
            light=np.tile(np.array([0.05, 0.05, 0.05, 1], "f4"), (4, 1)),
            beam=np.tile(np.array([0.16, 0.16, 0.16, 0.8], "f4"), (4, 1)),
            scatter_and_cover=np.tile(np.array([0.125, 0.125, 0.125, 0], "f4"), (4, 1)),
            receiver=np.column_stack((sides, np.ones(4, "f4"))),
            faces=np.array([[0, 1, 2], [2, 1, 3]]),
            bed=None,
            caustic_decay=(0.0, 0.0, 0.0),
        )
        with patch.object(
            blender_transmission, "aperture_geometry", return_value=iter([batch])
        ):
            image = blender_transmission.capture_transmission(
                SimpleNamespace(caustics=None), np.ones(3), 1.0, None
            )
        try:
            offset = 4 * (image.size[0] * (image.size[1] // 2) + image.size[0] // 2)
            np.testing.assert_allclose(
                image.pixels[offset : offset + 3], 0.335, atol=0.0003
            )
        finally:
            bpy.data.images.remove(image)
