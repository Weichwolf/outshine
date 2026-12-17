import unittest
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
