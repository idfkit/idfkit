"""Tests for the straight-skeleton helper behind CORE_PERIMETER zoning."""

from __future__ import annotations

import pytest

from idfkit._straight_skeleton import (  # pyright: ignore[reportPrivateUsage]
    SkeletonError,
    _check_tiling,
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
