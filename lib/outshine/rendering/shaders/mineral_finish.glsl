uniform vec3 mineralWaveEast, mineralWaveNorth, mineralWavePhase;
uniform vec2 mineralWaveWeights;

vec3 mineralVariation(vec2 xy) {
  vec3 waves = sin(mineralWaveEast * xy.x + mineralWaveNorth * xy.y + mineralWavePhase);
  return waves * mineralWaveWeights.x + waves.yzx * mineralWaveWeights.y;
}

void polishAsphalt(inout vec4 finish, float wear) {
  if (asphaltPolish.x > 0.) {
    finish.rgb *= 1. - asphaltPolish.x * wear;
    finish.a = max(.05, finish.a - asphaltPolish.y * wear);
  }
}
