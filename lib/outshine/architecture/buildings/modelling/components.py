"""CGA face component selection, exclusion, connected groups and inherited shape metadata."""

from collections import deque
from dataclasses import dataclass

from .component_geometry import component_shape
from .component_surface import Surface
from .selectors import select
from .shape_data import CompInfo


@dataclass(frozen=True)
class Branch:
    selector: object='all'
    operator: str=':'

    def __post_init__(self):
        if self.operator not in (':','=','=:'):raise ValueError('A component operator must be :, = or =:')


def connected(surface,indices):
    remaining=set(indices);groups=[]
    for first in indices:
        if first not in remaining:continue
        remaining.remove(first);pending=deque([first]);found=[]
        while pending:
            current=pending.popleft();found.append(current)
            neighbours=sorted(surface.neighbours[current]&remaining)
            remaining.difference_update(neighbours);pending.extend(neighbours)
        groups.append(tuple(sorted(found)))
    return tuple(groups)


def split_components(shape,component,branches,alignment):
    if component not in ('f','e','fe','v','fv','g','m','h'):raise ValueError('Unknown component kind')
    if alignment not in ('zUp','noAlign'):raise ValueError('Unknown component scope alignment')
    branches=branches or (Branch(),)
    if any(not isinstance(branch,Branch) for branch in branches):raise ValueError('Component rules require Branch objects')
    if component=='f':surface=Surface(shape);count=len(surface.faces);constructor=component_shape
    elif component in ('g','m','h'):
        from .group_components import GroupSet, group_shape
        surface=GroupSet(shape,component);count=len(surface.records);constructor=group_shape
    else:
        from .wire_components import WireSet, wire_component_shape
        surface=WireSet(shape,component);count=len(surface.records);constructor=wire_component_shape
    queries=tuple(surface.query(i) for i in range(count));remaining=set(range(len(queries)));products=[]
    for branch in branches:
        selector=select(branch.selector)
        indices=tuple(i for i in range(len(queries)) if i in remaining and selector(queries[i]));remaining.difference_update(indices)
        if not indices:continue
        groups=tuple((i,) for i in indices) if branch.operator==':' else (indices,) if branch.operator=='=' else connected(surface,indices)
        products.extend(constructor(surface,group,alignment,CompInfo(selector.name,index,len(groups),group,component)) for index,group in enumerate(groups))
    return tuple(products)
