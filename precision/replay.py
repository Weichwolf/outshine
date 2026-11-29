import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.eevee.taa_render_samples = 6
scene.render.resolution_x = scene.render.resolution_y = 128
scene.render.resolution_percentage = 100
scene.view_settings.view_transform = "AgX"
scene.world = bpy.data.worlds.new("HDR precision test")
scene.world.use_nodes = True
background = scene.world.node_tree.nodes["Background"]
background.inputs["Strength"].default_value = 1.0
scene.world.sun_threshold = 0

bpy.ops.mesh.primitive_plane_add(size=3)
plane = bpy.context.object
material = bpy.data.materials.new("Lambert plane")
material.use_nodes = True
nodes = material.node_tree.nodes
diffuse = nodes.new("ShaderNodeBsdfDiffuse")
diffuse.inputs["Color"].default_value = (0.8, 0.8, 0.8, 1.0)
material.node_tree.links.new(diffuse.outputs[0], nodes["Material Output"].inputs["Surface"])
plane.data.materials.append(material)

bpy.ops.object.camera_add(location=(0, 0, 5))
scene.camera = bpy.context.object
scene.camera.data.type = "ORTHO"
scene.camera.data.ortho_scale = 6

for label, radiance, ev in (
    ("low", 5e-8, 15.5),
    ("preexposed", 5e-8 * 2**14, 1.5),
    ("daylight", 0.15, 1.5),
):
    background.inputs["Color"].default_value = (radiance, radiance, radiance, 1.0)
    scene.view_settings.exposure = ev
    scene.render.filepath = f"/tmp/outshine-1965-eevee-precision-{label}.png"
    bpy.ops.render.render(write_still=True)
