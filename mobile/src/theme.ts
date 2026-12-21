import { useColorScheme } from 'react-native';

/**
 * 시안(house-look)에서 검증한 3단계 정숙한 표면 토큰.
 * 밝은 모드/다크 모드 팔레트를 한 곳에서 관리한다.
 */
export interface Palette {
  scheme: 'light' | 'dark';
  ground: string;
  card: string;
  fill: string;
  text: string;
  quiet: string;
  faint: string;
  key: string;
  onKey: string;
  walk: string;
  arterial: string;
  alley: string;
  park: string;
  border: string;
}

export const LIGHT: Palette = {
  scheme: 'light',
  ground: '#F6F7F9',
  card: '#FFFFFF',
  fill: '#F3F4F6',
  text: '#111214',
  quiet: '#6B7078',
  faint: '#9AA0A8',
  key: '#000000',
  onKey: '#FFFFFF',
  walk: '#1F8A4C',
  arterial: '#B26A00',
  alley: '#C63A32',
  park: '#0F8B8D',
  border: 'rgba(0,0,0,0.10)',
};

export const DARK: Palette = {
  scheme: 'dark',
  ground: '#101114',
  card: '#1B1D22',
  fill: 'rgba(255,255,255,0.07)',
  text: '#F4F5F7',
  quiet: '#B6BAC4',
  faint: '#7E8490',
  key: '#F4F5F7',
  onKey: '#111214',
  walk: '#4CC38A',
  arterial: '#E0A23C',
  alley: '#F07268',
  park: '#3FB8B8',
  border: 'rgba(255,255,255,0.12)',
};

export function usePalette(): Palette {
  return useColorScheme() === 'dark' ? DARK : LIGHT;
}

/** 구간 종류별 지도·범례 색상 */
export type SegmentKind = 'walk' | 'arterial' | 'alley' | 'park';

export function kindColor(kind: SegmentKind, palette: Palette): string {
  return palette[kind];
}
