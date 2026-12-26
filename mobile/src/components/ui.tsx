import React from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleProp,
  StyleSheet,
  Text,
  TextInput,
  TextInputProps,
  TextStyle,
  View,
  ViewStyle,
} from 'react-native';
import { Image } from 'expo-image';
import { LinearGradient } from 'expo-linear-gradient';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { colors, layout, radius } from '../theme';
import { clamp01, pct } from '../lib/format';

export type IconName = React.ComponentProps<typeof Ionicons>['name'];
export type Tone = 'neutral' | 'accent' | 'green' | 'red' | 'blue' | 'amber' | 'purple';

const TONES: Record<Tone, { bg: string; fg: string; border: string }> = {
  neutral: { bg: 'rgba(255,255,255,0.06)', fg: colors.muted, border: colors.border },
  accent: { bg: 'rgba(255,210,63,0.14)', fg: colors.accent, border: 'rgba(255,210,63,0.35)' },
  green: { bg: colors.greenSoft, fg: colors.green, border: 'rgba(79,227,161,0.35)' },
  red: { bg: colors.redSoft, fg: colors.red, border: 'rgba(255,115,115,0.35)' },
  blue: { bg: colors.blueSoft, fg: colors.blue, border: 'rgba(108,184,255,0.35)' },
  amber: { bg: colors.amberSoft, fg: colors.amber, border: 'rgba(255,180,84,0.35)' },
  purple: { bg: colors.purpleSoft, fg: colors.purple, border: 'rgba(184,155,255,0.35)' },
};

export function Screen({
  children,
  contentStyle,
}: {
  children: React.ReactNode;
  contentStyle?: StyleProp<ViewStyle>;
}) {
  return (
    <LinearGradient colors={[colors.bg, colors.bg2, colors.bg]} style={styles.gradient}>
      <SafeAreaView style={styles.safe} edges={['top', 'left', 'right']}>
        <ScrollView
          contentContainerStyle={styles.scroll}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
        >
          <View style={[styles.container, contentStyle]}>{children}</View>
        </ScrollView>
      </SafeAreaView>
    </LinearGradient>
  );
}

export function Panel({
  children,
  style,
}: {
  children: React.ReactNode;
  style?: StyleProp<ViewStyle>;
}) {
  return <View style={[styles.panel, style]}>{children}</View>;
}

export function Pill({
  label,
  tone = 'neutral',
  icon,
  style,
}: {
  label: string;
  tone?: Tone;
  icon?: IconName;
  style?: StyleProp<ViewStyle>;
}) {
  const t = TONES[tone] || TONES.neutral;
  return (
    <View style={[styles.pill, { backgroundColor: t.bg, borderColor: t.border }, style]}>
      {icon ? <Ionicons name={icon} size={12} color={t.fg} style={{ marginRight: 4 }} /> : null}
      <Text style={[styles.pillText, { color: t.fg }]} numberOfLines={1}>
        {label}
      </Text>
    </View>
  );
}

export function Button({
  label,
  onPress,
  variant = 'primary',
  icon,
  disabled,
  loading,
  style,
  compact,
}: {
  label: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary' | 'ghost' | 'dark';
  icon?: IconName;
  disabled?: boolean;
  loading?: boolean;
  style?: StyleProp<ViewStyle>;
  compact?: boolean;
}) {
  const isDisabled = Boolean(disabled || loading);
  const fg =
    variant === 'primary'
      ? colors.accentText
      : variant === 'ghost'
        ? colors.accent
        : colors.text;
  return (
    <Pressable
      onPress={onPress}
      disabled={isDisabled}
      accessibilityRole="button"
      accessibilityLabel={label}
      style={({ pressed }) => [
        styles.button,
        compact && styles.buttonCompact,
        variant === 'primary' && { backgroundColor: colors.accent },
        variant === 'secondary' && { backgroundColor: colors.surface2, borderColor: colors.border, borderWidth: 1 },
        variant === 'dark' && { backgroundColor: 'rgba(0,0,0,0.28)', borderColor: 'rgba(255,255,255,0.12)', borderWidth: 1 },
        variant === 'ghost' && { backgroundColor: 'transparent', paddingHorizontal: 8 },
        pressed && !isDisabled && { opacity: 0.82, transform: [{ scale: 0.99 }] },
        isDisabled && { opacity: 0.45 },
        style,
      ]}
    >
      {loading ? (
        <ActivityIndicator size="small" color={fg} style={{ marginRight: 8 }} />
      ) : icon ? (
        <Ionicons name={icon} size={compact ? 16 : 18} color={fg} style={{ marginRight: 7 }} />
      ) : null}
      <Text style={[styles.buttonText, { color: fg }, compact && { fontSize: 13 }]} numberOfLines={1}>
        {label}
      </Text>
    </Pressable>
  );
}

export function SectionTitle({
  title,
  subtitle,
  right,
  style,
}: {
  title: string;
  subtitle?: string;
  right?: React.ReactNode;
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <View style={[styles.sectionHead, style]}>
      <View style={{ flex: 1, paddingRight: 10 }}>
        <Text style={styles.sectionTitle}>{title}</Text>
        {subtitle ? <Text style={styles.sectionSub}>{subtitle}</Text> : null}
      </View>
      {right}
    </View>
  );
}

export function TextField({
  label,
  hint,
  style,
  inputStyle,
  containerStyle,
  ...rest
}: TextInputProps & {
  label?: string;
  hint?: string;
  inputStyle?: StyleProp<TextStyle>;
  containerStyle?: StyleProp<ViewStyle>;
}) {
  return (
    <View style={[{ marginBottom: 12 }, containerStyle]}>
      {label ? <Text style={styles.fieldLabel}>{label}</Text> : null}
      <TextInput
        placeholderTextColor={colors.faint}
        {...rest}
        style={[styles.input, rest.multiline && styles.inputMultiline, inputStyle, style]}
      />
      {hint ? <Text style={styles.fieldHint}>{hint}</Text> : null}
    </View>
  );
}

export function Notice({
  text,
  tone = 'blue',
  icon = 'information-circle-outline',
  style,
}: {
  text: string;
  tone?: Tone;
  icon?: IconName;
  style?: StyleProp<ViewStyle>;
}) {
  const t = TONES[tone];
  return (
    <View style={[styles.notice, { backgroundColor: t.bg, borderColor: t.border }, style]}>
      <Ionicons name={icon} size={18} color={t.fg} style={{ marginRight: 9, marginTop: 1 }} />
      <Text style={[styles.noticeText, { color: t.fg }]}>{text}</Text>
    </View>
  );
}

export function ScoreBar({
  label,
  value,
  color = colors.accent,
  style,
}: {
  label: string;
  value: number | null | undefined;
  color?: string;
  style?: StyleProp<ViewStyle>;
}) {
  const v = clamp01(Number(value) || 0);
  return (
    <View style={[{ marginBottom: 11 }, style]}>
      <View style={styles.barLabels}>
        <Text style={styles.barName}>{label}</Text>
        <Text style={[styles.barValue, { color }]}>{pct(v)}</Text>
      </View>
      <View style={styles.barTrack}>
        <View style={[styles.barFill, { width: `${Math.round(v * 100)}%`, backgroundColor: color }]} />
      </View>
    </View>
  );
}

export function TopBar({
  title,
  subtitle,
  onBack,
  right,
}: {
  title: string;
  subtitle?: string;
  onBack?: () => void;
  right?: React.ReactNode;
}) {
  return (
    <View style={styles.topBar}>
      {onBack ? (
        <Pressable onPress={onBack} style={({ pressed }) => [styles.backButton, pressed && { opacity: 0.7 }]} accessibilityRole="button" accessibilityLabel="Go back">
          <Ionicons name="chevron-back" size={22} color={colors.text} />
        </Pressable>
      ) : null}
      <View style={{ flex: 1 }}>
        <Text style={styles.topTitle} numberOfLines={1}>
          {title}
        </Text>
        {subtitle ? (
          <Text style={styles.topSubtitle} numberOfLines={1}>
            {subtitle}
          </Text>
        ) : null}
      </View>
      {right ? <View style={{ marginLeft: 10 }}>{right}</View> : null}
    </View>
  );
}

export function ImageModal({
  visible,
  uri,
  title,
  onClose,
}: {
  visible: boolean;
  uri: string;
  title?: string;
  onClose: () => void;
}) {
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose} statusBarTranslucent>
      <View style={styles.modalBackdrop}>
        <SafeAreaView style={{ flex: 1 }} edges={['top', 'bottom']}>
          <View style={styles.modalBar}>
            <Text style={styles.modalTitle} numberOfLines={1}>
              {title || ''}
            </Text>
            <Pressable onPress={onClose} style={styles.backButton} accessibilityRole="button" accessibilityLabel="Close image">
              <Ionicons name="close" size={22} color={colors.text} />
            </Pressable>
          </View>
          <Pressable style={{ flex: 1 }} onPress={onClose}>
            {uri ? <Image source={{ uri }} style={{ flex: 1 }} contentFit="contain" transition={150} /> : null}
          </Pressable>
        </SafeAreaView>
      </View>
    </Modal>
  );
}

export const uiStyles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center' },
  spaceBetween: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  muted: { color: colors.muted },
  tiny: { fontSize: 11, color: colors.faint, letterSpacing: 0.8, textTransform: 'uppercase', fontWeight: '700' },
});

const styles = StyleSheet.create({
  gradient: { flex: 1 },
  safe: { flex: 1 },
  scroll: { flexGrow: 1 },
  container: {
    width: '100%',
    maxWidth: layout.maxWidth,
    alignSelf: 'center',
    paddingHorizontal: layout.pad,
    paddingTop: 8,
    paddingBottom: 56,
  },
  panel: {
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.borderSoft,
    padding: 16,
  },
  pill: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    borderRadius: radius.pill,
    borderWidth: 1,
    paddingHorizontal: 9,
    paddingVertical: 4,
  },
  pillText: { fontSize: 11, fontWeight: '700', letterSpacing: 0.2 },
  button: {
    minHeight: 50,
    borderRadius: radius.md,
    paddingHorizontal: 18,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
  },
  buttonCompact: { minHeight: 38, paddingHorizontal: 13, borderRadius: radius.sm },
  buttonText: { fontSize: 15, fontWeight: '800', letterSpacing: 0.1 },
  sectionHead: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    justifyContent: 'space-between',
    marginTop: 26,
    marginBottom: 12,
  },
  sectionTitle: { fontSize: 21, fontWeight: '800', color: colors.text, letterSpacing: -0.4 },
  sectionSub: { fontSize: 13, color: colors.muted, marginTop: 3, lineHeight: 18 },
  fieldLabel: { fontSize: 12, color: colors.muted, fontWeight: '700', marginBottom: 6, letterSpacing: 0.2 },
  input: {
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: 14,
    paddingVertical: 13,
    color: colors.text,
    fontSize: 15,
    minHeight: 50,
  },
  inputMultiline: { minHeight: 86, textAlignVertical: 'top' },
  fieldHint: { fontSize: 12, color: colors.faint, marginTop: 6, lineHeight: 17 },
  notice: { flexDirection: 'row', alignItems: 'flex-start', borderRadius: radius.md, borderWidth: 1, padding: 12, marginBottom: 12 },
  noticeText: { flex: 1, fontSize: 13, lineHeight: 19, fontWeight: '600' },
  barLabels: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 5 },
  barName: { fontSize: 12, color: colors.muted, fontWeight: '600' },
  barValue: { fontSize: 12, fontWeight: '800' },
  barTrack: { height: 7, borderRadius: 99, backgroundColor: 'rgba(255,255,255,0.07)', overflow: 'hidden' },
  barFill: { height: 7, borderRadius: 99 },
  topBar: { flexDirection: 'row', alignItems: 'center', paddingTop: 6, marginBottom: 16, minHeight: 44 },
  backButton: {
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.border,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 12,
  },
  topTitle: { fontSize: 18, fontWeight: '800', color: colors.text, letterSpacing: -0.3 },
  topSubtitle: { fontSize: 12.5, color: colors.muted, marginTop: 2 },
  modalBackdrop: { flex: 1, backgroundColor: 'rgba(3, 6, 10, 0.96)' },
  modalBar: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 16, paddingVertical: 8 },
  modalTitle: { flex: 1, color: colors.text, fontSize: 15, fontWeight: '700', marginRight: 12 },
});
