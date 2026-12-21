import { Platform } from 'react-native';

import {
  DEFAULT_WEIGHTS,
  type CoursePreset,
  type DimensionKey,
  type OptionWeights,
  type PlaceSearchResponse,
  type WalkOptions,
  type WalkRoutesRequest,
  type WalkRoutesResponse,
} from '../types/route';

/**
 * 백엔드 주소.
 * - 실기기(Expo Go)에서는 `EXPO_PUBLIC_API_URL=http://<PC의 LAN IP>:8000` 을 .env 에 지정
 * - 안드로이드 에뮬레이터는 10.0.2.2 가 호스트 PC의 localhost
 * - iOS 시뮬레이터/웹은 localhost
 */
const defaultHost = Platform.select({
  android: 'http://10.0.2.2:8000',
  default: 'http://localhost:8000',
});

export const API_BASE_URL = (process.env.EXPO_PUBLIC_API_URL ?? defaultHost ?? 'http://localhost:8000').replace(
  /\/+$/,
  '',
);

/** 시안에서 검증한 서울 실제 동선 3곳 (backend/osm_client.py PRESET_COURSES와 동일) */
export const PRESET_COURSES: CoursePreset[] = [
  {
    id: 'c1',
    name: '상도역 → 은천동작은도서관',
    meta: '1.4km · 언덕 지형',
    origin: { lat: 37.5031, lng: 126.9477 },
    destination: { lat: 37.4964, lng: 126.943 },
  },
  {
    id: 'c2',
    name: '보라매역 → 김영삼도서관',
    meta: '1.8km · 공원 vs 언덕길',
    origin: { lat: 37.4996, lng: 126.9215 },
    destination: { lat: 37.5052, lng: 126.9481 },
  },
  {
    id: 'c3',
    name: '서울시청 → 동대문 문구거리',
    meta: '3.7km · 청계천 vs 6차선 큰길',
    origin: { lat: 37.5663, lng: 126.9779 },
    destination: { lat: 37.5701, lng: 127.0094 },
  },
];

/**
 * UI 토글 상태 → 서버 `options` 페이로드.
 * 하나도 켜지 않았으면 `undefined` 를 보내 서버 기본 균형 가중치를 쓰게 한다.
 */
export function optionsToPayload(options: WalkOptions): Partial<WalkOptions> | undefined {
  const keys = Object.keys(options) as DimensionKey[];
  if (!keys.some((k) => options[k])) return undefined;
  return { ...options };
}

/**
 * UI 토글 상태 → 명시적 가중치(로컬 미리보기·디버그용).
 * 서버의 `weights_from_options` 와 같은 규칙: 켜진 항목만 기본 가중치, 아무것도 없으면 기본 전체.
 */
export function optionsToWeights(options: WalkOptions): OptionWeights {
  const picked: OptionWeights = {};
  let any = false;
  (Object.keys(DEFAULT_WEIGHTS) as DimensionKey[]).forEach((key) => {
    if (options[key]) {
      picked[key] = DEFAULT_WEIGHTS[key];
      any = true;
    }
  });
  return any ? picked : { ...DEFAULT_WEIGHTS };
}

export class ApiError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit, timeoutMs = 45_000): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const external = init?.signal;
  if (external) {
    if (external.aborted) controller.abort();
    else external.addEventListener('abort', () => controller.abort(), { once: true });
  }
  try {
    const res = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: { Accept: 'application/json', ...(init?.headers ?? {}) },
      signal: controller.signal,
    });
    const text = await res.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = null;
    }
    if (!res.ok) {
      const detail =
        body && typeof body === 'object' && 'detail' in body
          ? String((body as { detail: unknown }).detail)
          : `요청이 실패했습니다 (HTTP ${res.status})`;
      throw new ApiError(detail, res.status);
    }
    if (body === null) {
      throw new ApiError('서버 응답을 읽지 못했습니다.');
    }
    return body as T;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    const aborted = err instanceof Error && err.name === 'AbortError';
    throw new ApiError(
      aborted
        ? '서버 응답이 너무 오래 걸립니다. 잠시 후 다시 시도해 주세요.'
        : `백엔드(${API_BASE_URL})에 연결하지 못했습니다. 서버가 실행 중인지 확인해 주세요.`,
    );
  } finally {
    clearTimeout(timer);
  }
}

/** POST /api/routes/walk */
export function fetchWalkRoutes(
  payload: WalkRoutesRequest,
  signal?: AbortSignal,
): Promise<WalkRoutesResponse> {
  return requestJson<WalkRoutesResponse>(
    '/api/routes/walk',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    },
    60_000,
  );
}

/** GET /api/places/search?q=...&lat=...&lon=... */
export function searchPlaces(
  query: string,
  lat?: number,
  lon?: number,
  signal?: AbortSignal,
): Promise<PlaceSearchResponse> {
  const params = [`q=${encodeURIComponent(query.trim())}`];
  if (typeof lat === 'number' && Number.isFinite(lat) && typeof lon === 'number' && Number.isFinite(lon)) {
    params.push(`lat=${lat.toFixed(6)}`, `lon=${lon.toFixed(6)}`);
  }
  return requestJson<PlaceSearchResponse>(`/api/places/search?${params.join('&')}`, { signal }, 20_000);
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  time: string;
}

/** GET /health */
export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/health', undefined, 8_000);
}
