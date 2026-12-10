from itertools import chain
from math import radians, sin

from outshine.architecture.buildings.entrance_canopies import (
    CANOPY_LIGHT_BEAM_DEG,
    CANOPY_LIGHT_CD,
    CANOPY_LIGHT_REACH_M,
)
from outshine.architecture.buildings.interiors.entrance_lighting import (
    ENTRANCE_LIGHT_BEAM_DEG,
    ENTRANCE_LIGHT_CD,
    ENTRANCE_LIGHT_REACH_M,
)
from outshine.architecture.buildings.parking_stair_access import STAIR_LAMP_INTENSITY_CD
from outshine.architecture.transport.tunnel_lighting import (
    LUMINAIRE_BEAM_DEG,
    LUMINAIRE_BLEND,
    LUMINAIRE_CD,
    LUMINAIRE_REACH_M,
    PEDESTRIAN_LUMINAIRE_CD,
)
from outshine.materials.palette import ENTRANCE_LIGHT_RGB, TUNNEL_LIGHT_RGB
from outshine.rendering.spotlights import Spotlight

CANOPY_LIGHT_FULL_SUN_UP = sin(radians(-6.0))
CANOPY_LIGHT_OFF_SUN_UP = sin(radians(-1.0))


def canopy_light_level(sun_up):
    width = CANOPY_LIGHT_OFF_SUN_UP - CANOPY_LIGHT_FULL_SUN_UP
    fraction = min(1.0, max(0.0, (CANOPY_LIGHT_OFF_SUN_UP - sun_up) / width))
    return fraction * fraction * (3.0 - 2.0 * fraction)


def _spotlight(
    frame,
    position,
    intensity,
    *,
    heading=0,
    pitch=-90,
    beam=LUMINAIRE_BEAM_DEG,
    reach=LUMINAIRE_REACH_M,
    radius=0.045,
):
    return Spotlight.from_local(
        frame,
        position,
        heading_deg=heading,
        pitch_deg=pitch,
        beam_deg=beam,
        intensity_cd=intensity,
        reach_m=reach,
        linear_rgb=TUNNEL_LIGHT_RGB,
        blend=LUMINAIRE_BLEND,
        radius_m=radius,
    )


def architecture_spotlights(frame, architecture, *, canopy_level=1.0):
    underpass = architecture.platform_underpass
    fixtures = chain(
        (
            (light, LUMINAIRE_CD)
            for tunnel in architecture.tram_tunnels
            for light in tunnel.luminaires
        ),
        (
            (light, LUMINAIRE_CD / 2)
            for light in (underpass.luminaires if underpass else ())
        ),
        (
            (light, PEDESTRIAN_LUMINAIRE_CD)
            for tunnel in architecture.pedestrian_tunnels
            for light in tunnel.luminaires
        ),
        (
            (light, STAIR_LAMP_INTENSITY_CD)
            for access in architecture.parking_stair_access
            for light in access.luminaires
        ),
    )
    entries = chain(
        (
            (
                canopy.light_position,
                CANOPY_LIGHT_CD * canopy_level,
                CANOPY_LIGHT_BEAM_DEG,
                CANOPY_LIGHT_REACH_M,
                0.05,
            )
            for canopy in architecture.entrance_canopies.values()
            if canopy_level > 0
        ),
        (
            (
                position,
                ENTRANCE_LIGHT_CD,
                ENTRANCE_LIGHT_BEAM_DEG,
                ENTRANCE_LIGHT_REACH_M,
                0.095,
            )
            for position in architecture.entrance_luminaires
        ),
    )
    return (
        *(
            Spotlight.from_local(
                frame,
                position,
                heading_deg=0,
                pitch_deg=-90,
                beam_deg=beam,
                intensity_cd=intensity,
                reach_m=reach,
                linear_rgb=ENTRANCE_LIGHT_RGB,
                blend=0.42,
                radius_m=radius,
            )
            for position, intensity, beam, reach, radius in entries
        ),
        *(
            _spotlight(frame, light.position, intensity)
            for light, intensity in fixtures
        ),
        *(
            _spotlight(
                frame,
                light.fixture.position,
                light.intensity_cd,
                heading=light.heading_deg,
                pitch=light.pitch_deg,
                beam=light.beam_deg,
                reach=light.reach_m,
                radius=light.radius_m,
            )
            for light in architecture.bus_station_luminaires
        ),
    )
