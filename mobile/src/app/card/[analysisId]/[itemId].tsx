import React, { useCallback, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Image } from 'expo-image';
import { Ionicons } from '@expo/vector-icons';
import * as Haptics from 'expo-haptics';
import { router, useFocusEffect, useLocalSearchParams } from 'expo-router';
import {
  Button,
  ImageModal,
  Notice,
  Panel,
  Pill,
  Screen,
  ScoreBar,
  SectionTitle,
  TextField,
  Tone,
  TopBar,
} from '../../../components/ui';
import { colors, radius } from '../../../theme';
import {
  Analysis,
  Candidate,
  CardItem,
  CardPricing,
  getAnalysis,
  getServerUrl,
  mediaUrl,
  overrideCard,
  searchCatalog,
  SearchResult,
  UnidentifiedItem,
} from '../../../lib/api';
import { conditionTone, flagLabel, money, pct, titleCase } from '../../../lib/format';

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function confidenceTone(v: number | null | undefined): Tone {
  const n = Number(v) || 0;
  if (n >= 0.75) return 'green';
  if (n >= 0.6) return 'blue';
  if (n >= 0.5) return 'amber';
  return 'red';
}

interface Banner {
  tone: Tone;
  text: string;
}

function OptionCard({
  label,
  value,
  sub,
  selected,
  onPress,
  disabled,
  loading,
}: {
  label: string;
  value?: string;
  sub?: string;
  selected?: boolean;
  onPress: () => void;
  disabled?: boolean;
  loading?: boolean;
}) {
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled || loading}
      accessibilityRole="button"
      accessibilityLabel={`${label}${selected ? ', selected' : ''}`}
      style={({ pressed }) => [
        styles.optionCard,
        selected && styles.optionCardSelected,
        pressed && !disabled && { opacity: 0.78 },
        disabled && !selected && { opacity: 0.55 },
      ]}
    >
      <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}>
        <Text style={[styles.optionLabel, selected && { color: colors.accent }]} numberOfLines={1}>
          {label}
        </Text>
        {loading ? (
          <ActivityIndicator size="small" color={colors.accent} />
        ) : selected ? (
          <Ionicons name="checkmark-circle" size={16} color={colors.accent} />
        ) : null}
      </View>
      {value ? <Text style={styles.optionValue}>{value}</Text> : null}
      {sub ? <Text style={styles.optionSub}>{sub}</Text> : null}
    </Pressable>
  );
}

function CandidateRow({
  cand,
  baseUrl,
  isCurrent,
  onUse,
  loading,
  disabled,
  showValue,
}: {
  cand: Candidate;
  baseUrl: string;
  isCurrent: boolean;
  onUse: () => void;
  loading: boolean;
  disabled: boolean;
  showValue: boolean;
}) {
  const img = mediaUrl(baseUrl, cand.image_url);
  return (
    <View style={styles.candRow}>
      <View style={styles.candImageWrap}>
        {img ? <Image source={{ uri: img }} style={styles.candImage} contentFit="contain" transition={100} /> : null}
      </View>
      <View style={{ flex: 1, marginLeft: 11 }}>
        <Text style={styles.candName} numberOfLines={1}>
          {cand.name}
        </Text>
        <Text style={styles.candMeta} numberOfLines={2}>
          {cand.set_name || 'Unknown set'}
          {cand.number ? ` · #${cand.number}${cand.printed_total ? `/${cand.printed_total}` : ''}` : ''}
          {cand.rarity ? ` · ${cand.rarity}` : ''}
          {cand.hp ? ` · ${cand.hp} HP` : ''}
        </Text>
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 5, marginTop: 6 }}>
          <Pill label={`${pct(cand.confidence)} match`} tone={confidenceTone(cand.confidence)} />
          {cand.selected_finish_label ? <Pill label={cand.selected_finish_label} tone="neutral" /> : null}
          {cand.selected_edition_label ? <Pill label={cand.selected_edition_label} tone="neutral" /> : null}
        </View>
      </View>
      <View style={styles.candRight}>
        {showValue && cand.market_value != null ? <Text style={styles.candValue}>{money(cand.market_value)}</Text> : null}
        {isCurrent ? (
          <Pill label="Current" tone="accent" style={{ marginTop: 7 }} />
        ) : (
          <Button
            label="Use"
            variant="secondary"
            compact
            onPress={onUse}
            loading={loading}
            disabled={disabled}
            style={{ marginTop: 7, minHeight: 34, paddingHorizontal: 12 }}
          />
        )}
      </View>
    </View>
  );
}

export default function CardDetailScreen() {
  const params = useLocalSearchParams<{ analysisId?: string | string[]; itemId?: string | string[] }>();
  const analysisId = Array.isArray(params.analysisId) ? params.analysisId[0] : params.analysisId || '';
  const itemId = Array.isArray(params.itemId) ? params.itemId[0] : params.itemId || '';

  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const analysisRef = useRef<Analysis | null>(null);
  const [baseUrl, setBaseUrl] = useState('');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<Banner | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const [viewer, setViewer] = useState<{ uri: string; title: string } | null>(null);

  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchNote, setSearchNote] = useState<string | null>(null);

  useFocusEffect(
    useCallback(() => {
      let active = true;
      (async () => {
        if (!analysisId || !itemId) {
          setError('Missing card reference.');
          setLoading(false);
          return;
        }
        if (analysisRef.current) setRefreshing(true);
        else setLoading(true);
        try {
          const [a, url] = await Promise.all([getAnalysis(analysisId), getServerUrl()]);
          if (!active) return;
          analysisRef.current = a;
          setAnalysis(a);
          setBaseUrl(url);
          setError(null);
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
    }, [analysisId, itemId]),
  );

  const card: CardItem | undefined = analysis?.cards.find((c) => c.item_id === itemId);
  const unc: UnidentifiedItem | undefined = analysis?.unidentified.find((u) => u.item_id === itemId);
  const ident = card?.identification;
  const pricing: CardPricing | undefined = card?.pricing || (ident?.pricing as CardPricing | undefined);
  const candidates: Candidate[] = (card ? ident?.candidates : unc?.candidates) || [];
  const refUrl = mediaUrl(baseUrl, card?.reference_url || ident?.image_url || unc?.reference_url || candidates[0]?.image_url);
  const cropUrl = mediaUrl(baseUrl, card?.crop_url || unc?.crop_url || '');
  const currentId = ident?.card_id || '';

  const applyOverride = async (
    key: string,
    payload: { match_card_id?: string; condition?: string; finish?: string; edition?: string },
    successText: string,
  ) => {
    setWorking(key);
    setBanner(null);
    try {
      const updated = await overrideCard(analysisId, itemId, payload);
      analysisRef.current = updated;
      setAnalysis(updated);
      setBanner({ tone: 'green', text: successText });
      if (payload.match_card_id) {
        setSearchResults([]);
        setSearchQuery('');
        setSearchNote(null);
      }
      if (Platform.OS !== 'web') Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
    } catch (err) {
      setBanner({ tone: 'red', text: errText(err) });
    } finally {
      setWorking(null);
    }
  };

  const handleSearch = async () => {
    const q = searchQuery.trim();
    if (!q) {
      setSearchNote('Type a card name, set or collector number first.');
      return;
    }
    setSearching(true);
    setSearchNote(null);
    setSearchResults([]);
    try {
      const res = await searchCatalog(q);
      setSearchResults(res.results || []);
      if (!res.results?.length) setSearchNote('No cards matched that search. Try a shorter name or a collector number like 4/102.');
    } catch (err) {
      setSearchNote(errText(err));
    } finally {
      setSearching(false);
    }
  };

  const changeCondition = (code: string) => {
    if (working || !card) return;
    if (code === (ident?.condition?.code || '').toUpperCase()) return;
    applyOverride(`cond-${code}`, { condition: code }, `Condition set to ${code}. Values, fees and the offer were recalculated.`);
  };

  const changeFinish = (key: string) => {
    if (working) return;
    if (key === (ident?.variant?.finish_key || ident?.selected_finish)) return;
    applyOverride(`finish-${key}`, { finish: key }, 'Printing finish updated. Values and the offer were recalculated.');
  };

  const changeEdition = (key: string) => {
    if (working) return;
    if (key === (ident?.variant?.edition_key || ident?.selected_edition)) return;
    applyOverride(`edition-${key}`, { edition: key }, 'Edition updated. Values and the offer were recalculated.');
  };

  const selectCandidate = (cand: Candidate) => {
    if (working || cand.card_id === currentId) return;
    applyOverride(
      `match-${cand.card_id}`,
      { match_card_id: cand.card_id },
      `Confirmed as ${cand.name} (${cand.set_name || 'set'} #${cand.number || '—'}). Values, duplicates and the offer were recalculated.`,
    );
  };

  const selectSearchResult = (res: SearchResult) => {
    if (working) return;
    applyOverride(
      `search-${res.id}`,
      { match_card_id: res.id },
      `Confirmed as ${res.name} (${res.set_name || 'set'} #${res.number || '—'}). Values, duplicates and the offer were recalculated.`,
    );
  };

  const goBack = () => {
    if (router.canGoBack()) router.back();
    else if (analysisId) router.replace(`/results/${analysisId}`);
    else router.replace('/');
  };

  if (loading && !analysis) {
    return (
      <Screen>
        <TopBar title="Loading card" onBack={goBack} />
        <Panel style={{ alignItems: 'center', paddingVertical: 42 }}>
          <ActivityIndicator size="large" color={colors.accent} />
          <Text style={{ color: colors.muted, fontSize: 13.5, marginTop: 14 }}>Loading card details and prices…</Text>
        </Panel>
      </Screen>
    );
  }

  if (error && !analysis) {
    return (
      <Screen>
        <TopBar title="Card unavailable" onBack={goBack} />
        <Notice tone="red" icon="alert-circle-outline" text={error} />
        <Button label="Back to results" variant="secondary" onPress={goBack} />
      </Screen>
    );
  }

  if (!card && !unc) {
    return (
      <Screen>
        <TopBar title="Card not found" onBack={goBack} />
        <Notice tone="amber" icon="alert-circle-outline" text="This card item is not part of the current analysis. It may have been replaced after an edit." />
        <Button label="Back to results" variant="secondary" onPress={goBack} />
      </Screen>
    );
  }

  const label = card?.label || unc?.label || '';
  const title = card ? ident?.name || 'Identified card' : 'Unconfirmed card';
  const condCode = (ident?.condition?.code || '').toUpperCase();
  const selectedFinish = ident?.variant?.finish_key || ident?.selected_finish || '';
  const selectedEdition = ident?.variant?.edition_key || ident?.selected_edition || '';
  const finishOpts = (pricing?.finish_alternatives || []).filter((o) => o && o.key);
  const editionOpts = (pricing?.edition_alternatives || []).filter((o) => o && o.key);
  const condPrices =
    pricing?.condition_prices && pricing.condition_prices.length
      ? pricing.condition_prices
      : (['NM', 'LP', 'MP', 'HP', 'DMG'] as const).map((code) => ({
          code,
          label: titleCase(code === 'NM' ? 'Near Mint' : code === 'LP' ? 'Lightly Played' : code === 'MP' ? 'Moderately Played' : code === 'HP' ? 'Heavily Played' : 'Damaged'),
          multiplier: 1,
          value: Number(pricing?.market_value) || 0,
        }));
  const flags = (ident?.flags || []).filter((f) => f !== 'manually_corrected' && f !== 'confirmed_by_user');
  const notes = [...(ident?.notes || []), ...(card?.duplicate?.counted === false ? [card.duplicate.note || ''] : [])].filter(Boolean);

  return (
    <Screen>
      <TopBar
        title={`Card #${label}`}
        subtitle={`${card ? `${ident?.set_name || ''} · #${ident?.number || '—'}` : `Photo ${(unc?.photo_index ?? 0) + 1} · needs review`}${refreshing ? ' · syncing…' : ''}`}
        onBack={goBack}
        right={ident?.confirmed ? <Pill label="Confirmed by you" tone="green" icon="checkmark-circle-outline" /> : null}
      />

      {banner ? <Notice tone={banner.tone} icon={banner.tone === 'green' ? 'checkmark-circle-outline' : 'alert-circle-outline'} text={banner.text} style={{ marginBottom: 12 }} /> : null}
      {error ? <Notice tone="red" icon="alert-circle-outline" text={error} style={{ marginBottom: 12 }} /> : null}

      {/* Images */}
      <Panel style={{ padding: 12 }}>
        <View style={styles.imageRow}>
          <View style={{ flex: 1, marginRight: 6 }}>
            <Pressable onPress={() => cropUrl && setViewer({ uri: cropUrl, title: `Card #${label} · your photo` })} accessibilityRole="button" accessibilityLabel="Open card crop">
              <View style={styles.cardImageBox}>
                {cropUrl ? <Image source={{ uri: cropUrl }} style={styles.cardImage} contentFit="contain" transition={130} /> : <Ionicons name="image-outline" size={28} color={colors.faint} />}
              </View>
            </Pressable>
            <Text style={styles.imageCaption}>YOUR PHOTO</Text>
          </View>
          <View style={{ flex: 1, marginLeft: 6 }}>
            <Pressable onPress={() => refUrl && setViewer({ uri: refUrl, title: `Card #${label} · catalog reference` })} accessibilityRole="button" accessibilityLabel="Open catalog reference image">
              <View style={styles.cardImageBox}>
                {refUrl ? <Image source={{ uri: refUrl }} style={styles.cardImage} contentFit="contain" transition={130} /> : <Ionicons name="albums-outline" size={28} color={colors.faint} />}
              </View>
            </Pressable>
            <Text style={styles.imageCaption}>{card ? 'CATALOG MATCH' : 'CLOSEST CANDIDATE'}</Text>
          </View>
        </View>
      </Panel>

      {/* Identity */}
      <View style={{ marginTop: 18 }}>
        <Text style={styles.eyebrow}>{card ? 'IDENTIFIED CARD' : 'UNCONFIRMED CARD'}</Text>
        <Text style={styles.h1}>{title}</Text>
        {card && ident ? (
          <Text style={styles.setLine}>
            {ident.set_name} · #{ident.number}
            {ident.printed_total ? `/${ident.printed_total}` : ''}
            {ident.release_date ? ` · ${String(ident.release_date).slice(0, 4)}` : ''}
            {ident.rarity ? ` · ${ident.rarity}` : ''}
            {ident.hp ? ` · ${ident.hp} HP` : ''}
          </Text>
        ) : (
          <Text style={styles.setLine}>{unc?.reason || 'The local matcher was not confident enough to pick a card.'}</Text>
        )}
        {card && ident ? (
          <View style={styles.pillRow}>
            <Pill label={`${pct(ident.confidence)} overall match`} tone={confidenceTone(ident.confidence)} />
            <Pill label={`${ident.condition?.label || ident.condition?.code || 'Condition'} (${ident.condition?.code || '—'})`} tone={conditionTone(ident.condition?.code)} />
            <Pill label={ident.variant?.finish_label || ident.selected_finish_label || 'Finish unknown'} tone={ident.variant?.finish_uncertain ? 'amber' : 'neutral'} />
            <Pill label={ident.variant?.edition_label || ident.selected_edition_label || 'Edition unknown'} tone={ident.variant?.edition_uncertain ? 'amber' : 'neutral'} />
            {flags.map((f) => (
              <Pill key={f} label={flagLabel(f)} tone="amber" />
            ))}
          </View>
        ) : (
          <View style={styles.pillRow}>
            <Pill label="Needs your review" tone="amber" icon="help-circle-outline" />
          </View>
        )}
        {notes.length > 0 ? (
          <View style={{ marginTop: 12 }}>
            {notes.map((n) => (
              <View key={n} style={styles.noteRow}>
                <Ionicons name="information-circle-outline" size={15} color={colors.muted} style={{ marginRight: 7, marginTop: 2 }} />
                <Text style={styles.noteText}>{n}</Text>
              </View>
            ))}
          </View>
        ) : null}
      </View>

      {/* Value */}
      {card && ident && pricing ? (
        <>
          <SectionTitle title="Market value" subtitle="Near Mint market price, then a realistic resale estimate for the visible condition." />
          <Panel>
            <View style={styles.valueHead}>
              <View style={{ flex: 1, marginRight: 10 }}>
                <Text style={styles.valueLabel}>MARKET VALUE · NEAR MINT</Text>
                <Text style={styles.valueBig}>{money(pricing.market_value)}</Text>
                <Text style={styles.valueSource}>
                  {pricing.price_source || ident.price_source || 'No price source'}
                  {pricing.price_is_exact_printing === false ? ' · price may be an estimate for this printing' : ''}
                </Text>
              </View>
              <View style={{ alignItems: 'flex-end' }}>
                <Pill label={`${ident.condition?.code || '—'} · ${titleCase(ident.condition?.label || '')}`} tone={conditionTone(ident.condition?.code)} />
                <Text style={styles.valueRange}>
                  {pricing.low_value != null && pricing.high_value != null
                    ? `Range ${money(pricing.low_value)} – ${money(pricing.high_value)}`
                    : ''}
                </Text>
              </View>
            </View>

            <View style={styles.valueStats}>
              <View style={styles.valueStat}>
                <Text style={styles.valueStatLabel}>Realistic resale</Text>
                <Text style={styles.valueStatValue}>{money(pricing.realistic_resale)}</Text>
              </View>
              <View style={styles.valueStat}>
                <Text style={styles.valueStatLabel}>Est. selling fees</Text>
                <Text style={styles.valueStatValue}>{money(pricing.estimated_fees)}</Text>
              </View>
              <View style={styles.valueStat}>
                <Text style={styles.valueStatLabel}>Net after fees</Text>
                <Text style={styles.valueStatValue}>{money(pricing.net_value)}</Text>
              </View>
            </View>

            <Text style={styles.subLabel}>CONDITION · TAP TO CHANGE</Text>
            <Text style={styles.subHint}>
              Automatic estimates never claim Near Mint. Pick the real condition only if you can inspect the card.
            </Text>
            <View style={styles.optionGrid}>
              {condPrices.map((cp) => (
                <OptionCard
                  key={cp.code}
                  label={`${cp.code} · ${cp.label}`}
                  value={money(cp.value)}
                  selected={condCode === cp.code.toUpperCase()}
                  onPress={() => changeCondition(cp.code)}
                  disabled={Boolean(working)}
                  loading={working === `cond-${cp.code}`}
                />
              ))}
            </View>
            {ident.condition?.note ? <Text style={styles.conditionNote}>{ident.condition.note}</Text> : null}
            {ident.condition?.source ? <Text style={styles.miniMeta}>Condition source: {ident.condition.source}</Text> : null}

            {(pricing.sources || []).length > 0 ? (
              <>
                <Text style={[styles.subLabel, { marginTop: 16 }]}>PRICE SOURCES</Text>
                {(pricing.sources || []).map((s, i) => (
                  <View key={`${s.name}-${i}`} style={styles.sourceRow}>
                    <View style={{ flex: 1, marginRight: 10 }}>
                      <Text style={styles.sourceName}>{s.name}</Text>
                      <Text style={styles.sourceRole}>{s.role || s.condition || 'Market price'}</Text>
                    </View>
                    <View style={{ alignItems: 'flex-end' }}>
                      <Text style={styles.sourcePrice}>{money(s.price)}</Text>
                      {s.native_price != null && s.native_currency && s.currency !== s.native_currency ? (
                        <Text style={styles.sourceNative}>
                          {s.native_currency} {Number(s.native_price).toFixed(2)}
                        </Text>
                      ) : null}
                    </View>
                  </View>
                ))}
              </>
            ) : null}
            {(pricing.recent_averages || []).length > 0 ? (
              <>
                <Text style={[styles.subLabel, { marginTop: 16 }]}>RECENT CARDMARKET AVERAGES</Text>
                <View style={styles.pillRow}>
                  {(pricing.recent_averages || []).slice(0, 5).map((r, i) => (
                    <Pill key={`${r.label}-${i}`} label={`${r.label}: ${money(r.value)}`} tone="neutral" />
                  ))}
                </View>
                <Text style={styles.miniMeta}>
                  These are Cardmarket averages, not confirmed sold listings. eBay sold data is not connected.
                </Text>
              </>
            ) : null}
          </Panel>
        </>
      ) : null}

      {/* Confidence */}
      {card && ident ? (
        <>
          <SectionTitle title="Confidence breakdown" subtitle="Each part is scored on its own, so you can see what the photo proves and what it does not." />
          <Panel>
            <ScoreBar label="Pokémon identity" value={ident.scores?.identity} color={colors.accent} />
            <ScoreBar label="Exact card printing" value={ident.scores?.printing} color={colors.blue} />
            <ScoreBar label="Edition" value={ident.scores?.edition} color={colors.purple} />
            <ScoreBar label="Rarity" value={ident.scores?.rarity} color={colors.amber} />
            <ScoreBar label="Condition" value={ident.scores?.condition} color={colors.green} style={{ marginBottom: 2 }} />
            <Text style={[styles.miniMeta, { marginTop: 8 }]}>
              Edition is the least certain part on vintage cards. A binder photo cannot prove Near Mint or a 1st Edition stamp.
            </Text>
          </Panel>
        </>
      ) : null}

      {/* Finish and edition overrides */}
      {card && ident && (finishOpts.length > 1 || editionOpts.length > 1) ? (
        <>
          <SectionTitle title="Fix the printing" subtitle="Different finishes and editions can have very different values. Tap the one that matches the physical card." />
          <Panel>
            {finishOpts.length > 1 ? (
              <>
                <Text style={styles.subLabel}>FINISH / PRINTING</Text>
                <View style={styles.optionGrid}>
                  {finishOpts.map((o) => (
                    <OptionCard
                      key={o.key}
                      label={o.label}
                      value={money(o.market_value)}
                      sub={o.source || undefined}
                      selected={selectedFinish === o.key}
                      onPress={() => changeFinish(o.key)}
                      disabled={Boolean(working)}
                      loading={working === `finish-${o.key}`}
                    />
                  ))}
                </View>
              </>
            ) : null}
            {editionOpts.length > 1 ? (
              <>
                <Text style={[styles.subLabel, { marginTop: finishOpts.length > 1 ? 16 : 0 }]}>EDITION</Text>
                {ident.variant?.edition_uncertain ? (
                  <Text style={styles.subHint}>
                    The photo did not prove the edition. Change this only if you can see the stamp, copyright or print difference yourself.
                  </Text>
                ) : null}
                <View style={styles.optionGrid}>
                  {editionOpts.map((o) => (
                    <OptionCard
                      key={o.key}
                      label={o.label}
                      value={o.market_value != null ? money(o.market_value) : 'No price listed'}
                      sub={o.estimated ? 'Estimated from similar printings' : o.source || undefined}
                      selected={selectedEdition === o.key}
                      onPress={() => changeEdition(o.key)}
                      disabled={Boolean(working)}
                      loading={working === `edition-${o.key}`}
                    />
                  ))}
                </View>
              </>
            ) : null}
          </Panel>
        </>
      ) : null}

      {/* Alternatives */}
      <SectionTitle
        title={card ? 'Other possible matches' : 'Pick the correct card'}
        subtitle={
          card
            ? 'Check the artwork, set symbol and collector number. If the matcher picked the wrong printing, switch it here.'
            : 'These are closest guesses only, with no dollar value until you confirm one. Check the artwork, set symbol and collector number.'
        }
      />
      <Panel style={{ paddingVertical: 4 }}>
        {candidates.length > 0 ? (
          candidates.map((cand, idx) => (
            <View key={cand.card_id} style={idx > 0 ? { borderTopWidth: 1, borderTopColor: colors.borderSoft } : null}>
              <CandidateRow
                cand={cand}
                baseUrl={baseUrl}
                isCurrent={Boolean(currentId && cand.card_id === currentId)}
                onUse={() => selectCandidate(cand)}
                loading={working === `match-${cand.card_id}`}
                disabled={Boolean(working)}
                showValue={Boolean(card)}
              />
            </View>
          ))
        ) : (
          <Text style={[styles.emptyText, { padding: 12 }]}>
            The matcher did not find a close catalog alternative. Search the full card database below.
          </Text>
        )}
      </Panel>

      {/* Search catalog */}
      <SectionTitle title="Wrong card? Search the database" subtitle="Search by Pokémon name, set or collector number. All English printings in the catalog are searchable." />
      <Panel>
        <View style={styles.searchRow}>
          <TextField
            value={searchQuery}
            onChangeText={setSearchQuery}
            onSubmitEditing={handleSearch}
            placeholder="e.g. Charizard 4/102, Umbreon, Base Set"
            autoCapitalize="none"
            autoCorrect={false}
            returnKeyType="search"
            style={{ flex: 1, marginBottom: 0, marginRight: 8 }}
            containerStyle={{ flex: 1 }}
          />
          <Button label="Search" variant="secondary" onPress={handleSearch} loading={searching} compact style={{ minHeight: 50 }} />
        </View>
        {searchNote ? <Notice style={{ marginTop: 12, marginBottom: 0 }} tone="amber" icon="alert-circle-outline" text={searchNote} /> : null}
        {searchResults.length > 0 ? (
          <View style={{ marginTop: 10 }}>
            {searchResults.map((r, idx) => (
              <View key={r.id} style={[styles.searchRowItem, idx > 0 && { borderTopWidth: 1, borderTopColor: colors.borderSoft }]}>
                <View style={{ flex: 1, marginRight: 10 }}>
                  <Text style={styles.searchName} numberOfLines={1}>
                    {r.name}
                  </Text>
                  <Text style={styles.searchMeta} numberOfLines={1}>
                    {r.set_name || 'Unknown set'} · #{r.number || '—'}
                    {r.printed_total ? `/${r.printed_total}` : ''}
                    {r.rarity ? ` · ${r.rarity}` : ''} · {r.id}
                  </Text>
                </View>
                <Text style={styles.searchValue}>{money(r.market_value)}</Text>
                <Button
                  label="Use"
                  variant={r.id === currentId ? 'dark' : 'primary'}
                  compact
                  disabled={Boolean(working) || r.id === currentId}
                  loading={working === `search-${r.id}`}
                  onPress={() => selectSearchResult(r)}
                  style={{ marginLeft: 8, minHeight: 36, paddingHorizontal: 13 }}
                />
              </View>
            ))}
          </View>
        ) : null}
        <Text style={styles.miniMeta}>
          Selecting a card recalculates values, duplicate groups, fees and the recommended offer for the whole lot.
        </Text>
      </Panel>

      <Button label="Back to lot dashboard" variant="secondary" icon="chevron-back" onPress={goBack} style={{ marginTop: 20 }} />
      <Text style={styles.footerId}>Item {itemId} · analysis {analysisId}</Text>

      <ImageModal visible={Boolean(viewer)} uri={viewer?.uri || ''} title={viewer?.title} onClose={() => setViewer(null)} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  imageRow: { flexDirection: 'row' },
  cardImageBox: {
    aspectRatio: 0.72,
    borderRadius: radius.md,
    backgroundColor: '#0A121B',
    borderWidth: 1,
    borderColor: colors.border,
    overflow: 'hidden',
    alignItems: 'center',
    justifyContent: 'center',
  },
  cardImage: { width: '100%', height: '100%' },
  imageCaption: { color: colors.faint, fontSize: 9.5, fontWeight: '800', letterSpacing: 1.2, textAlign: 'center', marginTop: 8 },
  eyebrow: { color: colors.accent, fontSize: 10.5, fontWeight: '800', letterSpacing: 1.5, marginBottom: 6 },
  h1: { color: colors.text, fontSize: 28, lineHeight: 33, fontWeight: '900', letterSpacing: -0.9 },
  setLine: { color: colors.muted, fontSize: 13.5, lineHeight: 19, marginTop: 6 },
  pillRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 12 },
  noteRow: { flexDirection: 'row', alignItems: 'flex-start', marginBottom: 6 },
  noteText: { flex: 1, color: colors.muted, fontSize: 12.5, lineHeight: 18 },
  valueHead: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between' },
  valueLabel: { color: colors.faint, fontSize: 10, fontWeight: '800', letterSpacing: 1.2 },
  valueBig: { color: colors.accent, fontSize: 36, lineHeight: 42, fontWeight: '900', letterSpacing: -1.3, marginTop: 3 },
  valueSource: { color: colors.muted, fontSize: 12, lineHeight: 17, marginTop: 2, maxWidth: 360 },
  valueRange: { color: colors.faint, fontSize: 11.5, marginTop: 7, textAlign: 'right' },
  valueStats: { flexDirection: 'row', flexWrap: 'wrap', marginTop: 15, gap: 8 },
  valueStat: {
    flexGrow: 1,
    flexBasis: '30%',
    minWidth: 100,
    backgroundColor: 'rgba(255,255,255,0.045)',
    borderWidth: 1,
    borderColor: colors.borderSoft,
    borderRadius: 12,
    paddingHorizontal: 11,
    paddingVertical: 9,
  },
  valueStatLabel: { color: colors.muted, fontSize: 10.5, fontWeight: '700' },
  valueStatValue: { color: colors.text, fontSize: 17, fontWeight: '900', letterSpacing: -0.3, marginTop: 2 },
  subLabel: { color: colors.faint, fontSize: 10, fontWeight: '800', letterSpacing: 1.2, marginTop: 18, marginBottom: 5 },
  subHint: { color: colors.muted, fontSize: 12, lineHeight: 17, marginBottom: 9 },
  optionGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  optionCard: {
    flexGrow: 1,
    flexBasis: '46%',
    minWidth: 132,
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 13,
    paddingHorizontal: 11,
    paddingVertical: 10,
  },
  optionCardSelected: { borderColor: colors.accent, backgroundColor: 'rgba(255,210,63,0.08)' },
  optionLabel: { flex: 1, color: colors.text, fontSize: 12.5, fontWeight: '800', marginRight: 6 },
  optionValue: { color: colors.text, fontSize: 15, fontWeight: '900', marginTop: 4 },
  optionSub: { color: colors.faint, fontSize: 10.5, lineHeight: 14, marginTop: 2 },
  conditionNote: { color: colors.muted, fontSize: 12.5, lineHeight: 18, marginTop: 11 },
  miniMeta: { color: colors.faint, fontSize: 11.5, lineHeight: 17, marginTop: 7 },
  sourceRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: colors.borderSoft },
  sourceName: { color: colors.text, fontSize: 13, fontWeight: '800' },
  sourceRole: { color: colors.faint, fontSize: 11.5, lineHeight: 16, marginTop: 1 },
  sourcePrice: { color: colors.text, fontSize: 14, fontWeight: '800' },
  sourceNative: { color: colors.faint, fontSize: 11, marginTop: 1 },
  candRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 12 },
  candImageWrap: { width: 48, height: 68, borderRadius: 8, overflow: 'hidden', backgroundColor: '#0A121B', borderWidth: 1, borderColor: colors.border },
  candImage: { width: '100%', height: '100%' },
  candName: { color: colors.text, fontSize: 14, fontWeight: '800' },
  candMeta: { color: colors.muted, fontSize: 11.5, lineHeight: 16, marginTop: 2 },
  candRight: { alignItems: 'flex-end', marginLeft: 8 },
  candValue: { color: colors.accent, fontSize: 14, fontWeight: '900' },
  emptyText: { color: colors.muted, fontSize: 13, lineHeight: 19 },
  searchRow: { flexDirection: 'row', alignItems: 'flex-start' },
  searchRowItem: { flexDirection: 'row', alignItems: 'center', paddingVertical: 10 },
  searchName: { color: colors.text, fontSize: 13.5, fontWeight: '800' },
  searchMeta: { color: colors.muted, fontSize: 11.5, lineHeight: 16, marginTop: 2 },
  searchValue: { color: colors.accent, fontSize: 13, fontWeight: '800' },
  footerId: { color: colors.faint, fontSize: 10.5, textAlign: 'center', marginTop: 16 },
});
