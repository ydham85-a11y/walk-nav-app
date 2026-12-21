import React, { useMemo, useRef, useState } from 'react';
import {
  type AccessibilityActionEvent,
  type GestureResponderEvent,
  type LayoutChangeEvent,
  PanResponder,
  StyleSheet,
  View,
} from 'react-native';
import Svg, { Circle, Line, Path, Text as SvgText } from 'react-native-svg';

import type { Palette } from '../theme';
import type { ElevationPoint } from '../types/route';

interface Props {
  profile: ElevationPoint[];
  distanceM: number;
  selectedDist: number;
  onSeek: (distM: number) => void;
  palette: Palette;
}

const VIEW_H = 144;
const PAD_L = 12;
const PAD_R = 12;
const PLOT_TOP = 18;
const PLOT_BOTTOM = 104;

/** 거리 지점의 해발고도를 프로파일에서 선형 보간 */
export function elevationAt(profile: ElevationPoint[], distM: number): ElevationPoint | null {
  if (profile.length === 0) return null;
  if (distM <= profile[0].dist_m) return profile[0];
  const last = profile[profile.length - 1];
  if (distM >= last.dist_m) return last;
  for (let i = 0; i < profile.length - 1; i += 1) {
    const a = profile[i];
    const b = profile[i + 1];
    if (distM >= a.dist_m && distM <= b.dist_m) {
      const span = b.dist_m - a.dist_m;
      const t = span <= 0 ? 1 : (distM - a.dist_m) / span;
      return {
        dist_m: distM,
        elev_m: a.elev_m + (b.elev_m - a.elev_m) * t,
        slope_pct: b.slope_pct,
      };
    }
  }
  return last;
}

/**
 * 인터랙티브 고도 변화 차트.
 * 손가락으로 끌거나 누르면 해당 거리 지점으로 커서가 이동하고(`onSeek`),
 * 지도 마커·거리/해발/경사/도로 환경 수치가 함께 갱신된다.
 */
export function ElevationChart({ profile, distanceM, selectedDist, onSeek, palette }: Props) {
  const [width, setWidth] = useState(340);
  const widthRef = useRef(width);
  widthRef.current = width;

  const chart = useMemo(() => {
    if (profile.length === 0 || distanceM <= 0) return null;
    let lo = Infinity;
    let hi = -Infinity;
    for (const p of profile) {
      if (p.elev_m < lo) lo = p.elev_m;
      if (p.elev_m > hi) hi = p.elev_m;
    }
    const pad = Math.max(2, (hi - lo) * 0.12);
    const yLo = lo - pad * 0.4;
    const yHi = hi + pad;
    const plotW = Math.max(1, width - PAD_L - PAD_R);
    const xFor = (dist: number) => PAD_L + Math.max(0, Math.min(1, dist / distanceM)) * plotW;
    const yFor = (elev: number) => PLOT_BOTTOM - ((elev - yLo) / (yHi - yLo)) * (PLOT_BOTTOM - PLOT_TOP);

    let line = '';
    profile.forEach((p, i) => {
      line += `${i === 0 ? 'M' : ' L'}${xFor(p.dist_m).toFixed(1)} ${yFor(p.elev_m).toFixed(1)}`;
    });
    const area = `${line} L${(width - PAD_R).toFixed(1)} ${PLOT_BOTTOM} L${PAD_L} ${PLOT_BOTTOM} Z`;
    return { lo, hi, xFor, yFor, line, area };
  }, [profile, distanceM, width]);

  const seekers = useRef({ distanceM, onSeek });
  seekers.current = { distanceM, onSeek };

  const panResponder = useMemo(
    () =>
      PanResponder.create({
        onStartShouldSetPanResponderCapture: () => true,
        onMoveShouldSetPanResponderCapture: () => true,
        onPanResponderGrant: (evt: GestureResponderEvent) => seekFromX(evt.nativeEvent.locationX),
        onPanResponderMove: (evt: GestureResponderEvent) => seekFromX(evt.nativeEvent.locationX),
      }),
    // seekers ref를 읽으므로 의존성 없이 한 번만 만든다
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  function seekFromX(locationX: number) {
    const plotW = Math.max(1, widthRef.current - PAD_L - PAD_R);
    const ratio = Math.max(0, Math.min(1, (locationX - PAD_L) / plotW));
    seekers.current.onSeek(ratio * seekers.current.distanceM);
  }

  function onLayout(e: LayoutChangeEvent) {
    const w = e.nativeEvent.layout.width;
    if (w > 0 && Math.abs(w - width) > 1) setWidth(w);
  }

  function onAccessibilityAction(e: AccessibilityActionEvent) {
    const step = distanceM * 0.05;
    const delta = e.nativeEvent.actionName === 'increment' ? step : -step;
    onSeek(Math.max(0, Math.min(distanceM, selectedDist + delta)));
  }

  const safeDist = Math.max(0, Math.min(distanceM, selectedDist));
  const sel = elevationAt(profile, safeDist);
  const cursorX = chart ? chart.xFor(safeDist) : PAD_L;
  const cursorY = chart && sel ? chart.yFor(sel.elev_m) : PLOT_BOTTOM;
  const midDist = distanceM / 2;

  return (
    <View
      onLayout={onLayout}
      style={styles.wrap}
      accessible
      accessibilityRole="adjustable"
      accessibilityLabel="고도 변화 그래프. 위아래로 조절하거나 그래프를 끌어 지점을 확인할 수 있어요"
      accessibilityValue={{ min: 0, max: Math.round(distanceM), now: Math.round(safeDist) }}
      accessibilityActions={[{ name: 'increment' }, { name: 'decrement' }]}
      onAccessibilityAction={onAccessibilityAction}
      {...panResponder.panHandlers}
    >
      {chart ? (
        <Svg width={width} height={VIEW_H} viewBox={`0 0 ${width} ${VIEW_H}`} pointerEvents="none">
          <Line x1={PAD_L} y1={PLOT_BOTTOM} x2={width - PAD_R} y2={PLOT_BOTTOM} stroke={palette.faint} strokeWidth={1} opacity={0.55} />
          <Path d={chart.area} fill={palette.fill} stroke="none" />
          <Path d={chart.line} fill="none" stroke={palette.key} strokeWidth={2.2} strokeLinejoin="round" strokeLinecap="round" />
          <Line
            x1={cursorX}
            y1={PLOT_TOP}
            x2={cursorX}
            y2={PLOT_BOTTOM}
            stroke={palette.quiet}
            strokeWidth={1}
            strokeDasharray="3 3"
            opacity={0.7}
          />
          <Circle cx={cursorX} cy={cursorY} r={5} fill={palette.key} stroke={palette.card} strokeWidth={2.5} />
          <SvgText x={PAD_L} y={12} fontSize={12} fill={palette.quiet}>
            {`최고 ${Math.round(chart.hi)}m`}
          </SvgText>
          <SvgText x={width - PAD_R} y={PLOT_BOTTOM - 5} fontSize={12} fill={palette.quiet} textAnchor="end">
            {`최저 ${Math.round(chart.lo)}m`}
          </SvgText>
          <SvgText x={PAD_L} y={VIEW_H - 8} fontSize={12} fill={palette.quiet}>
            0m
          </SvgText>
          <SvgText x={chart.xFor(midDist)} y={VIEW_H - 8} fontSize={12} fill={palette.quiet} textAnchor="middle">
            {`${(midDist / 1000).toFixed(1)}km`}
          </SvgText>
          <SvgText x={width - PAD_R} y={VIEW_H - 8} fontSize={12} fill={palette.quiet} textAnchor="end">
            {`${(distanceM / 1000).toFixed(1)}km`}
          </SvgText>
        </Svg>
      ) : (
        <View style={[styles.empty, { height: VIEW_H }]} />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { width: '100%' },
  empty: { width: '100%' },
});
