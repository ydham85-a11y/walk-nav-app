"""scoring.py 핵심 로직 단위 테스트.

실행:
    cd projects/walk-nav-app/backend
    python -m pytest test_scoring.py -v
"""

from __future__ import annotations

import math

import pytest

import scoring
from osm_client import build_demo_routes as _demo_routes
from scoring import (
    DEFAULT_WEIGHTS,
    DIMENSIONS,
    ElevationSample,
    Route,
    Segment,
    arterial_quality,
    compute_elevation_stats,
    describe_basis,
    dimension_scores,
    gentle_score_from_stats,
    park_quality,
    rank_routes,
    resolve_weights,
    route_metrics,
    score_route,
    segment_slopes,
    walk_quality,
    weights_from_options,
    weighted_score,
)


# ── 테스트용 경로 구성 도우미 ─────────────────────────────────────────
def make_route(segments: list[Segment], profile: list[tuple[float, float]] | None = None, rid: str = "t") -> Route:
    elevation = [ElevationSample(dist_m=d, elev_m=e) for d, e in (profile or [])]
    return Route(id=rid, name="테스트 경로", summary="", segments=segments, elevation=elevation)


def seg(**kwargs) -> Segment:
    base = dict(id="s", name="구간", length_m=100.0)
    base.update(kwargs)
    return Segment(**base)


# ── 가중치 ────────────────────────────────────────────────────────────
def test_resolve_weights_defaults_when_none_or_zero():
    assert resolve_weights(None) == DEFAULT_WEIGHTS
    assert resolve_weights({"walk": 0, "arterial": 0, "gentle": 0, "park": 0}) == DEFAULT_WEIGHTS


def test_resolve_weights_rejects_negative_and_unknown():
    with pytest.raises(ValueError):
        resolve_weights({"walk": -1})
    with pytest.raises(ValueError):
        resolve_weights({"walk": 1, "teleport": 1})
    with pytest.raises(ValueError):
        resolve_weights({"walk": float("nan")})


def test_resolve_weights_allows_partial_keys():
    w = resolve_weights({"walk": 2.0})
    assert w == {"walk": 2.0, "arterial": 0.0, "gentle": 0.0, "park": 0.0}


def test_weights_from_options():
    # 아무것도 안 켜면 기본 균형 가중치
    assert weights_from_options({k: False for k in DIMENSIONS}) == DEFAULT_WEIGHTS
    assert weights_from_options(None) == DEFAULT_WEIGHTS
    # 켜진 옵션만 기본 가중치로 반영
    w = weights_from_options({"walk": True, "arterial": False, "gentle": True, "park": False})
    assert w == {"walk": 0.35, "gentle": 0.30}
    assert set(w) == {"walk", "gentle"}


# ── 세그먼트 품질 ─────────────────────────────────────────────────────
def test_walk_quality_prefers_pedestrian_only_and_sidewalks():
    pedestrian = seg(highway="pedestrian")
    separated = seg(highway="primary", sidewalk="both", lanes=4, width_m=2.8)
    one_side = seg(highway="residential", sidewalk="left")
    no_sidewalk = seg(highway="service", sidewalk="no", lanes=1)
    footway = seg(highway="footway")
    steps = seg(highway="steps", has_stairs=True)

    assert walk_quality(footway) == 1.0
    assert walk_quality(pedestrian) == 1.0
    assert walk_quality(separated) == pytest.approx(0.95, abs=0.02)  # 넓은 보도 보정 +0.03
    assert walk_quality(one_side) == pytest.approx(0.80, abs=0.01)
    assert walk_quality(no_sidewalk) == pytest.approx(0.08, abs=0.01)
    assert walk_quality(steps) == pytest.approx(0.85, abs=0.01)
    assert walk_quality(footway) > walk_quality(separated) > walk_quality(one_side) > walk_quality(no_sidewalk)


def test_walk_quality_penalizes_narrow_sidewalk():
    normal = seg(highway="residential", sidewalk="both", width_m=1.8)
    narrow = seg(highway="residential", sidewalk="both", width_m=0.9)
    assert walk_quality(narrow) < walk_quality(normal)


def test_arterial_quality_requires_two_lanes_and_sidewalk():
    four_lane = seg(highway="primary", lanes=4, sidewalk="both")
    two_lane = seg(highway="tertiary", lanes=2, sidewalk="left")
    one_lane = seg(highway="residential", lanes=1, sidewalk="both")
    no_lanes_tag = seg(highway="primary", lanes=None, sidewalk="both")
    big_road_no_sidewalk = seg(highway="primary", lanes=6, sidewalk="no")
    footway = seg(highway="footway")
    park_path = seg(highway="path", lanes=4, sidewalk="both", is_park=True)

    assert arterial_quality(four_lane) == 1.0
    assert arterial_quality(two_lane) == pytest.approx(0.8)
    assert arterial_quality(one_lane) == 0.0
    assert arterial_quality(no_lanes_tag) == 0.0
    assert arterial_quality(big_road_no_sidewalk) == 0.0
    assert arterial_quality(footway) == 0.0
    assert arterial_quality(park_path) == 0.0


def test_park_quality():
    assert park_quality(seg(is_park=True)) == 1.0
    assert park_quality(seg(shaded=True)) == 0.5
    assert park_quality(seg(shaded=True, is_park=True)) == 1.0
    assert park_quality(seg()) == 0.0


# ── 고도·경사 계산 ────────────────────────────────────────────────────
def test_elevation_stats_gain_loss_and_max_slope():
    # 0m 10m → 100m 14m (+4%, 상승 4) → 200m 11m (−3%, 하강 3) → 300m 20m (+9%, 상승 9)
    profile = [
        ElevationSample(0, 10),
        ElevationSample(100, 14),
        ElevationSample(200, 11),
        ElevationSample(300, 20),
    ]
    st = compute_elevation_stats(profile)
    assert st.gain_m == pytest.approx(13.0)
    assert st.loss_m == pytest.approx(3.0)
    assert st.min_m == 10.0
    assert st.max_m == 20.0
    assert st.max_slope_pct == pytest.approx(9.0, abs=0.05)
    # 6% 초과 구간은 마지막 100m 뿐 → 1/3
    assert st.steep_fraction == pytest.approx(1 / 3, abs=0.01)
    assert st.steep_distance_m == pytest.approx(100.0, abs=1.0)
    assert st.gain_per_km == pytest.approx(13.0 / 0.3, abs=0.1)


def test_elevation_stats_handles_empty_and_single_point():
    empty = compute_elevation_stats([])
    assert empty.gain_m == 0 and empty.max_slope_pct == 0
    one = compute_elevation_stats([ElevationSample(0, 42)])
    assert one.min_m == 42 and one.max_m == 42 and one.gain_m == 0


def test_elevation_stats_ignores_unsorted_input():
    profile = [ElevationSample(100, 20), ElevationSample(0, 10)]
    st = compute_elevation_stats(profile)
    assert st.gain_m == pytest.approx(10.0)
    assert st.max_slope_pct == pytest.approx(10.0)


def test_incline_fallback_profile_without_elevation_samples():
    # 고도 프로파일이 없으면 세그먼트 incline 태그로 누적 상승·경사를 계산
    route = make_route(
        [
            seg(id="a", length_m=100, incline=4.0),
            seg(id="b", length_m=100, incline=10.0),
            seg(id="c", length_m=100, incline=0.0),
        ]
    )
    m = route_metrics(route)
    assert m.distance_m == 300.0
    assert m.gain_m == pytest.approx(14.0)
    assert m.max_slope_pct == pytest.approx(10.0)
    assert m.steep_fraction == pytest.approx(100 / 300, abs=0.01)
    assert m.gain_per_km == pytest.approx(14.0 / 0.3, abs=0.1)


def test_segment_slopes_uses_profile_within_segment_range():
    route = make_route(
        [seg(id="a", length_m=100), seg(id="b", length_m=100)],
        profile=[(0, 10), (50, 12.5), (100, 15), (150, 15), (200, 21)],
    )
    slopes = segment_slopes(route, route.elevation)
    assert slopes[0][0] == pytest.approx(5.0, abs=0.1)  # 평균 +5%
    assert slopes[0][1] == pytest.approx(5.0, abs=0.1)  # 최대 5%
    assert slopes[0][2] == pytest.approx(5.0, abs=0.1)  # 상승 5m
    assert slopes[1][0] == pytest.approx(6.0, abs=0.1)  # 평균 +6%
    assert slopes[1][1] == pytest.approx(12.0, abs=0.1)  # 150→200m 구간 12%
    assert slopes[1][2] == pytest.approx(6.0, abs=0.1)


# ── 완만 점수 ─────────────────────────────────────────────────────────
def test_gentle_score_monotonic_in_slope_stairs_and_gain():
    base = gentle_score_from_stats(max_slope_pct=3.0, steep_fraction=0.0, gain_per_km=10.0, stairs_count=0)
    assert base == 100.0
    steeper = gentle_score_from_stats(max_slope_pct=8.0, steep_fraction=0.0, gain_per_km=10.0, stairs_count=0)
    steeper2 = gentle_score_from_stats(max_slope_pct=12.0, steep_fraction=0.0, gain_per_km=10.0, stairs_count=0)
    assert base > steeper > steeper2 > 0
    with_stairs = gentle_score_from_stats(max_slope_pct=3.0, steep_fraction=0.0, gain_per_km=10.0, stairs_count=1)
    assert with_stairs < base
    with_steep = gentle_score_from_stats(max_slope_pct=3.0, steep_fraction=0.2, gain_per_km=10.0, stairs_count=0)
    assert with_steep < base
    with_climb = gentle_score_from_stats(max_slope_pct=3.0, steep_fraction=0.0, gain_per_km=40.0, stairs_count=0)
    assert with_climb < base
    assert 0.0 <= gentle_score_from_stats(30.0, 1.0, 100.0, 10) <= 100.0


def test_gentle_score_extremes_floor_at_zero():
    assert gentle_score_from_stats(30.0, 1.0, 200.0, 10) >= 0.0
    assert gentle_score_from_stats(30.0, 1.0, 200.0, 10) <= 100.0


# ── 가중 점수·순위 ────────────────────────────────────────────────────
def test_weighted_score_matches_manual_average():
    dims = {"walk": 90, "arterial": 80, "gentle": 60, "park": 40}
    weights = {"walk": 0.5, "gentle": 0.5}
    # 가중치 합으로 정규화 → (90*0.5 + 60*0.5)/1 = 75
    assert weighted_score(dims, weights) == pytest.approx(75.0)


def test_zero_weight_equals_default_score():
    route = make_route([seg(highway="footway", length_m=100)], profile=[(0, 10), (100, 14)])
    zero = score_route(route, {"walk": 0, "arterial": 0, "gentle": 0, "park": 0})
    default = score_route(route, None)
    assert zero.score == default.score
    assert zero.weights == DEFAULT_WEIGHTS


def test_score_dimensions_are_bounded_0_100():
    routes = _demo_routes("c1") + _demo_routes("c2") + _demo_routes("c3")
    for route in routes:
        scored = score_route(route)
        for key in DIMENSIONS:
            assert 0.0 <= scored.dimension_scores[key] <= 100.0
        assert 0.0 <= scored.score <= 100.0


def test_rank_routes_assigns_rank_and_recommended():
    ranked = rank_routes(_demo_routes("c1"))
    assert [sr.rank for sr in ranked] == [1, 2, 3]
    assert [sr.recommended for sr in ranked] == [True, False, False]
    scores = [sr.score for sr in ranked]
    assert scores == sorted(scores, reverse=True)


def test_tie_break_prefers_shorter_duration():
    a = Route(id="slow", name="느림", segments=[seg(id="a1", length_m=500, highway="footway")],
              elevation=[ElevationSample(0, 0), ElevationSample(500, 0)])
    b = Route(id="fast", name="빠름", segments=[seg(id="b1", length_m=300, highway="footway")],
              elevation=[ElevationSample(0, 0), ElevationSample(300, 0)])
    ranked = rank_routes([a, b], {"walk": 1})
    assert ranked[0].score == ranked[1].score
    assert ranked[0].route.id == "fast"


# ── 옵션 조합별 1순위 경로 전환 (시안 예시 데이터) ─────────────────────────
@pytest.mark.parametrize(
    "course_id, options, expected_top",
    [
        # c1: 기본·완만·큰길 → 큰길 우회길 / 보행·공원 → 보행로 중심길
        ("c1", None, "c1r1"),
        ("c1", {"gentle": True}, "c1r1"),
        ("c1", {"arterial": True}, "c1r1"),
        ("c1", {"walk": True}, "c1r2"),
        ("c1", {"park": True}, "c1r2"),
        ("c1", {"walk": True, "gentle": True}, "c1r1"),  # 보행만으로는 r2가 앞서지만 완만을 함께 보면 r1 우위
        # c2: 기본·보행·공원 → 공원 관통길 / 큰길·완만 → 큰길 평탄길
        ("c2", None, "c2r1"),
        ("c2", {"walk": True}, "c2r1"),
        ("c2", {"park": True}, "c2r1"),
        ("c2", {"arterial": True}, "c2r2"),
        ("c2", {"gentle": True}, "c2r2"),
        ("c2", {"arterial": True, "gentle": True}, "c2r2"),
        # c3: 기본·보행·공원 → 청계천 보행전용로 / 큰길·완만 → 종로 큰길
        ("c3", None, "c3r1"),
        ("c3", {"walk": True}, "c3r1"),
        ("c3", {"park": True}, "c3r1"),
        ("c3", {"arterial": True}, "c3r2"),
        ("c3", {"gentle": True}, "c3r2"),
        ("c3", {"arterial": True, "gentle": True}, "c3r2"),
    ],
)
def test_option_combination_switches_top_route(course_id, options, expected_top):
    routes = _demo_routes(course_id)
    weights = weights_from_options(options) if options else None
    ranked = rank_routes(routes, weights)
    assert len(ranked) == 3
    assert ranked[0].route.id == expected_top
    assert ranked[0].recommended is True


def test_custom_continuous_weights_shift_winner():
    routes = _demo_routes("c3")
    # 큰길 비중을 최대로 → 종로 큰길
    big = rank_routes(routes, {"walk": 0.05, "arterial": 1.0, "gentle": 0.25, "park": 0.0})
    assert big[0].route.id == "c3r2"
    # 공원 비중을 최대로 → 청계천
    green = rank_routes(routes, {"walk": 0.05, "arterial": 0.0, "gentle": 0.25, "park": 1.0})
    assert green[0].route.id == "c3r1"


# ── 시안 예시 데이터 구조·고도 정합성 ─────────────────────────────────────
@pytest.mark.parametrize("course_id", ["c1", "c2", "c3"])
def test_demo_routes_structure_and_elevation(course_id):
    routes = _demo_routes(course_id)
    assert len(routes) == 3
    ids = set()
    for route in routes:
        assert route.id not in ids
        ids.add(route.id)
        assert route.segments, "세그먼트가 비어 있으면 안 됨"
        total = sum(s.length_m for s in route.segments)
        m = route_metrics(route)
        assert m.distance_m == pytest.approx(total, abs=0.5)
        # 고도 프로파일은 0m에서 시작해 총 거리에서 끝난다
        assert route.elevation[0].dist_m == 0.0
        assert route.elevation[-1].dist_m == pytest.approx(total, abs=1.0)
        assert len(route.elevation) >= 10
        # 누적 상승 > 0, 최대 경사 > 0, 비율 지표는 0~1
        assert m.gain_m > 0 and m.max_slope_pct > 0
        assert 0.0 <= m.walk_ratio <= 1.0
        assert 0.0 <= m.arterial_ratio <= 1.0
        assert 0.0 <= m.park_ratio <= 1.0
        assert m.duration_min >= 1
        # 지오메트리는 서울 부근의 유효한 위경도
        for s in route.segments:
            assert s.road_env and len(s.geometry) >= 2
            for lat, lng in s.geometry:
                assert 37.3 < lat < 37.8 and 126.7 < lng < 127.2


def test_segment_slopes_sum_close_to_total_gain():
    route = _demo_routes("c1")[0]
    slopes = segment_slopes(route, route.elevation)
    m = route_metrics(route)
    # 세그먼트별 상승 합은 프로파일 누적 상승과 거의 같다(샘플링 경계 오차 허용)
    assert sum(s[2] for s in slopes) == pytest.approx(m.gain_m, abs=1.0)
    assert max(s[1] for s in slopes) == pytest.approx(m.max_slope_pct, abs=0.3)


def test_describe_basis_text():
    scored = score_route(_demo_routes("c1")[0], None)
    basis = describe_basis(scored)
    assert basis.startswith("기본 균형 기준 ·")
    assert "보행" in basis and "완만" in basis
    scored_walk = score_route(_demo_routes("c1")[0], {"walk": 1})
    assert describe_basis(scored_walk).startswith("켜진 기준 1가지로 계산 · 보행")
