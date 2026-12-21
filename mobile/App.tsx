import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { StatusBar } from 'expo-status-bar';
import * as Location from 'expo-location';
import { SafeAreaProvider, SafeAreaView, useSafeAreaInsets } from 'react-native-safe-area-context';

import { API_BASE_URL, PRESET_COURSES, fetchWalkRoutes, optionsToPayload } from './src/api/routes';
import { ElevationChart, elevationAt } from './src/components/ElevationChart';
import { OptionChips } from './src/components/OptionChips';
import { PlaceSearchModal } from './src/components/PlaceSearchModal';
import { RouteCard } from './src/components/RouteCard';
import { RouteMap, segmentKind } from './src/components/RouteMap';
import { usePalette, type Palette, type SegmentKind } from './src/theme';
import type {
  DimensionKey,
  Endpoint,
  Place,
  RouteCandidate,
  RouteSegment,
  WalkOptions,
} from './src/types/route';

const INITIAL_OPTIONS: WalkOptions = { walk: false, arterial: false, gentle: false, park: false };

function presetEndpoints(course: (typeof PRESET_COURSES)[number]): {
  origin: Endpoint;
  destination: Endpoint;
} {
  const [originName, destinationName] = course.name.split('→').map((part) => part.trim());
  return {
    origin: {
      lat: course.origin.lat,
      lng: course.origin.lng,
      name: originName || '출발지',
    },
    destination: {
      lat: course.destination.lat,
      lng: course.destination.lng,
      name: destinationName || '도착지',
    },
  };
}

function formatCoord(endpoint: Endpoint): string {
  return endpoint.address ?? `${endpoint.lat.toFixed(5)}, ${endpoint.lng.toFixed(5)}`;
}

const KIND_LABEL: Record<SegmentKind, string> = {
  walk: '보행로 양호',
  arterial: '2차선 이상 도로변',
  alley: '보도 미확보 골목',
  park: '공원·녹지',
};

function fmtSignedSlope(pct: number): string {
  if (Math.abs(pct) < 0.05) return '0.0';
  return `${pct > 0 ? '+' : '−'}${Math.abs(pct).toFixed(1)}`;
}

function segmentAt(route: RouteCandidate, distM: number): RouteSegment | null {
  const segs = route.segments;
  if (segs.length === 0) return null;
  for (const s of segs) {
    if (distM < s.end_m) return s;
  }
  return segs[segs.length - 1];
}

function segmentSlopeTag(seg: RouteSegment): string {
  if (seg.avg_slope_pct >= 1.2) return `오르막 ${seg.avg_slope_pct.toFixed(1)}%`;
  if (seg.avg_slope_pct <= -1.2) return `내리막 ${Math.abs(seg.avg_slope_pct).toFixed(1)}%`;
  return '평탄';
}

export default function App() {
  return (
    <SafeAreaProvider>
      <WalkNavScreen />
    </SafeAreaProvider>
  );
}

function WalkNavScreen() {
  const palette = usePalette();
  const insets = useSafeAreaInsets();
  const styles = useMemo(() => makeStyles(palette), [palette]);

  const [courseId, setCourseId] = useState<string | null>(PRESET_COURSES[0].id);
  const [origin, setOrigin] = useState<Endpoint>(() => presetEndpoints(PRESET_COURSES[0]).origin);
  const [destination, setDestination] = useState<Endpoint>(
    () => presetEndpoints(PRESET_COURSES[0]).destination,
  );
  const [searchTarget, setSearchTarget] = useState<'origin' | 'destination' | null>(null);
  const [locating, setLocating] = useState(false);
  const [locationNote, setLocationNote] = useState<string | null>(null);
  const [options, setOptions] = useState<WalkOptions>(INITIAL_OPTIONS);
  const [routes, setRoutes] = useState<RouteCandidate[]>([]);
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [selectedDist, setSelectedDist] = useState(0);
  const [source, setSource] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const searchBias = useMemo(() => {
    if (searchTarget === 'origin') return { lat: destination.lat, lng: destination.lng };
    if (searchTarget === 'destination') return { lat: origin.lat, lng: origin.lng };
    return null;
  }, [searchTarget, origin.lat, origin.lng, destination.lat, destination.lng]);

  // 출발지·도착지 또는 옵션이 바뀔 때마다 서버에서 옵션 반영 순위를 다시 받는다
  useEffect(() => {
    const controller = new AbortController();
    let alive = true;
    setLoading(true);
    setError(null);

    fetchWalkRoutes(
      {
        origin: { lat: origin.lat, lng: origin.lng },
        destination: { lat: destination.lat, lng: destination.lng },
        options: optionsToPayload(options),
      },
      controller.signal,
    )
      .then((res) => {
        if (!alive) return;
        setRoutes(res.routes);
        setSource(res.source);
        setNotice(res.notice);
        setSelectedRouteId(res.routes[0]?.id ?? null);
        setSelectedDist(0);
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setError(err instanceof Error ? err.message : '경로를 불러오지 못했습니다.');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [origin, destination, options, reloadTick]);

  const selectedRoute = useMemo(
    () => routes.find((r) => r.id === selectedRouteId) ?? routes[0] ?? null,
    [routes, selectedRouteId],
  );

  const handleToggle = useCallback((key: DimensionKey) => {
    setOptions((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  const handleSelectPreset = useCallback((c: (typeof PRESET_COURSES)[number]) => {
    const ep = presetEndpoints(c);
    setCourseId(c.id);
    setOrigin(ep.origin);
    setDestination(ep.destination);
    setLocationNote(null);
  }, []);

  const handleSwap = useCallback(() => {
    setOrigin(destination);
    setDestination(origin);
    setCourseId(null);
    setLocationNote(null);
  }, [origin, destination]);

  const handleSelectPlace = useCallback(
    (place: Place) => {
      const ep: Endpoint = {
        lat: place.lat,
        lng: place.lon,
        name: place.name,
        address: place.address,
      };
      if (searchTarget === 'origin') setOrigin(ep);
      else if (searchTarget === 'destination') setDestination(ep);
      setCourseId(null);
      setSearchTarget(null);
      setLocationNote(null);
    },
    [searchTarget],
  );

  const handleUseMyLocation = useCallback(async () => {
    if (locating) return;
    setLocating(true);
    setLocationNote(null);
    try {
      const permission = await Location.requestForegroundPermissionsAsync();
      if (!permission.granted) {
        setLocationNote('위치 권한이 필요해요. 설정에서 위치 접근을 허용해 주세요.');
        return;
      }
      const position = await Location.getCurrentPositionAsync({
        accuracy: Location.Accuracy.Balanced,
      });
      const { latitude, longitude } = position.coords;
      setOrigin({
        lat: latitude,
        lng: longitude,
        name: '내 위치',
        address: `${latitude.toFixed(5)}, ${longitude.toFixed(5)}`,
      });
      setCourseId(null);
      setLocationNote('현재 위치를 출발지로 설정했어요.');
    } catch (err: unknown) {
      setLocationNote(
        err instanceof Error
          ? `현재 위치를 가져오지 못했어요: ${err.message}`
          : '현재 위치를 가져오지 못했어요.',
      );
    } finally {
      setLocating(false);
    }
  }, [locating]);

  const handleSeek = useCallback(
    (distM: number) => {
      if (!selectedRoute) return;
      const total = selectedRoute.metrics.distance_m;
      setSelectedDist(Math.max(0, Math.min(total, distM)));
    },
    [selectedRoute],
  );

  const handleSelectRoute = useCallback((routeId: string) => {
    setSelectedRouteId(routeId);
    setSelectedDist(0);
  }, []);

  const cursorElev = selectedRoute
    ? elevationAt(selectedRoute.elevation_profile, selectedDist)
    : null;
  const cursorSeg = selectedRoute ? segmentAt(selectedRoute, selectedDist) : null;

  const sourceNote =
    source === 'live'
      ? '실시간 OpenStreetMap 도로 태그 · OSRM 보행 라우팅 · DEM 고도로 계산했어요.'
      : source === 'demo-fallback'
        ? `실시간 조회에 실패해 예시 데이터로 대체했어요.${notice ? ` (${notice})` : ''}`
        : '시안에서 검증한 예시 데이터예요. 실제 서비스에서는 OSM 도로 태그와 고도(DEM) 정보로 계산해요.';

  return (
    <SafeAreaView style={styles.safe} edges={['top', 'left', 'right']}>
      <StatusBar style={palette.scheme === 'dark' ? 'light' : 'dark'} />
      <ScrollView
        style={styles.scroll}
        contentContainerStyle={[styles.wrap, { paddingBottom: 28 + insets.bottom }]}
        showsVerticalScrollIndicator={false}
      >
        {/* 헤더 */}
        <View style={styles.head}>
          <View style={styles.titleRow}>
            <Text style={styles.h1}>도보 길찾기</Text>
            <View style={styles.pill}>
              <Text style={styles.pillText}>앱</Text>
            </View>
          </View>
          <Text style={styles.headSub}>고도 변화와 보행 환경을 따져 걷기 좋은 길을 골라 드려요</Text>
        </View>

        {/* 출발지·도착지 검색 + 현재 위치 */}
        <View>
          <View style={styles.secHead}>
            <Text style={styles.secTitle}>출발지 · 도착지</Text>
            <Text style={styles.secSub}>검색하거나 내 위치로 설정</Text>
          </View>
          <View style={[styles.card, styles.endpointCard, { backgroundColor: palette.card }]}>
            <View style={styles.endpointRow}>
              <View style={[styles.endpointTag, { backgroundColor: palette.key }]}>
                <Text style={[styles.endpointTagText, { color: palette.onKey }]}>출발</Text>
              </View>
              <Pressable
                style={styles.endpointInfo}
                accessibilityRole="button"
                accessibilityLabel={`출발지 ${origin.name}, 눌러서 검색`}
                onPress={() => setSearchTarget('origin')}
              >
                <Text style={[styles.endpointName, { color: palette.text }]} numberOfLines={1}>
                  {origin.name}
                </Text>
                <Text style={[styles.endpointAddr, { color: palette.quiet }]} numberOfLines={1}>
                  {formatCoord(origin)}
                </Text>
              </Pressable>
              <Pressable
                onPress={() => setSearchTarget('origin')}
                accessibilityRole="button"
                accessibilityLabel="출발지 검색"
                style={({ pressed }) => [styles.endpointSearch, pressed && styles.pressed]}
              >
                <Text style={styles.endpointSearchText}>검색</Text>
              </Pressable>
            </View>

            <View style={styles.endpointActions}>
              <Pressable
                onPress={handleSwap}
                accessibilityRole="button"
                accessibilityLabel="출발지와 도착지 바꾸기"
                style={({ pressed }) => [
                  styles.endpointAction,
                  { backgroundColor: palette.fill },
                  pressed && styles.pressed,
                ]}
              >
                <Text style={[styles.endpointActionText, { color: palette.text }]}>⇅ 바꾸기</Text>
              </Pressable>
              <Pressable
                onPress={handleUseMyLocation}
                disabled={locating}
                accessibilityRole="button"
                accessibilityLabel="내 위치를 출발지로 설정"
                style={({ pressed }) => [
                  styles.endpointAction,
                  { backgroundColor: palette.fill },
                  pressed && styles.pressed,
                  locating && styles.disabled,
                ]}
              >
                {locating ? <ActivityIndicator size="small" color={palette.text} /> : null}
                <Text style={[styles.endpointActionText, { color: palette.text }]}>
                  {locating ? '위치 확인 중…' : '📍 내 위치'}
                </Text>
              </Pressable>
            </View>

            <View style={styles.endpointRow}>
              <View style={[styles.endpointTag, { backgroundColor: palette.fill }]}>
                <Text style={[styles.endpointTagText, { color: palette.text }]}>도착</Text>
              </View>
              <Pressable
                style={styles.endpointInfo}
                accessibilityRole="button"
                accessibilityLabel={`도착지 ${destination.name}, 눌러서 검색`}
                onPress={() => setSearchTarget('destination')}
              >
                <Text style={[styles.endpointName, { color: palette.text }]} numberOfLines={1}>
                  {destination.name}
                </Text>
                <Text style={[styles.endpointAddr, { color: palette.quiet }]} numberOfLines={1}>
                  {formatCoord(destination)}
                </Text>
              </Pressable>
              <Pressable
                onPress={() => setSearchTarget('destination')}
                accessibilityRole="button"
                accessibilityLabel="도착지 검색"
                style={({ pressed }) => [styles.endpointSearch, pressed && styles.pressed]}
              >
                <Text style={styles.endpointSearchText}>검색</Text>
              </Pressable>
            </View>

            {locationNote ? (
              <Text style={[styles.locationNote, { color: palette.quiet }]}>{locationNote}</Text>
            ) : null}
          </View>
        </View>

        {/* 구간 선택 */}
        <View>
          <View style={styles.secHead}>
            <Text style={styles.secTitle}>구간</Text>
            <Text style={styles.secSub}>서울 실제 동선 3곳</Text>
          </View>
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            style={styles.courseScroll}
            contentContainerStyle={styles.courseList}
            accessibilityRole="tablist"
          >
            {PRESET_COURSES.map((c) => {
              const active = c.id === courseId;
              return (
                <Pressable
                  key={c.id}
                  accessibilityRole="tab"
                  accessibilityState={{ selected: active }}
                  accessibilityLabel={`${c.name}, ${c.meta}`}
                  onPress={() => {
                    if (!active) handleSelectPreset(c);
                  }}
                  style={({ pressed }) => [
                    styles.course,
                    { backgroundColor: active ? palette.key : palette.fill },
                    pressed && styles.pressed,
                  ]}
                >
                  <Text style={[styles.courseName, { color: active ? palette.onKey : palette.text }]} numberOfLines={1}>
                    {c.name}
                  </Text>
                  <Text
                    style={[styles.courseMeta, { color: active ? palette.onKey : palette.quiet, opacity: active ? 0.72 : 1 }]}
                  >
                    {c.meta}
                  </Text>
                </Pressable>
              );
            })}
          </ScrollView>
        </View>

        {/* 보행 옵션 */}
        <View>
          <View style={styles.secHead}>
            <Text style={styles.secTitle}>보행 옵션</Text>
            <Text style={styles.secSub}>{loading ? '계산 중…' : '켤수록 추천이 달라져요'}</Text>
          </View>
          <OptionChips palette={palette} options={options} onToggle={handleToggle} disabled={loading} />
        </View>

        {/* 오류 안내 */}
        {error ? (
          <View style={[styles.card, { backgroundColor: palette.card }]}>
            <Text style={[styles.errorTitle, { color: palette.text }]}>경로를 불러오지 못했어요</Text>
            <Text style={[styles.errorBody, { color: palette.quiet }]}>{error}</Text>
            <Text style={[styles.errorHint, { color: palette.quiet }]}>
              백엔드: {API_BASE_URL}
              {'\n'}실기기에서는 EXPO_PUBLIC_API_URL 에 PC의 LAN 주소를 지정해 주세요.
            </Text>
            <Pressable
              accessibilityRole="button"
              onPress={() => setReloadTick((t) => t + 1)}
              style={({ pressed }) => [styles.retry, { backgroundColor: palette.key }, pressed && styles.pressed]}
            >
              <Text style={[styles.retryText, { color: palette.onKey }]}>다시 시도</Text>
            </Pressable>
          </View>
        ) : null}

        {/* 경로 비교 */}
        <View>
          <View style={styles.secHead}>
            <Text style={styles.secTitle}>경로 비교</Text>
            <Text style={styles.secSub}>옵션 반영 적합도 순</Text>
          </View>
          <View style={styles.routes}>
            {routes.length === 0 && loading ? (
              <View style={[styles.card, styles.loadingCard, { backgroundColor: palette.card }]}>
                <ActivityIndicator color={palette.text} />
                <Text style={[styles.loadingText, { color: palette.quiet }]}>보행 환경과 고도를 계산하고 있어요…</Text>
              </View>
            ) : null}
            {routes.map((route) => (
              <RouteCard
                key={route.id}
                route={route}
                palette={palette}
                selected={selectedRoute?.id === route.id}
                onPress={() => handleSelectRoute(route.id)}
              />
            ))}
          </View>
        </View>

        {/* 선택 경로 상세: 지도 + 고도 차트 */}
        {selectedRoute ? (
          <>
            <View style={[styles.card, styles.detail]} accessibilityLabel="지금 보는 경로의 지도와 고도">
              <View style={styles.detailTop}>
                <View style={styles.detailLead}>
                  <Text style={[styles.detailK, { color: palette.quiet }]}>지금 보는 경로</Text>
                  <Text style={[styles.detailName, { color: palette.text }]}>{selectedRoute.name}</Text>
                </View>
                <View style={styles.detailScoreWrap}>
                  <Text style={[styles.detailK, { color: palette.quiet }]}>적합도</Text>
                  <Text style={[styles.detailScore, { color: palette.text }]}>
                    {Math.round(selectedRoute.score)}
                    <Text style={[styles.detailScoreUnit, { color: palette.quiet }]}> 점</Text>
                  </Text>
                </View>
              </View>
              <Text style={[styles.basis, { color: palette.quiet, backgroundColor: palette.fill }]}>
                {selectedRoute.basis}
              </Text>

              <RouteMap route={selectedRoute} palette={palette} selectedDist={selectedDist} />

              <View style={styles.legend} accessibilityLabel="지도 색상 안내">
                {(Object.keys(KIND_LABEL) as SegmentKind[]).map((kind) => (
                  <View key={kind} style={styles.lg}>
                    <View style={[styles.lgDot, { backgroundColor: palette[kind] }]} />
                    <Text style={[styles.lgText, { color: palette.quiet }]}>{KIND_LABEL[kind]}</Text>
                  </View>
                ))}
              </View>

              <View>
                <View style={styles.chartHead}>
                  <Text style={[styles.chartTitle, { color: palette.text }]}>고도 변화</Text>
                  <Text style={[styles.chartTip, { color: palette.quiet }]}>그래프를 끌어 지점을 확인하세요</Text>
                </View>
                <ElevationChart
                  profile={selectedRoute.elevation_profile}
                  distanceM={selectedRoute.metrics.distance_m}
                  selectedDist={selectedDist}
                  onSeek={handleSeek}
                  palette={palette}
                />
              </View>

              <View style={styles.readout}>
                <View style={[styles.ro, { backgroundColor: palette.fill }]}>
                  <Text style={[styles.roK, { color: palette.quiet }]}>거리</Text>
                  <Text style={[styles.roV, { color: palette.text }]}>
                    {Math.round(selectedDist)}
                    <Text style={[styles.roUnit, { color: palette.quiet }]}> m</Text>
                  </Text>
                </View>
                <View style={[styles.ro, { backgroundColor: palette.fill }]}>
                  <Text style={[styles.roK, { color: palette.quiet }]}>해발고도</Text>
                  <Text style={[styles.roV, { color: palette.text }]}>
                    {cursorElev ? Math.round(cursorElev.elev_m) : 0}
                    <Text style={[styles.roUnit, { color: palette.quiet }]}> m</Text>
                  </Text>
                </View>
                <View style={[styles.ro, { backgroundColor: palette.fill }]}>
                  <Text style={[styles.roK, { color: palette.quiet }]}>경사도</Text>
                  <Text style={[styles.roV, { color: palette.text }]}>
                    {fmtSignedSlope(cursorElev?.slope_pct ?? 0)}
                    <Text style={[styles.roUnit, { color: palette.quiet }]}> %</Text>
                  </Text>
                </View>
                <View style={[styles.ro, styles.roEnv, { backgroundColor: palette.fill }]}>
                  <Text style={[styles.roK, { color: palette.quiet }]}>도로 환경</Text>
                  <Text style={[styles.roEnvV, { color: palette.text }]}>
                    {cursorSeg ? `${cursorSeg.name} · ${cursorSeg.road_env}` : '—'}
                  </Text>
                </View>
              </View>
            </View>

            {/* 구간별 안내 */}
            <View style={[styles.card, { backgroundColor: palette.card }]}>
              <View style={styles.cardHead}>
                <Text style={[styles.cardTitle, { color: palette.text }]}>구간별 안내</Text>
                <Text style={[styles.cardSub, { color: palette.quiet }]}>
                  {selectedRoute.segments.length}개 구간 · 총 {(selectedRoute.metrics.distance_m / 1000).toFixed(1)}km
                </Text>
              </View>
              <View style={styles.segs}>
                {selectedRoute.segments.map((seg) => {
                  const kind = segmentKind(seg);
                  return (
                    <View key={seg.id} style={styles.seg}>
                      <View style={[styles.segDot, { backgroundColor: palette[kind] }]} />
                      <View style={styles.segBody}>
                        <View style={styles.segTop}>
                          <Text style={[styles.segName, { color: palette.text }]}>{seg.name}</Text>
                          <Text style={[styles.segRange, { color: palette.quiet }]}>
                            {Math.round(seg.start_m)}–{Math.round(seg.end_m)}m
                          </Text>
                        </View>
                        <Text style={[styles.segEnv, { color: palette.quiet }]}>{seg.road_env}</Text>
                        <View style={styles.segTags}>
                          <View style={[styles.segTag, { backgroundColor: palette.fill }]}>
                            <Text style={[styles.segTagText, { color: palette.text }]}>{segmentSlopeTag(seg)}</Text>
                          </View>
                          {seg.has_stairs ? (
                            <View style={[styles.segTag, { backgroundColor: palette.fill }]}>
                              <Text style={[styles.segTagText, { color: palette.alley }]}>계단 있음</Text>
                            </View>
                          ) : null}
                          {seg.is_park ? (
                            <View style={[styles.segTag, { backgroundColor: palette.fill }]}>
                              <Text style={[styles.segTagText, { color: palette.park }]}>공원·그늘</Text>
                            </View>
                          ) : null}
                        </View>
                      </View>
                    </View>
                  );
                })}
              </View>
            </View>
          </>
        ) : null}

        <Text style={[styles.note, { color: palette.quiet }]}>{sourceNote}</Text>
      </ScrollView>

      <PlaceSearchModal
        visible={searchTarget !== null}
        title={searchTarget === 'origin' ? '출발지 검색' : '도착지 검색'}
        palette={palette}
        bias={searchBias}
        onClose={() => setSearchTarget(null)}
        onSelect={handleSelectPlace}
      />
    </SafeAreaView>
  );
}

function makeStyles(palette: Palette) {
  void palette;
  return StyleSheet.create({
    safe: { flex: 1, backgroundColor: palette.ground },
    scroll: { flex: 1, backgroundColor: palette.ground },
    wrap: { paddingHorizontal: 16, paddingTop: 20, gap: 12 },
    head: { gap: 4, paddingHorizontal: 2, paddingTop: 2 },
    titleRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8 },
    h1: { fontSize: 24, lineHeight: 29, letterSpacing: -0.5, fontWeight: '800', color: palette.text },
    pill: { backgroundColor: palette.fill, borderRadius: 999, paddingHorizontal: 9, paddingVertical: 3 },
    pillText: { fontSize: 11.5, fontWeight: '700', color: palette.quiet },
    headSub: { fontSize: 13, color: palette.quiet },

    endpointCard: { gap: 10 },
    endpointRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
    endpointTag: { borderRadius: 999, paddingHorizontal: 9, paddingVertical: 4, minWidth: 40, alignItems: 'center' },
    endpointTagText: { fontSize: 11.5, fontWeight: '700' },
    endpointInfo: { flex: 1, minWidth: 0, gap: 1, paddingVertical: 2 },
    endpointName: { fontSize: 15.5, fontWeight: '700', letterSpacing: -0.2 },
    endpointAddr: { fontSize: 11.5 },
    endpointSearch: { backgroundColor: palette.fill, borderRadius: 10, paddingHorizontal: 11, paddingVertical: 7 },
    endpointSearchText: { fontSize: 12.5, fontWeight: '600', color: palette.text },
    endpointActions: { flexDirection: 'row', gap: 8 },
    endpointAction: {
      flex: 1,
      flexDirection: 'row',
      alignItems: 'center',
      justifyContent: 'center',
      gap: 6,
      minHeight: 40,
      borderRadius: 12,
      paddingHorizontal: 10,
    },
    endpointActionText: { fontSize: 12.5, fontWeight: '600' },
    locationNote: { fontSize: 11.5, lineHeight: 17 },
    disabled: { opacity: 0.55 },

    secHead: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: 8, paddingHorizontal: 2, marginBottom: 8 },
    secTitle: { fontSize: 13, fontWeight: '700', color: palette.quiet },
    secSub: { fontSize: 12, color: palette.quiet },

    courseScroll: { marginHorizontal: -16 },
    courseList: { paddingHorizontal: 16, paddingBottom: 4, gap: 8 },
    course: { borderRadius: 12, paddingHorizontal: 14, paddingVertical: 11, minHeight: 56, justifyContent: 'center', gap: 2 },
    courseName: { fontSize: 14, fontWeight: '600' },
    courseMeta: { fontSize: 12 },
    pressed: { transform: [{ scale: 0.97 }] },

    card: { borderRadius: 20, padding: 16 },
    loadingCard: { alignItems: 'center', justifyContent: 'center', gap: 10, paddingVertical: 28 },
    loadingText: { fontSize: 13 },

    errorTitle: { fontSize: 16, fontWeight: '700', marginBottom: 6 },
    errorBody: { fontSize: 13, lineHeight: 19 },
    errorHint: { fontSize: 12, lineHeight: 18, marginTop: 8 },
    retry: { marginTop: 14, minHeight: 48, borderRadius: 14, alignItems: 'center', justifyContent: 'center' },
    retryText: { fontSize: 15, fontWeight: '700' },

    routes: { gap: 10 },

    detail: { gap: 12 },
    detailTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-end', gap: 10 },
    detailLead: { flex: 1, minWidth: 0, gap: 3 },
    detailK: { fontSize: 12 },
    detailName: { fontSize: 20, fontWeight: '800', letterSpacing: -0.3, lineHeight: 25 },
    detailScoreWrap: { alignItems: 'flex-end', gap: 2 },
    detailScore: { fontSize: 30, fontWeight: '800', lineHeight: 32, letterSpacing: -0.5 },
    detailScoreUnit: { fontSize: 13, fontWeight: '500' },
    basis: { fontSize: 12, lineHeight: 18, borderRadius: 12, paddingHorizontal: 11, paddingVertical: 8, overflow: 'hidden' },

    legend: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, columnGap: 12, paddingHorizontal: 2 },
    lg: { flexDirection: 'row', alignItems: 'center', gap: 6 },
    lgDot: { width: 9, height: 9, borderRadius: 5 },
    lgText: { fontSize: 12 },

    chartHead: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: 8, marginBottom: 6, paddingHorizontal: 2 },
    chartTitle: { fontSize: 14, fontWeight: '700' },
    chartTip: { fontSize: 11.5 },

    readout: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
    ro: { width: '31%', flexGrow: 1, flexBasis: '30%', borderRadius: 12, paddingVertical: 9, paddingHorizontal: 11, gap: 1 },
    roK: { fontSize: 11.5 },
    roV: { fontSize: 17, fontWeight: '700', lineHeight: 22 },
    roUnit: { fontSize: 11.5, fontWeight: '500' },
    roEnv: { width: '100%', flexBasis: '100%', flexDirection: 'row', flexWrap: 'wrap', alignItems: 'baseline', gap: 2, columnGap: 8 },
    roEnvV: { fontSize: 13.5, fontWeight: '600', lineHeight: 19, flexShrink: 1 },

    cardHead: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: 8, marginBottom: 12, paddingHorizontal: 2 },
    cardTitle: { fontSize: 16, fontWeight: '700', letterSpacing: -0.2 },
    cardSub: { fontSize: 12 },
    segs: { gap: 14 },
    seg: { flexDirection: 'row', alignItems: 'flex-start', gap: 10 },
    segDot: { width: 10, height: 10, borderRadius: 5, marginTop: 5 },
    segBody: { flex: 1, minWidth: 0, gap: 3 },
    segTop: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: 8 },
    segName: { fontSize: 14.5, fontWeight: '600', flexShrink: 1 },
    segRange: { fontSize: 11.5 },
    segEnv: { fontSize: 12.5 },
    segTags: { flexDirection: 'row', flexWrap: 'wrap', gap: 5, marginTop: 2 },
    segTag: { borderRadius: 999, paddingHorizontal: 8, paddingVertical: 3 },
    segTagText: { fontSize: 11.5, fontWeight: '600' },

    note: { fontSize: 11.5, lineHeight: 18, textAlign: 'center', paddingHorizontal: 6, marginTop: 4 },
  });
}
