"""Select and run a hip solver within the caller's preparation limits."""

import threading
import time as clock

import numpy as np

from .hip_fit import finish
from .hip_plan import SkeletonBudgetExceeded, SkeletonLimits, input_data
from .hip_rectangle import rectangle_data, rectangular
from .hip_validation import face_boundaries

_TRACER_LOCK = threading.Lock()
_DEFAULT_LIMITS = SkeletonLimits()

def skeleton_data(rings, limits, began):
    try:
        from py_straight_skeleton import algorithm
    except ModuleNotFoundError as error:
        raise ModuleNotFoundError('Skeleton roofs require the optional outshine[roofs] extra') from error

    class Tracer(algorithm.NoopAlgorithmTracer):
        steps = 0

        def on_step_begin(self, step, time, algorithm):
            self.steps = step
            if step > limits.python_events:
                raise SkeletonBudgetExceeded('Skeleton event budget exceeded')
            if clock.perf_counter()-began > limits.seconds:
                raise SkeletonBudgetExceeded('Skeleton cooperative time budget exceeded')

    remaining = limits.seconds-(clock.perf_counter()-began)
    if remaining <= 0 or not _TRACER_LOCK.acquire(timeout=remaining):
        raise SkeletonBudgetExceeded('Skeleton tracer acquisition exceeded the cooperative budget')
    previous = algorithm.GLOBAL_ALGORITHM_TRACER; tracer = Tracer()
    try:
        algorithm.set_global_algorithm_tracer(tracer)
        try:
            result = algorithm.StraightSkeletonAlgorithm().compute_skeleton(rings[0].tolist(), [ring.tolist() for ring in rings[1:]])
            if len(result.nodes) > limits.nodes:
                raise SkeletonBudgetExceeded('Skeleton node budget exceeded')
            nodes = np.array([[node.position.x, node.position.y] for node in result.nodes])
            distances = np.array([node.time for node in result.nodes])
            faces = tuple(tuple(face[:-1] if face[0] == face[-1] else face) for face in result.get_faces())
        except SkeletonBudgetExceeded:
            raise
        except (RuntimeError, ArithmeticError) as error:
            raise ValueError('Skeleton backend rejected the input: '+str(error)) from error
    finally:
        algorithm.set_global_algorithm_tracer(previous); _TRACER_LOCK.release()
    return nodes, distances, faces, tracer.steps

def native_data(local, rings, boundaries, limits):
    if local.interiors:
        from .skeleton_graph import graph_data
        data, _ = graph_data(local, rings, limits.nodes)
        return data, face_boundaries(data[0], data[2], boundaries)
    from .skeleton_native import partition
    nodes, faces = partition(local, rings, limits.nodes)
    owners = face_boundaries(nodes, faces, boundaries); incident = [[] for _ in nodes]
    for face, (_, gradient, intercept) in zip(faces, owners, strict=True):
        for index in face:
            incident[index].append(nodes[index]@gradient+intercept)
    original = {tuple(point) for ring in rings for point in ring}
    distances = np.array([0. if tuple(point) in original else np.mean(heights)
                          for point, heights in zip(nodes, incident, strict=True)])
    return (nodes, distances, faces, None), owners

def prepare_hip(polygon, method='auto', limits=_DEFAULT_LIMITS):
    """Prepare immutable facets; lifting never repeats skeleton construction.

    Auto tries strict native ownership first, then Python if native validation
    rejects it. Rectangles avoid both backends. Python event limits do not
    measure native events; native deadlines are checked after the call. Calls
    belong in cancellable workers, not a frame. Sources never get simplified.
    Contour selects the independent bounded GEOS-based roof reference and never
    calls either skeleton backend. Its native port is a separate integration.
    """
    if method not in ('auto', 'skeleton', 'rectangle', 'contour') or not isinstance(limits, SkeletonLimits):
        raise ValueError('Unknown hip planning method or limits')
    if method == 'contour':
        from .roof_partition import prepare
        return prepare(polygon, limits=limits)
    began = clock.perf_counter(); origin, local, rings, boundaries = input_data(polygon, limits)
    if method == 'rectangle' or method == 'auto' and rectangular(rings):
        return finish(origin, local, boundaries, rectangle_data(rings), 'rectangle', limits, began)
    fallback = None
    if method == 'auto':
        try:
            data, owners = native_data(local, rings, boundaries, limits)
            return finish(origin, local, boundaries, data, 'native', limits, began, owners=owners)
        except ValueError as error:
            fallback = str(error)
    if clock.perf_counter()-began > limits.seconds:
        raise SkeletonBudgetExceeded('No cooperative time budget remains for the Python solver')
    data = skeleton_data(rings, limits, began)
    return finish(origin, local, boundaries, data, 'skeleton', limits, began, fallback)
