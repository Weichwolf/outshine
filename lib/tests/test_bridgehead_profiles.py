import unittest

from outshine.architecture.transport.endpoint_grades import (
    GRADE_CHANGE_PER_M,
    derivative_bounds,
)

from lib.tests.experiments.bridgehead_profiles import (
    BridgeheadArm,
    fit_bridgehead_profiles,
)


class BridgeheadProfilesTest(unittest.TestCase):
    def test_both_bent_arms_meet_the_shared_grade_before_the_deck(self):
        arms = (
            BridgeheadArm(83.2, 7.6, 0.052, 0.10, 0.90),
            BridgeheadArm(72.2, 9.7, 0.030, 0.10, 0.999),
        )
        solution = fit_bridgehead_profiles(arms, 38.4, 16, 0.025, 0.10, 11.8)
        self.assertIsNotNone(solution)
        for arm, profile in zip(arms, solution.arms, strict=True):
            self.assertAlmostEqual(profile.evaluate([0])[0], arm.ground_height_m)
            self.assertAlmostEqual(
                profile.evaluate([0], derivative=1)[0], arm.ground_grade
            )
            self.assertAlmostEqual(
                profile.evaluate([profile.length_m])[0], solution.merge_height_m
            )
            self.assertAlmostEqual(
                profile.evaluate([profile.length_m], derivative=1)[0],
                solution.merge_grade * arm.alignment,
            )
        shared = solution.shared
        self.assertAlmostEqual(shared.evaluate([0])[0], solution.merge_height_m)
        self.assertAlmostEqual(
            shared.evaluate([0], derivative=1)[0], solution.merge_grade
        )
        self.assertAlmostEqual(shared.evaluate([shared.length_m])[0], 16)
        self.assertAlmostEqual(
            shared.evaluate([shared.length_m], derivative=1)[0], 0.025
        )
        for profile in (*solution.arms, shared):
            grade, rate = derivative_bounds(profile.breaks, profile.coefficients)
            self.assertLessEqual(grade, 0.10 + 1e-10)
            self.assertLessEqual(rate, GRADE_CHANGE_PER_M + 1e-12)

    def test_fixed_landings_with_no_common_reachable_height_decline(self):
        arms = (
            BridgeheadArm(8, 0, 0, 0.10, 0.95),
            BridgeheadArm(8, 2, 0, 0.10, 0.96),
        )
        self.assertIsNone(fit_bridgehead_profiles(arms, 15, 2, 0, 0.10, 1))
