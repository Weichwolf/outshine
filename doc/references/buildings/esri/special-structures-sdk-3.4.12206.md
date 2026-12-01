# Specialist structures from a local SDK reference

Reviewed `~/Downloads/esri_ce_sdk-3.4.12206`. Core SHA-256
`850a1b10182e9793f67791438989835de08a9facc2bd0d4f12c26c9a8be5ab45`.
The provider and Python contract belongs to
[#130](https://github.com/Weichwolf/outshine/issues/130).

The reviewed SDK tree contains zero `.cga`, `.cgb`, `.rpk`, `.obj` and
`.glb` files. Four CGA sample rules live separately in
`~/Downloads/cityengine-reference-rules/`, including Candler Building,
Extrusion and Translation. These samples cover individual modeling methods.
The CityEngine application's additional rule and asset library was outside
the reviewed installation.

## Modeling methods

The local CGA reference includes
`doc/html/cgaref/cgareference/op_primitive.html`, `op_taper.html`,
`op_comp.html`, `op_split.html` and `op_i.html`. Cylinders and cones
supply parameterized base shapes. `taper` produces tapered extrusions.
Component selection, subdivision, transforms and asset insertion compose
specialist forms. The cylinder has at least three sides and defaults to
16. It takes an explicit radius and height or fits the scope. With explicit
dimensions it is centered in XZ at Y=0 and uses the first texture channel
for UVs. The review included the cylinder and taper figures.

Parameterized shapes and rules follow
[CGA Shape, SIGGRAPH 2006](../siggraph/2006-procedural-modeling-of-buildings.pdf).
Outshine's current interpretations do not yet build that modeling tree.

## Bounded Ghidra review

`esri_special_reference.py` exports current symbol bodies for
`Processor::primitiveCylinder(double,double,double)`,
`Processor::primitiveCone(double,double,double)`, `Processor::taper(double)`
and the specialized `util::CylinderMesh` constructor. All four
decompilations are checked for complete export and terminal headless status.
Explicit primitives dispatch to asset insertion. The cylinder path checks
subdivision and minimum sides. This supports the primitive mechanism.
Chimney, antenna and water tower recipes need separate evidence, as do
Ghidra types, indirect calls and complete ABI, UV and normal equivalence.
The build report records exports, script and binary hashes and scope.

## Source limits

The OpenFreeMap building layer supplies outlines, processed top and bottom
heights, colour and `hide_3d`. A tall circular outline can have several uses.
Industrial context and shape can narrow the plausible families. POIs supply
local classes with a subset of source tags. Names and known sites select
test cases only. Track absent point features and types as missing evidence.
Treat the top elevation as a provider value.
