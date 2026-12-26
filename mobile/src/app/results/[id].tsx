import React, { useCallback, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Image } from 'expo-image';
import { LinearGradient } from 'expo-linear-gradient';
import { Ionicons } from '@expo/vector-icons';
import * as Clipboard from 'expo-clipboard';
import * as Haptics from 'expo-haptics';
import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import {
  Button,
  ImageModal,
  Notice,
  Panel,
  Pill,
  Screen,
  SectionTitle,
  Tone,
  TopBar,
} from '../../components/ui';
import { colors, radius } from '../../theme';
import {
  Analysis,
  CardItem,
  DuplicateGroup,
  getAnalysis,
  getServerUrl,
  mediaUrl,
  Photo,
  SealedItem,
  UnidentifiedItem,
} from '../../lib/api';
import { conditionTone, flagLabel, money, pct, ratingTone } from '../../lib/format';

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function goBack() {
  if (router.canGoBack()) router.back();
  else router.replace('/');
}

function confidenceTone(v: number | null | undefined): Tone {
  const n = Number(v) || 0;
  if (n >= 0.75) return 'green';
  if (n >= 0.6) return 'blue';
  if (n >= 0.5) return 'amber';
  return 'red';
}

function duplicatePill(group: DuplicateGroup): { label: string; tone: Tone } {
  if (group.status === 'repeated_photo') return { label: 'Same physical card', tone: 'blue' };
  if (group.status === 'possible_duplicate') return { label: 'Possible repeat', tone: 'amber' };
  if (group.status === 'multiple_copies') return { label: 'Real copies', tone: 'green' };
  return { label: group.status, tone: 'neutral' };
}

function duplicateCardPill(card: CardItem): { label: string; tone: Tone } | null {
  if (card.counted) return null;
  if (card.duplicate?.status === 'repeated_photo') return { label: 'Counted once', tone: 'blue' };
  return { label: 'Possible repeat', tone: 'amber' };
}

function Metric({
  label,
  value,
  hint,
  valueColor,
}: {
  label: string;
  value: string;
  hint?: string;
  valueColor?: string;
}) {
  return (
    <View style={styles.metric}>
      <Text style={styles.metricLabel}>{label}</Text>
      <Text style={[styles.metricValue, valueColor ? { color: valueColor } : null]}>{value}</Text>
      {hint ? <Text style={styles.metricHint}>{hint}</Text> : null}
    </View>
  );
}

function PhotoTile({
  photo,
  baseUrl,
  onOpen,
}: {
  photo: Photo;
  baseUrl: string;
  onOpen: (uri: string, title: string) => void;
}) {
  const [mode, setMode] = useState<'annotated' | 'original'>('annotated');
  const uri = mediaUrl(baseUrl, mode === 'annotated' ? photo.annotated_url : photo.original_url);
  return (
    <View style={styles.photoTile}>
      <Pressable onPress={() => onOpen(uri, `Photo ${photo.index} · ${mode === 'annotated' ? 'cards detected' : 'original'}`)} accessibilityRole="button" accessibilityLabel={`Open photo ${photo.index}`}>
        <Image source={{ uri }} style={styles.photoImage} contentFit="cover" transition={150} />
      </Pressable>
      <View style={styles.photoTopRow}>
        <View style={styles.photoBadge}>
          <Text style={styles.photoBadgeText}>PHOTO {photo.index}</Text>
        </View>
        <View style={styles.photoBadge}>
          <Ionicons name="scan-outline" size={11} color={colors.text} style={{ marginRight: 4 }} />
          <Text style={styles.photoBadgeText}>{photo.detected_count} FOUND</Text>
        </View>
      </View>
      <View style={styles.photoBottomRow}>
        <View style={styles.modeSwitch}>
          {(['annotated', 'original'] as const).map((m) => (
            <Pressable
              key={m}
              onPress={() => setMode(m)}
              style={[styles.modeOption, mode === m && styles.modeOptionActive]}
              accessibilityRole="button"
              accessibilityLabel={m === 'annotated' ? 'Show detected cards' : 'Show original photo'}
            >
              <Text style={[styles.modeText, mode === m && styles.modeTextActive]}>
                {m === 'annotated' ? 'Detected' : 'Original'}
              </Text>
            </Pressable>
          ))}
        </View>
      </View>
    </View>
  );
}

function CardRow({
  card,
  baseUrl,
  onPress,
}: {
  card: CardItem;
  baseUrl: string;
  onPress: () => void;
}) {
  const ident = card.identification;
  const dup = duplicateCardPill(card);
  const value = card.pricing?.market_value;
  const flags = (ident.flags || []).filter((f) => !['blurry', 'manually_corrected', 'confirmed_by_user'].includes(f));
  return (
    <Pressable
      onPress={onPress}
      style={({ pressed }) => [styles.cardRow, !card.counted && { opacity: 0.78 }, pressed && { opacity: 0.7 }]}
      accessibilityRole="button"
      accessibilityLabel={`Open card ${card.label} ${ident.name}`}
    >
      <View style={styles.cropWrap}>
        <Image source={{ uri: mediaUrl(baseUrl, card.crop_url) }} style={styles.cropImage} contentFit="cover" transition={120} />
        <View style={styles.cardLabelBadge}>
          <Text style={styles.cardLabelText}>#{card.label}</Text>
        </View>
      </View>
      <View style={{ flex: 1, marginLeft: 12 }}>
        <View style={styles.cardTopLine}>
          <Text style={styles.cardName} numberOfLines={1}>
            {ident.name}
          </Text>
          <Text style={[styles.cardValue, !card.counted && { color: colors.muted }]}>{money(value)}</Text>
        </View>
        <Text style={styles.cardSet} numberOfLines={1}>
          {ident.set_name} · #{ident.number}
          {ident.printed_total ? `/${ident.printed_total}` : ''} · {ident.variant?.finish_label || ident.selected_finish_label || '—'} ·{' '}
          {ident.variant?.edition_label || ident.selected_edition_label || '—'}
        </Text>
        <View style={styles.cardPills}>
          <Pill label={ident.condition?.code || '—'} tone={conditionTone(ident.condition?.code)} />
          <Pill label={`${pct(ident.confidence)} match`} tone={confidenceTone(ident.confidence)} />
          {dup ? <Pill label={dup.label} tone={dup.tone} icon={dup.tone === 'amber' ? 'alert-circle-outline' : 'copy-outline'} /> : null}
          {flags.slice(0, 2).map((f) => (
            <Pill key={f} label={flagLabel(f)} tone="amber" />
          ))}
        </View>
      </View>
      <Ionicons name="chevron-forward" size={18} color={colors.faint} style={{ marginLeft: 6 }} />
    </Pressable>
  );
}

function SealedRow({ item, baseUrl }: { item: SealedItem; baseUrl: string }) {
  const value = item.pricing?.market_value;
  const low = item.pricing?.low_value;
  const high = item.pricing?.high_value;
  const source = item.pricing?.price_source || 'TCGplayer market';
  return (
    <View style={styles.cardRow}>
      <View style={[styles.cropWrap, { backgroundColor: '#FFFFFF' }]}>
        <Image source={{ uri: mediaUrl(baseUrl, item.image_url) }} style={styles.cropImage} contentFit="contain" transition={120} />
      </View>
      <View style={{ flex: 1, marginLeft: 12 }}>
        <View style={styles.cardTopLine}>
          <Text style={styles.cardName} numberOfLines={2}>
            {item.name}
          </Text>
          {value != null ? <Text style={styles.cardValue}>{money(value)}</Text> : null}
        </View>
        <Text style={styles.cardSet} numberOfLines={1}>
          {item.group_name || 'Sealed product'}
        </Text>
        <Text style={styles.cardSet} numberOfLines={1}>
          {source}
        </Text>
        {low != null && high != null ? (
          <Text style={styles.cardSet} numberOfLines={2}>
            Asking prices on TCGplayer: Low {money(low)} · High {money(high)}
          </Text>
        ) : null}
        <View style={styles.cardPills}>
          <Pill label="Sealed product" tone="blue" icon="cube-outline" />
          {item.confidence != null ? <Pill label={`${pct(item.confidence)} match`} tone={confidenceTone(item.confidence)} /> : null}
        </View>
      </View>
    </View>
  );
}

function UnidentifiedRow({
  item,
  baseUrl,
  onPress,
}: {
  item: UnidentifiedItem;
  baseUrl: string;
  onPress: () => void;
}) {
  const top = item.candidates?.[0];
  const flags = Array.isArray(item.quality?.flags) ? (item.quality?.flags as string[]) : [];
  const sealedUnknown = item.kind === 'sealed_unknown' || flags.includes('sealed_not_confirmed');
  return (
    <Pressable
      onPress={onPress}
      style={({ pressed }) => [styles.cardRow, pressed && { opacity: 0.75 }]}
      accessibilityRole="button"
      accessibilityLabel={`Review unidentified card ${item.label}`}
    >
      <View style={styles.cropWrap}>
        <Image source={{ uri: mediaUrl(baseUrl, item.crop_url) }} style={styles.cropImage} contentFit="cover" transition={120} />
        <View style={styles.cardLabelBadge}>
          <Text style={styles.cardLabelText}>#{item.label}</Text>
        </View>
      </View>
      <View style={{ flex: 1, marginLeft: 12 }}>
        <View style={styles.cardTopLine}>
          <Text style={styles.cardName} numberOfLines={1}>
            {sealedUnknown ? 'Sealed product not confirmed' : 'Card not confirmed'}
          </Text>
        </View>
        <Text style={styles.cardSet} numberOfLines={2}>
          {sealedUnknown || !top
            ? item.reason
            : `Closest guess: ${top.name} · ${top.set_name || ''}${top.number ? ` #${top.number}` : ''} · ${pct(top.confidence)} match`}
        </Text>
        <View style={styles.cardPills}>
          <Pill label={sealedUnknown ? 'Sealed · needs review' : 'Needs review'} tone="amber" icon="help-circle-outline" />
        </View>
      </View>
      <Ionicons name="chevron-forward" size={18} color={colors.faint} style={{ marginLeft: 6 }} />
    </Pressable>
  );
}

export default function ResultsScreen() {
  const params = useLocalSearchParams<{ id?: string | string[] }>();
  const analysisId = Array.isArray(params.id) ? params.id[0] : params.id || '';
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const analysisRef = useRef<Analysis | null>(null);
  const [baseUrl, setBaseUrl] = useState('');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [viewer, setViewer] = useState<{ uri: string; title: string } | null>(null);

  const load = useCallback(async () => {
    if (!analysisId) {
      setError('Missing analysis id.');
      setLoading(false);
      return;
    }
    setError(null);
    if (analysisRef.current) setRefreshing(true);
    else setLoading(true);
    try {
      const [a, url] = await Promise.all([getAnalysis(analysisId), getServerUrl()]);
      analysisRef.current = a;
      setAnalysis(a);
      setBaseUrl(url);
    } catch (err) {
      setError(errText(err));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [analysisId]);

  useFocusEffect(
    useCallback(() => {
      let active = true;
      (async () => {
        if (!analysisId) return;
        if (analysisRef.current) setRefreshing(true);
        else setLoading(true);
        setError(null);
        try {
          const [a, url] = await Promise.all([getAnalysis(analysisId), getServerUrl()]);
          if (!active) return;
          analysisRef.current = a;
          setAnalysis(a);
          setBaseUrl(url);
        } catch (err) {
          if (active) setError(errText(err));
        } finally {
          if (active) {
            setLoading(false);
            setRefreshing(false);
          }
        }
      })();
      return () => {
        active = false;
      };
    }, [analysisId]),
  );

  const sortedCards = useMemo(() => {
    if (!analysis) return [];
    return [...analysis.cards].sort((a, b) => {
      if (a.counted !== b.counted) return a.counted ? -1 : 1;
      const av = Number(a.pricing?.market_value) || 0;
      const bv = Number(b.pricing?.market_value) || 0;
      if (bv !== av) return bv - av;
      return Number(a.label) - Number(b.label);
    });
  }, [analysis]);

  const handleCopy = async () => {
    const msg = analysis?.deal?.offer_message || '';
    if (!msg) return;
    try {
      await Clipboard.setStringAsync(msg);
      setCopied(true);
      if (Platform.OS !== 'web') Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
      setTimeout(() => setCopied(false), 2200);
    } catch (err) {
      setError(errText(err));
    }
  };

  if (loading && !analysis) {
    return (
      <Screen>
        <TopBar title="Loading analysis" subtitle="Checking saved prices and cards…" onBack={goBack} />
        <Panel style={{ alignItems: 'center', paddingVertical: 42 }}>
          <ActivityIndicator size="large" color={colors.accent} />
          <Text style={[styles.loadingText, { marginTop: 14 }]}>Loading your lot dashboard…</Text>
        </Panel>
      </Screen>
    );
  }

  if (!analysis) {
    return (
      <Screen>
        <TopBar title="Analysis unavailable" onBack={goBack} />
        <Notice tone="red" icon="alert-circle-outline" text={error || 'This analysis could not be loaded.'} />
        <Button label="Try again" icon="refresh" variant="secondary" onPress={load} style={{ marginBottom: 10 }} />
        <Button label="Back to home" variant="ghost" onPress={goBack} />
      </Screen>
    );
  }

  const { deal, listing, photos, cards, unidentified, duplicates, process } = analysis;
  const sealed = analysis.sealed || [];
  const countedCards = cards.filter((c) => c.counted);
  const duplicatesFound = duplicates?.length || 0;
  const tone = ratingTone(deal.rating);
  const profitColor = (deal.expected_profit ?? 0) >= 0 ? colors.green : colors.red;
  const roiColor = (deal.roi_percent ?? 0) >= 0 ? colors.green : colors.red;
  const askingHint =
    listing.listing_price != null
      ? `Asking ${money(listing.listing_price)}${Number(listing.shipping_cost || 0) > 0 ? ` + ${money(listing.shipping_cost)} shipping` : ''}`
      : 'No asking price entered';

  return (
    <Screen>
      <TopBar
        title={listing.title || 'Marketplace card lot'}
        subtitle={`${countedCards.length} counted card${countedCards.length === 1 ? '' : 's'}${sealed.length ? ` · ${sealed.length} sealed` : ''} · ${photos.length} photo${photos.length === 1 ? '' : 's'}`}
        onBack={goBack}
        right={
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
            {refreshing ? <ActivityIndicator size="small" color={colors.muted} /> : null}
            {listing.demo ? <Pill label="Demo lot" tone="purple" /> : null}
          </View>
        }
      />

      {error ? <Notice tone="red" icon="alert-circle-outline" text={error} style={{ marginBottom: 12 }} /> : null}

      {/* Deal hero */}
      <LinearGradient colors={['#1A2838', '#101A26', '#0D151E']} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={styles.hero}>
        <View style={styles.heroTop}>
          <Pill label={deal.label || deal.rating} tone={tone} icon={tone === 'green' ? 'trending-up' : tone === 'red' ? 'alert-circle-outline' : 'sparkles-outline'} />
          <Text style={styles.heroAsking}>{askingHint}</Text>
        </View>
        <Text style={styles.heroHeadline}>{deal.headline}</Text>

        {deal.recommended_offer != null ? (
          <>
            <View style={styles.offerBlock}>
              <View style={{ flex: 1 }}>
                <Text style={styles.offerEyebrow}>RECOMMENDED OFFER</Text>
                <Text style={styles.offerValue}>{money(deal.recommended_offer)}</Text>
                <Text style={styles.offerSub}>for the whole lot, before shipping</Text>
              </View>
              <View style={styles.offerSide}>
                <View style={styles.offerMini}>
                  <Text style={styles.offerMiniLabel}>OPEN AT</Text>
                  <Text style={styles.offerMiniValue}>{money(deal.opening_offer)}</Text>
                </View>
                <View style={[styles.offerMini, { marginTop: 8 }]}>
                  <Text style={styles.offerMiniLabel}>WALK AWAY AT</Text>
                  <Text style={styles.offerMiniValue}>{money(deal.max_offer)}</Text>
                </View>
              </View>
            </View>

            <View style={styles.metricGrid}>
              <Metric label="Market value" value={money(deal.total_market_value)} hint={`${pct(deal.coverage_percent)} of detected items priced`} />
              <Metric label="Realistic resale" value={money(deal.realistic_resale_value)} hint="After condition + quick-sale factor" />
              <Metric label="Net after fees" value={money(deal.net_resale_value)} hint={`${money(deal.estimated_fees)} selling fees`} />
              <Metric label="Total cost" value={deal.purchase_price != null ? money(deal.purchase_price) : '—'} hint={askingHint} />
              <Metric
                label="Expected profit"
                value={deal.expected_profit != null ? money(deal.expected_profit) : '—'}
                hint="Net resale minus total cost"
                valueColor={profitColor}
              />
              <Metric
                label="Return on investment"
                value={deal.roi_percent != null ? `${deal.roi_percent.toFixed(1)}%` : '—'}
                hint={`Target ${deal.target_roi_percent ?? 30}% ROI`}
                valueColor={roiColor}
              />
            </View>
          </>
        ) : (
          <View style={styles.noOfferBox}>
            <View style={{ flexDirection: 'row', alignItems: 'center', marginBottom: 6 }}>
              <Ionicons name="search-outline" size={17} color={colors.accent} style={{ marginRight: 7 }} />
              <Text style={styles.noOfferTitle}>No offer can be calculated yet</Text>
            </View>
            <Text style={styles.noOfferText}>
              CardLens detected {deal.detected_count} item{deal.detected_count === 1 ? '' : 's'} but confirmed no catalog matches, so it will not guess a value.
              Check the photos below. Closer, sharper photos of the cards or the front of a sealed box work best.
              You can also review the detected items below and pick the right card by hand.
            </Text>
          </View>
        )}

        <View style={styles.heroStats}>
          <Text style={styles.heroStatText}>{deal.counted_count} counted</Text>
          <View style={styles.heroStatDot} />
          {sealed.length ? (
            <>
              <Text style={styles.heroStatText}>{sealed.length} sealed</Text>
              <View style={styles.heroStatDot} />
            </>
          ) : null}
          <Text style={styles.heroStatText}>{deal.detected_count} detected</Text>
          <View style={styles.heroStatDot} />
          <Text style={styles.heroStatText}>{deal.unidentified_count} unidentified</Text>
          <View style={styles.heroStatDot} />
          <Text style={styles.heroStatText}>{pct((deal.overall_confidence_percent ?? 0) / 100)} avg confidence</Text>
        </View>

        {deal.offer_message ? (
          <View style={styles.messageBox}>
            <View style={styles.messageHead}>
              <Text style={styles.messageTitle}>Offer message</Text>
              <Button
                label={copied ? 'Copied' : 'Copy message'}
                icon={copied ? 'checkmark' : 'copy-outline'}
                variant={copied ? 'dark' : 'primary'}
                compact
                onPress={handleCopy}
              />
            </View>
            <Text style={styles.messageText}>{deal.offer_message}</Text>
          </View>
        ) : null}
      </LinearGradient>

      {/* Photos */}
      <SectionTitle
        title="Listing photos"
        subtitle="Tap a photo to enlarge it. Switch between the detection overlay and the untouched original."
      />
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ paddingRight: 6 }}>
        {photos.map((p) => (
          <PhotoTile key={p.photo_id} photo={p} baseUrl={baseUrl} onOpen={(uri, title) => setViewer({ uri, title })} />
        ))}
      </ScrollView>

      {/* Repeat check */}
      {duplicatesFound > 0 ? (
        <>
          <SectionTitle
            title="Repeat check"
            subtitle="Cards seen in more than one photo are counted once. Copies in the same photo count separately."
          />
          <Panel style={{ paddingVertical: 6 }}>
            {duplicates.map((g, idx) => {
              const dp = duplicatePill(g);
              return (
                <View key={g.group_id} style={[styles.dupRow, idx > 0 && { borderTopWidth: 1, borderTopColor: colors.borderSoft }]}>
                  <View style={styles.dupIcon}>
                    <Ionicons name="copy-outline" size={17} color={colors.blue} />
                  </View>
                  <View style={{ flex: 1, marginLeft: 11 }}>
                    <View style={styles.dupHead}>
                      <Text style={styles.dupName} numberOfLines={1}>
                        {g.card_name || 'Card'} · {g.set_name || ''}
                        {g.number ? ` #${g.number}` : ''}
                      </Text>
                      <Pill label={dp.label} tone={dp.tone} />
                    </View>
                    <Text style={styles.dupNote}>{g.note}</Text>
                    {g.labels?.length ? (
                      <Text style={styles.dupMeta}>
                        Seen as card {g.labels.map((l) => `#${l}`).join(', ')} · counted as {g.copies} cop{g.copies === 1 ? 'y' : 'ies'}
                      </Text>
                    ) : null}
                  </View>
                </View>
              );
            })}
          </Panel>
        </>
      ) : null}

      {/* Sealed products */}
      {sealed.length > 0 ? (
        <>
          <SectionTitle
            title="Sealed products"
            subtitle="Identified from packaging text and TCGplayer product images. Values use TCGplayer market prices."
            right={<Pill label={`${sealed.length} sealed`} tone="blue" icon="cube-outline" />}
          />
          <Panel style={{ paddingVertical: 4 }}>
            {sealed.map((s, idx) => (
              <View key={s.item_id} style={idx > 0 ? { borderTopWidth: 1, borderTopColor: colors.borderSoft } : null}>
                <SealedRow item={s} baseUrl={baseUrl} />
              </View>
            ))}
          </Panel>
        </>
      ) : null}

      {/* Cards */}
      <SectionTitle
        title="Cards in this lot"
        subtitle={`${cards.length} identified, ${countedCards.length} counted in totals. Tap any card to see confidence, prices and alternatives.`}
        right={<Pill label={money(deal.total_market_value)} tone="accent" />}
      />
      {sortedCards.length ? (
        <Panel style={{ paddingVertical: 4 }}>
          {sortedCards.map((c, idx) => (
            <View key={c.item_id} style={idx > 0 ? { borderTopWidth: 1, borderTopColor: colors.borderSoft } : null}>
              <CardRow
                card={c}
                baseUrl={baseUrl}
                onPress={() => router.push(`/card/${analysisId}/${c.item_id}`)}
              />
            </View>
          ))}
        </Panel>
      ) : (
        <Panel>
          <Text style={styles.emptyText}>
            {sealed.length > 0
              ? 'No loose cards were confidently identified in these photos. The sealed products above are included in the value.'
              : 'No cards were confidently identified in these photos. Check the review section below.'}
          </Text>
        </Panel>
      )}

      {/* Unidentified */}
      {unidentified.length > 0 ? (
        <>
          <SectionTitle
            title="Needs a closer look"
            subtitle="Detected but not confident enough to price. No dollar value is shown until you confirm the right card."
          />
          <Panel style={{ paddingVertical: 4 }}>
            {unidentified.map((u, idx) => (
              <View key={u.item_id} style={idx > 0 ? { borderTopWidth: 1, borderTopColor: colors.borderSoft } : null}>
                <UnidentifiedRow
                  item={u}
                  baseUrl={baseUrl}
                  onPress={() => router.push(`/card/${analysisId}/${u.item_id}`)}
                />
              </View>
            ))}
          </Panel>
        </>
      ) : null}

      {/* Assumptions / process */}
      <SectionTitle title="How the numbers work" subtitle="What the estimate assumes, so you can judge it yourself." />
      <Panel>
        {(deal.assumptions || []).map((a) => (
          <View key={a} style={styles.assumptionRow}>
            <Ionicons name="ellipse" size={5} color={colors.faint} style={{ marginTop: 7, marginRight: 9 }} />
            <Text style={styles.assumptionText}>{a}</Text>
          </View>
        ))}
        <View style={styles.processBox}>
          <Text style={styles.processText}>OCR: {process?.ocr || 'RapidOCR'}</Text>
          <Text style={styles.processText}>Artwork matching: {process?.embeddings || 'CLIP ViT-B/32'}</Text>
          <Text style={styles.processText}>
            Vision AI: {process?.vision_ai?.enabled ? `${process.vision_ai.model || 'enabled'} · ${process.vision_ai.successful || 0}/${process.vision_ai.calls || 0} answered` : 'optional, not enabled'}
          </Text>
          {process?.duration_ms ? <Text style={styles.processText}>Processing time: {(process.duration_ms / 1000).toFixed(1)} s</Text> : null}
        </View>
        {(process?.warnings || []).map((w) => (
          <Notice key={w} tone="amber" icon="alert-circle-outline" text={w} style={{ marginTop: 10, marginBottom: 0 }} />
        ))}
        {(listing.notes || []).map((n) => (
          <Notice key={n} tone="blue" icon="information-circle-outline" text={n} style={{ marginTop: 10, marginBottom: 0 }} />
        ))}
      </Panel>

      <Button
        label={copied ? 'Offer message copied' : 'Copy offer message'}
        icon={copied ? 'checkmark' : 'copy-outline'}
        onPress={handleCopy}
        disabled={!deal.offer_message}
        style={{ marginTop: 20 }}
      />
      <Button label="Analyze another listing" variant="secondary" icon="add-outline" onPress={() => router.replace('/')} style={{ marginTop: 10 }} />
      <Text style={styles.footerId}>Analysis {analysis.analysis_id}</Text>

      <ImageModal visible={Boolean(viewer)} uri={viewer?.uri || ''} title={viewer?.title} onClose={() => setViewer(null)} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  hero: {
    borderRadius: radius.xl,
    borderWidth: 1,
    borderColor: 'rgba(255,210,63,0.22)',
    padding: 18,
    overflow: 'hidden',
  },
  heroTop: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 },
  heroAsking: { color: colors.muted, fontSize: 12.5, fontWeight: '700' },
  heroHeadline: { color: colors.text, fontSize: 23, lineHeight: 29, fontWeight: '900', letterSpacing: -0.6, marginTop: 13 },
  offerBlock: { flexDirection: 'row', alignItems: 'flex-end', marginTop: 18, gap: 12 },
  offerEyebrow: { color: colors.accent, fontSize: 10.5, fontWeight: '800', letterSpacing: 1.5 },
  offerValue: { color: colors.accent, fontSize: 44, lineHeight: 50, fontWeight: '900', letterSpacing: -1.6, marginTop: 2 },
  offerSub: { color: colors.muted, fontSize: 12, marginTop: 1 },
  offerSide: { width: 132 },
  offerMini: { backgroundColor: 'rgba(0,0,0,0.28)', borderWidth: 1, borderColor: 'rgba(255,255,255,0.08)', borderRadius: 12, paddingHorizontal: 11, paddingVertical: 8 },
  offerMiniLabel: { color: colors.faint, fontSize: 9, fontWeight: '800', letterSpacing: 1.1 },
  offerMiniValue: { color: colors.text, fontSize: 18, fontWeight: '900', marginTop: 1 },
  metricGrid: { flexDirection: 'row', flexWrap: 'wrap', marginTop: 18, gap: 8 },
  metric: {
    flexGrow: 1,
    flexBasis: '30%',
    minWidth: 132,
    backgroundColor: 'rgba(255,255,255,0.045)',
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.07)',
    borderRadius: 14,
    paddingHorizontal: 12,
    paddingVertical: 11,
  },
  metricLabel: { color: colors.muted, fontSize: 11.5, fontWeight: '700' },
  metricValue: { color: colors.text, fontSize: 20, fontWeight: '900', letterSpacing: -0.5, marginTop: 3 },
  metricHint: { color: colors.faint, fontSize: 10.5, lineHeight: 14, marginTop: 2 },
  noOfferBox: {
    marginTop: 16,
    backgroundColor: 'rgba(0,0,0,0.26)',
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.09)',
    borderRadius: radius.md,
    padding: 13,
  },
  noOfferTitle: { color: colors.text, fontSize: 13.5, fontWeight: '800' },
  noOfferText: { color: colors.muted, fontSize: 12.5, lineHeight: 19 },
  heroStats: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', marginTop: 14, gap: 7 },
  heroStatText: { color: colors.muted, fontSize: 11.5, fontWeight: '700' },
  heroStatDot: { width: 3, height: 3, borderRadius: 2, backgroundColor: colors.faint },
  messageBox: { marginTop: 16, backgroundColor: 'rgba(0,0,0,0.26)', borderWidth: 1, borderColor: 'rgba(255,255,255,0.09)', borderRadius: radius.md, padding: 13 },
  messageHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 },
  messageTitle: { color: colors.muted, fontSize: 12, fontWeight: '800', letterSpacing: 0.5, textTransform: 'uppercase' },
  messageText: { color: colors.text, fontSize: 13.5, lineHeight: 20 },
  photoTile: {
    width: 270,
    height: 206,
    borderRadius: radius.lg,
    overflow: 'hidden',
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.borderSoft,
    marginRight: 10,
  },
  photoImage: { width: '100%', height: 206, backgroundColor: colors.surface2 },
  photoTopRow: { position: 'absolute', top: 9, left: 9, right: 9, flexDirection: 'row', justifyContent: 'space-between' },
  photoBadge: { flexDirection: 'row', alignItems: 'center', backgroundColor: 'rgba(4,8,12,0.76)', borderRadius: 8, paddingHorizontal: 7, paddingVertical: 4 },
  photoBadgeText: { color: colors.text, fontSize: 9.5, fontWeight: '800', letterSpacing: 0.7 },
  photoBottomRow: { position: 'absolute', bottom: 9, left: 9 },
  modeSwitch: { flexDirection: 'row', backgroundColor: 'rgba(4,8,12,0.82)', borderRadius: 9, padding: 3 },
  modeOption: { paddingHorizontal: 9, paddingVertical: 5, borderRadius: 7 },
  modeOptionActive: { backgroundColor: colors.accent },
  modeText: { color: colors.muted, fontSize: 11, fontWeight: '800' },
  modeTextActive: { color: colors.accentText },
  cardRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 12 },
  cropWrap: { width: 62, height: 86, borderRadius: 10, overflow: 'hidden', backgroundColor: colors.surface2, borderWidth: 1, borderColor: colors.border },
  cropImage: { width: '100%', height: '100%' },
  cardLabelBadge: { position: 'absolute', left: 4, top: 4, backgroundColor: 'rgba(4,8,12,0.82)', borderRadius: 6, paddingHorizontal: 5, paddingVertical: 2 },
  cardLabelText: { color: colors.accent, fontSize: 9.5, fontWeight: '900' },
  cardTopLine: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  cardName: { flex: 1, color: colors.text, fontSize: 15.5, fontWeight: '800', letterSpacing: -0.2, marginRight: 8 },
  cardValue: { color: colors.accent, fontSize: 16, fontWeight: '900', letterSpacing: -0.4 },
  cardSet: { color: colors.muted, fontSize: 12, lineHeight: 17, marginTop: 2 },
  cardPills: { flexDirection: 'row', flexWrap: 'wrap', gap: 5, marginTop: 7 },
  dupRow: { flexDirection: 'row', alignItems: 'flex-start', paddingVertical: 12 },
  dupIcon: { width: 34, height: 34, borderRadius: 11, backgroundColor: colors.blueSoft, alignItems: 'center', justifyContent: 'center', marginTop: 2 },
  dupHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  dupName: { flex: 1, color: colors.text, fontSize: 13.5, fontWeight: '800' },
  dupNote: { color: colors.muted, fontSize: 12, lineHeight: 17, marginTop: 3 },
  dupMeta: { color: colors.faint, fontSize: 11.5, marginTop: 3 },
  loadingText: { color: colors.muted, fontSize: 13.5 },
  emptyText: { color: colors.muted, fontSize: 13.5, lineHeight: 20 },
  assumptionRow: { flexDirection: 'row', alignItems: 'flex-start', marginBottom: 7 },
  assumptionText: { flex: 1, color: colors.muted, fontSize: 12.5, lineHeight: 18 },
  processBox: { marginTop: 9, paddingTop: 11, borderTopWidth: 1, borderTopColor: colors.borderSoft },
  processText: { color: colors.faint, fontSize: 11.5, lineHeight: 17 },
  footerId: { color: colors.faint, fontSize: 10.5, textAlign: 'center', marginTop: 16 },
});
