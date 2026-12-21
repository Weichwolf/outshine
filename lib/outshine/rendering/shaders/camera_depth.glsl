float cameraDepth() {
  return log2(1.+1./gl_FragCoord.w)/log2(240001.);
}
