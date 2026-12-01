"""Fit road grades through a shared bridgehead merge and an existing deck seat."""

from dataclasses import dataclass

import numpy as np
from outshine.architecture.transport.endpoint_grades import (
    GRADE_CHANGE_PER_M,
    EndpointTransition,
    derivative_bounds,
    grade_envelopes,
    plan_endpoint_transition,
)
from scipy.optimize import minimize_scalar


@dataclass(frozen=True, slots=True)
class BridgeheadArm:
    length_m: float
    ground_height_m: float
    ground_grade: float
    grade_limit: float
    alignment: float


@dataclass(frozen=True, slots=True)
class BridgeheadProfiles:
    arms: tuple[EndpointTransition, ...]
    shared: EndpointTransition
    merge_height_m: float
    merge_grade: float


def fit_bridgehead_profiles(
    arms, shared_length, deck_height, deck_grade, shared_limit, merge_ground_height
):
    """Orient all arms toward the merge and the shared route toward the deck."""
    if (
        len(arms) < 2
        or not np.isfinite(
            [shared_length, deck_height, deck_grade, shared_limit, merge_ground_height]
        ).all()
        or shared_length <= 0
        or not 0 < shared_limit <= 1
        or abs(deck_grade) > shared_limit
    ):
        return None
    bend = GRADE_CHANGE_PER_M
    first = max(-shared_limit, deck_grade - bend * shared_length)
    last = min(shared_limit, deck_grade + bend * shared_length)
    for arm in arms:
        if (
            not np.isfinite(
                [arm.length_m, arm.ground_height_m, arm.ground_grade, arm.grade_limit]
            ).all()
            or not 0 < arm.alignment <= 1
            or not 0 < arm.grade_limit <= 1
            or abs(arm.ground_grade) > arm.grade_limit
            or arm.length_m <= 0
        ):
            return None
        change = bend * arm.length_m
        first = max(
            first, max(-arm.grade_limit, arm.ground_grade - change) / arm.alignment
        )
        last = min(
            last, min(arm.grade_limit, arm.ground_grade + change) / arm.alignment
        )
    if first > last:
        return None

    def height_range(grade):
        lo, hi = grade_envelopes(shared_length, grade, deck_grade, shared_limit, bend)[
            3
        ]
        lower, upper = deck_height - hi, deck_height - lo
        for arm in arms:
            lo, hi = grade_envelopes(
                arm.length_m,
                arm.ground_grade,
                grade * arm.alignment,
                arm.grade_limit,
                bend,
            )[3]
            lower = max(lower, arm.ground_height_m + lo)
            upper = min(upper, arm.ground_height_m + hi)
        return lower, upper

    grade = float(np.clip(deck_grade, first, last))
    lower, upper = height_range(grade)
    if lower > upper:

        def shortfall(value):
            lo, hi = height_range(value)
            return lo - hi

        if first == last:
            return None
        optimum = minimize_scalar(
            shortfall, bounds=(first, last), method="bounded", options={"xatol": 1e-10}
        )
        grade = float(min((first, optimum.x, last), key=shortfall))
        lower, upper = height_range(grade)
        if lower > upper + 1e-9:
            return None
    height = float(np.clip(merge_ground_height, lower, max(lower, upper)))
    shared, _ = plan_endpoint_transition(
        height, deck_height, shared_length, grade, deck_grade, grade=shared_limit
    )
    if shared is None:
        return None
    selected = []
    for arm in arms:
        profile, _ = plan_endpoint_transition(
            arm.ground_height_m,
            height,
            arm.length_m,
            arm.ground_grade,
            grade * arm.alignment,
            grade=arm.grade_limit,
        )
        if profile is None:
            return None
        selected.append(profile)
    return BridgeheadProfiles(tuple(selected), shared, height, grade)


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    args = parser.parse_args()
    cases = json.loads(args.fixture.read_text())["bridgehead_profile_cases"]
    for name, case in cases.items():
        arms = tuple(BridgeheadArm(**arm) for arm in case["arms"])
        result = fit_bridgehead_profiles(arms, **case["shared"])
        if result is None:
            raise SystemExit(f"{name}: no common merge")
        sections = (*result.arms, result.shared)
        grades = [derivative_bounds(p.breaks, p.coefficients) for p in sections]
        print(
            json.dumps(
                {
                    "bank": name,
                    "merge_m": result.merge_height_m,
                    "merge_grade": result.merge_grade,
                    "max_grade": max(pair[0] for pair in grades),
                    "max_grade_change_per_m": max(pair[1] for pair in grades),
                }
            )
        )
