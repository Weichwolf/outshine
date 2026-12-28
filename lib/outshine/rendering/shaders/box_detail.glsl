uniform vec3 detailFrameScale, fineWavePhase, broadWavePhase;
uniform mat3 detailWaves;
uniform float broadWaveStretch, barkBoxBlend;

vec3 variedDetailPosition(float stretch, vec3 phase, vec3 offset) {
  vec3 metric=point*detailFrameScale;
  vec3 wave=vec3(dot(metric,detailWaves[0]),dot(metric,detailWaves[1]),dot(metric,detailWaves[2]));
  return metric+offset+stretch*waveMetres*sin(wave/stretch+phase);
}

vec2 detailCoordinates(vec3 normal, vec3 position) {
  vec3 axis=abs(normal);
  // Use Blender BOX axes and mirroring for the shared texture.
  if (axis.z>=max(axis.x,axis.y))
    return vec2(normal.z>0. ? -position.y : position.y,position.x);
  if (axis.y>axis.x)
    return vec2(normal.y>0. ? -position.x : position.x,position.z);
  return vec2(normal.x<0. ? -position.y : position.y,position.z);
}

vec4 boxDetail(sampler2D detail, vec3 normal, vec3 position, float span) {
  vec3 axis=abs(normal);
  vec3 ratios=axis/max(axis.x,max(axis.y,axis.z));
  vec3 w=smoothstep(vec3(1.-barkBoxBlend),vec3(1.),ratios);
  w/=w.x+w.y+w.z;
  vec2 x=vec2(normal.x<0. ? -position.y : position.y,position.z)/span;
  vec2 y=vec2(normal.y>0. ? -position.x : position.x,position.z)/span;
  vec2 z=vec2(normal.z>0. ? -position.y : position.y,position.x)/span;
  return w.x*texture(detail,x)+w.y*texture(detail,y)+w.z*texture(detail,z);
}

vec3 bumpNormal(vec3 normal, vec3 dx, vec3 dy, float height) {
  vec3 reciprocalX=cross(dy,normal),reciprocalY=cross(normal,dx);
  float det=dot(dx,reciprocalX);
  vec3 gradient=sign(det)*(dFdx(height)*reciprocalX+dFdy(height)*reciprocalY);
  return abs(det)>1.e-15 ? normalize(abs(det)*normal-gradient) : normal;
}
