import React, { useMemo, useState } from 'react';
import { type LayoutChangeEvent, StyleSheet, View } from 'react-native';
import Svg, { Circle, Path } from 'react-native-svg';

import type { Palette, SegmentKind } from '../theme';
import type { RouteCandidate, RouteSegment } from '../types/route';

interface Props {
  route: RouteCandidate;
  palette: Palette;
  /** 선택한 지점의 경로상 누적 거리(m) — 마커가 이 위치로 이동한다 */
  selectedDist: number;
}

const VIEW_W = 340;
const VIEW_H = 200;
const PAD = 26;

/** 구간 종류 판정(시안 범례: 보행로 양호 / 2차선 이상 도로변 / 보도 미확보 골목 / 공원·녹지) */
export function segmentKind(seg: RouteSegment): SegmentKind {
  if (seg.is_park) return 'park';
  if (seg.arterial_quality >= 0.5) return 'arterial';
  if (seg.walk_quality < 0.3) return 'alley';
  return 'walk';
}

function haversineM(lat1: number, lng1: number, lat2: number, lng2: number): number {
  const R = 6_371_000;
  const toRad = (v: number) => (v * Math.PI) / 180;
  const p1 = toRad(lat1);
  const p2 = toRad(lat2);
  const dp = p2 - p1;
  const dl = toRad(lng2 - lng1);
  const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
}

/** 경로상 누적 거리(m)에 해당하는 위경도 */
export function pointAtDistance(
  route: RouteCandidate,
  distM: number,
): { lat: number; lng: number } | null {
  const segs = route.segments;
  if (segs.length === 0) return null;
  const total = route.metrics.distance_m > 0 ? route.metrics.distance_m : segs[segs.length - 1].end_m;
  const target = Math.max(0, Math.min(total, distM));
  let seg = segs[segs.length - 1];
  for (const s of segs) {
    if (target <= s.end_m) {
      seg = s;
      break;
    }
  }
  const geom = seg.geometry;
  if (!geom || geom.length === 0) return null;
  if (geom.length === 1) return { lat: geom[0][0], lng: geom[0][1] };
  const span = Math.max(1, seg.end_m - seg.start_m);
  const ratio = Math.max(0, Math.min(1, (target - seg.start_m) / span));

  const lengths: number[] = [];
  let sum = 0;
  for (let i = 0; i < geom.length - 1; i += 1) {
    const d = haversineM(geom[i][0], geom[i][1], geom[i + 1][0], geom[i + 1][1]);
    lengths.push(d);
    sum += d;
  }
  if (sum <= 0) return { lat: geom[0][0], lng: geom[0][1] };
  let want = ratio * sum;
  for (let i = 0; i < lengths.length; i += 1) {
    if (want <= lengths[i] || i === lengths.length - 1) {
      const t = lengths[i] > 0 ? Math.min(1, want / lengths[i]) : 1;
      const a = geom[i];
      const b = geom[i + 1];
      return { lat: a[0] + (b[0] - a[0]) * t, lng: a[1] + (b[1] - a[1]) * t };
    }
    want -= lengths[i];
  }
  return { lat: geom[geom.length - 1][0], lng: geom[geom.length - 1][1] };
}

/**
 * 선택한 경로의 SVG 미니 지도.
 * 구간별 색상으로 보행 환경을 구분하고, 출발·도착 핀과 현재 확인 중인 지점 마커를 그린다.
 */
export function RouteMap({ route, palette, selectedDist }: Props) {
  const [width, setWidth] = useState(VIEW_W);

  const model = useMemo(() => {
    const pts: [number, number][] = [];
    for (const s of route.segments) {
      for (const p of s.geometry) pts.push(p);
    }
    if (pts.length === 0) return null;

    let minLat = Infinity;
    let maxLat = -Infinity;
    let minLng = Infinity;
    let maxLng = -Infinity;
    for (const [lat, lng] of pts) {
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
      if (lng < minLng) minLng = lng;
      if (lng > maxLng) maxLng = lng;
    }
    const midLat = (minLat + maxLat) / 2;
    const mPerLat = 110_540;
    const mPerLng = 111_320 * Math.cos((midLat * Math.PI) / 180);
    const geoW = Math.max(1, (maxLng - minLng) * mPerLng);
    const geoH = Math.max(1, (maxLat - minLat) * mPerLat);
    const scale = Math.min((VIEW_W - PAD * 2) / geoW, (VIEW_H - PAD * 2) / geoH);
    const usedW = geoW * scale;
    const usedH = geoH * scale;
    const offX = (VIEW_W - usedW) / 2;
    const offY = (VIEW_H - usedH) / 2;
    const proj = (lat: number, lng: number): [number, number] => [
      offX + (lng - minLng) * mPerLng * scale,
      offY + (maxLat - lat) * mPerLat * scale,
    ];

    const paths = route.segments.map((s) => {
      let d = '';
      s.geometry.forEach((p, i) => {
        const [x, y] = proj(p[0], p[1]);
        d += `${i === 0 ? 'M' : ' L'}${x.toFixed(1)} ${y.toFixed(1)}`;
      });
      return { id: s.id, d, kind: segmentKind(s) };
    });

    const first = route.segments[0];
    const last = route.segments[route.segments.length - 1];
    const startGeo = first?.geometry[0];
    const endGeo = last?.geometry[last.geometry.length - 1];
    const start = startGeo ? proj(startGeo[0], startGeo[1]) : null;
    const end = endGeo ? proj(endGeo[0], endGeo[1]) : null;

    return { proj, paths, start, end };
  }, [route]);

  const markerGeo = pointAtDistance(route, selectedDist);
  const marker = model && markerGeo ? model.proj(markerGeo.lat, markerGeo.lng) : null;

  function onLayout(e: LayoutChangeEvent) {
    const w = e.nativeEvent.layout.width;
    if (w > 0 && Math.abs(w - width) > 1) setWidth(w);
  }

  if (!model) {
    return <View style={[styles.placeholder, { backgroundColor: palette.fill }]} />;
  }

  const height = (width * VIEW_H) / VIEW_W;

  return (
    <View onLayout={onLayout} style={styles.wrap}>
      <Svg width={width} height={height} viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}>
        {model.paths.map((p) => (
          <Path
            key={p.id}
            d={p.d}
            fill="none"
            stroke={palette[p.kind]}
            strokeWidth={7}
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        ))}
        {model.start ? (
          <Circle cx={model.start[0]} cy={model.start[1]} r={6.5} fill={palette.key} stroke={palette.card} strokeWidth={3} />
        ) : null}
        {model.end ? (
          <>
            <Circle cx={model.end[0]} cy={model.end[1]} r={8} fill={palette.card} stroke={palette.key} strokeWidth={2.5} />
            <Circle cx={model.end[0]} cy={model.end[1]} r={3.2} fill={palette.key} />
          </>
        ) : null}
        {marker ? (
          <Circle cx={marker[0]} cy={marker[1]} r={7} fill={palette.key} stroke={palette.card} strokeWidth={3} />
        ) : null}
      </Svg>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { width: '100%' },
  placeholder: { width: '100%', height: 180, borderRadius: 12 },
});
