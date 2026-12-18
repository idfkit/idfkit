"""Straight skeleton of a simple polygon, truncated at an offset depth.

Private helper of [idfkit.zoning][] (``ZoningScheme.CORE_PERIMETER``).

Every edge of the polygon moves inward at unit speed, parallel to itself.  The
moving boundary, the *wavefront*, is the mitred inward offset; its vertices
trace the *straight skeleton* (Aichholzer, Aurenhammer, Alberts and Gärtner,
1995).  The region an edge sweeps before its part of the wavefront vanishes is
that edge's *face*.  The faces tile the polygon, and two faces meet along whole
skeleton arcs, so cutting them at time ``depth`` gives:

* one perimeter zone per polygon edge: the edge's face, up to ``depth``;
* one core per wavefront component still alive at ``depth``.

The wavefront changes shape at *events*: an *edge event*, when a wavefront edge
shrinks to nothing (a wing narrower than ``2 * depth`` collapses), and a *split
event*, when a vertex runs into a non-adjacent edge and the wavefront splits in
two (an H whose connector is narrower than ``2 * depth``).

The simulation is kinetic, as in Felkel and Obdržálek (1998): find the time of
the next event, move every vertex there and update the wavefront.  The update is
geometric rather than a case analysis per event type, which is where the
degenerate cases of the straight skeleton live (simultaneous events, a vertex
meeting a vertex, parallel edges colliding along a segment).  At the event time:

1. vertices closer than ``tol`` are merged into one skeleton node;
2. a vertex closer than ``tol`` to a non-adjacent edge is inserted into it;
3. each loop of the wavefront through a repeated node is cut off as its own
   polygon, and a loop with no area (a collapsed wing, a spike, the overlap of
   two colliding edges) is closed off and dropped.

Snapping to ``tol`` treats events less than about ``tol`` apart as one event.
The result is checked by construction, not by trust: every face must be a
closed chain of nodes, and every directed edge of every face, apart from the
polygon's own edges, must be matched by the same edge reversed in another face
or core.  Together with every face and core being simple and counter-clockwise,
which the caller checks, that proves an exact tiling (the winding numbers sum to
the polygon's), and it is what EnergyPlus needs to pair interior walls.  Anything
else raises `SkeletonError`, and the caller falls back.
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from dataclasses import dataclass

from .geometry import _point_segment_distance, line_intersect_2d  # pyright: ignore[reportPrivateUsage]

Point = tuple[float, float]


class SkeletonError(Exception):
    """The wavefront reached a configuration this module does not resolve."""


@dataclass(frozen=True)
class TruncatedSkeleton:
    """Faces of a straight skeleton cut at an offset depth, and the cores left inside.

    Attributes:
        faces: One counter-clockwise polygon per polygon edge ``i``, starting
            with that edge's two vertices.
        cores: Counter-clockwise polygons of the wavefront at ``depth``, ordered
            by the lowest polygon-edge index on each one's boundary, each
            starting where its edge of that index starts.
    """

    faces: list[list[Point]]
    cores: list[list[Point]]


@dataclass(frozen=True)
class _Corner:
    """A wavefront vertex between polygon edges *e_in* and *e_out*, leaving *node* at time *t0*."""

    e_in: int
    e_out: int
    node: int
    t0: float
    vx: float
    vy: float


@dataclass(frozen=True)
class _Fresh:
    """A wavefront vertex an event created at *node*, between polygon edges *e_in* and *e_out*."""

    node: int
    e_in: int
    e_out: int


# A vertex of the wavefront being rebuilt at an event: an unchanged corner, or a fresh one.
_Slot = _Corner | _Fresh


def _box(p: Point, q: Point, pad: float) -> tuple[float, float, float, float]:
    """Bounding box of the segment *p*-*q*, grown by *pad* on every side."""
    return (min(p[0], q[0]) - pad, min(p[1], q[1]) - pad, max(p[0], q[0]) + pad, max(p[1], q[1]) + pad)


def _signed_area(pts: list[Point]) -> float:
    n = len(pts)
    return sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n)) / 2.0


class _Wavefront:
    """Kinetic simulation of the wavefront of one simple counter-clockwise polygon."""

    def __init__(self, polygon: list[Point], tol: float) -> None:
        n = len(polygon)
        self.n = n
        self.tol = tol
        self.nodes: list[Point] = list(polygon)
        self.dirs: list[Point] = []
        self.normals: list[Point] = []
        self.offsets: list[float] = []
        for i in range(n):
            (x1, y1), (x2, y2) = polygon[i], polygon[(i + 1) % n]
            length = math.hypot(x2 - x1, y2 - y1)
            if length < tol:
                msg = f"edge {i} is shorter than {tol}"
                raise SkeletonError(msg)
            ux, uy = (x2 - x1) / length, (y2 - y1) / length
            self.dirs.append((ux, uy))
            self.normals.append((-uy, ux))  # inward: left of travel
            self.offsets.append(-uy * x1 + ux * y1)
        # Skeleton arcs (from node, to node, edge before, edge after) and the extra directed
        # boundary edges of faces: wavefront edges at depth, and those of collapsed loops.
        self.arcs: list[tuple[int, int, int, int]] = []
        self.closures: list[tuple[int, int, int]] = []
        self.components: list[list[_Corner]] = [[self._corner((i - 1) % n, i, i, 0.0) for i in range(n)]]
        self.t = 0.0

    # -- primitives ------------------------------------------------------------------------

    def _corner(self, e_in: int, e_out: int, node: int, t0: float) -> _Corner:
        # The vertex stays on both edges' offset lines, n . x = c + t, so its velocity v has
        # n_in . v = n_out . v = 1, which (n_in + n_out) / (1 + n_in . n_out) satisfies.
        (ax, ay), (bx, by) = self.normals[e_in], self.normals[e_out]
        denom = 1.0 + ax * bx + ay * by
        if denom < 1e-9:
            msg = f"edges {e_in} and {e_out} meet head-on"
            raise SkeletonError(msg)
        return _Corner(e_in, e_out, node, t0, (ax + bx) / denom, (ay + by) / denom)

    def _pos(self, c: _Corner, t: float) -> Point:
        """Where corner *c* is at time *t*: where its two edges' offset lines cross.

        This is the arithmetic of a plain mitred inset, operation for operation, so
        an offset with no event before *t* comes out bit for bit as that inset.
        Between collinear edges the corner moves straight in from its node.
        """
        a1, a2 = self._offset(c.e_in, t)
        b1, b2 = self._offset(c.e_out, t)
        p = line_intersect_2d(a1, a2, b1, b2)
        if p is not None:
            return p
        (x, y), (nx, ny) = self.nodes[c.node], self.normals[c.e_out]
        return (x + nx * (t - c.t0), y + ny * (t - c.t0))

    def _offset(self, e: int, t: float) -> tuple[Point, Point]:
        """Edge *e* moved inward by *t*."""
        (x1, y1), (x2, y2) = self.nodes[e], self.nodes[(e + 1) % self.n]  # the polygon's own vertices
        nx, ny = self.normals[e]
        return (x1 + nx * t, y1 + ny * t), (x2 + nx * t, y2 + ny * t)

    def _node(self, p: Point) -> int:
        """The node at *p*: an existing one closer than ``tol``, or a new one."""
        for k in range(self.n, len(self.nodes)):
            if math.dist(self.nodes[k], p) < self.tol:
                return k
        self.nodes.append(p)
        return len(self.nodes) - 1

    def _end(self, c: _Corner, node: int) -> None:
        if c.node != node:
            self.arcs.append((c.node, node, c.e_in, c.e_out))

    # -- events ----------------------------------------------------------------------------

    def _next_event(self, cs: list[_Corner]) -> float:
        """Time of the next edge or split event in component *cs* (``inf`` if none).

        Corners start where `_pos` puts them now and move on at their velocity.
        """
        t, m, best, tol = self.t, len(cs), math.inf, self.tol
        pos = [self._pos(c, t) for c in cs]
        edges = [(self.normals[c.e_out], self.dirs[c.e_out], self.offsets[c.e_out]) for c in cs]
        for k in range(m):  # edge events: an edge's length, linear in time, reaches zero
            a, b, kb = cs[k], cs[(k + 1) % m], (k + 1) % m
            ux, uy = edges[k][1]
            length = ux * (pos[kb][0] - pos[k][0]) + uy * (pos[kb][1] - pos[k][1])
            rate = ux * (b.vx - a.vx) + uy * (b.vy - a.vy)
            if rate < -1e-12:
                best = min(best, t + max(length, 0.0) / -rate)
        for r in range(m):  # split events: a vertex reaches a non-adjacent edge within its extent
            c, (px, py) = cs[r], pos[r]
            for k in range(m):
                kb = (k + 1) % m
                if r in (k, kb):
                    continue
                (nx, ny), (ux, uy), offset = edges[k]
                gap = nx * px + ny * py - offset - t
                closing = 1.0 - (nx * c.vx + ny * c.vy)
                if closing <= 1e-12 or gap < -tol:
                    continue
                tau = t + max(gap, 0.0) / closing
                if tau >= best:
                    continue
                dt, a, b = tau - t, cs[k], cs[kb]
                ax, ay = pos[k][0] + a.vx * dt, pos[k][1] + a.vy * dt
                bx, by = pos[kb][0] + b.vx * dt, pos[kb][1] + b.vy * dt
                along = ux * (px + c.vx * dt - ax) + uy * (py + c.vy * dt - ay)
                if -tol / 2 <= along <= ux * (bx - ax) + uy * (by - ay) + tol / 2:
                    best = tau
        return best

    def _clean(self, cs: list[_Corner], t: float) -> list[list[_Corner]] | None:
        """Resolve every event of component *cs* at time *t*; ``None`` if there is none."""
        pos = [self._pos(c, t) for c in cs]
        label = _cluster(pos, self.tol)
        touches = self._touches(cs, pos, label)
        sizes = Counter(label)
        involved = {i for i in range(len(cs)) if sizes[label[i]] > 1}
        involved |= {i for hits in touches.values() for _, i in hits}
        if not involved:
            return None

        node_of: dict[int, int] = {}
        for i in sorted(involved):
            if i not in node_of:
                group = [j for j in range(len(cs)) if label[j] == label[i]]
                centre = (sum(pos[j][0] for j in group) / len(group), sum(pos[j][1] for j in group) / len(group))
                node = self._node(centre)
                node_of.update(dict.fromkeys(group, node))
            self._end(cs[i], node_of[i])

        slots: list[_Slot] = []
        for k, c in enumerate(cs):
            slots.append(_Fresh(node_of[k], c.e_in, c.e_out) if k in involved else c)
            slots += [_Fresh(node_of[i], c.e_out, c.e_out) for _, i in sorted(touches.get(k, []))]
        return self._rebuild(slots, t)

    def _touches(self, cs: list[_Corner], pos: list[Point], label: list[int]) -> dict[int, list[tuple[float, int]]]:
        """Vertices closer than ``tol`` to an edge they are not an end of: ``{edge: [(along, vertex)]}``."""
        m, tol = len(cs), self.tol
        boxes = [_box(pos[k], pos[(k + 1) % m], tol) for k in range(m)]
        touches: dict[int, list[tuple[float, int]]] = {}
        for i in range(m):
            x, y = pos[i]
            for k in range(m):
                kb = (k + 1) % m
                x0, y0, x1, y1 = boxes[k]
                if not (x0 <= x <= x1 and y0 <= y <= y1) or label[i] in (label[k], label[kb]):
                    continue
                if _point_segment_distance(pos[i], pos[k], pos[kb]) >= tol:
                    continue
                ux, uy = self.dirs[cs[k].e_out]
                touches.setdefault(k, []).append((ux * (pos[i][0] - pos[k][0]) + uy * (pos[i][1] - pos[k][1]), i))
        return touches

    def _rebuild(self, slots: list[_Slot], t: float) -> list[list[_Corner]]:
        """The wavefront components the rebuilt vertex cycle *slots* falls into at time *t*."""
        tol = self.tol
        result: list[list[_Corner]] = []
        for loop in _split_loops(_merge_runs(slots)):
            loop = _drop_pass_through(loop)
            pts = [self.nodes[s.node] if isinstance(s, _Fresh) else self._pos(s, t) for s in loop]
            area = _signed_area(pts) if len(loop) >= 3 else 0.0
            if area < -tol * tol:
                msg = f"the wavefront turned inside out at t={t:g}"
                raise SkeletonError(msg)
            if area <= tol * tol:
                self._close_loop(loop, t)
                continue
            result.append([s if isinstance(s, _Corner) else self._corner(s.e_in, s.e_out, s.node, t) for s in loop])
        return result

    def _close_loop(self, loop: list[_Slot], t: float) -> None:
        """Drop a loop with no area, closing the faces of its edges along it.

        Its edges overlap in pairs, so each is cut at every node of the loop it
        passes through: then the faces on its two sides get exactly reversed edges.
        """
        ids: list[int] = []
        for s in loop:
            if isinstance(s, _Fresh):
                ids.append(s.node)
            else:
                node = self._node(self._pos(s, t))
                self._end(s, node)
                ids.append(node)
        k, on_loop = len(ids), set(ids)
        for a in range(k):
            start, end = ids[(a + 1) % k], ids[a]  # the face runs against the wavefront
            if start == end:
                continue
            p, q = self.nodes[start], self.nodes[end]
            length = math.dist(p, q)
            inner = sorted(
                (along, v)
                for v in on_loop - {start, end}
                if _point_segment_distance(self.nodes[v], p, q) < self.tol
                and 0 < (along := math.dist(p, self.nodes[v])) < length
            )
            chain = [start, *(v for _, v in inner), end]
            self.closures += [(loop[a].e_out, x, y) for x, y in itertools.pairwise(chain)]

    # -- driver ----------------------------------------------------------------------------

    def _settle(self, t: float) -> bool:
        """Resolve all events at time *t*; whether anything changed."""
        changed = False
        for _ in range(4 * self.n + 8):
            stepped = False
            components: list[list[_Corner]] = []
            for cs in self.components:
                cleaned = self._clean(cs, t)
                if cleaned is None:
                    components.append(cs)
                else:
                    components.extend(cleaned)
                    stepped = True
            self.components = components
            if not stepped:
                return changed
            changed = True
        msg = f"events at t={t:g} did not settle"
        raise SkeletonError(msg)

    def run(self, depth: float) -> TruncatedSkeleton:
        for _ in range(8 * self.n + 16):
            tau = min((self._next_event(cs) for cs in self.components), default=math.inf)
            if tau >= depth:
                break
            if not self._settle(tau) and tau <= self.t:
                msg = f"no progress at t={tau:g}"
                raise SkeletonError(msg)
            self.t = tau
        else:
            msg = "too many events"
            raise SkeletonError(msg)
        self._settle(depth)
        self.t = depth

        cores: list[list[int]] = []
        core_edges: list[int] = []
        for cs in self.components:
            first = min(range(len(cs)), key=lambda k: cs[k].e_out)  # start where its first edge starts
            cs = cs[first:] + cs[:first]
            ids = [self._node(self._pos(c, depth)) for c in cs]
            for c, node in zip(cs, ids, strict=True):
                self._end(c, node)
            for a in range(len(cs)):
                self.closures.append((cs[a].e_out, ids[(a + 1) % len(cs)], ids[a]))
            cores.append(ids)
            core_edges.append(cs[0].e_out)
        faces = self._faces()
        _check_tiling(faces, cores, self.n)
        order = sorted(range(len(cores)), key=core_edges.__getitem__)
        return TruncatedSkeleton(
            faces=[[self.nodes[v] for v in f] for f in faces],
            cores=[[self.nodes[v] for v in cores[k]] for k in order],
        )

    def _faces(self) -> list[list[int]]:
        """Chain each edge's face out of its directed boundary edges."""
        n = self.n
        edges: list[list[tuple[int, int]]] = [[(i, (i + 1) % n)] for i in range(n)]
        for x, y, e_in, e_out in self.arcs:
            edges[e_in].append((x, y))
            edges[e_out].append((y, x))
        for e, x, y in self.closures:
            edges[e].append((x, y))
        return [_chain(i, face_edges) for i, face_edges in enumerate(edges)]


def _chain(i: int, face_edges: list[tuple[int, int]]) -> list[int]:
    """Face *i* as a node loop from its directed boundary edges, starting at node *i*."""
    # A face crossing its own boundary both ways has a zero-width slit: drop it.
    pending = list(face_edges)
    for x, y in face_edges:
        if (x, y) in pending and (y, x) in pending:
            pending.remove((x, y))
            pending.remove((y, x))
    succ: dict[int, int] = {}
    for x, y in pending:
        if x in succ:
            msg = f"face {i} passes node {x} twice"
            raise SkeletonError(msg)
        succ[x] = y
    face = [i]
    while succ.get(face[-1], i) != i and len(face) <= len(succ):
        face.append(succ[face[-1]])
    if len(face) != len(succ) or succ.get(face[-1]) != i:
        msg = f"face {i} is not one closed loop"
        raise SkeletonError(msg)
    return face


def _cluster(points: list[Point], tol: float) -> list[int]:
    """Label each point with the lowest index of the points it is chained to by gaps under *tol*."""
    label = list(range(len(points)))
    for i in range(len(points)):
        for j in range(i):
            if label[i] != label[j] and math.dist(points[i], points[j]) < tol:
                old, new = max(label[i], label[j]), min(label[i], label[j])
                label = [new if v == old else v for v in label]
    return label


def _merge_runs(slots: list[_Slot]) -> list[_Slot]:
    """Merge consecutive slots at one node (a wavefront edge that shrank to nothing)."""
    out: list[_Slot] = []
    for s in slots:
        prev = out[-1] if out else None
        if isinstance(s, _Fresh) and isinstance(prev, _Fresh) and prev.node == s.node:
            out[-1] = _Fresh(s.node, prev.e_in, s.e_out)
        else:
            out.append(s)
    while len(out) > 1:
        first, last = out[0], out[-1]
        if not (isinstance(first, _Fresh) and isinstance(last, _Fresh) and first.node == last.node):
            break
        out.pop()
        out[0] = _Fresh(last.node, last.e_in, first.e_out)
    return out


def _split_loops(slots: list[_Slot]) -> list[list[_Slot]]:
    """Cut a closed wavefront that passes a node twice into the loops between the visits."""
    seen: dict[int, int] = {}
    for j, s in enumerate(slots):
        if not isinstance(s, _Fresh):
            continue
        i = seen.get(s.node)
        if i is not None:
            first = [_Fresh(s.node, s.e_in, slots[i].e_out), *slots[i + 1 : j]]
            second = [_Fresh(s.node, slots[i].e_in, s.e_out), *slots[j + 1 :], *slots[:i]]
            return _split_loops(_merge_runs(first)) + _split_loops(_merge_runs(second))
        seen[s.node] = j
    return [slots]


def _drop_pass_through(loop: list[_Slot]) -> list[_Slot]:
    """Remove nodes with the same edge on both sides: the edge runs straight through them."""
    while True:
        kept = _merge_runs([s for s in loop if not (isinstance(s, _Fresh) and s.e_in == s.e_out)])
        if len(kept) == len(loop):
            return kept
        loop = kept


def _check_tiling(faces: list[list[int]], cores: list[list[int]], n: int) -> None:
    """Raise unless the faces and cores tile the polygon with exactly paired shared edges.

    Every directed edge other than the polygon's own ``(i, i + 1)`` must be met
    by its reverse exactly once, so the shared boundaries cancel and the
    winding numbers of the pieces sum to the polygon's.
    """
    count: dict[tuple[int, int], int] = {}
    for loop in [*faces, *cores]:
        if len(loop) < 3 or len(set(loop)) != len(loop):
            msg = "a zone has fewer than three distinct vertices"
            raise SkeletonError(msg)
        for a in range(len(loop)):
            key = (loop[a], loop[(a + 1) % len(loop)])
            count[key] = count.get(key, 0) + 1
    outer = {(i, (i + 1) % n) for i in range(n)}
    for (x, y), k in count.items():
        reverse = count.get((y, x), 0)
        if k != 1 or reverse != (0 if (x, y) in outer else 1):
            msg = f"edge {x}->{y} is not paired"
            raise SkeletonError(msg)


def truncated_skeleton(polygon: list[Point], depth: float, tol: float) -> TruncatedSkeleton:
    """Faces of the straight skeleton of *polygon* cut at offset *depth*, and the cores inside.

    *polygon* must be simple, counter-clockwise and have at least three
    vertices.  Points closer than *tol* are merged.

    Raises:
        SkeletonError: If the wavefront reaches a configuration this module
            does not resolve, or the result fails the tiling check.
    """
    if len(polygon) < 3:
        msg = "a polygon needs at least three vertices"
        raise SkeletonError(msg)
    return _Wavefront(polygon, tol).run(depth)
