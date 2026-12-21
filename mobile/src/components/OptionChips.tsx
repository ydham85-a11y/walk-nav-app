import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { Palette } from '../theme';
import { OPTION_DEFS, type DimensionKey, type WalkOptions } from '../types/route';

interface Props {
  palette: Palette;
  options: WalkOptions;
  onToggle: (key: DimensionKey) => void;
  disabled?: boolean;
}

/**
 * 보행 옵션 4종 토글 칩(2열 그리드).
 * 켜진 옵션은 검은(다크 모드에서는 밝은) 표면으로 반전되고 체크 표시가 붙는다.
 */
export function OptionChips({ palette, options, onToggle, disabled = false }: Props) {
  return (
    <View style={styles.grid} accessibilityRole="none">
      {OPTION_DEFS.map((def) => {
        const on = options[def.key];
        return (
          <Pressable
            key={def.key}
            accessibilityRole="switch"
            accessibilityState={{ checked: on, disabled }}
            accessibilityLabel={`${def.label}, ${def.hint}`}
            disabled={disabled}
            onPress={() => onToggle(def.key)}
            style={({ pressed }) => [
              styles.chip,
              { backgroundColor: on ? palette.key : palette.fill },
              pressed && styles.pressed,
              disabled && styles.disabled,
            ]}
          >
            <View style={styles.textWrap}>
              <Text style={[styles.label, { color: on ? palette.onKey : palette.text }]} numberOfLines={1}>
                {def.label}
              </Text>
              <Text
                style={[styles.hint, { color: on ? palette.onKey : palette.quiet, opacity: on ? 0.72 : 1 }]}
                numberOfLines={1}
              >
                {def.hint}
              </Text>
            </View>
            {on ? (
              <Text style={[styles.check, { color: palette.onKey }]} accessible={false}>
                ✓
              </Text>
            ) : null}
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  chip: {
    width: '48.5%',
    flexGrow: 1,
    flexBasis: '47%',
    minHeight: 60,
    borderRadius: 12,
    paddingVertical: 10,
    paddingHorizontal: 11,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  pressed: { transform: [{ scale: 0.97 }] },
  disabled: { opacity: 0.55 },
  textWrap: { flex: 1, minWidth: 0, gap: 2 },
  label: { fontSize: 14, fontWeight: '600', lineHeight: 18 },
  hint: { fontSize: 11.5, lineHeight: 15 },
  check: { fontSize: 16, fontWeight: '800' },
});
