import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { Palette } from '../theme';
import type { RouteCandidate } from '../types/route';

interface Props {
  route: RouteCandidate;
  palette: Palette;
  selected: boolean;
  onPress: () => void;
}

export function formatKm(meters: number): string {
  return `${(meters / 1000).toFixed(1)}km`;
}

export function formatSlope(pct: number): string {
  return `${Math.abs(pct).toFixed(1)}%`;
}

/**
 * 경로 비교 카드: 추천 배지, 적합도 점수·진행 바, 소요 시간·거리,
 * 누적 상승 / 최대 경사 / 보행로 확보 / 2차선↑ 도로변 비율.
 */
export function RouteCard({ route, palette, selected, onPress }: Props) {
  const { metrics } = route;
  const score = Math.max(0, Math.min(100, route.score));
  const stats: { k: string; v: string; unit: string }[] = [
    { k: '누적 상승', v: `+${Math.round(metrics.gain_m)}`, unit: 'm' },
    { k: '최대 경사', v: metrics.max_slope_pct.toFixed(1), unit: '%' },
    { k: '보행로 확보', v: String(Math.round(metrics.walk_ratio * 100)), unit: '%' },
    { k: '2차선↑ 도로변', v: String(Math.round(metrics.arterial_ratio * 100)), unit: '%' },
  ];

  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ selected }}
      accessibilityLabel={`${route.name}, ${route.recommended ? '추천, ' : ''}적합도 ${Math.round(
        route.score,
      )}점, ${metrics.duration_min}분, ${formatKm(metrics.distance_m)}`}
      onPress={onPress}
      style={({ pressed }) => [
        styles.card,
        { backgroundColor: palette.card },
        selected && { borderWidth: 2, borderColor: palette.key, paddingHorizontal: 14, paddingVertical: 13 },
        pressed && styles.pressed,
      ]}
    >
      <View style={styles.head}>
        <View style={styles.info}>
          <View style={styles.nameRow}>
            <Text style={[styles.name, { color: palette.text }]}>{route.name}</Text>
            {route.recommended ? (
              <View style={[styles.badge, { backgroundColor: palette.key }]}>
                <Text style={[styles.badgeText, { color: palette.onKey }]}>추천</Text>
              </View>
            ) : null}
          </View>
          <Text style={[styles.sub, { color: palette.quiet }]} numberOfLines={2}>
            {route.summary}
          </Text>
        </View>
        <View style={styles.scoreWrap}>
          <Text style={[styles.scoreNum, { color: palette.text }]}>{Math.round(route.score)}</Text>
          <Text style={[styles.scoreUnit, { color: palette.quiet }]}>점</Text>
        </View>
      </View>

      <View style={[styles.barTrack, { backgroundColor: palette.fill }]} accessibilityElementsHidden>
        <View style={[styles.barFill, { backgroundColor: palette.key, width: `${score}%` }]} />
      </View>

      <Text style={[styles.meta, { color: palette.quiet }]}>
        {metrics.duration_min}분 · {formatKm(metrics.distance_m)}
      </Text>

      <View style={styles.stats}>
        {stats.map((s) => (
          <View key={s.k} style={[styles.stat, { backgroundColor: palette.fill }]}>
            <Text style={[styles.statKey, { color: palette.quiet }]}>{s.k}</Text>
            <Text style={[styles.statVal, { color: palette.text }]}>
              {s.v}
              <Text style={[styles.statUnit, { color: palette.quiet }]}> {s.unit}</Text>
            </Text>
          </View>
        ))}
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  card: {
    borderRadius: 20,
    paddingVertical: 15,
    paddingHorizontal: 16,
    gap: 10,
  },
  pressed: { transform: [{ scale: 0.97 }] },
  head: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between', gap: 10 },
  info: { flex: 1, minWidth: 0, gap: 3 },
  nameRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 6 },
  name: { fontSize: 16, fontWeight: '700', letterSpacing: -0.2 },
  badge: { borderRadius: 999, paddingHorizontal: 8, paddingVertical: 2.5 },
  badgeText: { fontSize: 11, fontWeight: '700' },
  sub: { fontSize: 12.5, lineHeight: 17 },
  scoreWrap: { flexDirection: 'row', alignItems: 'baseline', gap: 1 },
  scoreNum: { fontSize: 24, lineHeight: 26, fontWeight: '800', letterSpacing: -0.5 },
  scoreUnit: { fontSize: 12, fontWeight: '500' },
  barTrack: { height: 6, borderRadius: 999, overflow: 'hidden' },
  barFill: { height: 6, borderRadius: 999 },
  meta: { fontSize: 13, fontWeight: '500' },
  stats: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  stat: { width: '48.5%', flexGrow: 1, flexBasis: '47%', borderRadius: 12, paddingVertical: 8, paddingHorizontal: 10, gap: 1 },
  statKey: { fontSize: 11.5 },
  statVal: { fontSize: 16, fontWeight: '700', lineHeight: 20 },
  statUnit: { fontSize: 11.5, fontWeight: '500' },
});
