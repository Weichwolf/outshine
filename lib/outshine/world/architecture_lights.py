from itertools import chain
from math import atan2, degrees, hypot, radians, sin
from operator import sub

from outshine.architecture.buildings.entrance_canopies import (
    CANOPY_LIGHT_BEAM_DEG,
    CANOPY_LIGHT_CD,
    CANOPY_LIGHT_REACH_M,
)
from outshine.architecture.buildings.interiors.dining import PENDANT_INTENSITY_CD
from outshine.architecture.buildings.interiors.entrance_lighting import (
    ENTRANCE_LIGHT_BEAM_DEG,
    ENTRANCE_LIGHT_CD,
    ENTRANCE_LIGHT_REACH_M,
)
from outshine.architecture.buildings.parking_stair_access import STAIR_LAMP_INTENSITY_CD
from outshine.architecture.buildings.stoop_lighting import (
    STOOP_LIGHT_BEAM_DEG,
    STOOP_LIGHT_INTENSITY_CD,
    STOOP_LIGHT_REACH_M,
)
from outshine.architecture.transport.station_lighting import passage_luminaires
from outshine.architecture.transport.tunnel_lighting import (
    LUMINAIRE_BEAM_DEG,
    LUMINAIRE_BLEND,
    LUMINAIRE_CD,
    LUMINAIRE_REACH_M,
    PEDESTRIAN_LUMINAIRE_CD,
)
from outshine.materials.palette import ENTRANCE_LIGHT_RGB, PENDANT_RGB, TUNNEL_LIGHT_RGB
from outshine.rendering.spotlights import Spotlight

EXTERIOR_LIGHT_FULL_SUN_UP = sin(radians(-6.0))
EXTERIOR_LIGHT_OFF_SUN_UP = sin(radians(-1.0))


def exterior_entrance_light_level(sun_up):
    width = EXTERIOR_LIGHT_OFF_SUN_UP - EXTERIOR_LIGHT_FULL_SUN_UP
    fraction = min(1.0, max(0.0, (EXTERIOR_LIGHT_OFF_SUN_UP - sun_up) / width))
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
    linear_rgb=TUNNEL_LIGHT_RGB,
    blend=LUMINAIRE_BLEND,
):
    return Spotlight.from_local(
        frame,
        position,
        heading_deg=heading,
        pitch_deg=pitch,
        beam_deg=beam,
        intensity_cd=intensity,
        reach_m=reach,
        linear_rgb=linear_rgb,
        blend=blend,
        radius_m=radius,
    )


def _stoop_spotlight(frame, fixture, level):
    east, north, up = map(sub, fixture.target, fixture.position)
    return _spotlight(
        frame,
        fixture.position,
        STOOP_LIGHT_INTENSITY_CD * level,
        heading=degrees(atan2(east, north)),
        pitch=degrees(atan2(up, hypot(east, north))),
        beam=STOOP_LIGHT_BEAM_DEG,
        reach=STOOP_LIGHT_REACH_M,
        radius=0.02,
        linear_rgb=ENTRANCE_LIGHT_RGB,
        blend=0.42,
    )


def architecture_spotlights(frame, architecture, *, exterior_level=1.0):
    fixtures = chain(
        (
            (light, LUMINAIRE_CD)
            for tunnel in architecture.tram_tunnels
            for light in tunnel.luminaires
        ),
        (
            (light, PEDESTRIAN_LUMINAIRE_CD)
            for tunnel in (
                *architecture.pedestrian_tunnels,
                *architecture.bank_cycleways,
            )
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
                CANOPY_LIGHT_CD * exterior_level,
                CANOPY_LIGHT_BEAM_DEG,
                CANOPY_LIGHT_REACH_M,
                0.05,
            )
            for canopy in architecture.entrance_canopies.values()
            if exterior_level > 0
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
            _spotlight(
                frame,
                position,
                intensity,
                beam=beam,
                reach=reach,
                linear_rgb=ENTRANCE_LIGHT_RGB,
                blend=0.42,
                radius=radius,
            )
            for position, intensity, beam, reach, radius in entries
        ),
        *(
            _spotlight(
                frame,
                pendant.position,
                PENDANT_INTENSITY_CD,
                beam=92,
                reach=2.5,
                radius=0.09,
                linear_rgb=PENDANT_RGB,
                blend=0.5,
            )
            for pendant in architecture.dining_pendants
        ),
        *(
            _spotlight(
                frame,
                light.position,
                light.intensity_cd,
                beam=110,
                reach=5,
                radius=0.13,
                linear_rgb=ENTRANCE_LIGHT_RGB,
                blend=0.5,
            )
            for light in architecture.task_lights
        ),
        *(
            _stoop_spotlight(frame, fixture, exterior_level)
            for fixture in architecture.stoop_luminaires
            if exterior_level > 0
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
            for light in chain(
                passage_luminaires(
                    architecture.platform_underpass,
                    architecture.platform_passages,
                    architecture.station_concourses,
                ),
                architecture.bus_station_luminaires,
                architecture.rail_station_luminaires,
            )
        ),
    )
