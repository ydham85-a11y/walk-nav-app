"""장소 검색: OpenStreetMap Nominatim + 프리셋 장소 로컬 매칭 폴백.

* 실시간: Nominatim ``/search`` (한국어 ``accept-language=ko``, ``countrycodes=kr``,
  ``lat``/``lon`` 이 있으면 그 주변을 viewbox 로 우선 편향)
* 폴백: 네트워크 실패·결과 없음 시 시안 프리셋 장소(상도역, 은천동작은도서관,
  보라매역, 김영삼도서관, 서울시청, 동대문 문구거리 등) 로컬 매칭
* 동일 질의는 짧은 TTL 캐시로 재조회
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence

try:  # 패키지/단독 실행 모두 지원
    from .cache import TTLCache
    from . import osm_client
except ImportError:  # pragma: no cover
    from cache import TTLCache
    import osm_client

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_TIMEOUT_S = 8.0
NOMINATIM_CACHE_TTL_S = 300.0
NOMINATIM_RESULT_LIMIT = 8
#: lat/lon 주변 편향 viewbox 크기(도) — 약 30km×28km
VIEWBOX_DEG_LAT = 0.25
VIEWBOX_DEG_LON = 0.35

_nominatim_cache = TTLCache(ttl=NOMINATIM_CACHE_TTL_S, maxsize=128)


@dataclass(frozen=True)
class LocalPlace:
    name: str
    address: str
    lat: float
    lon: float
    aliases: tuple[str, ...] = ()


#: 시안 프리셋 코스의 출발/도착 장소와 주변 기준점 (좌표는 동 단위 근사값)
PRESET_PLACES: tuple[LocalPlace, ...] = (
    LocalPlace("상도역", "서울특별시 동작구 상도동 (7호선)", 37.5031, 126.9477, ("상도역", "상도지하철역", "상도")),
    LocalPlace(
        "은천동작은도서관",
        "서울특별시 관악구 은천동",
        37.4964,
        126.9430,
        ("은천동 작은도서관", "은천동작은도서관", "은천도서관", "작은도서관"),
    ),
    LocalPlace("보라매역", "서울특별시 동작구 보라매동 (7호선·신림선)", 37.4996, 126.9215, ("보라매역", "보라매지하철역")),
    LocalPlace(
        "김영삼도서관",
        "서울특별시 동작구 성대전동길 (보라매공원 인근)",
        37.5052,
        126.9481,
        ("김영삼도서관", "김영삼 도서관", "성대전동길 도서관"),
    ),
    LocalPlace("서울시청", "서울특별시 중구 세종대로 110", 37.5663, 126.9779, ("서울시청", "시청", "서울특별시청")),
    LocalPlace(
        "동대문 문구거리",
        "서울특별시 종로구 창신동 (동대문 문구도매상가)", 
        37.5701,
        127.0094,
        ("동대문 문구거리", "동대문문구거리", "문구거리", "동대문"),
    ),
    LocalPlace("장승배기역", "서울특별시 동작구 상도동 (7호선)", 37.5049, 126.9420, ("장승배기역", "장승배기")),
    LocalPlace("보라매공원", "서울특별시 동작구 여의대방로20길", 37.4965, 126.9235, ("보라매공원", "보라매 공원")),
)


def clear_caches() -> None:
    _nominatim_cache.clear()


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", text or "").strip().lower()


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return osm_client.haversine_m(lat1, lon1, lat2, lon2)


def _local_match_score(query: str, place: LocalPlace) -> int:
    """질의와 장소 이름·별칭·주소의 로컬 매칭 점수(0=불일치)."""
    q = _normalize(query)
    if not q:
        return 0
    names = [_normalize(place.name), *(_normalize(a) for a in place.aliases)]
    address = _normalize(place.address)
    haystacks = [*names, address]

    best = 0
    for name in names:
        if not name:
            continue
        if q == name:
            best = max(best, 100)
        elif name.startswith(q):
            best = max(best, 80)
        elif q in name:
            best = max(best, 65)
    tokens = [t for t in re.split(r"\s+", query.strip().lower()) if t]
    if len(tokens) > 1 and any(all(t in h for t in tokens) for h in haystacks):
        best = max(best, 70)
    if q in address:
        best = max(best, 40)
    return best


def _local_search(
    query: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    limit: int = NOMINATIM_RESULT_LIMIT,
) -> list[dict[str, Any]]:
    scored: list[tuple[int, float, LocalPlace]] = []
    for place in PRESET_PLACES:
        score = _local_match_score(query, place)
        if score <= 0:
            continue
        dist = _haversine_m(lat, lon, place.lat, place.lon) if lat is not None and lon is not None else 0.0
        scored.append((score, dist, place))
    scored.sort(key=lambda item: (-item[0], item[1], item[2].name))
    return [
        {
            "name": place.name,
            "address": place.address,
            "lat": place.lat,
            "lon": place.lon,
            "source": "local",
        }
        for _, _, place in scored[:limit]
    ]


def _parse_nominatim(items: Sequence[dict[str, Any]] | Any, limit: int) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, float, float]] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            plat = float(item.get("lat"))
            plon = float(item.get("lon"))
        except (TypeError, ValueError):
            continue
        display = str(item.get("display_name") or "").strip()
        name = str(item.get("name") or "").strip()
        if not name and display:
            name = display.split(",")[0].strip()
        if not name:
            continue
        key = (_normalize(name), round(plat, 5), round(plon, 5))
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "name": name,
                "address": display or name,
                "lat": round(plat, 6),
                "lon": round(plon, 6),
                "source": "nominatim",
            }
        )
        if len(out) >= limit:
            break
    return out


def _nominatim_search(
    query: str,
    lat: Optional[float],
    lon: Optional[float],
    limit: int,
    timeout: float = NOMINATIM_TIMEOUT_S,
) -> list[dict[str, Any]]:
    """Nominatim 검색 1회 호출. 한국어·한국 한정, lat/lon 주변 우선."""
    params: dict[str, str] = {
        "q": query,
        "format": "jsonv2",
        "addressdetails": "1",
        "limit": str(max(1, limit)),
        "accept-language": "ko",
        "countrycodes": "kr",
        "dedupe": "1",
    }
    if lat is not None and lon is not None:
        left = lon - VIEWBOX_DEG_LON
        right = lon + VIEWBOX_DEG_LON
        top = lat + VIEWBOX_DEG_LAT
        bottom = lat - VIEWBOX_DEG_LAT
        params["viewbox"] = f"{left:.6f},{top:.6f},{right:.6f},{bottom:.6f}"
        params["bounded"] = "0"  # 주변을 우선하되 한국 전역 결과도 허용

    payload = osm_client._http_json(NOMINATIM_URL, params=params, timeout=timeout)  # noqa: SLF001
    return _parse_nominatim(payload, limit)


def _dedupe_places(places: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for place in places:
        duplicate = False
        for existing in out:
            same_name = _normalize(place["name"]) == _normalize(existing["name"])
            near = _haversine_m(place["lat"], place["lon"], existing["lat"], existing["lon"]) < 150.0
            if same_name or (same_name and near):
                duplicate = True
                break
            # 이름이 달라도 150m 이내 동일 좌표면 중복으로 본다
            if near and _normalize(place["name"]) in _normalize(existing["name"]):
                duplicate = True
                break
        if duplicate:
            continue
        out.append(place)
        if len(out) >= limit:
            break
    return out


def search_places(
    query: str,
    *,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    allow_live: bool = True,
    limit: int = NOMINATIM_RESULT_LIMIT,
    timeout: float = NOMINATIM_TIMEOUT_S,
) -> list[dict[str, Any]]:
    """장소 검색. Nominatim 결과 우선, 실패/빈 결과 시 프리셋 로컬 매칭 폴백."""
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(20, int(limit)))

    live: list[dict[str, Any]] = []
    if allow_live:
        cache_key = (
            "nominatim",
            _normalize(q),
            round(lat, 2) if lat is not None else None,
            round(lon, 2) if lon is not None else None,
            limit,
        )
        cached = _nominatim_cache.get(cache_key)
        if cached is not None:
            live = cached
        else:
            try:
                live = _nominatim_search(q, lat, lon, limit, timeout=timeout)
                _nominatim_cache.set(cache_key, live)
            except Exception:  # noqa: BLE001 — 어떤 네트워크 실패든 로컬 폴백
                live = []

    local = _local_search(q, lat, lon, limit)
    if live:
        return _dedupe_places([*live, *local], limit)
    return local[:limit]
