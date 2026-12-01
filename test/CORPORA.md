# Test corpora

Reference corpora check specific engine contracts. The status below describes
how each corpus is wired into the engine. A successful run still needs evidence.

| In use | Purpose | Test path |
|---|---|---|
| WPT CSS | Supported layout rules | Manifests in `test/wpt/css/` and numeric scorer in `test/harness/wpt/css/`. Scope is the supported CSS subset. |
| test262 | Supported script semantics | Manifests in `test/test262/` and scorer in `test/harness/test262/js/`. Define the ECMAScript subset explicitly. |
| GeographicLib GeodTest | Geodetic distance and direction against higher-precision values | Pinned tables in `test/harness/geographiclib/geodesic/` test `GeodesicOn`. ECEF, ENU and Web Mercator require separate checks. |

| Prepared reference | Purpose and next step |
|---|---|
| Clear-sky / Egbert and ASTM G173 | Manifest and measured inputs for atmospheric lighting. Native comparison is pending. |
| OpenDRIVE / A9 | Manifest and inputs for road profiles and networks. The native comparison should check the profiles and network without requiring exact reconstruction of the original road. |

`make corpus-prepare MANIFEST=...` prepares declared data.
`make test` checks world contracts and offline Places.
`make test-all` runs all declared suites. `make suite SUITE=...` selects one
contract. The HTML, CSS and JS corpora remain available.

Keep pins, provenance, license and expected results in the case manifests.
Keep large data and images in the cache. Schema 2 names source inputs
`inputs`. `CorpusInput` tracks their files and origin. Run
`make corpus-prepare` again for older prepared manifests. Unchanged source
files stay in the cache. Ordinary tests preserve references. Report missing
inputs, skipped cases and tool failures as such. Limit reference-code review
to local checkouts under `/Users/cosmo/Git/`.

Use analytical solutions, high-precision calculations and independent
implementations as oracles. Input collections alone test robustness. Use
image metrics to measure deviations and open the PNGs to assess appearance.
Record new references and priorities in their GitHub issue. Assess the license
for each source and use instead of carrying over blanket exclusions.
