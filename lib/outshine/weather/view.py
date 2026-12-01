"""Resolve the optical weather inputs for a dated camera view."""

from dataclasses import dataclass
from datetime import datetime

from .air_profile import aerosol_extinction
from .cloud_profile import (
    CloudProfile,
    cloud_base_km,
    cloud_profile,
    observed_cloud_profile,
)
from .series import WeatherState
from .visibility import VeilLayer, ground_fog, precipitation_veil


@dataclass(frozen=True, slots=True)
class ViewWeather:
    preset: str
    observed: WeatherState | None
    aerosol_extinction: float
    clouds: CloudProfile
    ground_fog: VeilLayer | None
    layers: tuple[VeilLayer, ...]


def view_weather(place, config, utc, xy):
    preset = place.get("weather", config.get("weather", "clear"))
    observed = place.get("observed_weather")
    weather_state = WeatherState(**observed) if observed is not None else None
    if weather_state is None:
        aerosol = aerosol_extinction(preset)
    else:
        elevation = weather_state.aerosol_elevation_m
        aerosol = aerosol_extinction(
            preset,
            weather_state.aerosol_optical_depth_550,
            elevation if elevation is not None else weather_state.elevation_m,
        )
    surface_weather = place.get("surface_weather", config.get("surface_weather"))
    layers = []
    fog = None
    if weather_state is None:
        clouds = cloud_profile(
            preset,
            place["longitude"],
            place["latitude"],
            xy,
            (utc - datetime.fromisoformat(config["utc"])).total_seconds(),
            config["seed"],
            surface_weather=surface_weather,
        )
        if preset == "overcast" and surface_weather is not None:
            layers.append(clouds.veil_layer())
    else:
        clouds = observed_cloud_profile(
            weather_state, place["longitude"], place["latitude"], xy, config["seed"]
        )
        layer = clouds.veil_layer()
        if layer.extinction_per_km > 0:
            layers.append(layer)
        if weather_state.fog_extinction_per_km > 0:
            fog = ground_fog(
                weather_state.elevation_m,
                weather_state.fog_depth_m,
                weather_state.fog_extinction_per_km,
            )
            layers.append(fog)
        if weather_state.rain_mm_h > 0 or weather_state.snowfall_cm_h > 0:
            layers.append(
                precipitation_veil(
                    weather_state.elevation_m,
                    cloud_base_km(**weather_state.surface_weather),
                    weather_state.rain_mm_h,
                    weather_state.snowfall_cm_h,
                )
            )
    return ViewWeather(preset, weather_state, aerosol, clouds, fog, tuple(layers))
