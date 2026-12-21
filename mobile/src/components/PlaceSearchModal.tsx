import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { searchPlaces } from '../api/routes';
import type { Palette } from '../theme';
import type { Place } from '../types/route';

interface Props {
  visible: boolean;
  title: string;
  palette: Palette;
  /** 현재 위치나 반대편 지점 — 검색 결과를 주변 우선으로 편향 */
  bias: { lat: number; lng: number } | null;
  onClose: () => void;
  onSelect: (place: Place) => void;
}

/**
 * 출발지·도착지 장소 검색 모달.
 * 백엔드 GET /api/places/search (Nominatim + 프리셋 로컬 매칭 폴백)을 호출한다.
 */
export function PlaceSearchModal({ visible, title, palette, bias, onClose, onSelect }: Props) {
  const insets = useSafeAreaInsets();
  const styles = useMemo(() => makeStyles(palette), [palette]);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Place[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searched, setSearched] = useState(false);
  const controllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (visible) {
      setQuery('');
      setResults([]);
      setError(null);
      setSearched(false);
      setLoading(false);
    } else {
      controllerRef.current?.abort();
      controllerRef.current = null;
    }
  }, [visible]);

  useEffect(
    () => () => {
      controllerRef.current?.abort();
    },
    [],
  );

  const runSearch = useCallback(async () => {
    const q = query.trim();
    if (!q) {
      setError('장소 이름이나 주소를 입력해 주세요.');
      return;
    }
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);
    setError(null);
    setSearched(false);
    try {
      const res = await searchPlaces(q, bias?.lat, bias?.lng, controller.signal);
      if (controller.signal.aborted) return;
      setResults(res.places);
      setSearched(true);
    } catch (err: unknown) {
      if (controller.signal.aborted) return;
      setError(err instanceof Error ? err.message : '장소를 검색하지 못했습니다.');
      setResults([]);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [query, bias]);

  return (
    <Modal visible={visible} animationType="slide" transparent onRequestClose={onClose} statusBarTranslucent>
      <KeyboardAvoidingView
        style={styles.overlay}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <Pressable
          style={styles.backdrop}
          onPress={onClose}
          accessibilityRole="button"
          accessibilityLabel="검색 닫기"
        />
        <View style={[styles.sheet, { paddingBottom: 16 + insets.bottom }]}>
          <View style={styles.sheetHead}>
            <Text style={styles.sheetTitle}>{title}</Text>
            <Pressable
              onPress={onClose}
              accessibilityRole="button"
              accessibilityLabel="닫기"
              style={({ pressed }) => [styles.closeBtn, pressed && styles.pressed]}
            >
              <Text style={styles.closeText}>닫기</Text>
            </Pressable>
          </View>

          <View style={styles.searchRow}>
            <TextInput
              value={query}
              onChangeText={setQuery}
              onSubmitEditing={runSearch}
              returnKeyType="search"
              placeholder="장소·역·도서관 이름이나 주소"
              placeholderTextColor={palette.faint}
              autoFocus
              autoCorrect={false}
              style={styles.input}
              accessibilityLabel="장소 검색어 입력"
            />
            <Pressable
              onPress={runSearch}
              disabled={loading}
              accessibilityRole="button"
              accessibilityLabel="검색"
              style={({ pressed }) => [
                styles.searchBtn,
                pressed && styles.pressed,
                loading && styles.disabled,
              ]}
            >
              {loading ? (
                <ActivityIndicator color={palette.onKey} />
              ) : (
                <Text style={styles.searchBtnText}>검색</Text>
              )}
            </Pressable>
          </View>

          <Text style={styles.hint}>
            OpenStreetMap 장소 검색 · 네트워크가 없으면 기본 프리셋 장소에서 찾아요
          </Text>

          {error ? <Text style={styles.error}>{error}</Text> : null}

          <ScrollView
            style={styles.results}
            keyboardShouldPersistTaps="handled"
            contentContainerStyle={styles.resultsContent}
          >
            {results.map((place, idx) => (
              <Pressable
                key={`${place.name}-${place.lat}-${place.lon}-${idx}`}
                onPress={() => onSelect(place)}
                accessibilityRole="button"
                accessibilityLabel={`${place.name}, ${place.address}`}
                style={({ pressed }) => [styles.result, pressed && styles.pressed]}
              >
                <View style={styles.resultBody}>
                  <View style={styles.resultTop}>
                    <Text style={styles.resultName} numberOfLines={1}>
                      {place.name}
                    </Text>
                    <View style={styles.tag}>
                      <Text style={styles.tagText}>
                        {place.source === 'local' ? '기본 장소' : 'OSM'}
                      </Text>
                    </View>
                  </View>
                  <Text style={styles.resultAddr} numberOfLines={2}>
                    {place.address}
                  </Text>
                </View>
              </Pressable>
            ))}
            {searched && results.length === 0 && !loading ? (
              <Text style={styles.empty}>검색 결과가 없어요. 다른 이름으로 검색해 보세요.</Text>
            ) : null}
            {!searched && !loading && !error ? (
              <Text style={styles.emptyFaint}>
                예: 상도역, 은천동작은도서관, 보라매역, 서울시청
              </Text>
            ) : null}
          </ScrollView>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

function makeStyles(palette: Palette) {
  return StyleSheet.create({
    overlay: { flex: 1, justifyContent: 'flex-end' },
    backdrop: { flex: 1, backgroundColor: 'rgba(0,0,0,0.38)' },
    sheet: {
      backgroundColor: palette.card,
      borderTopLeftRadius: 24,
      borderTopRightRadius: 24,
      paddingHorizontal: 16,
      paddingTop: 16,
      maxHeight: '80%',
      minHeight: 340,
      gap: 10,
    },
    sheetHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
    sheetTitle: { fontSize: 18, fontWeight: '800', letterSpacing: -0.3, color: palette.text },
    closeBtn: { backgroundColor: palette.fill, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6 },
    closeText: { fontSize: 13, fontWeight: '600', color: palette.quiet },
    searchRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
    input: {
      flex: 1,
      minHeight: 48,
      borderRadius: 14,
      paddingHorizontal: 14,
      paddingVertical: 10,
      fontSize: 15,
      backgroundColor: palette.fill,
      color: palette.text,
    },
    searchBtn: {
      minHeight: 48,
      minWidth: 68,
      borderRadius: 14,
      alignItems: 'center',
      justifyContent: 'center',
      paddingHorizontal: 14,
      backgroundColor: palette.key,
    },
    searchBtnText: { fontSize: 15, fontWeight: '700', color: palette.onKey },
    hint: { fontSize: 11.5, lineHeight: 17, color: palette.quiet, paddingHorizontal: 2 },
    error: { fontSize: 13, lineHeight: 18, color: palette.alley, paddingHorizontal: 2 },
    results: { flexGrow: 0 },
    resultsContent: { gap: 8, paddingBottom: 8 },
    result: {
      flexDirection: 'row',
      alignItems: 'center',
      borderRadius: 14,
      paddingVertical: 11,
      paddingHorizontal: 12,
      backgroundColor: palette.fill,
    },
    resultBody: { flex: 1, minWidth: 0, gap: 3 },
    resultTop: { flexDirection: 'row', alignItems: 'center', gap: 6 },
    resultName: { flex: 1, fontSize: 15, fontWeight: '700', color: palette.text },
    tag: { backgroundColor: palette.card, borderRadius: 999, paddingHorizontal: 7, paddingVertical: 2 },
    tagText: { fontSize: 10.5, fontWeight: '600', color: palette.quiet },
    resultAddr: { fontSize: 12, lineHeight: 17, color: palette.quiet },
    empty: { fontSize: 13, lineHeight: 19, textAlign: 'center', paddingVertical: 18, color: palette.quiet },
    emptyFaint: { fontSize: 12.5, lineHeight: 18, textAlign: 'center', paddingVertical: 18, color: palette.faint },
    pressed: { transform: [{ scale: 0.97 }] },
    disabled: { opacity: 0.55 },
  });
}
