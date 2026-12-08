from itertools import chain

from outshine.architecture.buildings.parking_stair_access import STAIR_LAMP_INTENSITY_CD
from outshine.architecture.transport.tunnel_lighting import (
    LUMINAIRE_BEAM_DEG,
    LUMINAIRE_BLEND,
    LUMINAIRE_CD,
    LUMINAIRE_REACH_M,
    PEDESTRIAN_LUMINAIRE_CD,
)
from outshine.materials.palette import TUNNEL_LIGHT_RGB
from outshine.rendering.spotlights import Spotlight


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


def transport_spotlights(frame, architecture):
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
    return (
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
