#include "Atmosphere.h"
#include "Check.h"
#include <cmath>

int main() {
  using namespace outshine;
  using namespace outshine::medium_core;
  using namespace outshine::Test;
  const float ground = kEarthAir.BottomRadiusKm;
  const float biased = ground - 0.005f;
  CHECK(mediumGroundReach(kEarthAir, biased, -0.96f) == 0.0f,
        "an inward sunlight ray from a biased surface sample is blocked");
  CHECK(mediumGroundReach(kEarthAir, biased, 0.25f) < 0.0f,
        "outward light still reaches a biased surface sample");

  const float radius = std::nextafter(ground, ground + 1.0f);
  CHECK_NEAR(mediumGroundReach(kEarthAir, radius, -1.0f),
             radius - ground,
             1e-8,
             "near-vertical first hit",
             "the sphere intersection preserves sub-metre height above ground");
  CHECK(mediumGroundReach(kEarthAir, radius, -0.0001f) < 0.0f,
        "a shallow ray above the tangent still clears the planet");
  return Report();
}
