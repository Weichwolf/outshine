# Spatial audio with bounded work

Code reviewed on 2026-10-07. Native queries belong to
[#12](https://github.com/Weichwolf/outshine/issues/12) and audio to
[#2](https://github.com/Weichwolf/outshine/issues/2).
The native terrain query is integrated. The cubemap, voice selection and
GPU acoustic path are designs.

## Reviewed implementations

- [Steam Audio Unity integration](https://github.com/ValveSoftware/steam-audio/blob/480dd64f513cc8a6437e7d5b9eb0d3f1d30c2fac/unity/src/project/SteamAudioUnity/Assets/Plugins/SteamAudio/Scripts/Runtime/SteamAudioManager.cs).
  `ClosestHit` and `AnyHit` use `Physics.RaycastNonAlloc`. The simulator
  has explicit limits in `maxNumSources`, `maxNumRays` and
  `maxNumOcclusionSamples`.
- [Steam Audio integration](https://github.com/ValveSoftware/steam-audio/blob/480dd64f513cc8a6437e7d5b9eb0d3f1d30c2fac/core/doc/integration.rst).
  Reuse the engine ray tracer and decouple reflection and path work
  from the mixer.
- [Resonance Audio room parameters](https://github.com/resonance-audio/resonance-audio/blob/4556a46afd4ffae092aa281bfd072eb0279d3a29/platforms/common/room_effects_utils.cc).
  Six room surfaces, material reflection coefficients and frequency-dependent
  RT60 provide a model for shared room reverb. Outdoor occlusion needs
  its own method.

## Outshine design

1. Panning and distance attenuation require only source and listener
   positions. Occlusion uses native contact surfaces along audible segments.
   Sample the deformed terrain and share the existing world geometry.
2. Test coarse directional fields or cubemaps with attenuation in a few
   bands, path length and delay, and a few arrival directions. Include
   distance so the field can distinguish sources before and behind a wall.
   Use separate taps for distinct echoes and combine direct paths with
   shared parametric reverb.
3. Share one acoustic environment around the listener. Limit individual
   voices and use fixed reverb buses. Virtualize inaudible sources and
   group similar distant sounds spatially. Work scales with candidate
   sources and limits rather than source pairs or one cubemap per source.
4. For linear filtering, H(sum x) = sum H(x). Sum sources with the same
   transfer before shared filtering. Handle individual delays and HRTFs
   before aggregation. Source selection still has a cost.
5. Evaluating N sources costs O(N). Bound acoustic work with fixed ray and
   traversal budgets R and voice limit K. Use spatial candidates, events
   and incremental selection to avoid a full scan every frame. Coarsen
   under load. Use fixed priority buckets and linear selection. With fixed
   voice, ray, traversal and bus limits, evaluation is at most O(N) while
   expensive propagation and mixing are bounded independently of N.
6. Compare the CPU prototype with asynchronous GPU compute. Include uploads,
   readbacks and contention with image work. The mixer uses the latest
   complete smoothed snapshot. Measure time, memory, update age and audible
   errors.

`WorldRegionBuild.cpp::BuildGroundResidency` publishes elevations without
a global CPU triangle mesh. `TerrainResidency::HeightMAt` looks up native
cells through the existing page index and interpolates including uneven
sample spacing. Audio uses at most 64 samples per path. Narrow obstacles on
long paths may be missed. Conservative error bounds and physics contacts
need separate methods. Additional imported triangles use `TriangleBvh`.
Its query and full voice selection still need explicit budgets.
Further acoustic work follows the visual milestone in
[#2](https://github.com/Weichwolf/outshine/issues/2).
