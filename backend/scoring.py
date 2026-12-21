"""도보 길찾기 경로 스코어링 엔진.

도로 세그먼트의 실제 속성(``sidewalk``, ``lanes``, ``slope_pct``, ``has_stairs``,
``is_park`` 등)을 바탕으로 네 가지 보행 옵션별 차원 점수(0~100)와 종합 적합도
점수를 계산하고, 후보 경로들을 옵션 가중치에 따라 순위 매긴다.

설계 원칙
---------
* 순수 함수만 둔다(네트워크/IO 없음) → 단위 테스트가 빠르고 결정적이다.
* 점수는 모두 0~100 범위로 정규화한다.
* 차원 점수는 "거리 가중 평균"으로 계산해 짧은 구간 하나가 전체를 좌우하지 않게 한다.
* 가중치가 모두 0이면 UI 기본값(``DEFAULT_WEIGHTS``)으로 균형 평가한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Mapping, Optional, Sequence

# ── 상수 ──────────────────────────────────────────────────────────────
DIMENSIONS: tuple[str, ...] = ("walk", "arterial", "gentle", "park")

#: 아무 옵션도 켜지 않았을 때 쓰는 균형 기본 가중치(시안과 동일)
DEFAULT_WEIGHTS: dict[str, float] = {
    "walk": 0.35,
    "gentle": 0.30,
    "park": 0.20,
    "arterial": 0.15,
}

DIMENSION_LABELS: dict[str, str] = {
    "walk": "보행",
    "arterial": "큰길",
    "gentle": "완만",
    "park": "공원",
}

#: "2차선 이상 도로변" 판정 기준 차로 수 (편도가 아니라 왕복 합산 차로 수)
ARTERIAL_MIN_LANES = 2
#: 이보다 넓으면 충분한 보행 폭으로 본다(m)
COMFORTABLE_WIDTH_M = 2.5
#: 이보다 좁으면 좁은 보도/보행로로 감점(m)
NARROW_WIDTH_M = 1.2
#: 이 정도 경사까지는 완만하다고 보고 감점하지 않는다(%)
SLOPE_FREE_PCT = 3.0
#: 이보다 가파른 구간을 "급경사 구간"으로 집계한다(%)
STEEP_SLOPE_PCT = 6.0
#: 공원·그늘 비율 점수 보정 배율(시안: park 비율 × 1.8, 100 상한)
PARK_WEIGHT_BOOST = 1.8
#: 평지 보행 속도(m/min) — 4.7km/h
WALK_SPEED_M_PER_MIN = 78.0

#: 보행자 전용/우선 도로로 보는 OSM highway 값
PEDESTRIAN_ONLY_HIGHWAYS = frozenset(
    {"footway", "pedestrian", "path", "cycleway", "corridor", "steps"}
)


# ── 데이터 모델 ───────────────────────────────────────────────────────
@dataclass
class ElevationSample:
    """경로 시작점으로부터의 누적 거리(``dist_m``)에서의 해발고도(``elev_m``)."""

    dist_m: float
    elev_m: float


@dataclass
class Segment:
    """도로 세그먼트 하나. OSM way에서 파생한 실제 속성들을 담는다."""

    id: str
    name: str
    length_m: float
    highway: str = "residential"
    sidewalk: Optional[str] = None  # both | left | right | separate | no | yes | None
    lanes: Optional[int] = None  # 왕복 합산 차로 수
    width_m: Optional[float] = None  # 보도/보행로 폭(m)
    surface: Optional[str] = None
    incline: Optional[float] = None  # OSM incline 태그(%) — 고도 샘플이 없을 때 사용
    has_stairs: bool = False
    is_park: bool = False
    shaded: bool = False
    lit: Optional[bool] = None
    #: 인접(25m 내)에 2차선 이상 차도가 있어 lanes 를 보강한 경우 True
    arterial_nearby: bool = False
    arterial_nearby_name: Optional[str] = None  # 매칭된 인접 차도 이름(표시용)
    max_slope_pct: Optional[float] = None  # 고도 프로파일에서 미리 구한 최대 경사(%)
    geometry: list[tuple[float, float]] = field(default_factory=list)  # [(lat, lng), ...]
    osm_way_id: Optional[int] = None
    road_env: Optional[str] = None  # 사람이 읽는 도로 환경 설명


@dataclass
class Route:
    """후보 경로 하나: 세그먼트 연속체 + 고도 프로파일."""

    id: str
    name: str
    summary: str = ""
    segments: list[Segment] = field(default_factory=list)
    elevation: list[ElevationSample] = field(default_factory=list)


@dataclass
class ElevationStats:
    gain_m: float
    loss_m: float
    min_m: float
    max_m: float
    max_slope_pct: float
    steep_fraction: float  # 0~1, |경사| > STEEP_SLOPE_PCT 구간의 거리 비율
    steep_distance_m: float
    gain_per_km: float


@dataclass
class RouteMetrics:
    distance_m: float
    duration_min: int
    gain_m: float
    loss_m: float
    min_elev_m: float
    max_elev_m: float
    max_slope_pct: float
    steep_fraction: float
    steep_distance_m: float
    gain_per_km: float
    stairs_count: int
    walk_ratio: float  # 0~1
    arterial_ratio: float  # 0~1
    park_ratio: float  # 0~1


@dataclass
class ScoredRoute:
    route: Route
    score: float
    dimension_scores: dict[str, float]
    metrics: RouteMetrics
    weights: dict[str, float]
    rank: int = 0  # 1 = 최우선 추천
    recommended: bool = False


# ── 공통 도우미 ───────────────────────────────────────────────────────
def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


def _norm_highway(seg: Segment) -> str:
    return (seg.highway or "").strip().lower()


def _norm_sidewalk(seg: Segment) -> str:
    return (seg.sidewalk or "").strip().lower()


def has_sidewalk(seg: Segment) -> bool:
    """차도와 분리된 인도/보행로가 있는지."""
    hw = _norm_highway(seg)
    if hw in PEDESTRIAN_ONLY_HIGHWAYS and hw != "steps":
        return True
    return _norm_sidewalk(seg) in {"both", "left", "right", "separate", "yes"}


# ── 세그먼트별 품질(0~1) ──────────────────────────────────────────────
def walk_quality(seg: Segment) -> float:
    """'보행자로 확보' 정도.

    보행자전용·공원길 = 1.0, 차도와 분리된 인도(양쪽/분리) = 0.92,
    한쪽 인도 = 0.80, 인도 없음 = 0.08. 보도 폭이 좁으면 감점한다.
    """
    hw = _norm_highway(seg)
    sw = _norm_sidewalk(seg)

    if hw == "steps":
        q = 0.85  # 계단만으로 이뤄진 길: 걸을 수는 있지만 유모차·짐에는 불리
    elif hw in {"footway", "pedestrian", "path", "cycleway", "corridor"}:
        q = 1.0
    elif hw == "living_street":
        q = 0.97  # 보행자우선도로
    elif sw in {"both", "separate"}:
        q = 0.92
    elif sw in {"left", "right"}:
        q = 0.80
    elif sw == "yes":
        q = 0.85
    elif sw == "no":
        q = 0.08
    else:
        # sidewalk 태그가 없는 경우: 도로 위계로 추정
        q = {
            "residential": 0.45,
            "service": 0.30,
            "unclassified": 0.45,
            "tertiary": 0.50,
            "secondary": 0.45,
            "primary": 0.40,
            "trunk": 0.05,
            "motorway": 0.0,
        }.get(hw, 0.40)

    sidewalk_like = hw in PEDESTRIAN_ONLY_HIGHWAYS or sw in {
        "both",
        "left",
        "right",
        "separate",
        "yes",
    }
    if sidewalk_like and seg.width_m is not None:
        if seg.width_m < NARROW_WIDTH_M:
            q *= 0.75
        elif seg.width_m >= COMFORTABLE_WIDTH_M and q < 0.95:
            q += 0.03

    return _clamp(q, 0.0, 1.0)


def arterial_quality(seg: Segment) -> float:
    """'2차선 이상 도로변' 정도 (차도와 분리된 밝은 큰길).

    차로 수가 ``ARTERIAL_MIN_LANES`` 이상이고 차도와 분리된 인도가 있어야
    점수를 준다. 보행자전용로·공원길·골목은 0이지만, 한국 OSM에서 차도와
    별도 way로 분리된 보행로가 인접 차도와 매칭돼 ``arterial_nearby`` 가
    참이면 그 보행로도 큰길변으로 인정한다.
    """
    hw = _norm_highway(seg)
    if hw in {"service", "track"} or seg.is_park:
        return 0.0
    if hw in PEDESTRIAN_ONLY_HIGHWAYS:
        if not seg.arterial_nearby:
            return 0.0
        if seg.lanes is None or seg.lanes < ARTERIAL_MIN_LANES:
            return 0.0
        # 차도와 별도 way로 분리된 보행로 자체가 인도 역할을 한다
        return 1.0
    if seg.lanes is None or seg.lanes < ARTERIAL_MIN_LANES:
        return 0.0

    sw = _norm_sidewalk(seg)
    if sw in {"both", "separate"}:
        sep = 1.0
    elif sw in {"left", "right", "yes"}:
        sep = 0.8
    elif sw == "no":
        sep = 0.0
    else:
        sep = 0.35  # 인도 태그 미기재 큰길은 절반 이하로만 인정
    return _clamp(sep, 0.0, 1.0)


def park_quality(seg: Segment) -> float:
    """'공원·그늘길' 정도. 공원 내부 길 = 1.0, 가로수 그늘길 = 0.5."""
    if seg.is_park:
        return 1.0
    if seg.shaded:
        return 0.5
    return 0.0


# ── 가중치 ────────────────────────────────────────────────────────────
def resolve_weights(weights: Optional[Mapping[str, float]] = None) -> dict[str, float]:
    """가중치를 검증·정규화한다.

    * ``None`` 이거나 네 차원의 합이 0이면 ``DEFAULT_WEIGHTS`` 반환
    * 음수는 ``ValueError``
    * 알 수 없는 키는 ``ValueError``
    """
    if weights is None:
        return dict(DEFAULT_WEIGHTS)

    unknown = set(weights) - set(DIMENSIONS)
    if unknown:
        raise ValueError(f"알 수 없는 옵션 키: {sorted(unknown)}")

    resolved: dict[str, float] = {}
    for key in DIMENSIONS:
        raw = weights.get(key, 0.0)
        try:
            value = float(raw or 0.0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"가중치 '{key}'는 숫자여야 합니다: {raw!r}") from exc
        if math.isnan(value) or math.isinf(value) or value < 0:
            raise ValueError(f"가중치 '{key}'는 0 이상의 유한한 수여야 합니다: {raw!r}")
        resolved[key] = value

    if sum(resolved.values()) <= 0:
        return dict(DEFAULT_WEIGHTS)
    return resolved


def weights_from_options(options: Optional[Mapping[str, bool]]) -> dict[str, float]:
    """UI 토글(불리언) → 가중치. 켜진 옵션은 기본 가중치, 꺼진 옵션은 0.

    모두 꺼져 있으면 빈 딕셔너리 대신 기본 균형 가중치를 돌려준다.
    """
    if not options:
        return dict(DEFAULT_WEIGHTS)
    picked = {key: DEFAULT_WEIGHTS[key] for key in DIMENSIONS if bool(options.get(key))}
    if not picked:
        return dict(DEFAULT_WEIGHTS)
    return picked


# ── 고도 프로파일 분석 ────────────────────────────────────────────────
def compute_elevation_stats(profile: Sequence[ElevationSample]) -> ElevationStats:
    """고도 프로파일에서 누적 상승·하강, 최고/최저, 최대 경사, 급경사 비율을 계산."""
    pts = sorted(
        (ElevationSample(float(p.dist_m), float(p.elev_m)) for p in profile),
        key=lambda p: p.dist_m,
    )
    if len(pts) < 2:
        elev = pts[0].elev_m if pts else 0.0
        return ElevationStats(0.0, 0.0, elev, elev, 0.0, 0.0, 0.0, 0.0)

    gain = 0.0
    loss = 0.0
    max_slope = 0.0
    steep_dist = 0.0

    for a, b in zip(pts, pts[1:]):
        dd = b.dist_m - a.dist_m
        if dd <= 0:
            continue
        de = b.elev_m - a.elev_m
        if de > 0:
            gain += de
        else:
            loss += -de
        slope = abs(de) / dd * 100.0
        max_slope = max(max_slope, slope)
        if slope > STEEP_SLOPE_PCT:
            steep_dist += dd

    total = pts[-1].dist_m - pts[0].dist_m
    elevs = [p.elev_m for p in pts]
    return ElevationStats(
        gain_m=round(gain, 1),
        loss_m=round(loss, 1),
        min_m=round(min(elevs), 1),
        max_m=round(max(elevs), 1),
        max_slope_pct=round(max_slope, 1),
        steep_fraction=round(steep_dist / total, 4) if total > 0 else 0.0,
        steep_distance_m=round(steep_dist, 1),
        gain_per_km=round(gain / (total / 1000.0), 1) if total > 0 else 0.0,
    )


def _interp_elev(profile: Sequence[ElevationSample], dist_m: float) -> float:
    """프로파일에서 임의 거리의 해발고도를 선형 보간."""
    if not profile:
        return 0.0
    if dist_m <= profile[0].dist_m:
        return profile[0].elev_m
    if dist_m >= profile[-1].dist_m:
        return profile[-1].elev_m
    for a, b in zip(profile, profile[1:]):
        if a.dist_m <= dist_m <= b.dist_m:
            span = b.dist_m - a.dist_m
            if span <= 0:
                return b.elev_m
            t = (dist_m - a.dist_m) / span
            return a.elev_m + (b.elev_m - a.elev_m) * t
    return profile[-1].elev_m


def profile_with_slopes(route: Route) -> list[dict[str, float]]:
    """응답용 고도 프로파일: 각 지점의 거리·해발·경사(직전 구간 기준, %)."""
    pts = sorted(route.elevation, key=lambda p: p.dist_m)
    out: list[dict[str, float]] = []
    for i, p in enumerate(pts):
        slope = 0.0
        if i > 0:
            dd = p.dist_m - pts[i - 1].dist_m
            if dd > 0:
                slope = (p.elev_m - pts[i - 1].elev_m) / dd * 100.0
        out.append(
            {
                "dist_m": round(p.dist_m, 1),
                "elev_m": round(p.elev_m, 1),
                "slope_pct": round(slope, 1),
            }
        )
    return out


def effective_profile(route: Route) -> list[ElevationSample]:
    """경로 고도 프로파일. 비어 있으면 세그먼트 경사(incline)로 합성한다."""
    if len(route.elevation) >= 2:
        return sorted(route.elevation, key=lambda p: p.dist_m)

    # 고도 샘플이 없을 때: 세그먼트 incline(또는 max_slope) 태그로 누적 고도 생성
    prof: list[ElevationSample] = [ElevationSample(0.0, 0.0)]
    dist = 0.0
    elev = 0.0
    for seg in route.segments:
        slope = seg.incline
        if slope is None:
            slope = seg.max_slope_pct or 0.0
        dist += max(0.0, seg.length_m)
        elev += max(0.0, seg.length_m) * float(slope) / 100.0
        prof.append(ElevationSample(dist, round(elev, 2)))
    return prof


def segment_slopes(route: Route, profile: Sequence[ElevationSample]) -> list[tuple[float, float, float]]:
    """세그먼트별 (평균 경사 %, 최대 |경사| %, 누적 상승 m)를 계산."""
    result: list[tuple[float, float, float]] = []
    cursor = 0.0
    for seg in route.segments:
        start = cursor
        end = cursor + max(0.0, seg.length_m)
        cursor = end

        if seg.length_m <= 0 or len(profile) < 2:
            slope = seg.incline if seg.incline is not None else (seg.max_slope_pct or 0.0)
            result.append((round(float(slope), 1), round(abs(float(slope)), 1), 0.0))
            continue

        e0 = _interp_elev(profile, start)
        e1 = _interp_elev(profile, end)
        inner = [p for p in profile if start < p.dist_m < end]
        chain = [ElevationSample(start, e0), *inner, ElevationSample(end, e1)]

        max_slope = 0.0
        ascent = 0.0
        for a, b in zip(chain, chain[1:]):
            dd = b.dist_m - a.dist_m
            if dd <= 0:
                continue
            de = b.elev_m - a.elev_m
            max_slope = max(max_slope, abs(de) / dd * 100.0)
            if de > 0:
                ascent += de

        avg_slope = (e1 - e0) / seg.length_m * 100.0
        result.append((round(avg_slope, 1), round(max_slope, 1), round(ascent, 1)))
    return result


# ── 경로 지표·차원 점수 ───────────────────────────────────────────────
def estimate_duration_min(distance_m: float, gain_m: float, stairs_count: int) -> int:
    """평지 속도 + 오르막(10m당 1분, Naismith) + 계단·정체 보정으로 소요 시간 추정."""
    flat = distance_m / WALK_SPEED_M_PER_MIN
    climb = gain_m / 10.0 * 0.7
    stairs = stairs_count * 0.4
    return max(1, int(math.ceil(flat + climb + stairs)))


def route_metrics(route: Route) -> RouteMetrics:
    distance = round(sum(max(0.0, s.length_m) for s in route.segments), 1)
    profile = effective_profile(route)
    elev = compute_elevation_stats(profile)

    if distance <= 0:
        walk_ratio = arterial_ratio = park_ratio = 0.0
    else:
        walk_ratio = (
            sum(max(0.0, s.length_m) * walk_quality(s) for s in route.segments) / distance
        )
        arterial_ratio = (
            sum(max(0.0, s.length_m) * arterial_quality(s) for s in route.segments) / distance
        )
        park_ratio = (
            sum(max(0.0, s.length_m) * park_quality(s) for s in route.segments) / distance
        )

    stairs_count = sum(1 for s in route.segments if s.has_stairs)

    return RouteMetrics(
        distance_m=distance,
        duration_min=estimate_duration_min(distance, elev.gain_m, stairs_count),
        gain_m=elev.gain_m,
        loss_m=elev.loss_m,
        min_elev_m=elev.min_m,
        max_elev_m=elev.max_m,
        max_slope_pct=elev.max_slope_pct,
        steep_fraction=elev.steep_fraction,
        steep_distance_m=elev.steep_distance_m,
        gain_per_km=elev.gain_per_km,
        stairs_count=stairs_count,
        walk_ratio=round(walk_ratio, 4),
        arterial_ratio=round(arterial_ratio, 4),
        park_ratio=round(park_ratio, 4),
    )


def gentle_score_from_stats(
    max_slope_pct: float,
    steep_fraction: float,
    gain_per_km: float,
    stairs_count: int,
) -> float:
    """'급경사·계단 회피' 점수(0~100). 높을수록 완만하고 계단이 적다.

    감점 구성 (합계 최대 100):
      * 최대 경사 3% 초과분 1%p당 5점 (최대 55점)
      * 급경사(>6%) 구간 비율 1%p당 0.8점 (최대 30점)
      * 누적 상승 15m/km 초과분 1m당 0.3점 (최대 15점)
      * 계단 1곳당 8점 (최대 20점)
    """
    max_pen = min(55.0, max(0.0, max_slope_pct - SLOPE_FREE_PCT) * 5.0)
    steep_pen = min(30.0, max(0.0, steep_fraction * 100.0) * 0.8)
    gain_pen = min(15.0, max(0.0, gain_per_km - 15.0) * 0.3)
    stair_pen = min(20.0, max(0, stairs_count) * 8.0)
    return round(_clamp(100.0 - max_pen - steep_pen - gain_pen - stair_pen), 1)


def dimension_scores(route: Route, metrics: Optional[RouteMetrics] = None) -> dict[str, float]:
    """네 차원의 0~100 점수."""
    m = metrics or route_metrics(route)
    return {
        "walk": round(_clamp(100.0 * m.walk_ratio), 1),
        "arterial": round(_clamp(100.0 * m.arterial_ratio), 1),
        "gentle": gentle_score_from_stats(
            m.max_slope_pct, m.steep_fraction, m.gain_per_km, m.stairs_count
        ),
        "park": round(_clamp(min(100.0, 100.0 * m.park_ratio * PARK_WEIGHT_BOOST)), 1),
    }


def weighted_score(dim_scores: Mapping[str, float], weights: Mapping[str, float]) -> float:
    """가중 평균 종합 점수(0~100). 가중치 합이 0이면 기본 가중치 사용."""
    resolved = resolve_weights(weights)
    total_w = sum(resolved.values())
    if total_w <= 0:
        return 0.0
    total = sum(float(dim_scores.get(key, 0.0)) * resolved[key] for key in DIMENSIONS)
    return round(_clamp(total / total_w), 1)


def score_route(route: Route, weights: Optional[Mapping[str, float]] = None) -> ScoredRoute:
    """경로 하나를 평가해 ``ScoredRoute`` 반환."""
    resolved = resolve_weights(weights)
    metrics = route_metrics(route)
    dims = dimension_scores(route, metrics)
    return ScoredRoute(
        route=route,
        score=weighted_score(dims, resolved),
        dimension_scores=dims,
        metrics=metrics,
        weights=resolved,
    )


def rank_routes(
    routes: Sequence[Route], weights: Optional[Mapping[str, float]] = None
) -> list[ScoredRoute]:
    """후보 경로들을 옵션 가중치에 따라 순위 매긴다 (1위 = 추천).

    동점이면 소요 시간이 짧은 경로, 그다음 거리가 짧은 경로, 마지막으로 id 순.
    """
    scored = [score_route(route, weights) for route in routes]
    scored.sort(
        key=lambda sr: (
            -sr.score,
            sr.metrics.duration_min,
            sr.metrics.distance_m,
            sr.route.id,
        )
    )
    for i, sr in enumerate(scored, start=1):
        sr.rank = i
        sr.recommended = i == 1
    return scored


def describe_basis(scored: ScoredRoute) -> str:
    """UI 보조 설명 문구: '켜진 기준 2가지로 계산 · 보행 94 · 공원 58' 등."""
    active = [k for k in DIMENSIONS if scored.weights.get(k, 0) > 0]
    only_default = all(
        math.isclose(scored.weights.get(k, 0), DEFAULT_WEIGHTS[k], rel_tol=1e-6)
        for k in DIMENSIONS
    )
    parts = [f"{DIMENSION_LABELS[k]} {round(scored.dimension_scores[k])}" for k in active]
    head = "기본 균형 기준" if only_default else f"켜진 기준 {len(active)}가지로 계산"
    return f"{head} · " + " · ".join(parts)
