#version 410 core
in vec3 position;
in vec3 vertexNormal;
in vec3 groundBlend;
in float runoffDrop;
in vec4 offsetAngle;
in float scale;
uniform mat4 viewProjection;
#include "surface_parameters.glsl"
uniform vec3 eye;
out vec3 point;
out vec3 eyeOffset;
out vec3 smoothNormal;
out float blendWeight;
out float secondaryBlendWeight;
out float surfaceDepositWeight;
out float wallDrop;
flat out vec2 rotation;
void main(){
  float c=cos(offsetAngle.w),s=sin(offsetAngle.w);
  // Ground-cover detail stays aligned with the world as on expanded meshes.
  rotation=worldDetail ? vec2(1.,0.) : vec2(c,s);
  vec3 p=position*scale;
  point=vec3(c*p.x-s*p.y,s*p.x+c*p.y,p.z)+offsetAngle.xyz;
  eyeOffset=point-eye;
  smoothNormal=vec3(c*vertexNormal.x-s*vertexNormal.y,s*vertexNormal.x+c*vertexNormal.y,vertexNormal.z);
  blendWeight=groundBlend.x;
  secondaryBlendWeight=groundBlend.y;
  surfaceDepositWeight=groundBlend.z;
  wallDrop=runoffDrop;
  gl_Position=viewProjection*vec4(point,1.);
}
