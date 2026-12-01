# SoftGL optimization methods for Outshine

Compared with `/Users/cosmo/Git/softgl` at `74a6b6c` on 2026-10-05.
SoftGL is a C11 software rasterizer using SSE or WebAssembly SIMD. These
methods suggest experiments for Outshine's hardware rendering pipeline.
Measure their costs in Outshine.

| Production code | Application in Outshine | Limits |
|---|---|---|
| `workers.c:sg_bin_sort_z` sorts 4-byte keys for 496-byte triangle records | Sort compact cluster IDs and depth keys where needed. Keep native geometry in place. | Require equivalent opaque rendering semantics. Account for material batching and memory traffic. |
| `workers.c:sg_geometry_key` separates position and index revisions from material state | Reuse geometry selection across material and lighting updates. | Camera, projection, world basis, geometry and consumed depth must still be valid. |
| `workers.c:sg_workers_geometry_replay` rejects strictly occluded references | Use valid current depth to reject entire cluster subtrees. | Recheck occlusion after rotation. Treat shadow and transparent contributions separately. |
| `raster_hz.h:sg_hz_occlusion_class4` requires full coverage and conservative depth | Preserve HiZ gaps and equal depth. Verify reverse-Z and rounding explicitly. | Derive constants and depth conventions for Outshine. |
| Packed vertex paths and bounded transient geometry | Separate immutable attributes from motion. Reduce bytes actually read. | Avoid a second resident copy. Measure decoding and precision in the real shader. |

## Counterexamples and measurement

- `experiments/depth-visible-vertices/README.md` removed 25,668.35 of
  42,914.69 prepared vertices, or 59.81%. BMW at 4× MSAA showed no
  reproducible speedup and both variants were discarded.
- `experiments/hz4-span/README.md` measured 2.821% and 3.148% extra time
  for hierarchical row-span testing in two BMW 4× MSAA audits.
- `experiments/depth-replay-off-bound/README.md` found a benefit from reuse
  in BMW with MSAA disabled and a cost with 4× MSAA. Check other profiles
  and scenes separately.
- `experiments/raster-profile-20261005/README.md` shows that diagnostic
  outlining changes code generation. Measure frame and GPU latency directly.
- Alternate control and candidate runs on a quiet host with identical inputs
  and images. Run diagnostics separately from timing. Count work consumed.
  Include initial frames in Outshine Place acceptance.

## Implementation order

1. Correlate frame spikes with submitted GPU work and preparation.
   Measure host encoding, queue and fence waits, and GPU passes separately.
2. Apply spatial hierarchy and LOD before mesh creation under
   [#12](https://github.com/Weichwolf/outshine/issues/12). Compare cluster
   selection with a flat scan under [#16](https://github.com/Weichwolf/outshine/issues/16).
3. Measure the depth prepass against its geometry and bandwidth costs.
   Run material work after effective coverage and retain safe fallbacks.
4. Keep native vertex streams compact. Compare constant color and emission
   and static motion against per-vertex streams. Count memory peaks and
   decoding costs.

Acceptance uses complete images under identical profiles, visibility and
content. The review plan covers ten Places, including Tokyo and Central Park.
