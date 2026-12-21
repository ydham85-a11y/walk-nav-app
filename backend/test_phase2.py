"""Phase 2 기능 테스트: 장소 검색 · 인접 차도 매칭 · TTL 캐시 (네트워크 없이 실행).

실행:
    cd projects/walk-nav-app/backend
    python -m pytest test_phase2.py -v
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import main
import osm_client
import places
import scoring
from cache import TTLCache
from main import app, clear_caches
from scoring import Segment

client = TestClient(app)

C1_ORIGIN = {"lat": 37.5031, "lng": 126.9477}
C1_DEST = {"lat": 37.4964, "lng": 126.9430}


@pytest.fixture(autouse=True)
def _clean_caches():
    clear_caches()
    yield
    clear_caches()


# ── TTL 캐시 단위 테스트 ──────────────────────────────────────────────
def test_ttl_cache_hits_and_expires_with_clock():
    now = [100.0]
    cache = TTLCache(ttl=5.0, maxsize=8, clock=lambda: now[0])
    cache.set("a", {"v": 1})
    assert cache.get("a") == {"v": 1}
    assert cache.hits == 1

    now[0] = 104.999
    assert cache.get("a") == {"v": 1}

    now[0] = 105.0  # TTL 경과
    assert cache.get("a") is None
    assert cache.misses == 1
    assert len(cache) == 0


def test_ttl_cache_evicts_least_recently_used():
    cache = TTLCache(ttl=60.0, maxsize=2)
    cache.set("a", 1)
    cache.set("b", 2)
    assert cache.get("a") == 1  # a 를 최근 사용으로 갱신
    cache.set("c", 3)  # maxsize 초과 → b 제거
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3
    assert len(cache) == 2


def test_ttl_cache_set_custom_ttl_and_clear():
    now = [0.0]
    cache = TTLCache(ttl=10.0, maxsize=4, clock=lambda: now[0])
    cache.set("short", 1, ttl=2.0)
    now[0] = 3.0
    assert cache.get("short") is None
    cache.set("x", 1)
    cache.clear()
    assert len(cache) == 0 and cache.hits == 0 and cache.misses == 0


# ── 장소 검색 ─────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "query, expected_name",
    [
        ("상도역", "상도역"),
        ("은천동작은도서관", "은천동작은도서관"),
        ("보라매역", "보라매역"),
        ("김영삼도서관", "김영삼도서관"),
        ("서울시청", "서울시청"),
        ("동대문 문구거리", "동대문 문구거리"),
    ],
)
def test_places_search_local_presets_endpoint(query, expected_name):
    # allow_live=false → 프리셋 로컬 매칭만 사용
    res = client.get("/api/places/search", params={"q": query, "allow_live": "false"})
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"places"}
    found = body["places"]
    assert found and found[0]["name"] == expected_name
    assert found[0]["source"] == "local"
    assert set(found[0]) == {"name", "address", "lat", "lon", "source"}
    assert isinstance(found[0]["lat"], float) and isinstance(found[0]["lon"], float)


def test_places_search_local_fallback_on_network_failure(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(places, "_nominatim_search", boom)
    res = client.get(
        "/api/places/search",
        params={"q": "도서관", "lat": 37.50, "lon": 126.94},
    )
    assert res.status_code == 200
    found = res.json()["places"]
    assert {p["name"] for p in found} >= {"은천동작은도서관", "김영삼도서관"}
    assert all(p["source"] == "local" for p in found)


def test_places_search_uses_nominatim_params_and_schema(monkeypatch):
    captured: dict = {}

    def fake_http_json(url, *, params=None, data=None, timeout=12.0):
        captured["url"] = url
        captured["params"] = params
        return [
            {
                "name": "상도역",
                "display_name": "상도역, 상도로, 상도1동, 동작구, 서울특별시, 대한민국",
                "lat": "37.501894",
                "lon": "126.948525",
            },
            {
                "name": "",
                "display_name": "상도근린공원, 동작구, 서울특별시, 대한민국",
                "lat": "37.5001",
                "lon": "126.9450",
            },
        ]

    monkeypatch.setattr(osm_client, "_http_json", fake_http_json)
    res = client.get(
        "/api/places/search",
        params={"q": "상도역", "lat": 37.5020, "lon": 126.9419},
    )
    assert res.status_code == 200
    found = res.json()["places"]
    assert found[0] == {
        "name": "상도역",
        "address": "상도역, 상도로, 상도1동, 동작구, 서울특별시, 대한민국",
        "lat": 37.501894,
        "lon": 126.948525,
        "source": "nominatim",
    }
    assert found[1]["name"] == "상도근린공원"  # display_name 첫 조각으로 이름 보완

    assert captured["url"] == places.NOMINATIM_URL
    p = captured["params"]
    assert p["q"] == "상도역"
    assert p["accept-language"] == "ko"
    assert p["countrycodes"] == "kr"
    assert p["format"] == "jsonv2"
    assert "viewbox" in p and p["bounded"] == "0"


def test_places_search_caches_nominatim_query(monkeypatch):
    calls = {"n": 0}

    def fake_nominatim(query, lat, lon, limit, timeout=8.0):
        calls["n"] += 1
        return [
            {
                "name": "서울시청",
                "address": "서울특별시 중구 세종대로 110",
                "lat": 37.5663,
                "lon": 126.9779,
                "source": "nominatim",
            }
        ]

    monkeypatch.setattr(places, "_nominatim_search", fake_nominatim)
    params = {"q": "서울시청", "lat": 37.5, "lon": 126.95}
    for _ in range(3):
        res = client.get("/api/places/search", params=params)
        assert res.status_code == 200
    assert calls["n"] == 1  # 같은 질의는 캐시 재사용

    client.get("/api/places/search", params={"q": "서울시청", "lat": 37.566, "lon": 126.978})
    assert calls["n"] == 2  # 위치가 다르면 새로 조회


def test_places_search_rejects_blank_query():
    res = client.get("/api/places/search", params={"q": "   ", "allow_live": "false"})
    assert res.status_code == 422
    res = client.get("/api/places/search")
    assert res.status_code == 422


# ── 인접 차도 매칭 ────────────────────────────────────────────────────
def _overpass_way(way_id: int, tags: dict, pts: list[tuple[float, float]]) -> dict:
    return {
        "type": "way",
        "id": way_id,
        "tags": tags,
        "geometry": [{"lat": lat, "lon": lon} for lat, lon in pts],
    }


def test_parse_overpass_ways_matches_adjacent_arterial_road():
    lat = 37.5030
    foot = [(lat, 126.9430), (lat, 126.9450)]
    near_road = [(lat + 0.0001, 126.9430), (lat + 0.0001, 126.9450)]  # 약 11m 북쪽
    far_road = [(lat + 0.0020, 126.9430), (lat + 0.0020, 126.9450)]  # 약 220m 북쪽

    segs = osm_client.parse_overpass_ways(
        [
            _overpass_way(1, {"highway": "footway"}, foot),
            _overpass_way(2, {"highway": "primary", "lanes": "4", "name": "상도로"}, near_road),
            _overpass_way(3, {"highway": "primary", "lanes": "4", "name": "먼길"}, far_road),
        ]
    )
    by_id = {s.id: s for s in segs}
    walk = by_id["way-1"]
    assert walk.lanes == 4  # 인접 차도 lanes 보강
    assert walk.arterial_nearby is True
    assert walk.arterial_nearby_name == "상도로"
    assert "옆 차도 왕복 4차선" in walk.road_env
    # 인접 차도 매칭으로 보행로도 '2차선 이상 도로변' 점수를 받는다
    assert scoring.arterial_quality(walk) == pytest.approx(1.0)


def test_adjacent_arterial_infers_lanes_from_highway_class():
    lat = 37.5030
    foot = [(lat, 126.9430), (lat, 126.9450)]
    secondary = [(lat - 0.0001, 126.9430), (lat - 0.0001, 126.9450)]  # 약 11m 남쪽, lanes 태그 없음

    segs = osm_client.parse_overpass_ways(
        [
            _overpass_way(10, {"highway": "footway"}, foot),
            _overpass_way(11, {"highway": "secondary", "name": "성대로"}, secondary),
        ]
    )
    walk = next(s for s in segs if s.id == "way-10")
    assert walk.arterial_nearby is True
    assert walk.lanes == 2  # secondary 위계에서 추정
    assert scoring.arterial_quality(walk) == pytest.approx(1.0)


def test_far_or_perpendicular_road_is_not_matched():
    lat, lon = 37.5030, 126.9430
    foot = [(lat, lon), (lat, lon + 0.002)]
    far = [(lat + 0.003, lon), (lat + 0.003, lon + 0.002)]  # ~330m 북쪽
    crossing = [(lat - 0.0002, lon + 0.001), (lat + 0.0002, lon + 0.001)]  # 수직 교차(약 60m 길이)

    segs = osm_client.parse_overpass_ways(
        [
            _overpass_way(20, {"highway": "footway"}, foot),
            _overpass_way(21, {"highway": "primary", "lanes": "4"}, far),
            _overpass_way(22, {"highway": "secondary", "lanes": "4"}, crossing),
        ]
    )
    walk = next(s for s in segs if s.id == "way-20")
    assert walk.lanes is None
    assert walk.arterial_nearby is False
    assert scoring.arterial_quality(walk) == 0.0


def test_park_path_is_not_given_arterial_nearby():
    lat = 37.5030
    park_path = [(lat, 126.9430), (lat, 126.9450)]
    road = [(lat + 0.0001, 126.9430), (lat + 0.0001, 126.9450)]
    segs = osm_client.parse_overpass_ways(
        [
            _overpass_way(30, {"highway": "path", "name": "상도근린공원길"}, park_path),
            _overpass_way(31, {"highway": "primary", "lanes": "4", "name": "상도로"}, road),
        ]
    )
    path = next(s for s in segs if s.id == "way-30")
    assert path.arterial_nearby is False
    assert scoring.arterial_quality(path) == 0.0


def test_arterial_quality_with_arterial_nearby_flag():
    plain_footway = Segment(id="f", name="보행로", length_m=100, highway="footway")
    nearby_footway = Segment(
        id="f2", name="보행로", length_m=100, highway="footway", lanes=4, arterial_nearby=True
    )
    one_lane = Segment(
        id="f3", name="보행로", length_m=100, highway="footway", lanes=1, arterial_nearby=True
    )
    park = Segment(
        id="p", name="공원길", length_m=100, highway="path", lanes=4, arterial_nearby=True, is_park=True
    )
    assert scoring.arterial_quality(plain_footway) == 0.0
    assert scoring.arterial_quality(nearby_footway) == 1.0
    assert scoring.arterial_quality(one_lane) == 0.0
    assert scoring.arterial_quality(park) == 0.0


# ── 외부 질의·경로 해석 캐시 스모크 ───────────────────────────────────
def test_overpass_query_cache_avoids_repeat_http(monkeypatch):
    calls = {"n": 0}

    def fake_http_json(url, *, params=None, data=None, timeout=12.0):
        calls["n"] += 1
        return {"elements": [{"type": "way", "id": 1}]}

    monkeypatch.setattr(osm_client, "_http_json", fake_http_json)
    first = osm_client._run_overpass_query("query-A", 5.0)
    second = osm_client._run_overpass_query("query-A", 5.0)
    assert first == second == [{"type": "way", "id": 1}]
    assert calls["n"] == 1
    osm_client._run_overpass_query("query-B", 5.0)
    assert calls["n"] == 2


def test_walk_routes_cache_reused_across_option_toggles(monkeypatch):
    calls = {"n": 0}
    real = osm_client.resolve_walk_routes

    def counted(origin, destination, *, allow_live=True):
        calls["n"] += 1
        return real(origin, destination, allow_live=allow_live)

    monkeypatch.setattr(osm_client, "resolve_walk_routes", counted)

    def post(**extra):
        payload = {"origin": C1_ORIGIN, "destination": C1_DEST, "allow_live": False}
        payload.update(extra)
        return client.post("/api/routes/walk", json=payload)

    walk = post(options={"walk": True})
    gentle = post(options={"gentle": True})
    assert walk.status_code == gentle.status_code == 200
    assert calls["n"] == 1  # 같은 출발·도착 → 경로 해석 캐시 재사용
    # 옵션에 따른 순위 재계산은 그대로 반영된다
    assert walk.json()["routes"][0]["id"] == "c1r2"
    assert gentle.json()["routes"][0]["id"] == "c1r1"

    # 다른 좌표는 새로 계산
    post(origin={"lat": 37.4996, "lng": 126.9215}, destination={"lat": 37.5052, "lng": 126.9481})
    assert calls["n"] == 2


def test_walk_response_includes_arterial_nearby_field():
    res = client.post(
        "/api/routes/walk",
        json={"origin": C1_ORIGIN, "destination": C1_DEST, "allow_live": False},
    )
    assert res.status_code == 200
    for route in res.json()["routes"]:
        for seg in route["segments"]:
            assert "arterial_nearby" in seg
            assert seg["arterial_nearby"] is False  # 시안 데이터는 기본값


def test_clear_caches_resets_route_cache(monkeypatch):
    calls = {"n": 0}
    real = osm_client.resolve_walk_routes

    def counted(origin, destination, *, allow_live=True):
        calls["n"] += 1
        return real(origin, destination, allow_live=allow_live)

    monkeypatch.setattr(osm_client, "resolve_walk_routes", counted)
    payload = {"origin": C1_ORIGIN, "destination": C1_DEST, "allow_live": False}
    client.post("/api/routes/walk", json=payload)
    main.clear_caches()
    client.post("/api/routes/walk", json=payload)
    assert calls["n"] == 2
