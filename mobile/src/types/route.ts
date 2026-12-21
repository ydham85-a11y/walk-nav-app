/** 백엔드 `/api/routes/walk` 응답 및 보행 옵션 타입 (backend/main.py 스키마와 1:1). */

export type DimensionKey = 'walk' | 'arterial' | 'gentle' | 'park';

export interface LatLng {
  lat: number;
  lng: number;
}

/** 네 가지 보행 옵션 토글 상태 */
export type WalkOptions = Record<DimensionKey, boolean>;

/** 차원별 가중치. 0 이상. 모두 0이거나 생략하면 서버가 기본 균형 가중치를 사용한다. */
export type OptionWeights = Partial<Record<DimensionKey, number>>;

export interface OptionDef {
  key: DimensionKey;
  label: string;
  hint: string;
}

/** 시안과 동일한 옵션 정의 순서 */
export const OPTION_DEFS: OptionDef[] = [
  { key: 'walk', label: '보행자로 확보 우선', hint: '인도 분리·보행자전용도로' },
  { key: 'arterial', label: '2차선 이상 도로변', hint: '차도 분리된 밝은 큰길' },
  { key: 'gentle', label: '급경사·계단 회피', hint: '고도 변화·최대 경사 최소화' },
  { key: 'park', label: '공원·그늘길 선호', hint: '공원·가로수 그늘길' },
];

/** 옵션을 아무것도 켜지 않았을 때의 기본 균형 가중치 (서버 DEFAULT_WEIGHTS와 동일) */
export const DEFAULT_WEIGHTS: Record<DimensionKey, number> = {
  walk: 0.35,
  arterial: 0.15,
  gentle: 0.30,
  park: 0.20,
};

export const DIMENSION_LABELS: Record<DimensionKey, string> = {
  walk: '보행',
  arterial: '큰길',
  gentle: '완만',
  park: '공원',
};

export interface ElevationPoint {
  dist_m: number;
  elev_m: number;
  /** 직전 샘플 대비 경사도(%, 오르막 +) */
  slope_pct: number;
}

export interface ElevationSummary {
  gain_m: number;
  loss_m: number;
  min_m: number;
  max_m: number;
  max_slope_pct: number;
  steep_fraction: number;
  steep_distance_m: number;
  gain_per_km: number;
}

export interface RouteSegment {
  index: number;
  id: string;
  name: string;
  start_m: number;
  end_m: number;
  length_m: number;
  highway: string;
  sidewalk: string | null;
  lanes: number | null;
  width_m: number | null;
  surface: string | null;
  has_stairs: boolean;
  is_park: boolean;
  shaded: boolean;
  lit: boolean | null;
  avg_slope_pct: number;
  max_slope_pct: number;
  ascent_m: number;
  walk_quality: number;
  arterial_quality: number;
  park_quality: number;
  road_env: string;
  /** [[lat, lng], ...] */
  geometry: [number, number][];
}

export interface RouteMetrics {
  distance_m: number;
  duration_min: number;
  gain_m: number;
  loss_m: number;
  min_elev_m: number;
  max_elev_m: number;
  max_slope_pct: number;
  steep_fraction: number;
  gain_per_km: number;
  stairs_count: number;
  walk_ratio: number;
  arterial_ratio: number;
  park_ratio: number;
}

export interface DimensionScores {
  walk: number;
  arterial: number;
  gentle: number;
  park: number;
}

export interface RouteCandidate {
  id: string;
  /** 1 = 최우선 추천 */
  rank: number;
  recommended: boolean;
  name: string;
  summary: string;
  /** 옵션 가중 평균 종합 적합도(0~100) */
  score: number;
  /** 점수 산출 기준 요약 문구 */
  basis: string;
  dimension_scores: DimensionScores;
  metrics: RouteMetrics;
  elevation: ElevationSummary;
  segments: RouteSegment[];
  elevation_profile: ElevationPoint[];
}

export interface WalkRoutesRequest {
  origin: LatLng;
  destination: LatLng;
  /** UI 토글. 켜진 항목만 기본 가중치로 반영 */
  options?: Partial<WalkOptions>;
  /** 명시적 가중치. options보다 우선 */
  weights?: OptionWeights;
  /** false면 외부 OSM/고도 호출 없이 시안 예시 데이터만 사용 */
  allow_live?: boolean;
}

export type RouteDataSource = 'demo' | 'live' | 'demo-fallback';

export interface WalkRoutesResponse {
  source: RouteDataSource | string;
  course_id: string | null;
  notice: string | null;
  origin: LatLng;
  destination: LatLng;
  applied_weights: Record<DimensionKey, number>;
  routes: RouteCandidate[];
}

export interface CoursePreset {
  id: string;
  name: string;
  meta: string;
  origin: LatLng;
  destination: LatLng;
}

/** 장소 검색 결과 한 건 (GET /api/places/search) */
export interface Place {
  name: string;
  address: string;
  lat: number;
  lon: number;
  /** nominatim | local */
  source: string;
}

export interface PlaceSearchResponse {
  places: Place[];
}

/** 출발지·도착지로 쓰는 좌표 + 표시 이름 */
export interface Endpoint extends LatLng {
  name: string;
  address?: string;
}
