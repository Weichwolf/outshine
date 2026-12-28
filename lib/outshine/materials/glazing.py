"""Window surface identity and shared optical parameters for Cycles and GLSL."""

GLASS_IOR = 1.52
WINDOW_GLAZING = "window glazing"
PANE_ROUGHNESS = 0.055
# The median GGX slope is roughness squared. Reflection doubles its angle.
PANE_SPREAD = 4 * PANE_ROUGHNESS**2 / (1 - PANE_ROUGHNESS**4)
PANE_TRANSMISSION = (0.97, 0.985, 0.98)
