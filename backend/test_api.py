"""FastAPI 엔드포인트 스모크 테스트 (TestClient, 외부 네트워크 없이 실행).

실행:
    cd projects/walk-nav-app/backend
    python -m pytest test_api.py -v

모든 요청에 ``allow_live=False`` 를 주거나 시안 프리셋 좌표를 사용하므로
Overpass/OSRM/Open-Meteo 를 호출하지 않는다.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def post_walk(**body):
    payload = {"allow_live": False}
    payload.update(body)
    return client.post("/api/routes/walk", json=payload)


C1_ORIGIN = {"lat": 37.5031, "lng": 126.9477}
C1_DEST = {"lat": 37.4964, "lng": 126.9430}
C2_ORIGIN = {"lat": 37.4996, "lng": 126.9215}
C2_DEST = {"lat": 37.5052, "lng": 126.9481}
C3_ORIGIN = {"lat": 37.5663, "lng": 126.9779}
C3_DEST = {"lat": 37.5701, "lng": 127.0094}


def test_health():
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "walk-nav-backend"


def test_presets_lists_three_courses():
    res = client.get("/api/presets")
    assert res.status_code == 200
    presets = res.json()["presets"]
    assert [p["id"] for p in presets] == ["c1", "c2", "c3"]
    assert all(p["name"] and p["origin"]["lat"] for p in presets)


def test_walk_default_weights_on_c1():
    res = post_walk(origin=C1_ORIGIN, destination=C1_DEST)
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "demo"
    assert body["course_id"] == "c1"
    assert body["applied_weights"] == {"walk": 0.35, "arterial": 0.15, "gentle": 0.30, "park": 0.20}

    routes = body["routes"]
    assert len(routes) == 3
    assert [r["rank"] for r in routes] == [1, 2, 3]
    assert [r["recommended"] for r in routes] == [True, False, False]
    assert routes[0]["id"] == "c1r1"  # 큰길 우회길
    assert routes[0]["score"] >= routes[1]["score"] >= routes[2]["score"]

    top = routes[0]
    assert top["basis"].startswith("기본 균형 기준")
    assert set(top["dimension_scores"]) == {"walk", "arterial", "gentle", "park"}
    metrics = top["metrics"]
    assert metrics["distance_m"] == 2100.0
    assert metrics["gain_m"] > 30
    assert metrics["max_slope_pct"] > 5
    assert 0 <= metrics["walk_ratio"] <= 1

    # 고도 프로파일: 0m에서 시작해 총 거리에서 끝나고 경사 값이 채워져 있다
    profile = top["elevation_profile"]
    assert profile[0]["dist_m"] == 0.0
    assert profile[-1]["dist_m"] == round(metrics["distance_m"], 1)
    assert any(abs(p["slope_pct"]) > 1.0 for p in profile)
    assert top["elevation"]["gain_m"] == metrics["gain_m"]

    # 구간별 상세: 도로 환경, 경사, 신호(품질) 값, 선 형상
    segs = top["segments"]
    assert len(segs) == 4
    assert segs[0]["start_m"] == 0.0
    assert segs[-1]["end_m"] == metrics["distance_m"]
    for s in segs:
        assert s["road_env"]
        assert s["geometry"] and len(s["geometry"][0]) == 2
        assert 0.0 <= s["walk_quality"] <= 1.0
        assert 0.0 <= s["arterial_quality"] <= 1.0
        assert 0.0 <= s["park_quality"] <= 1.0
    assert "왕복 4차선" in segs[0]["road_env"]
    assert segs[0]["lanes"] == 4 and segs[0]["sidewalk"] == "both"


def test_walk_option_toggle_switches_recommended():
    # 보행자로 확보 옵션만 켜면 c1 보행로 중심길이 1순위
    res = post_walk(origin=C1_ORIGIN, destination=C1_DEST, options={"walk": True})
    assert res.status_code == 200
    body = res.json()
    assert body["applied_weights"]["walk"] == 0.35
    assert body["applied_weights"]["gentle"] == 0.0
    assert body["routes"][0]["id"] == "c1r2"
    assert body["routes"][0]["basis"].startswith("켜진 기준 1가지로 계산")


def test_explicit_weights_override_options():
    res = post_walk(
        origin=C2_ORIGIN,
        destination=C2_DEST,
        weights={"arterial": 1.0, "gentle": 0.0, "walk": 0.0, "park": 0.0},
        options={"park": True},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["routes"][0]["id"] == "c2r2"  # 큰길 평탄길
    assert body["applied_weights"]["arterial"] == 1.0
    assert body["applied_weights"]["park"] == 0.0


def test_gentle_option_on_c3():
    res = post_walk(origin=C3_ORIGIN, destination=C3_DEST, options={"gentle": True})
    assert res.status_code == 200
    assert res.json()["routes"][0]["id"] == "c3r2"  # 종로 큰길


def test_invalid_weights_rejected():
    res = post_walk(origin=C1_ORIGIN, destination=C1_DEST, weights={"teleport": 1})
    assert res.status_code == 422
    res = post_walk(origin=C1_ORIGIN, destination=C1_DEST, weights={"walk": -1})
    assert res.status_code == 422


def test_too_close_points_rejected():
    res = post_walk(origin=C1_ORIGIN, destination={"lat": 37.50311, "lng": 126.94771})
    assert res.status_code == 422


def test_unknown_coordinates_fall_back_without_network():
    # 시안 프리셋과 먼 좌표 + allow_live=False → 가장 가까운 시안 코스 예시로 폴백
    res = post_walk(
        origin={"lat": 37.5500, "lng": 126.9800},
        destination={"lat": 37.5600, "lng": 127.0000},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "demo-fallback"
    assert body["notice"]
    assert len(body["routes"]) == 3
    assert [r["rank"] for r in body["routes"]] == [1, 2, 3]


def test_custom_options_all_false_uses_defaults():
    res = post_walk(
        origin=C3_ORIGIN,
        destination=C3_DEST,
        options={"walk": False, "arterial": False, "gentle": False, "park": False},
    )
    assert res.status_code == 200
    assert res.json()["applied_weights"] == {
        "walk": 0.35,
        "arterial": 0.15,
        "gentle": 0.30,
        "park": 0.20,
    }
