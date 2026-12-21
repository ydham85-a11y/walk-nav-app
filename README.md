# 📱 도보 길찾기 앱 (Walk Nav App)

> **고도 변화 + 보행자로 확보 여부 + 2차선 이상 도로변 여부**를 따져 걷기 좋은 길을 추천하는 iOS·Android 겸용 도보 길찾기 앱의 프로젝트 뼈대입니다.
> 시안 미니앱(`mini-apps/walk-nav-proto/`)에서 검증한 UX·데이터 모델·점수 규칙을 그대로 **React Native(Expo) 앱 + FastAPI 백엔드**로 옮겨 실행 가능한 형태로 구축했습니다.

---

## 1. 한눈에 보기

| 구분 | 내용 | 상태 |
| --- | --- | --- |
| 모바일 앱 | React Native **Expo SDK 58** + TypeScript (`mobile/`) — 출발/도착 장소 검색·GPS(`expo-location`)·프리셋 3곳 | 타입체크(`tsc --noEmit`)·iOS JS 번들(Metro export) 통과 |
| 백엔드 | Python **FastAPI** (`backend/`) — 스코어링 엔진 + OSM/고도/장소 검색 클라이언트 + TTL 캐시 | 테스트 **76개 전체 통과** (`pytest`) |
| 스코어링 엔진 | 4개 옵션 차원 점수(0~100) + 가중 평균 랭킹, 고도 프로파일 분석, 인접 차도 매칭 보강 | 단위 테스트 44개 |
| 데이터 | 무료 공개 API(Overpass · OSRM foot · Open-Meteo 고도) + 시안 예시 데이터 폴백 | 실시간 호출·폴백 모두 동작 확인 |
| 시안 코스 | 상도역→은천동작은도서관 / 보라매역→김영삼도서관 / 서울시청→동대문 문구거리 | 경로 3개 × 3개 코스 = 9개 후보 경로 |

### 어떻게 동작하나
1. 앱에서 **출발지·도착지**를 검색(또는 프리셋 3곳 선택 / **내 위치** / 출발↔도착 바꾸기)하고 **보행 옵션(4개 토글)** 을 고릅니다.
2. 옵션을 켜고 끌 때마다 앱이 백엔드 `POST /api/routes/walk`를 호출합니다(백엔드는 짧은 TTL 캐시로 반복 토글을 빠르게 처리).
3. 백엔드는 후보 경로 3개를 옵션 가중치로 채점·순위 매겨 **경로 카드(점수·소요 시간·누적 상승·최대 경사·보행로 확보율·2차선↑ 도로변 비율)**, **고도 프로파일**, **구간별 도로 환경**을 돌려줍니다.
4. 앱은 1순위 경로를 추천 배지와 함께 맨 위에 두고, 선택한 경로의 **SVG 미니 지도**, **인터랙티브 고도 차트**, **구간별 안내**를 그립니다. 차트를 끌면 거리·해발고도·경사도·도로 환경 수치와 지도 마커가 함께 움직입니다.

---

## 2. 아키텍처

```
┌─────────────────────────────── 모바일 앱 (Expo Go / iOS·Android) ───────────────────────────────┐
│  App.tsx                                                                                       │
│   ├─ 출발지·도착지 카드 (장소 검색 · 내 위치(GPS) · 출발↔도착 바꾸기)                             │
│   ├─ 구간 선택 칩 (시안 프리셋 3곳)                                                              │
│   ├─ PlaceSearchModal.tsx  장소 검색 모달 (GET /api/places/search)                               │
│   ├─ OptionChips.tsx       보행 옵션 4토글 (walk / arterial / gentle / park)                     │
│   ├─ RouteCard.tsx         경로 비교 카드 (점수·추천 배지·4개 핵심 지표)                            │
│   ├─ RouteMap.tsx          SVG 미니 지도 (구간 색상·출발/도착 핀·현재 지점 마커)                    │
│   ├─ ElevationChart.tsx    SVG 고도 차트 (PanResponder 드래그/탭, 접근성 adjustable)              │
│   └─ src/api/routes.ts     fetch 클라이언트 (EXPO_PUBLIC_API_URL, 장소 검색 포함)                 │
└───────────────────────────────────────────┬────────────────────────────────────────────────────┘
                                            │ POST /api/routes/walk  {origin, destination, options | weights}
                                            │ GET  /api/places/search?q=...&lat=...&lon=...
                                            ▼
┌─────────────────────────────── 백엔드 (FastAPI, backend/) ──────────────────────────────────────┐
│  main.py        요청 검증(Pydantic) · 응답 직렬화 · CORS · 캐시 · /health · /api/presets ·       │
│                 /api/places/search · /api/routes/walk                                           │
│  places.py      장소 검색: Nominatim(한국어·한국) + 프리셋 로컬 매칭 폴백                        │
│  cache.py       인메모리 TTL·LRU 캐시 (경로 해석 · Overpass/OSRM/고도/Nominatim 질의)            │
│  scoring.py     순수 함수 스코어링 엔진                                                          │
│                 · 세그먼트 품질: walk_quality / arterial_quality / park_quality                   │
│                 · 고도 분석: 누적 상승·하강, 최대 경사, 급경사(>6%) 비율                            │
│                 · 차원 점수 4종(0~100) + 가중 평균 → 순위·추천 배지                                 │
│  osm_client.py  데이터 수집 + 폴백                                                                │
│                 · Overpass API  도로 태그(highway·sidewalk·lanes·incline·surface…)               │
│                 · 인접 차도 매칭: lanes 없는 보행로에 25m 내 병렬 2차선↑ 차도의 lanes 보강          │
│                 · OSRM foot     보행 대안 경로 + 도로명 스텝                                       │
│                 · Open-Meteo    격자 고도(DEM)                                                   │
│                 · 시안 예시 데이터셋(서울 3코스 × 3경로) — 실패/프리셋 시 폴백                        │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 데이터 흐름 (실시간 경로)
```
좌표 → OSRM foot 대안 경로(+도로명 스텝)
     → 경로 선 주변(around 80m) Overpass way 태그 조회 → 스텝 선을 OSM way에 스냅 매칭
     → 50m 간격으로 경로 선 샘플링 → Open-Meteo 고도 조회 → PCHIP/샘플 고도 프로파일
     → scoring.py: 지표·차원 점수·가중 랭킹 → 응답
```
* 실패하는 단계가 있으면 **가장 가까운 시안 코스 예시 데이터**로 폴백하고 `source: "demo-fallback"` + `notice`를 응답에 담습니다.
* 시안 프리셋 좌표(반경 350m 이내)로 요청하면 네트워크 없이 `source: "demo"`로 즉시 응답합니다.

---

## 3. 기술 스택 선정 이유

| 선택 | 이유 |
| --- | --- |
| **React Native + Expo (TypeScript)** | iPhone에서 Mac/Xcode 없이 **Expo Go**로 QR 스캔 실행이 가능하고, 같은 코드로 iOS·Android를 모두 배포할 수 있습니다. `react-native-svg`로 시안의 SVG 지도·고도 차트를 거의 그대로 옮길 수 있습니다. |
| **Python FastAPI** | 지오 데이터 가공(Overpass JSON 파싱, haversine, 고도 보간, 점수 함수)을 순수 Python으로 테스트하기 쉽고, Pydantic으로 요청·응답 스키마가 문서화됩니다. 외부 키 없이 무료 공개 API로 시작할 수 있습니다. |
| **스코어링 엔진 분리(`scoring.py`)** | 네트워크·DB 없이 도는 순수 함수라서 옵션 조합별 순위 전환을 단위 테스트로 고정할 수 있습니다. 나중에 코어를 그대로 두고 데이터 소스만 교체(VWorld·카카오·자체 라우터)할 수 있습니다. |
| **지도 추상화** | 지금은 경로 `geometry`([[lat,lng],…])를 SVG로 그리는 미니 지도입니다. `RouteMap.tsx`의 세그먼트 색상 규칙(`segmentKind`)만 유지하면 뒤에 **MapLibre**(오픈소스, 스타일 자유도) 또는 **카카오/네이버 지도 SDK**(국내 지도 품질·주소 품질)를 붙일 수 있게 분리했습니다. |
| **무료 데이터 우선** | Overpass(OSM) · FOSSGIS OSRM foot · Open-Meteo Elevation 모두 API 키 없이 동작합니다. 유료/키 발급(카카오맵·네이버 Maps·VWorld)은 지도 표시 품질·주소 검색·고정밀 DEM이 필요해지는 Phase 2에서 연결합니다. |

---

## 4. 디렉터리 구성

```
projects/walk-nav-app/
├── README.md
├── .gitignore
├── backend/
│   ├── main.py             FastAPI 앱: GET /health, GET /api/presets, GET /api/places/search, POST /api/routes/walk
│   ├── scoring.py          핵심 스코어링 엔진 (세그먼트 품질·고도 분석·가중 랭킹)
│   ├── osm_client.py       Overpass / OSRM foot / Open-Meteo 클라이언트 + 인접 차도 매칭 + 시안 예시 데이터 빌더 + 폴백
│   ├── places.py           Nominatim 장소 검색 + 프리셋 장소 로컬 매칭 폴백
│   ├── cache.py            인메모리 TTL·LRU 캐시
│   ├── demo_source.json    시안 미니앱에서 추출한 서울 3코스 × 3경로 원본 데이터
│   ├── requirements.txt
│   ├── test_scoring.py     스코어링 단위 테스트 44개
│   ├── test_api.py         FastAPI 스모크 테스트 10개 (네트워크 없이 실행)
│   └── test_phase2.py      Phase 2 테스트 22개 (장소 검색·인접 차도 매칭·TTL 캐시, 네트워크 없이 실행)
└── mobile/
    ├── App.tsx             메인 화면 (출발/도착 검색·내 위치·프리셋·옵션·경로 비교·지도·고도 차트·구간 상세)
    ├── index.ts            registerRootComponent(App)
    ├── app.json            Expo 설정 (SDK 58, 자동 다크모드, iOS/Android 식별자, 위치 권한 문구·expo-location 플러그인)
    ├── package.json / package-lock.json  (expo-location 포함)
    ├── tsconfig.json       expo/tsconfig.base + strict
    ├── .env.example        EXPO_PUBLIC_API_URL 예시
    └── src/
        ├── types/route.ts              API 응답·옵션·프리셋·장소 검색 타입
        ├── api/routes.ts               백엔드 클라이언트 (경로·장소 검색) + 프리셋 코스 + 옵션→가중치 변환
        ├── theme.ts                    밝은/다크 팔레트 (시안 house-look 토큰)
        └── components/
            ├── PlaceSearchModal.tsx    출발지·도착지 장소 검색 모달
            ├── OptionChips.tsx         보행 옵션 토글 4종
            ├── RouteCard.tsx           경로 비교 카드
            ├── ElevationChart.tsx      인터랙티브 고도 차트 (드래그·탭·접근성)
            └── RouteMap.tsx            SVG 미니 지도 + 구간 위치 보간
```

---

## 5. 백엔드 명세

### 5.1 엔드포인트

#### `GET /health`
```json
{ "status": "ok", "service": "walk-nav-backend", "version": "0.1.0", "time": "2026-…" }
```

#### `GET /api/presets`
시안 프리셋 코스 3곳의 id·이름·메타·출발/도착 좌표를 반환합니다. (모바일은 같은 목록을 상수로도 보관)

#### `GET /api/places/search`
장소 이름·주소로 검색합니다. OpenStreetMap **Nominatim**(`accept-language=ko`, `countrycodes=kr`, `lat`/`lon` 주변 viewbox 우선)으로 찾고, 네트워크 실패·결과 없음 시 프리셋 장소(상도역, 은천동작은도서관, 보라매역, 김영삼도서관, 서울시청, 동대문 문구거리 등) 로컬 매칭으로 폴백합니다. 동일 질의는 300초 TTL 캐시.

| 쿼리 | 설명 |
| --- | --- |
| `q` | 검색어(필수, 공백만 있으면 422) |
| `lat`, `lon` | 현재 위치(선택) — 있으면 주변을 우선 편향 |
| `allow_live` | `false`면 Nominatim 호출 없이 로컬 매칭만 사용(테스트·오프라인용) |
| `limit` | 최대 결과 수(기본 8) |

```json
{
  "places": [
    {
      "name": "상도역",
      "address": "상도역, 상도로, 상도1동, 동작구, 서울특별시, 06968, 대한민국",
      "lat": 37.501894,
      "lon": 126.948525,
      "source": "nominatim"
    }
  ]
}
```
`source`는 `nominatim`(실시간) 또는 `local`(프리셋 폴백)입니다.

#### `POST /api/routes/walk`

요청 본문:
```json
{
  "origin":      { "lat": 37.5031, "lng": 126.9477 },
  "destination": { "lat": 37.4964, "lng": 126.9430 },
  "options":     { "walk": true, "arterial": false, "gentle": true, "park": false },
  "weights":     null,
  "allow_live":  true
}
```
| 필드 | 설명 |
| --- | --- |
| `origin`, `destination` | 출발/도착 위경도 (필수). 거리 20m 미만·40km 초과는 422 |
| `options` | UI 토글 불리언. 켜진 항목은 기본 가중치(`walk .35 / gentle .30 / park .20 / arterial .15`)로 반영, 모두 꺼짐이면 기본 균형 가중치 |
| `weights` | 명시적 차원 가중치 `{walk, arterial, gentle, park}` (0 이상). 있으면 `options`보다 우선. 모두 0이면 기본값 |
| `allow_live` | `false`면 외부 호출 없이 시안 예시 데이터만 사용(테스트·오프라인용) |

응답 요약(실제는 `elevation_profile`, `segments[].geometry` 포함):
```jsonc
{
  "source": "demo",                       // demo | live | demo-fallback
  "course_id": "c1",
  "notice": null,
  "origin": {…}, "destination": {…},
  "applied_weights": { "walk": 0.35, "arterial": 0.0, "gentle": 0.3, "park": 0.0 },
  "routes": [                             // rank 1(추천)부터 정렬
    {
      "id": "c1r2", "rank": 1, "recommended": true,
      "name": "보행로 중심길", "summary": "상도근린공원 숲길을 지나가요",
      "score": 97.1,
      "basis": "켜진 기준 1가지로 계산 · 보행 97",
      "dimension_scores": { "walk": 97.1, "arterial": 0.0, "gentle": 63.5, "park": 57.6 },
      "metrics": {
        "distance_m": 1650.0, "duration_min": 24, "gain_m": 34.0, "loss_m": 3.6,
        "min_elev_m": 42.0, "max_elev_m": 72.4, "max_slope_pct": 9.0,
        "steep_fraction": 0.0606, "gain_per_km": 20.6, "stairs_count": 0,
        "walk_ratio": 0.9706, "arterial_ratio": 0.0, "park_ratio": 0.32
      },
      "elevation": { "gain_m": 34.0, "loss_m": 3.6, "max_slope_pct": 9.0, … },
      "elevation_profile": [ { "dist_m": 0, "elev_m": 42.0, "slope_pct": 0.0 }, … ],
      "segments": [
        {
          "index": 0, "id": "c1r2-s1", "name": "상도7길 보행자우선도로",
          "start_m": 0, "end_m": 297, "length_m": 297.0,
          "highway": "living_street", "sidewalk": null, "lanes": 1, "width_m": 4.0,
          "has_stairs": false, "is_park": false, "shaded": false, "lit": true, "arterial_nearby": false,
          "avg_slope_pct": 1.0, "max_slope_pct": 1.5, "ascent_m": 3.1,
          "walk_quality": 0.97, "arterial_quality": 0.0, "park_quality": 0.0,
          "road_env": "보행자우선도로 · 차도 겸용 폭 4m",
          "geometry": [[37.5031, 126.9477], …]
        }
      ]
    }
  ]
}
```

### 5.2 스코어링 엔진 (`scoring.py`)

#### 세그먼트 품질 (0~1)
| 품질 | 규칙 요약 |
| --- | --- |
| `walk_quality` (보행자로 확보) | 보행자전용·공원·보행로(`footway/pedestrian/path/cycleway`) = **1.0**, 보행자우선도로(`living_street`) = 0.97, 분리된 양쪽/분리 인도(`sidewalk=both/separate`) = 0.92, 한쪽 인도 = 0.80, `sidewalk=no` = 0.08, 태그 미기재 도로는 위계별 0.05~0.50, 계단(`steps`) = 0.85. 보도 폭 <1.2m는 ×0.75, ≥2.5m는 +0.03 |
| `arterial_quality` (2차선 이상 도로변) | **`lanes ≥ 2`** 이고 차도와 분리된 인도(`both/separate`=1.0, `left/right/yes`=0.8, 미기재=0.35, `no`=0). 보행자전용로·공원길·골목(`service`)은 0 — 단, 인접 차도 매칭으로 `arterial_nearby=true`가 된 보행로는 `lanes ≥ 2`이면 1.0(공원길 제외) |
| `park_quality` (공원·그늘길) | 공원 내부 길(`is_park`) = 1.0, 가로수 그늘길(`shaded`) = 0.5 |

#### 경로 지표
* `walk_ratio`, `arterial_ratio`, `park_ratio` = 세그먼트 길이 가중 평균
* `gain_m`(누적 상승), `loss_m`(누적 하강), `max_slope_pct`, `steep_fraction`(|경사| > 6% 구간의 거리 비율), `gain_per_km` — 고도 프로파일에서 계산(프로파일이 없으면 `incline`/`max_slope_pct` 태그로 합성)
* `duration_min` = 거리/78m·분 + 상승 10m당 0.7분 + 계단 0.4분(올림)
* 세그먼트별 `avg_slope_pct`, `max_slope_pct`, `ascent_m` — 프로파일을 세그먼트 거리 범위로 잘라 계산

#### 차원 점수 (0~100)
| 차원 | 계산 |
| --- | --- |
| `walk` | `100 × walk_ratio` |
| `arterial` | `100 × arterial_ratio` |
| `park` | `min(100, 100 × park_ratio × 1.8)` (시안과 동일한 보정 — 공원 50%면 90점) |
| `gentle` | `100 − 최대경사 벌점 − 급경사비율 벌점 − 누적상승 벌점 − 계단 벌점`<br>· 최대 경사 3% 초과분 1%p당 **5점** (최대 55)<br>· 급경사(>6%) 거리 비율 1%p당 **0.8점** (최대 30)<br>· 누적 상승 15m/km 초과분 1m당 **0.3점** (최대 15)<br>· 계단 1곳당 **8점** (최대 20) |

#### 종합 점수·순위
```
score = Σ(weight_k × dim_k) / Σ(weight_k)        (0~100, 가중치 합이 0이면 기본 균형 가중치)
순위: score 내림차순 → 같으면 소요 시간 ↑ → 거리 ↑ → id 순.  1위 = recommended: true
```
`basis` 문구는 서버가 만들어 줍니다(예: `기본 균형 기준 · 보행 95 · 큰길 78 · 완만 85 · 공원 0` / `켜진 기준 2가지로 계산 · 보행 96 · 완만 22`).

#### 옵션 조합 → 1순위 전환 (테스트로 고정된 동작)
| 코스 | 기본(균형) | `walk` | `arterial` | `gentle` | `park` |
| --- | --- | --- | --- | --- | --- |
| c1 상도역→은천동작은도서관 | 큰길 우회길 | **보행로 중심길** | 큰길 우회길 | 큰길 우회길 | **보행로 중심길** |
| c2 보라매역→김영삼도서관 | 보라매공원 관통길 | 보라매공원 관통길 | **큰길 평탄길** | **큰길 평탄길** | 보라매공원 관통길 |
| c3 서울시청→동대문 문구거리 | 청계천 보행전용로 | 청계천 보행전용로 | **종로 큰길** | **종로 큰길** | 청계천 보행전용로 |

### 5.3 데이터 소스 (`osm_client.py`)
| 소스 | 용도 | 사용처 |
| --- | --- | --- |
| **Overpass API** (미러 4곳 순차 시도) | `highway`, `sidewalk`, `lanes`, `width`, `incline`, `surface`, `lit` 등 도로 태그. 경로 선 주변 `around:80m` 우선 조회, 실패 시 bbox 재시도. 응답 120초 TTL 캐시 | 실시간 `live` |
| **인접 차도 매칭** (`osm_client.annotate_adjacent_arterials`) | `lanes` 태그가 없는 보행로/세그먼트에 같은 Overpass 결과 안의 25m 내 병렬 2차선↑ 차도(`primary|secondary|tertiary|trunk` 또는 `lanes≥2`)를 찾아 `lanes`·`arterial_nearby` 보강 → `arterial_quality` 반영 | 실시간 `live` |
| **OSRM foot** (`routing.openstreetmap.de/routed-foot`) | 보행 대안 경로(최대 3개)·도로명 스텝·형상. 응답 120초 TTL 캐시 | 실시간 `live` |
| **Open-Meteo Elevation** | 50m 간격 경로 샘플의 해발고도(요청당 100점씩 청크). 청크 300초 TTL 캐시 | 실시간 `live` |
| **Nominatim** (`nominatim.openstreetmap.org/search`) | 장소·주소 검색(한국어·한국 한정, 주변 우선). 300초 TTL 캐시 + 로컬 프리셋 폴백 | `GET /api/places/search` |
| **합성 지형** | 고도 API 실패 시 결정적 구릉 함수(서울 기준) | `live` 내부 폴백 |
| **시안 예시 데이터셋** (`demo_source.json`) | 서울 3코스 × 3경로(세그먼트 속성·PCHIP 고도·지오메트리) | `demo`, `demo-fallback` |

> 실시간 응답이 실패하면 예외를 500으로 던지지 않고 `source: "demo-fallback"` + `notice`로 폴백합니다. 폴백 경로는 가장 가까운 시안 코스의 예시 데이터입니다.

---

## 6. 모바일 앱

### 화면 구성 (`App.tsx`)
1. **헤더**: "도보 길찾기" + 안내 문구
2. **출발지·도착지**: 현재 출발/도착 이름·주소 표시, 누르면 `PlaceSearchModal`로 장소 검색(`GET /api/places/search`), **⇅ 바꾸기**, **📍 내 위치**(`expo-location` 권한 요청 후 GPS 좌표를 출발지로 설정)
3. **구간**: 가로 스크롤 3개 프리셋 칩 (선택 시 출발/도착을 프리셋 좌표로 되돌리고 재조회·1순위로 리셋)
4. **보행 옵션**: `OptionChips` 2열 그리드 — 켜진 칩은 반전 표면 + ✓
5. **경로 비교**: `RouteCard` 목록 (추천 배지, 점수, 진행 바, `N분 · N.Nkm`, 누적 상승/최대 경사/보행로 확보/2차선↑ 도로변). 선택 카드에 2px 테두리
6. **상세 카드**: 경로명·적합도 점수·산출 기준 → `RouteMap`(구간 색상·핀·마커) → 범례 → `ElevationChart`(드래그/탭) → 거리·해발고도·경사도·도로 환경 4칸 판독
7. **구간별 안내**: 색 점, 구간명, 거리 범위, 도로 환경, 경사 태그(오르막/내리막/평탄) + 계단/공원 태그
8. **하단 안내**: 데이터 출처(`demo`/`live`/`demo-fallback`)와 폴백 사유

### 시안 UX와의 대응
| 시안 (HTML) | 모바일 (React Native) |
| --- | --- |
| `localStorage` 옵션 개별 저장 | 상태로 관리(추가 시 `@react-native-async-storage/async-storage` 한 곳에서 영속화 — Phase 3) |
| JavaScript 점수 재계산 | **서버 스코어링**으로 위임(옵션 변경 → API 재호출 → 순위·basis 갱신). 옵션→가중치 변환 규칙은 `optionsToPayload`/서버 `weights_from_options`가 동일 |
| SVG 지도·차트 | `react-native-svg` + `PanResponder`(차트 드래그/탭) + 접근성 `adjustable`(위/아래 조절 동작) |
| CSS 변수 다크모드 | `useColorScheme()` 기반 `theme.ts` 팔레트 (동일 색상 토큰) |
| 경로 3종 예시 데이터 | 백엔드 시안 데이터셋을 그대로 API로 수신(지오메트리 포함) |

### 백엔드 주소 설정
기본값: iOS 시뮬레이터/웹 `http://localhost:8000`, Android 에뮬레이터 `http://10.0.2.2:8000`.
**실제 iPhone(Expo Go)** 에서는 PC와 같은 Wi-Fi에 연결하고 `mobile/.env` 에 PC의 LAN IP를 지정하세요:
```bash
cp mobile/.env.example mobile/.env
# EXPO_PUBLIC_API_URL=http://192.168.0.10:8000  ← PC의 LAN IP로 수정
```

---

## 7. 로컬 실행 방법

### 백엔드
```bash
cd projects/walk-nav-app/backend
python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --host 0.0.0.0 --port 8000
# 문서: http://localhost:8000/docs   헬스: http://localhost:8000/health
```
빠른 확인:
```bash
curl -s -X POST http://localhost:8000/api/routes/walk \
  -H 'Content-Type: application/json' \
  -d '{"origin":{"lat":37.5031,"lng":126.9477},"destination":{"lat":37.4964,"lng":126.9430},"options":{"walk":true}}'
```

### 모바일 (Expo Go)
```bash
cd projects/walk-nav-app/mobile
npm install
npx expo start          # QR 코드를 Expo Go 앱으로 스캔 (iPhone)
# Android 에뮬레이터: npm run android / iOS 시뮬레이터(Mac): npm run ios
```
실기기에서는 위 6절의 `EXPO_PUBLIC_API_URL` 설정이 필요하며, 백엔드를 `--host 0.0.0.0`으로 띄워야 합니다.

### 테스트
```bash
cd projects/walk-nav-app/backend
python -m pytest -v                 # test_scoring.py + test_api.py
python -m pytest test_scoring.py -v # 스코어링 엔진만
```
`test_api.py`는 `allow_live=False`/프리셋 좌표만 사용하므로 **네트워크 없이** 실행됩니다.

---

## 8. 검증 결과 (이번 작업에서 실제 실행)

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 백엔드 전체 테스트 | `python -m pytest -q` (backend) | ✅ **76 passed** (스코어링 44 + API 10 + Phase 2 22, 0.46초) |
| 모바일 타입체크 | `npx tsc --noEmit` (Expo SDK 58 의존성 설치 상태) | ✅ 오류 0 |
| Expo 설정 검증 | `npx expo config --type public` | ✅ `sdkVersion: 58.0.0`, iOS/Android·위치 권한 문구 인식 |
| iOS JS 번들 | `npx expo export --platform ios --max-workers 1` | ✅ 734 모듈, Hermes 번들 1.8MB 생성 |
| 장소 검색(실시간) | `GET /api/places/search?q=상도역&lat=37.50&lon=126.94` | ✅ Nominatim 결과(`source: nominatim`) + 프리셋 로컬 폴백 테스트 통과 |
| 실시간 경로(서울시청 부근→동대문 부근, 프리셋 외 좌표) | `POST /api/routes/walk` | ✅ `source: live`, OSRM 대안 2개, 소요 ~9초(미러 상태에 따라 18초) |
| 실패 폴백 | 네트워크 차단/Overpass 오류 상황 | ✅ `source: demo-fallback` + `notice`, 예시 3경로 반환 |
| 프리셋 요청 | `POST /api/routes/walk` (c1~c3) | ✅ `source: demo`, 3경로, 옵션별 1순위 전환 확인 |

> 참고: 공개 Overpass 미러는 상태가 들쭉날쭉합니다(작업 중 `overpass.kumi.systems`·`private.coffee`가 서버 내부 오류, `overpass-api.de`가 502를 반환하는 시간대가 있었고 `maps.mail.ru` 미러가 응답했습니다). 그래서 **미러 4곳 순차 시도 + around→bbox 재시도 + 예시 데이터 폴백**을 넣었습니다. 운영 단계에서는 Overpass 자체 호스팅 또는 상용 라우팅 API를 권장합니다.

---

## 9. 외부 API 키와 예상 비용

현재 코드는 **키 없이 무료로 동작**합니다. 아래는 Phase 2 이후 실제 서비스 품질을 위해 연결할 선택지입니다. (요금·무료 한도는 2026년 12월 공개 자료 기준이며 변동될 수 있으므로 도입 전 각 콘솔에서 최신 요금을 확인하세요.)

| 서비스 | 쓰임 | 무료 한도(약) | 초과 시 요금(약) | 키 필요 |
| --- | --- | --- | --- | --- |
| **카카오맵 API** (Kakao Developers) | 지도 SDK(Web/Android/iOS), 장소·주소 검색, 도보 경로 조회 | 개발자 계정 **첫 번째 활성화 앱**에만: 지도 SDK 각 일 30만 건, 월 전체 API 300만 건, 주소/좌표 변환 각 일 10만 건, 키워드·카테고리 검색 각 일 10만 건, 도보 경로 조회 일 1,000건 | 지도 SDK 0.1원/건, 주소 변환 0.5원/건, 장소 검색 2원/건, 도보 경로 10원/건(2026-07-21 개편 후 기준) | 필요 (REST/네이티브/JS 키) |
| **네이버 클라우드 Maps** | Dynamic Map(지도 표시), Geocoding, Static Map | 대표 계정 1개: Dynamic Map 월 600만 건, Static Map·Geocoding 각 월 300만 건 | Dynamic Map 0.1원/건, Static Map 2원/건, Geocoding 0.5원/건 | 필요 (NCP Maps 키) |
| **VWorld** (국토교통부 공간정보 오픈플랫폼) | 2D/WebGL 3D 지도, 지오코더, 국가공간정보. 고정밀 DEM은 국토지리정보원 수치표고모델 자료와 함께 활용 | 지도 API 무료(개인·비상업). 지오코더 일 4만 건 제한, 결과 저장·DB 적재 및 국외 반출 금지, 출처 표기 | 상업적 이용은 사전 문의(무료 운영 원칙) | 필요 (인증키) |
| **Open-Meteo Elevation** (현재 사용 중) | 격자 고도(DEM) | 비상업 무료(일일 호출 한도) | 상업 이용 시 유료 플랜 | 불필요(무료), 상업 시 키 |
| **Overpass API** (현재 사용 중) | OSM 도로 태그 | 공개 미러 무료(이용 정책·속도 제한 있음) | 자체 호스팅 서버 비용(소형 VPS 월 1~2만 원대) 또는 Geofabrik 추출본 | 불필요 |
| **OSRM foot** (현재 사용 중) | 보행 대안 경로 | FOSSGIS 공개 서버 무료(대량 호출 금지) | 자체 호스팅 또는 GraphHopper/Valhalla 유료 API | 불필요 |
| **Nominatim** (현재 사용 중) | 장소·주소 검색 | 공개 서버 무료(초당 1회 권장·대량 금지) | 자체 호스팅 또는 카카오/네이버 지오코더(위 표 참고) | 불필요 |

**예상 월 비용 시나리오**
* **개인/프로토타입(현재 구성)**: 0원 (무료 공개 API + 시안 데이터 폴백)
* **소규모 공개 서비스(일 수백~수천 요청)**: 지도 SDK 무료 쿼터 내 0원, 도보 경로 조회를 카카오로 붙이면 무료 쿼터(일 1,000건) 초과분 건당 10원 → 월 3만 건 기준 약 29만 원. OSRM/Overpass 자체 호스팅 시 서버비 월 1~3만 원대.
* **정식 출시(일 수만 요청)**: 카카오·네이버 지도 SDK 단가는 건당 0.1원 수준이라 지도 표시 비용은 작고, **경로 계산(OSRM/Overpass) 서버와 DEM 조회 캐시**가 주요 비용입니다. 라우팅 결과·고도는 좌표 격자/경로 단위로 캐시해 호출을 줄이는 것을 권장합니다.

---

## 10. 개발 로드맵 (Phase 1~4)

### Phase 1 — 프로젝트 뼈대 + 시안 충실 재현 ✅ (이번 작업)
* [x] FastAPI 앱·스코어링 엔진·OSM/고도 클라이언트·시안 예시 데이터 폴백
* [x] 옵션 조합별 순위 전환·경사도/누적 상승 계산 단위 테스트 44개 + API 스모크 10개
* [x] Expo(React Native + TypeScript) 앱: 구간 선택·옵션 토글·경로 비교·SVG 지도·인터랙티브 고도 차트·구간별 안내
* [x] Metro 번들·타입체크·Expo 설정 검증

### Phase 2 — 실제 데이터 품질 고도화 (2~4주) ✅ (핵심 기능 완료)
* [ ] **지도 교체**: `RouteMap` 자리에 MapLibre(무료 벡터 타일) 또는 카카오/네이버 지도 SDK 연결, 경로 폴리라인·핀·현재 위치 표시
* [x] **보행 데이터 보강**: 한국 OSM의 `sidewalk`/`lanes` 태그 희소성 보완
  * [x] 인접 차도 way와의 병렬 매칭(보행로 옆 25m 내 `lanes ≥ 2` 또는 `primary|secondary|tertiary|trunk` 차도way를 찾아 `lanes`·`arterial_nearby` 보강 → `arterial_quality` 반영)
  * [ ] `footway=sidewalk`, `sidewalk:both/left/right`, `sidewalk:width` 태그 파싱 확장
  * [ ] 지자체 보행자우선도로·보행자전용도로·공원 데이터(국가공간정보/지자체 오픈데이터) 보강
* [x] **장소 검색 + GPS**: `GET /api/places/search`(Nominatim + 프리셋 로컬 매칭 폴백), 모바일 장소 검색 모달·출발↔도착 바꾸기·`expo-location` **내 위치** 버튼
* [ ] **고도 정밀화**: Open-Meteo 외에 VWorld/국토지리정보원 수치표고모델(DEM)로 교체·비교, 3점 이동평균 등 노이즈 스무딩(지하상가·교량 보정)
* [ ] **경로 대안 3개 보장**: OSRM이 2개만 줄 때 우회 가중치(edge penalty)로 3번째 후보 생성, 카카오 도보 경로 조회를 교차 검증에 병행
* [x] **캐싱**: 경로 해석(출발·도착)·Overpass/OSRM/고도·Nominatim 질의 TTL 캐시(`cache.py`)로 반복 토글·재조회 시 외부 호출 절감

### Phase 3 — 사용자 기능 (4~8주)
* [x] 장소 검색·현재 위치(GPS) 출발지 설정 — Phase 2에서 선행 구현
* [ ] 옵션 개별 영속화, 최근 경로, 즐겨찾는 구간, 경로 저장·공유
* [ ] 도보 내비게이션 모드(현재 위치 추적·방향·구간 도달 알림) 및 오프라인 캐시
* [ ] 접근성 확장(음성 안내, 큰 글씨, 계단 회피 강조 모드), 다국어(영어·일본어·중국어)

### Phase 4 — 출시·운영
* [ ] **EAS Build**로 iOS/Android 스토어 빌드·제출(개발자 계정: Apple $99/년, Google Play $25 1회)
* [ ] 라우팅/Overpass/DEM 서버 자체 호스팅 + 모니터링(오류율·응답시간·폴백 비율)
* [ ] 사용자 피드백 기반 가중치 프리셋(임산부·어르신·유모차·휠체어 모드) 및 개인화
* [ ] 개인정보처리방침·위치정보 동의·OSM ODbL 출처 표기 정비

---

## 11. 알려진 한계와 참고 사항

* **실시간 경로의 대안 개수**: OSRM이 대안을 2개만 반환할 수 있어 `live` 응답은 2개일 수 있습니다(시안 데이터는 항상 3개). 클라이언트는 개수에 관계없이 처리합니다.
* **OSM 태그 커버리지**: 한국 OSM은 `sidewalk`·`lanes` 태그가 적어 실시간 경로의 `arterial` 점수가 낮게 나올 수 있습니다. Phase 2의 **인접 차도 매칭**(25m 내 병렬 2차선↑ 차도의 `lanes`·`arterial_nearby` 보강)으로 보완했지만, 보행로 자체가 OSM에 없거나 차도도 멀리 떨어진 경우에는 여전히 0에 가까울 수 있습니다.
* **Nominatim 이용 정책**: 공개 Nominatim은 초당 1회 수준의 이용을 권장합니다. 앱은 동일 질의를 300초 TTL 캐시하고, 실패 시 프리셋 로컬 매칭으로 폴백하지만, 공개 서비스 단계에서는 자체 호스팅·상용 지오코더로 교체하는 것이 좋습니다.
* **고도 노이즈**: DEM을 50m 간격으로 샘플링하면 지하상가·교량·계단에서 최대 경사가 과대 산출될 수 있습니다(실시간 테스트에서 최대 14% 관측). 시안 데이터는 PCHIP 보간으로 매끄럽습니다.
* **시안 프리셋 좌표**는 동 단위 근사값입니다(시안이 좌표를 제공하지 않아 지명 기준으로 지정). 실서비스에서는 지오코딩 결과로 교체합니다.
* **소요 시간 추정식**은 거리·상승·계단 기반의 단순 추정이라 시안 표기(예: 28분)와 1~3분 차이가 날 수 있습니다.
* **공개 Overpass/OSRM 서버**는 속도 제한과 일시 장애가 잦습니다. 폴백이 있으므로 앱은 항상 응답하지만, 실시간 데이터 최신성을 보장하려면 자체 호스팅이 필요합니다.
* **실기기(Expo Go) 연결**: `EXPO_PUBLIC_API_URL`을 PC LAN IP로 지정하고 백엔드를 `--host 0.0.0.0`으로 실행해야 합니다.

---

## 12. 다음 단계 제안

1. **GitHub 저장소 푸시** — `projects/walk-nav-app/`은 `ydham85-a11y/walk-nav-app` `main` 브랜치에 커밋·푸시되어 있습니다(`.gitignore`에 `node_modules`, `.expo`, `.venv`, `__pycache__`, `.env`, `dist` 제외 규칙 포함).
2. **실제 기기에서 바로 확인** — 백엔드 실행 후 `mobile/.env`에 PC IP를 넣고 `npx expo start` → Expo Go로 스캔. 프리셋 3곳은 네트워크 없이 바로 동작합니다.
3. **API 키 연결(선택)** — 지도 표시를 카카오/네이버 지도 SDK로 바꾸고 싶다면 키 발급 후 `mobile/src/components/RouteMap.tsx`를 지도 컴포넌트로 교체, 고정밀 고도를 원하면 VWorld/국토지리정보원 DEM 연동을 Phase 2로 진행합니다.
4. **스토어 배포 준비** — `app.json`의 `bundleIdentifier`(`com.hamyeongdae.walknav`)·`package`를 원하는 값으로 바꾸고 EAS Build를 설정합니다.
