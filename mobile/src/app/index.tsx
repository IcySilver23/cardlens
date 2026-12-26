import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Image } from 'expo-image';
import * as ImagePicker from 'expo-image-picker';
import * as Clipboard from 'expo-clipboard';
import * as Haptics from 'expo-haptics';
import { LinearGradient } from 'expo-linear-gradient';
import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import { useShareIntentContext } from 'expo-share-intent';
import { Button, IconName, Notice, Panel, Pill, Screen, SectionTitle, TextField } from '../components/ui';
import {
  analyzeLink,
  analyzePhotos,
  defaultServerUrl,
  getServerUrl,
  getStatus,
  PickedPhoto,
  saveServerUrl,
  startDemo,
  getJob,
  StatusResponse,
} from '../lib/api';
import { extractListingLink, shareFilesToPhotos, sharedLinkFromIntent } from '../lib/share';
import { colors, radius } from '../theme';

const STAGES = [
  'Reading listing photos',
  'Detecting and straightening cards',
  'Reading text and identifying cards',
  'Comparing artwork and prices',
  'Checking for duplicate cards',
  'Building your offer',
];

const MAX_PHOTOS = 12;

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function Brand({ status }: { status?: StatusResponse | null }) {
  return (
    <View style={styles.brandRow}>
      <View style={styles.logo}>
        <Ionicons name="flash" size={20} color={colors.accentText} />
      </View>
      <View style={{ flex: 1, marginLeft: 11 }}>
        <Text style={styles.brand}>CardLens</Text>
        <Text style={styles.brandSub}>MARKETPLACE LOT ANALYZER</Text>
      </View>
      <Pill
        label={status ? `${status.catalog.cards.toLocaleString('en-US')} cards` : 'Local engine'}
        tone="accent"
        icon="layers-outline"
      />
    </View>
  );
}

function StageList({ current }: { current: number }) {
  return (
    <View style={{ marginTop: 18 }}>
      {STAGES.map((s, i) => {
        const done = i < current;
        const active = i === current;
        return (
          <View key={s} style={styles.stageRow}>
            <View style={[styles.stageDot, done && styles.stageDotDone, active && styles.stageDotActive]}>
              {done ? (
                <Ionicons name="checkmark" size={13} color={colors.accentText} />
              ) : active ? (
                <View style={styles.stageDotInner} />
              ) : null}
            </View>
            <Text
              style={[
                styles.stageText,
                done && { color: colors.muted },
                active && { color: colors.text, fontWeight: '800' },
              ]}
            >
              {s}
            </Text>
          </View>
        );
      })}
    </View>
  );
}

export default function HomeScreen() {
  const [serverUrl, setServerUrlState] = useState(defaultServerUrl());
  const [serverInput, setServerInput] = useState(defaultServerUrl());
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [savingServer, setSavingServer] = useState(false);
  const [serverSaved, setServerSaved] = useState(false);

  const [listingUrl, setListingUrl] = useState('');
  const [listingTitle, setListingTitle] = useState('');
  const [priceText, setPriceText] = useState('');
  const [shippingText, setShippingText] = useState('');
  const [importNote, setImportNote] = useState<{ tone: 'green' | 'amber' | 'blue' | 'red'; text: string } | null>(null);
  const [importedImages, setImportedImages] = useState<string[]>([]);
  const [pickedPhotos, setPickedPhotos] = useState<PickedPhoto[]>([]);

  const [busy, setBusy] = useState<'analyze' | 'demo' | 'link' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [job, setJob] = useState<{ progress: number; stage: string; stage_index: number; message: string } | null>(null);
  const alive = useRef(true);
  const autoUrlRef = useRef('');
  const handledShareRef = useRef('');
  const { hasShareIntent, shareIntent, resetShareIntent, error: shareError } = useShareIntentContext();

  const totalPhotos = pickedPhotos.length + importedImages.length;
  const currentLink = extractListingLink(listingUrl);

  const refreshStatus = useCallback(async () => {
    setStatusLoading(true);
    setStatusError(null);
    try {
      const s = await getStatus();
      setStatus(s);
    } catch (err) {
      setStatus(null);
      setStatusError(errText(err));
    } finally {
      setStatusLoading(false);
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    (async () => {
      const url = await getServerUrl();
      setServerUrlState(url);
      setServerInput(url);
      await refreshStatus();
    })();
    return () => {
      alive.current = false;
    };
  }, [refreshStatus]);

  const handleSaveServer = async () => {
    setSavingServer(true);
    setServerSaved(false);
    setError(null);
    try {
      const url = await saveServerUrl(serverInput);
      setServerUrlState(url);
      setServerInput(url);
      await refreshStatus();
      setServerSaved(true);
      setTimeout(() => setServerSaved(false), 2500);
    } catch (err) {
      setError(errText(err));
    } finally {
      setSavingServer(false);
    }
  };

  const handlePaste = async () => {
    try {
      const text = await Clipboard.getStringAsync();
      if (text && text.trim()) {
        const link = extractListingLink(text);
        setError(null);
        setImportNote(null);
        if (link) {
          setListingUrl(link);
        } else {
          setListingUrl(text.trim());
          setError('That clipboard text has no Facebook Marketplace link. Paste a full listing link, or add photos below.');
        }
      }
    } catch {
      // Clipboard can be blocked; the user can still type the link.
    }
  };

  const handleClearLink = () => {
    setListingUrl('');
    setImportNote(null);
    setError(null);
    autoUrlRef.current = '';
  };

  const handlePickPhotos = async () => {
    setError(null);
    const remaining = MAX_PHOTOS - totalPhotos;
    if (remaining <= 0) {
      setError(`You already have ${MAX_PHOTOS} photos. Remove one before adding more.`);
      return;
    }
    try {
      if (Platform.OS !== 'web') {
        const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
        if (!perm.granted) {
          setError('Photo access is off. Allow it in settings so you can pick listing photos.');
          return;
        }
      }
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images', 'videos'],
        allowsMultipleSelection: true,
        selectionLimit: remaining,
        quality: 0.9,
      });
      if (result.canceled || !result.assets?.length) return;
      const additions: PickedPhoto[] = result.assets.slice(0, remaining).map((a) => ({
        uri: a.uri,
        fileName: a.fileName,
        mimeType: a.mimeType,
        type: a.type,
        file: (a as unknown as { file?: unknown }).file,
      }));
      setPickedPhotos((prev) => {
        const seen = new Set(prev.map((p) => p.uri));
        return [...prev, ...additions.filter((p) => !seen.has(p.uri))];
      });
      if (importedImages.length + pickedPhotos.length + additions.length > MAX_PHOTOS) {
        setImportedImages((prev) => prev.slice(0, Math.max(0, MAX_PHOTOS - pickedPhotos.length - additions.length)));
      }
      if (Platform.OS !== 'web') {
        Haptics.selectionAsync().catch(() => undefined);
      }
    } catch (err) {
      setError(errText(err));
    }
  };

  const removePicked = (uri: string) => setPickedPhotos((prev) => prev.filter((p) => p.uri !== uri));
  const removeImported = (uri: string) => setImportedImages((prev) => prev.filter((u) => u !== uri));

  const followJob = useCallback(async (jobId: string) => {
    setJob({ progress: 3, stage: STAGES[0], stage_index: 0, message: 'Opening listing photos…' });
    for (let i = 0; i < 400; i += 1) {
      const j = await getJob(jobId);
      if (!alive.current) return;
      setJob({
        progress: Number(j.progress) || 0,
        stage: j.stage || STAGES[0],
        stage_index: Number(j.stage_index) || 0,
        message: j.message || 'Working…',
      });
      if (j.status === 'done' && j.analysis_id) {
        router.push(`/results/${j.analysis_id}`);
        setJob(null);
        setBusy(null);
        return;
      }
      if (j.status === 'error') {
        throw new Error(j.error || 'The analysis stopped before it finished.');
      }
      await sleep(900);
    }
    throw new Error('The analysis is taking longer than expected. Check the server log and try again.');
  }, []);

  const handleAnalyze = async () => {
    if (totalPhotos === 0) {
      setError('Add at least one listing photo, screenshot or video. A share link alone is not enough.');
      return;
    }
    setBusy('analyze');
    setError(null);
    try {
      const started = await analyzePhotos({
        photos: pickedPhotos,
        imageUrls: importedImages,
        listingUrl,
        title: listingTitle,
        price: priceText,
        shipping: shippingText,
      });
      await followJob(started.job_id);
    } catch (err) {
      setJob(null);
      setBusy(null);
      setError(errText(err));
      if (Platform.OS !== 'web') Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => undefined);
    }
  };

  const handleDemo = async () => {
    setBusy('demo');
    setError(null);
    try {
      const started = await startDemo();
      await followJob(started.job_id);
    } catch (err) {
      setJob(null);
      setBusy(null);
      setError(errText(err));
    }
  };

  /** Read the link, collect the listing photos and run the full analysis without more input. */
  const runLink = useCallback(async (rawUrl: string, force = false, overrides?: { price?: string; shipping?: string }) => {
    const link = extractListingLink(rawUrl) || rawUrl.trim();
    if (!link) return;
    if (!force && autoUrlRef.current === link) return;
    autoUrlRef.current = link;
    setError(null);
    setImportNote(null);
    setBusy('link');
    setJob({ progress: 2, stage: STAGES[0], stage_index: 0, message: 'Opening the listing link and collecting its photos…' });
    try {
      const res = await analyzeLink(link, {
        listing_price: overrides?.price ?? priceText,
        shipping_cost: overrides?.shipping ?? shippingText,
      });
      if (!alive.current) return;
      if (!res.ok || !res.job_id) {
        setJob(null);
        setBusy(null);
        setImportNote({
          tone: res.blocked ? 'amber' : 'red',
          text: res.message || 'Could not read that link. Add photos or screenshots of the listing instead.',
        });
        return;
      }
      if (res.title) setListingTitle(res.title);
      if (res.price_placeholder) setPriceText('');
      else if (res.price != null) setPriceText(String(res.price));
      await followJob(res.job_id);
    } catch (err) {
      if (!alive.current) return;
      setJob(null);
      setBusy(null);
      setError(errText(err));
      setImportNote({ tone: 'amber', text: errText(err) });
    }
  }, [followJob, priceText, shippingText]);

  // Clear the handled marker when the share payload clears, so the same item can be shared again later.
  useEffect(() => {
    if (!hasShareIntent) handledShareRef.current = '';
  }, [hasShareIntent]);

  // Content shared from the Facebook app share sheet: a listing link runs by itself, photos are added for review.
  useEffect(() => {
    if (!hasShareIntent) return;
    const files = shareIntent.files || [];
    const key = JSON.stringify({
      text: shareIntent.text || '',
      webUrl: shareIntent.webUrl || '',
      files: files.map((f) => f.path),
    });
    if (handledShareRef.current === key) return;
    handledShareRef.current = key;

    const timer = setTimeout(() => {
      if (busy) {
        setError('Wait for the current analysis to finish, then share again.');
        resetShareIntent();
        return;
      }

      const link = sharedLinkFromIntent(shareIntent);
      resetShareIntent();

      if (link) {
        setError(null);
        setImportNote(null);
        setPickedPhotos([]);
        setImportedImages([]);
        setListingTitle('');
        setPriceText('');
        setShippingText('');
        setListingUrl(link);
        runLink(link, true, { price: '', shipping: '' });
        return;
      }

      const { photos, skipped } = shareFilesToPhotos(files, pickedPhotos.map((p) => p.uri), MAX_PHOTOS - totalPhotos);
      if (photos.length) {
        setError(null);
        setListingUrl('');
        setImportedImages([]);
        setListingTitle('');
        setPriceText('');
        setShippingText('');
        autoUrlRef.current = '';
        setPickedPhotos((prev) => {
          const seen = new Set(prev.map((p) => p.uri));
          return [...prev, ...photos.filter((p) => !seen.has(p.uri))].slice(0, MAX_PHOTOS);
        });
        const label = photos.length === 1 ? '1 shared photo added' : `${photos.length} shared photos added`;
        setImportNote({
          tone: 'blue',
          text: `${label}${skipped > 0 ? ` (${skipped} skipped: duplicate, unsupported or over the ${MAX_PHOTOS}-photo limit)` : ''}. Tap Analyze my photos to start.`,
        });
        if (Platform.OS !== 'web') Haptics.selectionAsync().catch(() => undefined);
        return;
      }

      setError(
        files.length
          ? `That share had no usable image or video for CardLens${skipped ? ` (${skipped} skipped)` : ''}.`
          : 'That share had no Facebook Marketplace link or photos CardLens can use.'
      );
    }, 0);
    return () => clearTimeout(timer);
  }, [hasShareIntent, shareIntent, busy, pickedPhotos, totalPhotos, resetShareIntent, runLink]);

  // Paste or finish typing a Marketplace link: start by itself after a short pause.
  useEffect(() => {
    const link = extractListingLink(listingUrl);
    if (!link || link === autoUrlRef.current || busy) return;
    const timer = setTimeout(() => {
      runLink(link, false);
    }, 850);
    return () => clearTimeout(timer);
  }, [listingUrl, busy, runLink]);

  const statusDotColor = status ? colors.green : statusLoading ? colors.amber : colors.red;
  const canAnalyze = totalPhotos > 0 && !busy;
  const shownError = shareError ? `Share shortcut: ${shareError}` : error;

  if (job) {
    const pct = Math.max(3, Math.min(100, Math.round(job.progress)));
    const stageIndex = Math.max(0, Math.min(STAGES.length - 1, job.stage_index));
    return (
      <Screen>
        <Brand status={status} />
        <View style={{ marginTop: 34 }}>
          <Text style={styles.eyebrow}>WORKING ON YOUR LOT</Text>
          <Text style={styles.progressTitle}>Reading cards, matching artwork, checking prices.</Text>
        </View>
        <Panel style={{ marginTop: 22 }}>
          <View style={styles.progressTop}>
            <View style={styles.progressIcon}>
              <Ionicons name="scan-outline" size={26} color={colors.accent} />
            </View>
            <View style={{ flex: 1, marginLeft: 14 }}>
              <Text style={styles.progressStage}>{job.stage}</Text>
              <Text style={styles.progressMsg}>{job.message}</Text>
            </View>
            <Text style={styles.progressPct}>{pct}%</Text>
          </View>
          <View style={styles.progressTrack}>
            <LinearGradient
              colors={[colors.accentDeep, colors.accent]}
              start={{ x: 0, y: 0 }}
              end={{ x: 1, y: 0 }}
              style={[styles.progressFill, { width: `${pct}%` }]}
            />
          </View>
          <StageList current={stageIndex} />
        </Panel>
        <Notice
          style={{ marginTop: 16 }}
          tone="blue"
          icon="server-outline"
          text="Everything runs on your own CardLens server. A 10-card lot usually takes 25–60 seconds while reference images and prices load."
        />
      </Screen>
    );
  }

  return (
    <Screen>
      <Brand status={status} />

      <View style={{ marginTop: 28 }}>
        <Text style={styles.eyebrow}>PASTE A LINK · GET AN OFFER</Text>
        <Text style={styles.h1}>
          Paste the link.{'\n'}
          <Text style={{ color: colors.accent }}>Get the offer.</Text>
        </Text>
        <Text style={styles.lead}>
          Give CardLens a Facebook Marketplace link. It opens the listing, collects the photos, finds every card and
          sealed product, checks artwork and text, looks up real prices, removes repeats and tells you what to pay.
          You do not need to add anything else.
        </Text>
      </View>

      <View style={styles.featureRow}>
        {[
          { icon: 'link-outline' as IconName, label: 'Link in, full analysis out' },
          { icon: 'eye-outline' as IconName, label: 'Cards + sealed products recognized' },
          { icon: 'pricetags-outline' as IconName, label: 'Market value and offer math' },
        ].map((f) => (
          <View key={f.label} style={styles.feature}>
            <Ionicons name={f.icon} size={15} color={colors.accent} style={{ marginRight: 6 }} />
            <Text style={styles.featureText}>{f.label}</Text>
          </View>
        ))}
      </View>

      <Panel style={{ marginTop: 22 }}>
        <Text style={styles.panelEyebrow}>STEP 1 · PASTE THE LISTING LINK</Text>
        <Text style={styles.panelTitle}>Just give the link. CardLens does the rest.</Text>
        <Text style={[styles.helper, { marginTop: 0, marginBottom: 12 }]}>
          Paste a Marketplace link. CardLens opens it, collects the listing photos, uses the asking price and starts
          the analysis by itself.
        </Text>
        <View style={styles.linkRow}>
          <TextInput
            value={listingUrl}
            onChangeText={(text) => {
              setListingUrl(text);
              setError(null);
            }}
            onSubmitEditing={() => {
              if (currentLink) runLink(currentLink, true);
            }}
            placeholder="Paste your Facebook Marketplace link"
            placeholderTextColor={colors.faint}
            style={[styles.input, { flex: 1, marginRight: 8 }]}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="url"
            returnKeyType="go"
          />
          {listingUrl ? (
            <Pressable
              onPress={handleClearLink}
              accessibilityRole="button"
              accessibilityLabel="Clear link"
              style={({ pressed }) => [styles.squareButton, { marginRight: 8 }, pressed && { opacity: 0.75 }]}
            >
              <Ionicons name="close" size={19} color={colors.text} />
            </Pressable>
          ) : null}
          <Pressable
            onPress={handlePaste}
            accessibilityRole="button"
            accessibilityLabel="Paste link from clipboard"
            style={({ pressed }) => [styles.squareButton, pressed && { opacity: 0.75 }]}
          >
            <Ionicons name="clipboard-outline" size={19} color={colors.text} />
          </Pressable>
        </View>
        {importNote ? (
          <Notice
            style={{ marginTop: 12 }}
            tone={importNote.tone}
            icon={importNote.tone === 'green' ? 'checkmark-circle-outline' : 'information-circle-outline'}
            text={importNote.text}
          />
        ) : null}
        {importNote && importNote.tone !== 'green' && currentLink ? (
          <Button
            label="Try this link again"
            variant="secondary"
            icon="refresh"
            compact
            onPress={() => runLink(currentLink, true)}
            style={{ marginTop: 10, alignSelf: 'flex-start' }}
          />
        ) : null}
        <Text style={styles.helper}>
          Works with links like facebook.com/share/…, facebook.com/marketplace/item/… and fb.me/…. Only the link is
          required. The fields below are optional, and photos are just a backup when Facebook blocks the link.
        </Text>
        <Text style={styles.helper}>
          In the installed CardLens app on your phone, open the Share sheet in the Facebook app and pick CardLens. A
          shared listing link starts by itself. Shared screenshots are added below so you can tap Analyze my photos.
        </Text>
      </Panel>

      <SectionTitle
        title="No photos from the link?"
        subtitle="Backup only: add screenshots, photos or one short video of the listing. Then start the photo analysis below."
        right={<Text style={styles.counter}>{totalPhotos}/{MAX_PHOTOS}</Text>}
      />

      <Panel>
        <View style={styles.photoActions}>
          <Button
            label="Add photos or video"
            variant="secondary"
            icon="images-outline"
            onPress={handlePickPhotos}
            style={{ flex: 1 }}
            disabled={totalPhotos >= MAX_PHOTOS}
            compact
          />
        </View>
        {totalPhotos === 0 ? (
          <Pressable onPress={handlePickPhotos} style={styles.emptyDrop} accessibilityRole="button" accessibilityLabel="Add photos or video">
            <View style={styles.emptyIcon}>
              <Ionicons name="images-outline" size={26} color={colors.accent} />
            </View>
            <Text style={styles.emptyTitle}>Add listing photos</Text>
            <Text style={styles.emptySub}>
              Pick from your library. For video, CardLens samples up to 6 frames.
            </Text>
          </Pressable>
        ) : (
          <View style={styles.thumbGrid}>
            {importedImages.map((uri, i) => (
              <View key={`imp-${uri}-${i}`} style={styles.thumb}>
                <Image source={{ uri }} style={styles.thumbImage} contentFit="cover" transition={120} />
                <View style={styles.thumbBadgeImported}>
                  <Text style={styles.thumbBadgeText}>LINK</Text>
                </View>
                <Pressable onPress={() => removeImported(uri)} style={styles.thumbRemove} accessibilityRole="button" accessibilityLabel="Remove imported photo">
                  <Ionicons name="close" size={14} color={colors.text} />
                </Pressable>
              </View>
            ))}
            {pickedPhotos.map((p, i) => (
              <View key={`${p.uri}-${i}`} style={styles.thumb}>
                {p.type === 'video' ? (
                  <View style={styles.videoThumb}>
                    <Ionicons name="videocam" size={26} color={colors.accent} />
                    <Text style={styles.videoThumbText} numberOfLines={1}>
                      {p.fileName || 'Video'}
                    </Text>
                  </View>
                ) : (
                  <Image source={{ uri: p.uri }} style={styles.thumbImage} contentFit="cover" transition={120} />
                )}
                {p.type === 'video' ? (
                  <View style={styles.thumbBadgeVideo}>
                    <Ionicons name="play" size={10} color={colors.accentText} />
                  </View>
                ) : null}
                <Pressable onPress={() => removePicked(p.uri)} style={styles.thumbRemove} accessibilityRole="button" accessibilityLabel="Remove photo">
                  <Ionicons name="close" size={14} color={colors.text} />
                </Pressable>
              </View>
            ))}
            {totalPhotos < MAX_PHOTOS ? (
              <Pressable onPress={handlePickPhotos} style={styles.addTile} accessibilityRole="button" accessibilityLabel="Add more photos">
                <Ionicons name="add" size={24} color={colors.muted} />
                <Text style={styles.addTileText}>Add</Text>
              </Pressable>
            ) : null}
          </View>
        )}
        <Text style={styles.helper}>
          Overlapping photos are matched and counted once. Two real copies in the same photo count twice.
        </Text>
      </Panel>

      <SectionTitle
        title="Optional numbers"
        subtitle="Link imports use the listing price when Facebook shares it. Add shipping here only for manual-photo analysis."
      />

      <Panel>
        <TextField
          label="Listing title (optional)"
          value={listingTitle}
          onChangeText={setListingTitle}
          placeholder="Huge Pokémon card binder lot"
          autoCapitalize="sentences"
        />
        <View style={styles.twoCol}>
          <View style={{ flex: 1, marginRight: 8 }}>
            <TextField
              label="Asking price (USD)"
              value={priceText}
              onChangeText={setPriceText}
              placeholder="e.g. 350"
              keyboardType="decimal-pad"
            />
          </View>
          <View style={{ flex: 1, marginLeft: 8 }}>
            <TextField
              label="Shipping ($)"
              value={shippingText}
              onChangeText={setShippingText}
              placeholder="15"
              keyboardType="decimal-pad"
            />
          </View>
        </View>
        <Text style={styles.helper}>
          Leave price blank to use the listing price (or market value only). Free, $1 and pattern prices like $11, $123,
          $1234 or $9999 count as placeholders, not real prices. Shipping is included in total cost and ROI.
        </Text>
        {currentLink && !busy ? (
          <Button
            label="Re-run link with these numbers"
            variant="secondary"
            icon="refresh"
            compact
            onPress={() => runLink(currentLink, true)}
            style={{ marginTop: 10, alignSelf: 'flex-start' }}
          />
        ) : null}
      </Panel>

      {shownError ? <Notice style={{ marginTop: 14 }} tone="red" icon="alert-circle-outline" text={shownError} /> : null}

      <Button
        label={busy === 'analyze' ? 'Starting analysis…' : 'Analyze my photos'}
        icon="sparkles-outline"
        onPress={handleAnalyze}
        disabled={!canAnalyze}
        loading={busy === 'analyze'}
        style={{ marginTop: 18, minHeight: 56 }}
      />
      <Button
        label="Try the demo lot instead"
        variant="ghost"
        icon="flash-outline"
        onPress={handleDemo}
        loading={busy === 'demo'}
        disabled={Boolean(busy)}
        style={{ marginTop: 8 }}
      />
      <Text style={styles.ctaHint}>
        {totalPhotos === 0
          ? 'Paste a link above to start automatically. Add photos only if Facebook blocks the link.'
          : 'Analyze my photos runs the local analysis on the photos above. The demo uses synthetic photos of a real card lot.'}
      </Text>

      <SectionTitle title="Server & engine" subtitle="Local, private processing on your CardLens server." />

      <Panel>
        <View style={styles.serverRow}>
          <View style={[styles.statusDot, { backgroundColor: statusDotColor }]} />
          <View style={{ flex: 1, marginLeft: 10 }}>
            {statusLoading ? (
              <Text style={styles.serverTitle}>Checking server…</Text>
            ) : status ? (
              <Text style={styles.serverTitle}>Server online · v{status.version}</Text>
            ) : (
              <Text style={[styles.serverTitle, { color: colors.red }]}>Server offline</Text>
            )}
            <Text style={styles.serverSub} numberOfLines={2}>
              {status
                ? `${status.catalog.cards.toLocaleString('en-US')} English cards · ${status.ocr.engine} · CLIP art matching`
                : statusError || 'Start the API on port 8787, or change the server URL below.'}
            </Text>
          </View>
          <Pressable onPress={refreshStatus} style={styles.squareButtonSmall} accessibilityRole="button" accessibilityLabel="Refresh server status">
            {statusLoading ? <ActivityIndicator size="small" color={colors.muted} /> : <Ionicons name="refresh" size={17} color={colors.text} />}
          </Pressable>
        </View>

        {status ? (
          <View style={styles.enginePills}>
            <Pill label={`OCR ${status.ocr.state}`} tone={status.ocr.state === 'ready' ? 'green' : 'amber'} />
            <Pill label={`Art ${status.embeddings.state}`} tone={status.embeddings.state === 'ready' ? 'green' : 'amber'} />
            <Pill label={`Vision AI ${status.vision_ai.enabled ? 'on' : 'optional off'}`} tone={status.vision_ai.enabled ? 'blue' : 'neutral'} />
            <Pill label="eBay sold · not connected" tone="neutral" />
          </View>
        ) : null}

        <Text style={[styles.fieldLabel, { marginTop: 14 }]}>Server URL</Text>
        <View style={styles.linkRow}>
          <TextInput
            value={serverInput}
            onChangeText={setServerInput}
            placeholder="http://127.0.0.1:8790"
            placeholderTextColor={colors.faint}
            style={[styles.input, { flex: 1, marginRight: 8 }]}
            autoCapitalize="none"
            autoCorrect={false}
          />
          <Button
            label={savingServer ? 'Testing…' : 'Save & test'}
            variant="secondary"
            onPress={handleSaveServer}
            loading={savingServer}
            compact
          />
        </View>
        <Text style={styles.helper}>
          On a phone, use your computer’s LAN address, for example http://192.168.1.20:8790. Web preview uses{' '}
          {serverUrl}.
        </Text>
        {serverSaved ? <Notice style={{ marginTop: 10 }} tone="green" icon="checkmark-circle-outline" text="Server URL saved." /> : null}
      </Panel>

      <View style={styles.disclaimer}>
        <Ionicons name="shield-checkmark-outline" size={16} color={colors.faint} style={{ marginRight: 8, marginTop: 1 }} />
        <Text style={styles.disclaimerText}>
          Research estimates, not a guarantee. Automatic condition estimates never assume Near Mint, and valuable
          vintage cards should be checked by hand before you pay. Prices come from TCGplayer and Cardmarket via
          TCGdex for cards, and TCGCSV for sealed product prices. eBay sold listings and PriceCharting are shown as
          not connected unless you add API credentials.
        </Text>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  fieldLabel: { color: colors.muted, fontSize: 12, fontWeight: '700', marginBottom: 6, letterSpacing: 0.2 },
  brandRow: { flexDirection: 'row', alignItems: 'center', marginTop: 6 },
  logo: {
    width: 40,
    height: 40,
    borderRadius: 13,
    backgroundColor: colors.accent,
    alignItems: 'center',
    justifyContent: 'center',
  },
  brand: { color: colors.text, fontSize: 20, fontWeight: '900', letterSpacing: -0.6 },
  brandSub: { color: colors.faint, fontSize: 9.5, fontWeight: '800', letterSpacing: 1.5, marginTop: 1 },
  eyebrow: { color: colors.accent, fontSize: 11, fontWeight: '800', letterSpacing: 1.6, marginBottom: 10 },
  h1: { color: colors.text, fontSize: 36, lineHeight: 40, fontWeight: '900', letterSpacing: -1.3 },
  lead: { color: colors.muted, fontSize: 14.5, lineHeight: 22, marginTop: 12, maxWidth: 620 },
  featureRow: { flexDirection: 'row', flexWrap: 'wrap', marginTop: 16, gap: 8 },
  feature: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: 'rgba(255,255,255,0.04)',
    borderWidth: 1,
    borderColor: colors.borderSoft,
    borderRadius: radius.pill,
    paddingHorizontal: 11,
    paddingVertical: 7,
  },
  featureText: { color: colors.muted, fontSize: 12, fontWeight: '600' },
  panelEyebrow: { color: colors.faint, fontSize: 10, fontWeight: '800', letterSpacing: 1.4, marginBottom: 5 },
  panelTitle: { color: colors.text, fontSize: 18, fontWeight: '800', letterSpacing: -0.3, marginBottom: 11 },
  linkRow: { flexDirection: 'row', alignItems: 'center' },
  input: {
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: 14,
    paddingVertical: 13,
    color: colors.text,
    fontSize: 14.5,
    minHeight: 50,
  },
  squareButton: {
    width: 50,
    height: 50,
    borderRadius: radius.md,
    backgroundColor: colors.surface3,
    borderWidth: 1,
    borderColor: colors.border,
    alignItems: 'center',
    justifyContent: 'center',
  },
  squareButtonSmall: {
    width: 38,
    height: 38,
    borderRadius: 19,
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.border,
    alignItems: 'center',
    justifyContent: 'center',
    marginLeft: 8,
  },
  helper: { color: colors.faint, fontSize: 12, lineHeight: 18, marginTop: 10 },
  counter: { color: colors.accent, fontSize: 13, fontWeight: '800' },
  photoActions: { flexDirection: 'row', marginBottom: 12 },
  emptyDrop: {
    borderWidth: 1,
    borderStyle: 'dashed',
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingVertical: 26,
    paddingHorizontal: 18,
    alignItems: 'center',
    backgroundColor: 'rgba(255,255,255,0.02)',
  },
  emptyIcon: {
    width: 54,
    height: 54,
    borderRadius: 27,
    backgroundColor: 'rgba(255,210,63,0.10)',
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 10,
  },
  emptyTitle: { color: colors.text, fontSize: 15, fontWeight: '800' },
  emptySub: { color: colors.faint, fontSize: 12.5, lineHeight: 18, textAlign: 'center', marginTop: 4, maxWidth: 320 },
  thumbGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  thumb: {
    width: 86,
    height: 112,
    borderRadius: 12,
    overflow: 'hidden',
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.border,
  },
  thumbImage: { width: '100%', height: '100%' },
  thumbRemove: {
    position: 'absolute',
    top: 5,
    right: 5,
    width: 24,
    height: 24,
    borderRadius: 12,
    backgroundColor: 'rgba(5, 8, 12, 0.78)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  thumbBadgeImported: {
    position: 'absolute',
    left: 5,
    bottom: 5,
    backgroundColor: 'rgba(5, 8, 12, 0.78)',
    borderRadius: 6,
    paddingHorizontal: 5,
    paddingVertical: 2,
  },
  thumbBadgeText: { color: colors.blue, fontSize: 8.5, fontWeight: '900', letterSpacing: 0.6 },
  thumbBadgeVideo: {
    position: 'absolute',
    left: 6,
    bottom: 6,
    width: 20,
    height: 20,
    borderRadius: 10,
    backgroundColor: colors.accent,
    alignItems: 'center',
    justifyContent: 'center',
  },
  videoThumb: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 8,
    backgroundColor: '#0D1723',
  },
  videoThumbText: { color: colors.muted, fontSize: 10, marginTop: 6, textAlign: 'center' },
  addTile: {
    width: 86,
    height: 112,
    borderRadius: 12,
    borderWidth: 1,
    borderStyle: 'dashed',
    borderColor: colors.border,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(255,255,255,0.02)',
  },
  addTileText: { color: colors.muted, fontSize: 11, fontWeight: '700', marginTop: 4 },
  twoCol: { flexDirection: 'row' },
  ctaHint: { color: colors.faint, fontSize: 12, textAlign: 'center', marginTop: 10, lineHeight: 17 },
  serverRow: { flexDirection: 'row', alignItems: 'center' },
  statusDot: { width: 10, height: 10, borderRadius: 5 },
  serverTitle: { color: colors.text, fontSize: 14.5, fontWeight: '800' },
  serverSub: { color: colors.muted, fontSize: 12, lineHeight: 17, marginTop: 2 },
  enginePills: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 13 },
  disclaimer: { flexDirection: 'row', alignItems: 'flex-start', marginTop: 24, paddingHorizontal: 2 },
  disclaimerText: { flex: 1, color: colors.faint, fontSize: 11.5, lineHeight: 17 },
  progressTitle: { color: colors.text, fontSize: 27, lineHeight: 32, fontWeight: '900', letterSpacing: -0.8, maxWidth: 560 },
  progressTop: { flexDirection: 'row', alignItems: 'center' },
  progressIcon: {
    width: 48,
    height: 48,
    borderRadius: 16,
    backgroundColor: 'rgba(255,210,63,0.10)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  progressStage: { color: colors.text, fontSize: 15.5, fontWeight: '800' },
  progressMsg: { color: colors.muted, fontSize: 12.5, lineHeight: 18, marginTop: 2 },
  progressPct: { color: colors.accent, fontSize: 22, fontWeight: '900', marginLeft: 10 },
  progressTrack: { height: 9, borderRadius: 99, backgroundColor: 'rgba(255,255,255,0.07)', overflow: 'hidden', marginTop: 18 },
  progressFill: { height: 9, borderRadius: 99 },
  stageRow: { flexDirection: 'row', alignItems: 'center', marginBottom: 11 },
  stageDot: {
    width: 22,
    height: 22,
    borderRadius: 11,
    borderWidth: 1.5,
    borderColor: colors.border,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 10,
  },
  stageDotDone: { backgroundColor: colors.accent, borderColor: colors.accent },
  stageDotActive: { borderColor: colors.accent, backgroundColor: 'rgba(255,210,63,0.12)' },
  stageDotInner: { width: 7, height: 7, borderRadius: 4, backgroundColor: colors.accent },
  stageText: { color: colors.faint, fontSize: 13.5, fontWeight: '600' },
});
