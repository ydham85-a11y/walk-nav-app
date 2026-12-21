"""OpenStreetMap(Overpass) · 보행 라우팅(OSRM foot) · 고도(DEM) 클라이언트.

외부 API가 살아 있으면 실제 데이터로 후보 경로 3개를 만들고, 호출이 실패하거나
시안 프리셋(서울 3개 코스) 좌표가 들어오면 시안에서 검증한 예시 데이터셋으로
폴백한다. 모든 외부 호출은 타임아웃이 있고, 실패해도 예외를 밖으로 던지지 않고
``source`` 필드로 데이터 출처를 표시한다.

외부 키 없이 동작하는 무료 엔드포인트만 사용한다.
  * Overpass API        — 도로 태그(highway, sidewalk, lanes, incline, surface …)
  * OSRM foot (FOSSGIS) — 보행 경로 후보(대안 경로 포함) + 도로명
  * Open-Meteo Elevation— 격자 고도(DEM) 값
"""

from __future__ import annotations

import copy
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional, Sequence

try:  # 패키지로 import 될 때와 단독 스크립트일 때 모두 지원
    from .cache import TTLCache
    from .scoring import ElevationSample, Route, Segment, segment_slopes
except ImportError:  # pragma: no cover
    from cache import TTLCache
    from scoring import ElevationSample, Route, Segment, segment_slopes

DATA_PATH = Path(__file__).with_name("demo_source.json")

OVERPASS_URLS = (
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)
OSRM_FOOT_URL = "https://routing.openstreetmap.de/routed-foot/route/v1/foot"
ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"
USER_AGENT = "walk-nav-app/0.1 (prototype; contact: local-dev)"

#: 외부 호출 타임아웃(초)
DEFAULT_TIMEOUT_S = 12
#: Overpass 처럼 응답이 큰 호출의 타임아웃(초)
OVERPASS_TIMEOUT_S = 25
#: 프리셋 판정 반경(m)
PRESET_MATCH_M = 350.0
#: 고도 프로파일 샘플 간격(m)
ELEVATION_SAMPLE_STEP_M = 25.0
#: 실시간 경로 고도 샘플 간격(m)
LIVE_ELEVATION_STEP_M = 50.0
#: 인접 2차선 이상 차도 매칭 반경(m)
ARTERIAL_NEARBY_RADIUS_M = 25.0
#: 인접 차도 매칭으로 인정할 최소 병렬 구간 비율(0~1)
ARTERIAL_NEARBY_MIN_FRACTION = 0.25
#: lanes 태그가 없을 때 도로 위계로 추정하는 왕복 차로 수
ARTERIAL_HIGHWAY_LANES: dict[str, int] = {
    "trunk": 4,
    "trunk_link": 2,
    "primary": 4,
    "primary_link": 2,
    "secondary": 2,
    "secondary_link": 2,
    "tertiary": 2,
    "tertiary_link": 2,
}

#: 외부 응답·경로 해석 TTL 캐시
OVERPASS_CACHE_TTL_S = 120.0
OSRM_CACHE_TTL_S = 120.0
ELEVATION_CACHE_TTL_S = 300.0
_overpass_cache = TTLCache(ttl=OVERPASS_CACHE_TTL_S, maxsize=64)
_osrm_cache = TTLCache(ttl=OSRM_CACHE_TTL_S, maxsize=64)
_elevation_cache = TTLCache(ttl=ELEVATION_CACHE_TTL_S, maxsize=128)


def clear_caches() -> None:
    """모듈 내 TTL 캐시 초기화(테스트·수동 리셋용)."""
    _overpass_cache.clear()
    _osrm_cache.clear()
    _elevation_cache.clear()


@dataclass(frozen=True)
class LatLng:
    lat: float
    lng: float


@dataclass(frozen=True)
class PresetCourse:
    id: str
    name: str
    meta: str
    origin: LatLng
    destination: LatLng


#: 시안에서 검증한 서울 실제 동선 3곳 (좌표는 동 단위 근사값)
PRESET_COURSES: dict[str, PresetCourse] = {
    "c1": PresetCourse(
        id="c1",
        name="상도역 → 은천동작은도서관",
        meta="1.4km · 언덕 지형",
        origin=LatLng(37.5031, 126.9477),
        destination=LatLng(37.4964, 126.9430),
    ),
    "c2": PresetCourse(
        id="c2",
        name="보라매역 → 김영삼도서관",
        meta="1.8km · 공원 vs 언덕길",
        origin=LatLng(37.4996, 126.9215),
        destination=LatLng(37.5052, 126.9481),
    ),
    "c3": PresetCourse(
        id="c3",
        name="서울시청 → 동대문 문구거리",
        meta="3.7km · 청계천 vs 6차선 큰길",
        origin=LatLng(37.5663, 126.9779),
        destination=LatLng(37.5701, 127.0094),
    ),
}


@dataclass
class RouteResolution:
    """경로 후보 해석 결과와 데이터 출처."""

    routes: list[Route]
    source: str  # "demo" | "live" | "demo-fallback"
    course_id: Optional[str] = None
    notice: Optional[str] = None


# ── 거리 계산 ─────────────────────────────────────────────────────────
def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _polyline_length_m(points: Sequence[tuple[float, float]]) -> float:
    return sum(
        haversine_m(a[0], a[1], b[0], b[1]) for a, b in zip(points, points[1:])
    )


# ── PCHIP(단조 3차 에르미트) 고도 프로파일 ────────────────────────────
def _pchip_slopes(xs: Sequence[float], ys: Sequence[float]) -> list[float]:
    n = len(xs)
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [0.0] * n
    m[0] = d[0]
    m[n - 1] = d[n - 2]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] <= 0:
            m[i] = 0.0
        else:
            w1 = 2 * h[i] + h[i - 1]
            w2 = h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    return m


def _pchip_eval(
    xs: Sequence[float], ys: Sequence[float], ms: Sequence[float], x: float
) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    k = 0
    for i in range(len(xs) - 1):
        if x <= xs[i + 1]:
            k = i
            break
    h = xs[k + 1] - xs[k]
    t = (x - xs[k]) / h
    t2, t3 = t * t, t * t * t
    return (
        (2 * t3 - 3 * t2 + 1) * ys[k]
        + (t3 - 2 * t2 + t) * h * ms[k]
        + (-2 * t3 + 3 * t2) * ys[k + 1]
        + (t3 - t2) * h * ms[k + 1]
    )


def sample_pchip_profile(
    knots: Sequence[tuple[float, float]], total_dist_m: float, step_m: float
) -> list[ElevationSample]:
    """정규화 거리(0~1)-고도 매듭에서 ``step_m`` 간격의 고도 프로파일을 생성."""
    xs = [float(k[0]) for k in knots]
    ys = [float(k[1]) for k in knots]
    ms = _pchip_slopes(xs, ys)
    steps = max(1, int(math.ceil(total_dist_m / step_m)))
    samples: list[ElevationSample] = []
    for i in range(steps + 1):
        frac = i / steps
        samples.append(
            ElevationSample(
                dist_m=round(frac * total_dist_m, 1),
                elev_m=round(_pchip_eval(xs, ys, ms, frac), 2),
            )
        )
    return samples


# ── 시안 예시 데이터셋 ────────────────────────────────────────────────
@lru_cache(maxsize=1)
def _demo_source() -> dict[str, Any]:
    with DATA_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _pixel_to_geo(
    points: Sequence[Sequence[float]],
    start_px: Sequence[float],
    end_px: Sequence[float],
    origin: LatLng,
    destination: LatLng,
) -> list[tuple[float, float]]:
    """시안 SVG 픽셀 좌표(viewBox 360×220, y아래)를 위경도로 유사변환."""
    a = complex(end_px[0] - start_px[0], start_px[1] - end_px[1])
    if abs(a) < 1e-6:
        return [(origin.lat, origin.lng) for _ in points]
    m_per_deg_lat = 110_540.0
    m_per_deg_lng = 111_320.0 * math.cos(math.radians(origin.lat))
    b = complex(
        (destination.lat - origin.lat) * m_per_deg_lat,
        (destination.lng - origin.lng) * m_per_deg_lng,
    )
    k = b / a
    out: list[tuple[float, float]] = []
    for x, y in points:
        v = complex(x - start_px[0], start_px[1] - y)
        g = k * v
        out.append(
            (
                round(origin.lat + g.real / m_per_deg_lat, 6),
                round(origin.lng + g.imag / m_per_deg_lng, 6),
            )
        )
    return out


def _demo_segment_attributes(kind: str, env: str) -> dict[str, Any]:
    """시안 구간 설명(env)과 종류(k)에서 OSM 유사 속성을 복원한다."""
    lanes_match = re.search(r"왕복\s*(\d+)차선", env)
    width_match = re.search(r"폭\s*([\d.]+)\s*m", env)
    lanes = int(lanes_match.group(1)) if lanes_match else None
    width = float(width_match.group(1)) if width_match else None
    stairs = "계단" in env

    if kind == "arterial":
        return dict(
            highway="primary" if (lanes or 0) >= 4 else "tertiary",
            sidewalk="both",
            lanes=lanes,
            width_m=width,
            has_stairs=False,
            is_park=False,
            shaded=False,
            surface="asphalt",
            lit=True,
        )
    if kind == "walk":
        if "보행자우선" in env:
            hw = "living_street"
            sidewalk = None
        elif "보행자전용" in env or "광장" in env:
            hw = "pedestrian"
            sidewalk = None
        else:
            hw = "residential"
            sidewalk = "both"
        return dict(
            highway=hw,
            sidewalk=sidewalk,
            lanes=1 if hw == "living_street" else None,
            width_m=width,
            has_stairs=False,
            is_park=False,
            shaded=False,
            surface="paved",
            lit=True,
        )
    if kind == "park":
        return dict(
            highway="path",
            sidewalk=None,
            lanes=None,
            width_m=width,
            has_stairs=stairs,
            is_park=True,
            shaded=True,
            surface="paved" if width else "ground",
            lit=False,
        )
    # alley
    return dict(
        highway="service",
        sidewalk="no",
        lanes=1,
        width_m=None,
        has_stairs=stairs,
        is_park=False,
        shaded=False,
        surface="asphalt",
        lit=False,
    )


@lru_cache(maxsize=4)
def build_demo_routes(course_id: str) -> list[Route]:
    """시안 예시 데이터셋에서 코스 하나의 후보 경로 3개를 Route 객체로 만든다."""
    src = _demo_source()
    course = next((c for c in src["courses"] if c["id"] == course_id), None)
    if course is None:
        raise KeyError(f"알 수 없는 시안 코스: {course_id}")
    preset = PRESET_COURSES[course_id]
    start_px = (course["start"]["x"], course["start"]["y"])
    end_px = (course["end"]["x"], course["end"]["y"])

    routes: list[Route] = []
    for raw in src["routes"]:
        if raw["course"] != course_id:
            continue
        dist = float(raw["dist"])
        segments: list[Segment] = []
        for idx, seg in enumerate(raw["segs"]):
            attrs = _demo_segment_attributes(seg["k"], seg["env"])
            length = round((float(seg["to"]) - float(seg["from"])) * dist, 1)
            geometry = _pixel_to_geo(
                seg["map"], start_px, end_px, preset.origin, preset.destination
            )
            segments.append(
                Segment(
                    id=f"{raw['id']}-s{idx + 1}",
                    name=seg["n"],
                    length_m=length,
                    geometry=geometry,
                    road_env=seg["env"],
                    osm_way_id=None,
                    **attrs,
                )
            )

        profile = sample_pchip_profile(
            raw["elev"], dist, ELEVATION_SAMPLE_STEP_M
        )
        route = Route(
            id=raw["id"],
            name=raw["name"],
            summary=raw["sub"],
            segments=segments,
            elevation=profile,
        )
        for seg, (_, max_slope, _) in zip(segments, segment_slopes(route, profile)):
            seg.max_slope_pct = max_slope
        routes.append(route)

    return routes


def find_preset(origin: LatLng, destination: LatLng, threshold_m: float = PRESET_MATCH_M) -> Optional[str]:
    """출발·도착 좌표가 시안 프리셋 중 하나와 가까우면 그 코스 id를 반환."""
    best_id: Optional[str] = None
    best_sum = float("inf")
    for cid, preset in PRESET_COURSES.items():
        d_o = haversine_m(origin.lat, origin.lng, preset.origin.lat, preset.origin.lng)
        d_d = haversine_m(
            destination.lat, destination.lng, preset.destination.lat, preset.destination.lng
        )
        if d_o <= threshold_m and d_d <= threshold_m and d_o + d_d < best_sum:
            best_id, best_sum = cid, d_o + d_d
    return best_id


def nearest_preset(origin: LatLng, destination: LatLng) -> str:
    """가장 가까운(중점 기준) 시안 코스를 고른다. 폴백용."""
    def mid(ll: LatLng) -> tuple[float, float]:
        return (ll.lat, ll.lng)

    m_lat = (mid(origin)[0] + mid(destination)[0]) / 2
    m_lng = (mid(origin)[1] + mid(destination)[1]) / 2
    best, best_d = "c1", float("inf")
    for cid, preset in PRESET_COURSES.items():
        p_lat = (preset.origin.lat + preset.destination.lat) / 2
        p_lng = (preset.origin.lng + preset.destination.lng) / 2
        d = haversine_m(m_lat, m_lng, p_lat, p_lng)
        if d < best_d:
            best, best_d = cid, d
    return best


# ── 외부 HTTP 호출 ────────────────────────────────────────────────────
def _http_json(
    url: str,
    *,
    params: Optional[dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> Any:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (고정 https 호스트)
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        snippet = raw[:160].replace("\n", " ")
        raise RuntimeError(f"JSON이 아닌 응답을 받았습니다: {snippet!r}") from exc


# ── Overpass: 도로 세그먼트 속성 ──────────────────────────────────────
def _parse_sidewalk(tags: dict[str, Any]) -> Optional[str]:
    sw = str(tags.get("sidewalk", "")).strip().lower()
    mapping = {
        "both": "both",
        "left": "left",
        "right": "right",
        "no": "no",
        "yes": "yes",
        "separate": "separate",
    }
    if sw in mapping:
        return mapping[sw]
    if tags.get("sidewalk") == "both":
        return "both"
    if str(tags.get("foot", "")).lower() == "designated" and tags.get("highway") in {
        "pedestrian",
        "footway",
        "path",
    }:
        return None
    return None


def _parse_incline(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    text = str(raw).strip().lower().replace("%", "").replace("−", "-")
    try:
        return float(text)
    except ValueError:
        return None


def guess_road_env(seg: Segment) -> str:
    """세그먼트 속성 → 사람이 읽는 도로 환경 문구(예: '왕복 4차선 · 보도 폭 2.5m 분리')."""
    parts: list[str] = []
    hw = (seg.highway or "").lower()
    sw = (seg.sidewalk or "").lower()

    if hw in {"footway", "pedestrian", "path", "cycleway", "corridor"}:
        label = "공원·녹지 보행로" if seg.is_park else ("보행자전용도로" if hw == "pedestrian" else "보행자전용 보행로")
        parts.append(label)
    elif hw == "living_street":
        parts.append("보행자우선도로")
    elif seg.lanes is not None:
        parts.append(f"왕복 {seg.lanes}차선")
    elif hw:
        parts.append({"residential": "주거지 도로", "service": "골목길", "tertiary": "보조간선도로"}.get(hw, hw))

    if seg.width_m is not None:
        if hw in {"footway", "pedestrian", "path", "cycleway"}:
            parts.append(f"폭 {seg.width_m:g}m")
        else:
            parts.append(f"보도 폭 {seg.width_m:g}m")
    if sw in {"both", "separate"}:
        parts.append("차도 분리")
    elif sw in {"left", "right"}:
        parts.append("한쪽 인도")
    elif sw == "no":
        parts.append("보도 없음")
    if seg.arterial_nearby and seg.lanes is not None:
        near_name = f" {seg.arterial_nearby_name}" if getattr(seg, "arterial_nearby_name", None) else ""
        parts.append(f"옆 차도 왕복 {seg.lanes}차선{near_name}")
    if seg.has_stairs:
        parts.append("계단 있음")
    if seg.shaded:
        parts.append("그늘")
    return " · ".join(parts) if parts else "도로 정보 없음"


def _normalize_highway(tags: dict[str, Any]) -> str:
    return str(tags.get("highway", "")).strip().lower()


def _is_arterial_roadway(seg: Segment) -> bool:
    """인접 차도 매칭 후보: 2차선 이상이거나 큰길 위계인 차도 way."""
    hw = (seg.highway or "").strip().lower()
    if hw in {
        "footway",
        "pedestrian",
        "path",
        "cycleway",
        "corridor",
        "steps",
        "living_street",
        "service",
        "track",
        "motorway",
        "motorway_link",
    }:
        return False
    if seg.is_park:
        return False
    if seg.lanes is not None and seg.lanes >= 2:
        return True
    return hw in ARTERIAL_HIGHWAY_LANES


def _inferred_lanes(seg: Segment) -> int:
    if seg.lanes is not None and seg.lanes >= 2:
        return int(seg.lanes)
    return int(ARTERIAL_HIGHWAY_LANES.get((seg.highway or "").strip().lower(), 2))


def _polyline_dir(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    """두 위경도 점 사이의 평면 근사 단위 방향 벡터(lat 기준 경도 보정)."""
    kx = 111_320.0 * math.cos(math.radians(a[0]))
    ky = 110_540.0
    dx = (b[1] - a[1]) * kx
    dy = (b[0] - a[0]) * ky
    n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n > 0 else (0.0, 0.0)


def _sample_polyline(
    points: Sequence[tuple[float, float]], step_m: float = 8.0
) -> list[tuple[float, float, tuple[float, float]]]:
    """폴리라인을 ``step_m`` 간격으로 표본화: [(lat, lng, 단위방향), ...]."""
    samples: list[tuple[float, float, tuple[float, float]]] = []
    for a, b in zip(points, points[1:]):
        d = haversine_m(a[0], a[1], b[0], b[1])
        n = max(1, int(math.ceil(d / step_m)))
        direction = _polyline_dir(a, b)
        for i in range(n):
            t = i / n
            samples.append(
                (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, direction)
            )
    if len(points) >= 2:
        last_dir = _polyline_dir(points[-2], points[-1])
        samples.append((points[-1][0], points[-1][1], last_dir))
    return samples


def _nearest_segment(
    p: tuple[float, float], points: Sequence[tuple[float, float]]
) -> tuple[float, tuple[float, float]]:
    """점 p 에서 폴리라인까지 최소 거리와 그 최근접 구간의 단위 방향."""
    best = float("inf")
    best_dir = (0.0, 0.0)
    for a, b in zip(points, points[1:]):
        d = _pt_seg_dist_m(p, a, b)
        if d < best:
            best = d
            best_dir = _polyline_dir(a, b)
    return best, best_dir


def polyline_nearby_fraction(
    points_a: Sequence[tuple[float, float]],
    points_b: Sequence[tuple[float, float]],
    radius_m: float = ARTERIAL_NEARBY_RADIUS_M,
    min_parallel_dot: float = 0.7,
) -> float:
    """선 A 표본점 중 선 B와 ``radius_m`` 이내에서 나란히(방향 유사) 달리는 비율(0~1).

    단순히 가까운 점만 세면 교차로에서 수직으로 지나가는 차도도 잡히므로,
    최근접 구간의 방향 벡터 내적으로 병렬 여부(기본 |dot| ≥ 0.7, 약 45° 이내)를
    함께 판정한다.
    """
    if len(points_a) < 2 or len(points_b) < 2:
        return 0.0
    samples = _sample_polyline(points_a)
    if not samples:
        return 0.0
    near = 0
    for lat, lng, a_dir in samples:
        dist, b_dir = _nearest_segment((lat, lng), points_b)
        if dist <= radius_m:
            dot = abs(a_dir[0] * b_dir[0] + a_dir[1] * b_dir[1])
            if dot >= min_parallel_dot:
                near += 1
    return near / len(samples)


def annotate_adjacent_arterials(
    segments: Sequence[Segment],
    radius_m: float = ARTERIAL_NEARBY_RADIUS_M,
    min_fraction: float = ARTERIAL_NEARBY_MIN_FRACTION,
) -> Sequence[Segment]:
    """``lanes`` 가 없는 세그먼트에 인접 2차선 이상 차도의 ``lanes``·``arterial_nearby`` 보강.

    한국 OSM에서는 보행로(footway/sidewalk)가 차도와 별도 way로 분리되어 있어
    보행로에 lanes 태그가 없는 경우가 많다. 같은 Overpass 응답 안의 차도 중
    25m 이내에 병렬로 붙어 있는 것을 찾아 차로 수를 복사하고 표시해 둔다.
    """
    roads = [
        s
        for s in segments
        if s.geometry and len(s.geometry) >= 2 and _is_arterial_roadway(s)
    ]
    if not roads:
        return segments
    for seg in segments:
        if seg.lanes is not None or seg.is_park or not seg.geometry or len(seg.geometry) < 2:
            continue
        if seg.osm_way_id is not None and any(r.osm_way_id == seg.osm_way_id for r in roads):
            continue
        best: Optional[Segment] = None
        best_frac = 0.0
        for road in roads:
            if road is seg:
                continue
            frac = polyline_nearby_fraction(seg.geometry, road.geometry, radius_m)
            if frac > best_frac:
                best, best_frac = road, frac
        if best is not None and best_frac >= min_fraction:
            seg.arterial_nearby = True
            seg.lanes = _inferred_lanes(best)
            seg.arterial_nearby_name = best.name
            seg.road_env = guess_road_env(seg)
    return segments


def parse_overpass_ways(elements: Sequence[dict[str, Any]]) -> list[Segment]:
    """Overpass ``out tags geom`` 응답을 Segment 목록으로 변환."""
    segments: list[Segment] = []
    for el in elements:
        if el.get("type") != "way" or not el.get("geometry"):
            continue
        tags = el.get("tags") or {}
        hw = _normalize_highway(tags)
        if not hw:
            continue
        points = [(float(p["lat"]), float(p["lon"])) for p in el["geometry"]]
        length = round(_polyline_length_m(points), 1)
        if length <= 0:
            continue

        lanes_raw = tags.get("lanes")
        lanes: Optional[int] = None
        if lanes_raw is not None:
            try:
                lanes = int(float(str(lanes_raw)))
            except ValueError:
                lanes = None

        width: Optional[float] = None
        for key in ("width", "sidewalk:width", "estimated_width"):
            raw = tags.get(key)
            if raw is not None:
                try:
                    width = float(str(raw).replace("m", "").strip())
                    break
                except ValueError:
                    continue

        name = str(tags.get("name", "")).strip() or "이름 없는 길"
        surface = str(tags.get("surface", "")).strip().lower() or None
        is_park = hw == "path" and (
            "공원" in name
            or "park" in str(tags.get("leisure", "")).lower()
            or surface in {"grass", "ground", "dirt", "woodchips", "earth"}
        )
        shaded = bool(is_park or str(tags.get("tree_row", "")).lower() == "yes")
        lit_raw = str(tags.get("lit", "")).lower()
        lit = True if lit_raw == "yes" else (False if lit_raw == "no" else None)

        seg = Segment(
            id=f"way-{el.get('id')}",
            name=name,
            length_m=length,
            highway=hw,
            sidewalk=_parse_sidewalk(tags),
            lanes=lanes,
            width_m=width,
            surface=surface,
            incline=_parse_incline(tags.get("incline")),
            has_stairs=hw == "steps",
            is_park=is_park,
            shaded=shaded,
            lit=lit,
            geometry=points,
            osm_way_id=int(el["id"]) if str(el.get("id", "")).isdigit() else None,
        )
        seg.road_env = guess_road_env(seg)
        segments.append(seg)
    annotate_adjacent_arterials(segments)
    return segments


def _downsample_polyline(
    geometries: Sequence[Sequence[Sequence[float]]], max_points: int = 60
) -> list[tuple[float, float]]:
    """경로 형상들([lng, lat] 목록)을 일정 간격으로 솎아낸 (lat, lng) 목록."""
    chains: list[list[tuple[float, float]]] = []
    total = 0.0
    for coords in geometries:
        pts = [(float(lat), float(lng)) for lng, lat in coords]
        if len(pts) < 2:
            continue
        chains.append(pts)
        total += _polyline_length_m(pts)
    if not chains or total <= 0:
        return []
    step = max(60.0, total / max(1, max_points - len(chains) * 2))
    picked: list[tuple[float, float]] = []
    for pts in chains:
        picked.append(pts[0])
        acc = 0.0
        last = pts[0]
        for p in pts[1:]:
            acc += haversine_m(last[0], last[1], p[0], p[1])
            last = p
            if acc >= step:
                picked.append(p)
                acc = 0.0
        if picked[-1] != pts[-1]:
            picked.append(pts[-1])
    return picked


def _overpass_query_around(points: Sequence[tuple[float, float]], radius_m: float = 80.0) -> str:
    coords = ",".join(f"{lat:.5f},{lng:.5f}" for lat, lng in points)
    highway_re = (
        "^(footway|pedestrian|path|steps|living_street|residential|service|"
        "tertiary|secondary|primary|unclassified|cycleway)$"
    )
    return (
        "[out:json][timeout:20];"
        "("
        f'way["highway"~"{highway_re}"](around:{radius_m:g},{coords});'
        ");"
        "out tags geom;"
    )


def _overpass_query_bbox(
    origin: LatLng, destination: LatLng, radius_m: float = 450.0
) -> str:
    dlat = radius_m / 110_540.0
    dlng = radius_m / (111_320.0 * max(0.2, math.cos(math.radians((origin.lat + destination.lat) / 2))))
    south = min(origin.lat, destination.lat) - dlat
    north = max(origin.lat, destination.lat) + dlat
    west = min(origin.lng, destination.lng) - dlng
    east = max(origin.lng, destination.lng) + dlng
    highway_re = (
        "^(footway|pedestrian|path|steps|living_street|residential|service|"
        "tertiary|secondary|primary|unclassified|cycleway)$"
    )
    return (
        "[out:json][timeout:20];"
        "("
        f'way["highway"~"{highway_re}"]({south:.6f},{west:.6f},{north:.6f},{east:.6f});'
        ");"
        "out tags geom;"
    )


def _run_overpass_query(query: str, timeout: float) -> list[dict[str, Any]]:
    cached = _overpass_cache.get(query)
    if cached is not None:
        return cached
    last_err: Optional[Exception] = None
    deadline = time.monotonic() + max(timeout * 2.5, timeout + 10.0)
    for url in OVERPASS_URLS:
        remaining = deadline - time.monotonic()
        if remaining <= 3.0:
            break
        try:
            payload = _http_json(
                url,
                data=urllib.parse.urlencode({"data": query}).encode("utf-8"),
                timeout=min(timeout, remaining),
            )
            elements = payload.get("elements")
            if not isinstance(elements, list):
                raise RuntimeError("Overpass 응답에 elements가 없습니다")
            _overpass_cache.set(query, elements)
            return elements
        except Exception as exc:  # noqa: BLE001 — 다음 미러로 재시도
            last_err = exc
            continue
    raise RuntimeError(f"Overpass API 호출 실패: {last_err}")


def fetch_overpass_segments(
    origin: LatLng,
    destination: LatLng,
    radius_m: float = 450.0,
    timeout: float = OVERPASS_TIMEOUT_S,
    via: Optional[Sequence[tuple[float, float]]] = None,
) -> list[Segment]:
    """보행 관련 OSM way를 받아 Segment로 변환.

    ``via`` (경로 선 위의 lat,lng 목록)가 있으면 그 선 주변(around)만 조회해
    응답을 작게 유지하고, 실패하면 출발·도착을 감싸는 사각형(bbox)으로 재시도한다.
    """
    queries: list[str] = []
    if via:
        queries.append(_overpass_query_around(via))
    queries.append(_overpass_query_bbox(origin, destination, radius_m))

    last_err: Optional[Exception] = None
    for query in queries:
        try:
            elements = _run_overpass_query(query, timeout)
            return parse_overpass_ways(elements)
        except Exception as exc:  # noqa: BLE001 — around 실패 시 bbox로
            last_err = exc
            continue
    raise RuntimeError(f"Overpass API 호출 실패: {last_err}")


# ── 고도(DEM) ─────────────────────────────────────────────────────────
def synthetic_elevation(lat: float, lng: float) -> float:
    """외부 고도 API 실패 시 쓰는 결정적 합성 지형(서울 기준 완만한 구릉)."""
    x = (lng - 126.94) * 111_320.0 * math.cos(math.radians(37.5))
    y = (lat - 37.50) * 110_540.0
    elev = 35.0 + 14.0 * math.sin(x / 260.0) + 9.0 * math.cos(y / 310.0) + 5.0 * math.sin((x + y) / 170.0)
    return round(elev, 1)


def fetch_elevations(
    points: Sequence[tuple[float, float]],
    timeout: float = DEFAULT_TIMEOUT_S,
    allow_fallback: bool = True,
) -> list[float]:
    """위경도 목록의 해발고도(m)를 Open-Meteo Elevation에서 조회.

    한 번에 최대 100개 지점까지 조회 가능하므로 청크로 나눠 호출하고,
    실패하면 ``allow_fallback`` 이 참일 때 합성 지형값을 돌려준다.
    """
    if not points:
        return []
    result: list[float] = []
    try:
        for i in range(0, len(points), 100):
            chunk = points[i : i + 100]
            chunk_key = ("elev", tuple((round(float(p[0]), 5), round(float(p[1]), 5)) for p in chunk))
            cached = _elevation_cache.get(chunk_key)
            if cached is not None:
                result.extend(cached)
                continue
            params = {
                "latitude": ",".join(f"{p[0]:.6f}" for p in chunk),
                "longitude": ",".join(f"{p[1]:.6f}" for p in chunk),
            }
            payload = _http_json(ELEVATION_URL, params=params, timeout=timeout)
            elevs = payload.get("elevation")
            if not isinstance(elevs, list) or len(elevs) != len(chunk):
                raise ValueError("고도 응답 형식이 예상과 다릅니다")
            values = [float(v) for v in elevs]
            _elevation_cache.set(chunk_key, values)
            result.extend(values)
        return result
    except Exception:
        if not allow_fallback:
            raise
        return [synthetic_elevation(lat, lng) for lat, lng in points]


# ── OSRM 보행 라우팅 ──────────────────────────────────────────────────
def _pt_seg_dist_m(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    """평면 근사(경위도→미터)로 점 p와 선분 ab 사이 거리."""
    lat0 = math.radians(p[0])
    kx = 111_320.0 * math.cos(lat0)
    ky = 110_540.0

    def to_xy(q: tuple[float, float]) -> tuple[float, float]:
        return ((q[1] - p[1]) * kx, (q[0] - p[0]) * ky)

    ax, ay = to_xy(a)
    bx, by = to_xy(b)
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / denom))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(cx, cy)


def match_point_to_way(
    lat: float, lng: float, ways: Sequence[Segment], max_dist_m: float = 35.0
) -> Optional[Segment]:
    """한 지점에 가장 가까운 OSM way를 찾는다(스냅 매칭)."""
    best: Optional[Segment] = None
    best_d = max_dist_m
    p = (lat, lng)
    for way in ways:
        geom = way.geometry
        if len(geom) < 2:
            continue
        for a, b in zip(geom, geom[1:]):
            d = _pt_seg_dist_m(p, a, b)
            if d < best_d:
                best_d = d
                best = way
    return best


def match_step_to_way(
    geometry: Sequence[tuple[float, float]],
    step_name: str,
    ways: Sequence[Segment],
    max_dist_m: float = 40.0,
) -> Optional[Segment]:
    """OSRM 스텝(선 형상 + 도로명)을 가장 잘 맞는 OSM way로 스냅.

    선 위 최대 5개 지점에서 가까운 way를 찾아 다수결로 고르되,
    스텝 도로명과 이름이 같은 way가 있으면 그것을 우선한다.
    """
    if not geometry:
        return None
    n = len(geometry)
    idxs = sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1})
    hits: list[Segment] = []
    for i in idxs:
        lat, lng = geometry[i]
        way = match_point_to_way(lat, lng, ways, max_dist_m)
        if way is not None:
            hits.append(way)
    if not hits:
        return None

    def majority(items: Sequence[Segment]) -> Segment:
        counts: dict[int, int] = {}
        by_key: dict[int, Segment] = {}
        for item in items:
            key = id(item)
            counts[key] = counts.get(key, 0) + 1
            by_key[key] = item
        return by_key[max(counts, key=lambda k: counts[k])]

    if step_name:
        named = [w for w in hits if w.name == step_name]
        if named:
            return majority(named)
    return majority(hits)


def fetch_foot_routes(
    origin: LatLng, destination: LatLng, timeout: float = DEFAULT_TIMEOUT_S
) -> list[dict[str, Any]]:
    """FOSSGIS OSRM 보행 프로필로 대안 경로(최대 3개)를 조회."""
    coords = f"{origin.lng:.6f},{origin.lat:.6f};{destination.lng:.6f},{destination.lat:.6f}"
    cached = _osrm_cache.get(coords)
    if cached is not None:
        return cached
    url = f"{OSRM_FOOT_URL}/{coords}"
    payload = _http_json(
        url,
        params={
            "alternatives": "3",
            "overview": "full",
            "geometries": "geojson",
            "steps": "true",
        },
        timeout=timeout,
    )
    routes = payload.get("routes") or []
    if not routes:
        raise RuntimeError("OSRM 보행 경로 응답이 비어 있습니다")
    _osrm_cache.set(coords, routes)
    return routes


def _sample_route_elevation(route: Route, step_m: float = LIVE_ELEVATION_STEP_M) -> None:
    """경로 전체 선을 따라 ``step_m`` 간격 지점의 고도를 채워 프로파일을 만든다."""
    chain: list[tuple[float, float, float]] = []  # (lat, lng, cumulative_m)
    total = 0.0
    for seg in route.segments:
        if not seg.geometry:
            # 형상이 없으면 세그먼트 경계만 기록
            total += seg.length_m
            continue
        for i, (lat, lng) in enumerate(seg.geometry):
            if i == 0 and chain:
                prev = chain[-1]
                d = haversine_m(prev[0], prev[1], lat, lng)
                if d < 0.5:
                    continue
                total += d
                chain.append((lat, lng, total))
            elif not chain:
                chain.append((lat, lng, total))
            else:
                prev = chain[-1]
                total += haversine_m(prev[0], prev[1], lat, lng)
                chain.append((lat, lng, total))

    if len(chain) < 2:
        route.elevation = [
            ElevationSample(0.0, 0.0),
            ElevationSample(max(route.segments[0].length_m if route.segments else 0.0, 1.0), 0.0),
        ]
        return

    route_dist = chain[-1][2]
    steps = max(2, int(math.ceil(route_dist / step_m)))
    sampled: list[tuple[float, float, float]] = []
    for i in range(steps + 1):
        want = route_dist * i / steps
        # want 지점을 선 상에서 보간
        for a, b in zip(chain, chain[1:]):
            if a[2] <= want <= b[2]:
                span = b[2] - a[2]
                t = 0.0 if span <= 0 else (want - a[2]) / span
                sampled.append(
                    (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, round(want, 1))
                )
                break
        else:
            sampled.append((chain[-1][0], chain[-1][1], round(want, 1)))

    elevs = fetch_elevations([(lat, lng) for lat, lng, _ in sampled])
    route.elevation = [
        ElevationSample(dist_m=d, elev_m=round(e, 2)) for (_, _, d), e in zip(sampled, elevs)
    ]


def build_live_routes(origin: LatLng, destination: LatLng) -> list[Route]:
    """실제 OSM 데이터로 후보 경로(최대 3개)를 구성한다. 실패 시 예외를 던진다."""
    raw_routes = fetch_foot_routes(origin, destination)
    geometries = [
        (r.get("geometry") or {}).get("coordinates") or [] for r in raw_routes[:3]
    ]
    ways = fetch_overpass_segments(
        origin, destination, via=_downsample_polyline(geometries) or None
    )
    if not ways:
        raise RuntimeError("주변 OSM 도로 태그를 찾지 못했습니다")

    routes: list[Route] = []
    labels = ["추천 경로", "대안 경로", "우회 경로"]
    for r_idx, raw in enumerate(raw_routes[:3]):
        leg = (raw.get("legs") or [{}])[0]
        steps = leg.get("steps") or []
        segments: list[Segment] = []
        street_names: dict[str, float] = {}
        cursor_m = 0.0

        for s_idx, step in enumerate(steps):
            length = float(step.get("distance") or 0.0)
            if length <= 0.5:
                continue
            coords = (step.get("geometry") or {}).get("coordinates") or []
            geometry = [(float(lat), float(lng)) for lng, lat in coords]
            if not geometry:
                # 스텝 형상이 없으면 전체 경로 형상의 일부를 쓸 수 없으므로 스킵
                geometry = []
            mid = geometry[len(geometry) // 2] if geometry else None
            if mid is None:
                # 스텝 형상이 없으면 출발→도착 직선 위에서 누적 거리 비율로 추정
                raw_total = max(1.0, float(raw.get("distance") or 1.0))
                ratio = min(1.0, cursor_m / raw_total)
                mid = (
                    origin.lat + (destination.lat - origin.lat) * ratio,
                    origin.lng + (destination.lng - origin.lng) * ratio,
                )
            step_name = str(step.get("name") or "").strip()
            way = match_step_to_way(geometry or [mid], step_name, ways)

            name = str(step.get("name") or "").strip() or (way.name if way else "이름 없는 길")
            if way is not None:
                seg = copy.copy(way)
                seg.id = f"r{r_idx + 1}-s{s_idx + 1}-{way.id}"
                seg.length_m = round(length, 1)
                seg.geometry = geometry or way.geometry
                seg.name = name
            else:
                seg = Segment(
                    id=f"r{r_idx + 1}-s{s_idx + 1}",
                    name=name,
                    length_m=round(length, 1),
                    highway="residential",
                    sidewalk=None,
                    lanes=None,
                    geometry=geometry,
                )
            seg.road_env = guess_road_env(seg)
            segments.append(seg)
            street_names[name] = street_names.get(name, 0.0) + length
            cursor_m += length

        if not segments:
            continue

        # 연속으로 같은 OSM way·도로명·도로 종류인 스텝을 합쳐 요약 가독성 확보
        merged: list[Segment] = []
        for seg in segments:
            if (
                merged
                and merged[-1].name == seg.name
                and merged[-1].highway == seg.highway
                and merged[-1].osm_way_id == seg.osm_way_id
            ):
                prev = merged[-1]
                prev.length_m = round(prev.length_m + seg.length_m, 1)
                if seg.geometry:
                    prev.geometry = list(prev.geometry) + (
                        seg.geometry[1:] if prev.geometry and prev.geometry[-1] == seg.geometry[0] else seg.geometry
                    )
            else:
                merged.append(seg)
        segments = merged

        top_names = [
            n for n, _ in sorted(street_names.items(), key=lambda kv: -kv[1]) if n and n != "이름 없는 길"
        ][:2]
        route = Route(
            id=f"live-r{r_idx + 1}",
            name=labels[r_idx] if r_idx < len(labels) else f"대안 {r_idx + 1}",
            summary=(" · ".join(top_names) + " 경유") if top_names else "보행 가능 도로 경유",
            segments=segments,
            elevation=[],
        )
        _sample_route_elevation(route)
        for seg, (_, max_slope, _) in zip(segments, segment_slopes(route, route.elevation)):
            seg.max_slope_pct = max_slope
        routes.append(route)

    if not routes:
        raise RuntimeError("보행 경로 후보를 만들지 못했습니다")
    return routes


# ── 오케스트레이터 ────────────────────────────────────────────────────
def resolve_walk_routes(origin: LatLng, destination: LatLng, *, allow_live: bool = True) -> RouteResolution:
    """요청 좌표에 대한 후보 경로를 결정한다.

    1. 시안 프리셋과 가까우면 → 예시 데이터(``demo``)
    2. 아니면 실시간 OSM/OSRM/DEM 조회(``live``)
    3. 실패 → 가장 가까운 시안 코스 예시로 폴백(``demo-fallback``)
    """
    preset_id = find_preset(origin, destination)
    if preset_id is not None:
        return RouteResolution(routes=build_demo_routes(preset_id), source="demo", course_id=preset_id)

    if allow_live:
        try:
            routes = build_live_routes(origin, destination)
            return RouteResolution(routes=routes, source="live", course_id=None)
        except Exception as exc:  # noqa: BLE001 — 어떤 외부 실패든 폴백
            fallback_id = nearest_preset(origin, destination)
            return RouteResolution(
                routes=build_demo_routes(fallback_id),
                source="demo-fallback",
                course_id=fallback_id,
                notice=(
                    "실시간 OSM/고도 조회에 실패해 가장 가까운 시안 코스의 예시 데이터로 대체했습니다 "
                    f"({type(exc).__name__}: {exc})"
                ),
            )

    fallback_id = nearest_preset(origin, destination)
    return RouteResolution(
        routes=build_demo_routes(fallback_id),
        source="demo-fallback",
        course_id=fallback_id,
        notice="실시간 조회가 비활성화되어 가장 가까운 시안 코스의 예시 데이터로 대체했습니다",
    )
