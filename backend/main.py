"""도보 길찾기 백엔드 API (FastAPI).

실행:
    cd projects/walk-nav-app/backend
    uvicorn main:app --reload --host 0.0.0.0 --port 8000

엔드포인트:
    GET  /health            — 헬스 체크
    GET  /api/presets       — 시안 프리셋 코스 목록(모바일 구간 선택용)
    GET  /api/places/search — 장소 검색(Nominatim + 프리셋 로컬 매칭 폴백)
    POST /api/routes/walk   — 출발/도착 좌표 + 옵션 → 옵션별 순위가 매겨진 후보 경로 3개
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

try:  # 패키지/단독 실행 모두 지원
    from . import osm_client, places, scoring
    from .cache import TTLCache
    from .osm_client import LatLng, PRESET_COURSES
except ImportError:  # pragma: no cover
    import osm_client
    import places
    import scoring
    from cache import TTLCache
    from osm_client import LatLng, PRESET_COURSES

APP_VERSION = "0.2.0"
MIN_TRIP_M = 20.0
MAX_TRIP_M = 40_000.0
#: 동일 출발·도착 좌표의 경로 해석 결과를 재사용하는 짧은 TTL 캐시(초)
ROUTE_CACHE_TTL_S = 120.0
_route_cache = TTLCache(ttl=ROUTE_CACHE_TTL_S, maxsize=64)


def clear_caches() -> None:
    """메인·외부 클라이언트의 인메모리 캐시를 모두 비운다(테스트용)."""
    _route_cache.clear()
    osm_client.clear_caches()
    places.clear_caches()

app = FastAPI(
    title="도보 길찾기 API",
    description=(
        "고도 변화 · 보행자로 확보 · 2차선 이상 도로변 · 공원/그늘 여부를 따져 "
        "보행 옵션별로 순위가 매겨진 대안 경로 3개와 고도 프로파일을 반환합니다."
    ),
    version=APP_VERSION,
)

# Expo Go/개발 기기에서 로컬 백엔드에 바로 붙을 수 있게 CORS 허용
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── 요청 모델 ─────────────────────────────────────────────────────────
class LatLngIn(BaseModel):
    lat: float = Field(..., ge=-90, le=90, description="위도")
    lng: float = Field(..., ge=-180, le=180, description="경도")


class WalkRoutesRequest(BaseModel):
    origin: LatLngIn
    destination: LatLngIn
    weights: Optional[dict[str, float]] = Field(
        default=None,
        description=(
            "차원별 가중치 {walk, arterial, gentle, park}. 0 이상. "
            "모두 0이거나 생략하면 UI 기본 균형 가중치(0.35/0.15/0.30/0.20)를 사용."
        ),
        examples=[{"walk": 0.35, "arterial": 0.0, "gentle": 0.30, "park": 0.0}],
    )
    options: Optional[dict[str, bool]] = Field(
        default=None,
        description=(
            "UI 토글 불리언 {walk, arterial, gentle, park}. 켜진 항목만 기본 가중치로 반영. "
            "weights가 주어지면 weights를 우선."
        ),
        examples=[{"walk": True, "gentle": True, "arterial": False, "park": False}],
    )
    allow_live: bool = Field(
        default=True,
        description="False면 외부 OSM/고도 호출 없이 시안 예시 데이터만 사용(오프라인/테스트용).",
    )


# ── 응답 모델 ─────────────────────────────────────────────────────────
class AppliedWeights(BaseModel):
    walk: float
    arterial: float
    gentle: float
    park: float


class ElevationSummaryOut(BaseModel):
    gain_m: float = Field(description="누적 상승 고도(m)")
    loss_m: float = Field(description="누적 하강 고도(m)")
    min_m: float
    max_m: float
    max_slope_pct: float = Field(description="구간 최대 경사도(%)")
    steep_fraction: float = Field(description="|경사| > 6% 구간의 거리 비율(0~1)")
    steep_distance_m: float
    gain_per_km: float


class ElevationPointOut(BaseModel):
    dist_m: float
    elev_m: float
    slope_pct: float = Field(description="직전 샘플 대비 경사도(%, 오르막 +)")


class SegmentOut(BaseModel):
    index: int
    id: str
    name: str
    start_m: float
    end_m: float
    length_m: float
    highway: str
    sidewalk: Optional[str] = None
    lanes: Optional[int] = None
    width_m: Optional[float] = None
    surface: Optional[str] = None
    has_stairs: bool
    is_park: bool
    shaded: bool
    lit: Optional[bool] = None
    arterial_nearby: bool = Field(
        default=False,
        description="인접(25m 내) 2차선 이상 차도와 매칭돼 lanes 를 보강한 세그먼트 여부",
    )
    avg_slope_pct: float = Field(description="구간 평균 경사도(%, 내리막 −)")
    max_slope_pct: float = Field(description="구간 최대 |경사|(%)")
    ascent_m: float = Field(description="구간 누적 상승(m)")
    walk_quality: float = Field(description="보행자로 확보 품질(0~1)")
    arterial_quality: float = Field(description="2차선 이상 도로변 품질(0~1)")
    park_quality: float = Field(description="공원·그늘 품질(0~1)")
    road_env: str = Field(description="사람이 읽는 도로 환경 설명")
    geometry: list[list[float]] = Field(description="[[lat, lng], ...] 구간 선 형상")


class RouteMetricsOut(BaseModel):
    distance_m: float
    duration_min: int
    gain_m: float
    loss_m: float
    min_elev_m: float
    max_elev_m: float
    max_slope_pct: float
    steep_fraction: float
    gain_per_km: float
    stairs_count: int
    walk_ratio: float = Field(description="보행자로 확보 비율(0~1)")
    arterial_ratio: float = Field(description="2차선 이상 도로변 비율(0~1)")
    park_ratio: float = Field(description="공원·그늘 비율(0~1)")


class DimensionScores(BaseModel):
    walk: float = Field(description="보행자로 확보 점수(0~100)")
    arterial: float = Field(description="2차선 이상 도로변 점수(0~100)")
    gentle: float = Field(description="급경사·계단 회피 점수(0~100)")
    park: float = Field(description="공원·그늘길 점수(0~100)")


class RouteOut(BaseModel):
    id: str
    rank: int = Field(description="1 = 최우선 추천")
    recommended: bool
    name: str
    summary: str
    score: float = Field(description="옵션 가중 평균 종합 적합도(0~100)")
    basis: str = Field(description="점수 산출 기준 요약 문구")
    dimension_scores: DimensionScores
    metrics: RouteMetricsOut
    elevation: ElevationSummaryOut
    segments: list[SegmentOut]
    elevation_profile: list[ElevationPointOut]


class WalkRoutesResponse(BaseModel):
    source: str = Field(description="demo | live | demo-fallback")
    course_id: Optional[str] = None
    notice: Optional[str] = None
    origin: LatLngIn
    destination: LatLngIn
    applied_weights: AppliedWeights
    routes: list[RouteOut]


class PresetOut(BaseModel):
    id: str
    name: str
    meta: str
    origin: LatLngIn
    destination: LatLngIn


class PresetsResponse(BaseModel):
    presets: list[PresetOut]


class PlaceOut(BaseModel):
    name: str
    address: str
    lat: float
    lon: float
    source: str = Field(description="nominatim | local")


class PlaceSearchResponse(BaseModel):
    places: list[PlaceOut]


# ── 직렬화 도우미 ─────────────────────────────────────────────────────
def _pick_weights(payload: WalkRoutesRequest) -> Optional[dict[str, float]]:
    if payload.weights is not None and sum(
        float(v or 0) for v in payload.weights.values() if isinstance(v, (int, float))
    ) > 0:
        return payload.weights
    if payload.options is not None:
        return scoring.weights_from_options(payload.options)
    return payload.weights


def _serialize_route(scored: scoring.ScoredRoute) -> RouteOut:
    route = scored.route
    m = scored.metrics
    profile = scoring.effective_profile(route)
    slopes = scoring.segment_slopes(route, profile)
    points = scoring.profile_with_slopes(
        scoring.Route(
            id=route.id, name=route.name, summary=route.summary, segments=route.segments, elevation=profile
        )
    )

    segments: list[SegmentOut] = []
    cursor = 0.0
    for i, seg in enumerate(route.segments):
        start = cursor
        cursor += max(0.0, seg.length_m)
        avg_slope, seg_max_slope, ascent = (
            slopes[i] if i < len(slopes) else (0.0, 0.0, 0.0)
        )
        segments.append(
            SegmentOut(
                index=i,
                id=seg.id,
                name=seg.name,
                start_m=round(start, 1),
                end_m=round(cursor, 1),
                length_m=round(seg.length_m, 1),
                highway=seg.highway,
                sidewalk=seg.sidewalk,
                lanes=seg.lanes,
                width_m=seg.width_m,
                surface=seg.surface,
                has_stairs=seg.has_stairs,
                is_park=seg.is_park,
                shaded=seg.shaded,
                lit=seg.lit,
                arterial_nearby=seg.arterial_nearby,
                avg_slope_pct=avg_slope,
                max_slope_pct=seg_max_slope,
                ascent_m=ascent,
                walk_quality=round(scoring.walk_quality(seg), 2),
                arterial_quality=round(scoring.arterial_quality(seg), 2),
                park_quality=round(scoring.park_quality(seg), 2),
                road_env=seg.road_env or osm_client.guess_road_env(seg),
                geometry=[[round(lat, 6), round(lng, 6)] for lat, lng in seg.geometry],
            )
        )

    return RouteOut(
        id=route.id,
        rank=scored.rank,
        recommended=scored.recommended,
        name=route.name,
        summary=route.summary,
        score=scored.score,
        basis=scoring.describe_basis(scored),
        dimension_scores=DimensionScores(**scored.dimension_scores),
        metrics=RouteMetricsOut(
            distance_m=m.distance_m,
            duration_min=m.duration_min,
            gain_m=m.gain_m,
            loss_m=m.loss_m,
            min_elev_m=m.min_elev_m,
            max_elev_m=m.max_elev_m,
            max_slope_pct=m.max_slope_pct,
            steep_fraction=m.steep_fraction,
            gain_per_km=m.gain_per_km,
            stairs_count=m.stairs_count,
            walk_ratio=m.walk_ratio,
            arterial_ratio=m.arterial_ratio,
            park_ratio=m.park_ratio,
        ),
        elevation=ElevationSummaryOut(
            gain_m=m.gain_m,
            loss_m=m.loss_m,
            min_m=m.min_elev_m,
            max_m=m.max_elev_m,
            max_slope_pct=m.max_slope_pct,
            steep_fraction=m.steep_fraction,
            steep_distance_m=m.steep_distance_m,
            gain_per_km=m.gain_per_km,
        ),
        segments=segments,
        elevation_profile=[ElevationPointOut(**p) for p in points],
    )


# ── 엔드포인트 ────────────────────────────────────────────────────────
@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": "walk-nav-backend",
        "version": APP_VERSION,
        "time": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/presets", response_model=PresetsResponse)
def presets() -> PresetsResponse:
    return PresetsResponse(
        presets=[
            PresetOut(
                id=c.id,
                name=c.name,
                meta=c.meta,
                origin=LatLngIn(lat=c.origin.lat, lng=c.origin.lng),
                destination=LatLngIn(lat=c.destination.lat, lng=c.destination.lng),
            )
            for c in PRESET_COURSES.values()
        ]
    )


@app.get("/api/places/search", response_model=PlaceSearchResponse)
def search_places(
    q: str = Query(..., min_length=1, description="검색어(장소명·주소)"),
    lat: Optional[float] = Query(None, ge=-90, le=90, description="현재 위치 위도(주변 우선)"),
    lon: Optional[float] = Query(None, ge=-180, le=180, description="현재 위치 경도(주변 우선)"),
    allow_live: bool = Query(True, description="False면 외부 호출 없이 프리셋 로컬 매칭만 사용"),
    limit: int = Query(8, ge=1, le=20),
) -> PlaceSearchResponse:
    query = q.strip()
    if not query:
        raise HTTPException(status_code=422, detail="검색어를 입력해 주세요.")
    results = places.search_places(
        query, lat=lat, lon=lon, allow_live=allow_live, limit=limit
    )
    return PlaceSearchResponse(places=[PlaceOut(**item) for item in results])


@app.post("/api/routes/walk", response_model=WalkRoutesResponse)
def walk_routes(payload: WalkRoutesRequest) -> WalkRoutesResponse:
    origin = LatLng(payload.origin.lat, payload.origin.lng)
    destination = LatLng(payload.destination.lat, payload.destination.lng)

    trip_m = osm_client.haversine_m(origin.lat, origin.lng, destination.lat, destination.lng)
    if trip_m < MIN_TRIP_M:
        raise HTTPException(status_code=422, detail="출발지와 도착지가 너무 가깝습니다(20m 미만).")
    if trip_m > MAX_TRIP_M:
        raise HTTPException(status_code=422, detail="도보 경로로는 너무 먼 거리입니다(40km 초과).")

    try:
        weights = scoring.resolve_weights(_pick_weights(payload))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # 출발·도착 좌표 해석 결과는 짧은 TTL 로 캐시한다. 옵션(가중치)이 바뀌어도
    # 같은 경로 후보에 순위만 다시 매기면 되므로 반복 토글이 빠르다.
    cache_key = (
        round(origin.lat, 5),
        round(origin.lng, 5),
        round(destination.lat, 5),
        round(destination.lng, 5),
        bool(payload.allow_live),
    )

    resolution = _route_cache.get(cache_key)
    if resolution is None:
        resolution = osm_client.resolve_walk_routes(origin, destination, allow_live=payload.allow_live)
        _route_cache.set(cache_key, resolution)
    ranked = scoring.rank_routes(resolution.routes, weights)

    if len(ranked) < 3:
        # 대안이 3개 미만이면 있는 후보만 반환(클라이언트는 유연하게 처리)
        pass

    return WalkRoutesResponse(
        source=resolution.source,
        course_id=resolution.course_id,
        notice=resolution.notice,
        origin=payload.origin,
        destination=payload.destination,
        applied_weights=AppliedWeights(**weights),
        routes=[_serialize_route(sr) for sr in ranked],
    )


if __name__ == "__main__":  # 로컬 디버그 실행: python main.py
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
