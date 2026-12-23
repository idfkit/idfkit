"""Tests for the straight-skeleton helper behind CORE_PERIMETER zoning."""

from __future__ import annotations

import pytest

from idfkit._straight_skeleton import (  # pyright: ignore[reportPrivateUsage]
    SkeletonError,
    _chain,
    _check_tiling,
    _Corner,
    _Fresh,
    _Wavefront,
    truncated_skeleton,
)

_SQUARE = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]


def test_square_before_its_center_has_one_core() -> None:
    skeleton = truncated_skeleton(_SQUARE, 2, 1e-3)
    assert skeleton.cores == [[(2.0, 2.0), (8.0, 2.0), (8.0, 8.0), (2.0, 8.0)]]
    assert skeleton.faces[0] == [(0.0, 0.0), (10.0, 0.0), (8.0, 2.0), (2.0, 2.0)]


def test_square_past_its_center_is_four_triangles() -> None:
    skeleton = truncated_skeleton(_SQUARE, 6, 1e-3)
    assert skeleton.cores == []
    assert skeleton.faces == [
        [(0.0, 0.0), (10.0, 0.0), (5.0, 5.0)],
        [(10.0, 0.0), (10.0, 10.0), (5.0, 5.0)],
        [(10.0, 10.0), (0.0, 10.0), (5.0, 5.0)],
        [(0.0, 10.0), (0.0, 0.0), (5.0, 5.0)],
    ]


def test_edge_shorter_than_tolerance_raises() -> None:
    with pytest.raises(SkeletonError, match="shorter than"):
        truncated_skeleton([(0.0, 0.0), (10.0, 0.0), (10.0, 0.0005), (0.0, 10.0)], 1, 1e-3)


def test_edges_meeting_head_on_raise() -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    wavefront.normals.append((0.0, -1.0))  # an edge running against edge 0
    with pytest.raises(SkeletonError, match="head-on"):
        wavefront._corner(0, 4, 0, 0.0)  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    ("faces", "cores", "match"),
    [
        pytest.param([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0]], [], "three distinct", id="two-vertex-face"),
        pytest.param([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 5]], [], "not paired", id="unpaired-edge"),
        pytest.param([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4], [1, 0, 5]], [], "not paired", id="outer-reversed"),
    ],
)
def test_tiling_check_rejects(faces: list[list[int]], cores: list[list[int]], match: str) -> None:
    with pytest.raises(SkeletonError, match=match):
        _check_tiling(faces, cores, 4)


def test_tiling_check_accepts_a_tiling() -> None:
    _check_tiling([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]], [], 4)


def test_face_through_a_node_twice_raises() -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    wavefront.closures += [(0, 1, 2), (0, 1, 3)]
    with pytest.raises(SkeletonError, match="passes node 1 twice"):
        wavefront._faces()  # pyright: ignore[reportPrivateUsage]


def test_open_face_raises() -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    wavefront.closures.append((0, 1, 2))
    with pytest.raises(SkeletonError, match="not one closed loop"):
        wavefront._faces()  # pyright: ignore[reportPrivateUsage]


def test_fewer_than_three_vertices_raise() -> None:
    with pytest.raises(SkeletonError, match="three vertices"):
        truncated_skeleton([(0.0, 0.0), (1.0, 0.0)], 1, 1e-3)


def test_slit_in_a_face_is_dropped() -> None:
    """A face that runs to a node and straight back has a zero-width slit, which chaining removes."""
    assert _chain(0, [(0, 1), (1, 2), (2, 0), (1, 5), (5, 1)]) == [0, 1, 2]


def test_inside_out_loop_raises() -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    clockwise: list[_Corner | _Fresh] = list(reversed(wavefront.components[0]))
    with pytest.raises(SkeletonError, match="inside out"):
        wavefront._rebuild(clockwise, 0.0)  # pyright: ignore[reportPrivateUsage]


def test_collapsed_loop_with_unmoved_corners_closes_their_faces() -> None:
    """A loop dropped with corners no event touched ends their arcs at new nodes and closes both faces."""
    wavefront = _Wavefront(_SQUARE, 1e-3)
    a, b = wavefront.components[0][:2]
    wavefront._close_loop([a, b, _Fresh(0, 3, 3)], 1.0)  # pyright: ignore[reportPrivateUsage]
    assert len(wavefront.arcs) == 2
    assert wavefront.closures


def test_events_that_never_settle_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    monkeypatch.setattr(wavefront, "_clean", lambda cs, t: [cs])
    with pytest.raises(SkeletonError, match="did not settle"):
        wavefront.run(1)


def test_an_event_that_changes_nothing_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    monkeypatch.setattr(wavefront, "_next_event", lambda cs: 0.0)
    with pytest.raises(SkeletonError, match="no progress"):
        wavefront.run(1)


def test_endless_events_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    monkeypatch.setattr(wavefront, "_next_event", lambda cs: wavefront.t + 1e-6)
    monkeypatch.setattr(wavefront, "_settle", lambda t: True)
    with pytest.raises(SkeletonError, match="too many events"):
        wavefront.run(1)


def test_collapsed_loop_at_one_node_closes_nothing() -> None:
    wavefront = _Wavefront(_SQUARE, 1e-3)
    wavefront._close_loop([_Fresh(0, 3, 0), _Fresh(0, 0, 3)], 1.0)  # pyright: ignore[reportPrivateUsage]
    assert wavefront.closures == []
