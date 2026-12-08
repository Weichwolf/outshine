from itertools import chain

from outshine.architecture.buildings.parking_stair_access import STAIR_LAMP_INTENSITY_CD
from outshine.architecture.transport.tunnel_lighting import (
    LUMINAIRE_BEAM_DEG,
    LUMINAIRE_BLEND,
    LUMINAIRE_CD,
    LUMINAIRE_REACH_M,
)
from outshine.materials.palette import TUNNEL_LIGHT_RGB
from outshine.rendering.spotlights import Spotlight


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
            (light, STAIR_LAMP_INTENSITY_CD)
            for access in architecture.parking_stair_access
            for light in access.luminaires
        ),
        (
            (light.fixture, light.intensity_cd)
            for light in architecture.bus_station_luminaires
        ),
    )
    return tuple(
        Spotlight.from_local(
            frame,
            light.position,
            heading_deg=0,
            pitch_deg=-90,
            beam_deg=LUMINAIRE_BEAM_DEG,
            intensity_cd=intensity,
            reach_m=LUMINAIRE_REACH_M,
            linear_rgb=TUNNEL_LIGHT_RGB,
            blend=LUMINAIRE_BLEND,
            radius_m=0.045,
        )
        for light, intensity in fixtures
    )
