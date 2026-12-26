import AsyncStorage from '@react-native-async-storage/async-storage';
import { File as ExpoFile } from 'expo-file-system';
import { Platform } from 'react-native';

const STORAGE_KEY = 'cardlens.serverUrl';
const ENV_URL = (process.env.EXPO_PUBLIC_API_URL || '').trim();

function initialServerUrl(): string {
  if (ENV_URL) return ENV_URL;
  if (Platform.OS === 'android') return 'http://10.0.2.2:8790';
  // A production web build served by the CardLens server uses the same origin.
  if (Platform.OS === 'web' && (typeof __DEV__ === 'undefined' || !__DEV__) && typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin;
  }
  return 'http://127.0.0.1:8790';
}

const DEFAULT_URL = initialServerUrl();

let cachedUrl: string | null = null;

export function normalizeServerUrl(raw: string): string {
  let s = String(raw || '').trim();
  if (!s) return DEFAULT_URL;
  if (!/^https?:\/\//i.test(s)) s = `http://${s}`;
  return s.replace(/\/+$/, '');
}

export async function getServerUrl(): Promise<string> {
  if (cachedUrl) return cachedUrl;
  try {
    const stored = await AsyncStorage.getItem(STORAGE_KEY);
    cachedUrl = normalizeServerUrl(stored || DEFAULT_URL);
  } catch {
    cachedUrl = normalizeServerUrl(DEFAULT_URL);
  }
  return cachedUrl;
}

export async function saveServerUrl(raw: string): Promise<string> {
  cachedUrl = normalizeServerUrl(raw);
  try {
    await AsyncStorage.setItem(STORAGE_KEY, cachedUrl);
  } catch {
    // In-memory URL still works for this session.
  }
  return cachedUrl;
}

export function defaultServerUrl(): string {
  return normalizeServerUrl(DEFAULT_URL);
}

export function mediaUrl(baseUrl: string, url: string | null | undefined): string {
  // Relative /files/... paths are served by the CardLens API.
  const u = String(url || '').trim();
  if (!u) return '';
  if (/^https?:\/\//i.test(u) || u.startsWith('data:') || u.startsWith('file:')) return u;
  return `${baseUrl.replace(/\/+$/, '')}/${u.replace(/^\/+/, '')}`;
}

// ----------------------------------------------------------------- types
export interface PickedPhoto {
  uri: string;
  fileName?: string | null;
  mimeType?: string | null;
  type?: string | null;
  file?: unknown;
}

export interface Job {
  job_id: string;
  analysis_id?: string | null;
  status: 'queued' | 'running' | 'done' | 'error' | string;
  progress: number;
  stage: string;
  stage_index: number;
  message: string;
  error?: string | null;
}

export interface ImportResult {
  ok: boolean;
  blocked: boolean;
  url?: string;
  final_url?: string;
  title?: string;
  description?: string;
  price?: number | null;
  price_placeholder?: boolean;
  price_note?: string;
  images: string[];
  message: string;
}

export interface AnalyzeLinkResult {
  ok: boolean;
  blocked?: boolean;
  url?: string;
  title?: string;
  price?: number | null;
  price_placeholder?: boolean;
  price_note?: string;
  images?: string[];
  message: string;
  job_id?: string;
  analysis_id?: string | null;
  status?: string;
  photos_used?: number;
}

export interface SearchResult {
  id: string;
  name: string;
  set_name?: string;
  set_id?: string;
  number?: string;
  printed_total?: number | null;
  rarity?: string | null;
  hp?: number | null;
  release_date?: string | null;
  market_value?: number | null;
}

export interface Candidate {
  card_id: string;
  name: string;
  set_id?: string;
  set_name?: string;
  set_code?: string;
  number?: string;
  printed_total?: number | null;
  rarity?: string | null;
  hp?: number | null;
  release_date?: string | null;
  image_url?: string;
  confidence: number;
  selected_finish?: string;
  selected_finish_label?: string;
  selected_edition?: string;
  selected_edition_label?: string;
  market_value?: number | null;
  price_source?: string | null;
  [key: string]: unknown;
}

export interface FinishAlternative {
  key: string;
  label: string;
  market_value?: number | null;
  selected?: boolean;
  source?: string | null;
}

export interface EditionAlternative {
  key: string;
  label: string;
  market_value?: number | null;
  selected?: boolean;
  source?: string | null;
  estimated?: boolean;
}

export interface SourceRow {
  name: string;
  price?: number | null;
  currency?: string;
  condition?: string;
  updated_at?: string;
  role?: string;
  native_price?: number | null;
  native_currency?: string;
}

export interface CardPricing {
  currency?: string;
  market_value?: number | null;
  low_value?: number | null;
  high_value?: number | null;
  price_source?: string | null;
  price_confidence?: number;
  price_is_exact_printing?: boolean;
  realistic_resale?: number | null;
  estimated_fees?: number | null;
  net_value?: number | null;
  condition_prices?: { code: string; label: string; multiplier: number; value: number }[];
  finish_alternatives?: FinishAlternative[];
  edition_alternatives?: EditionAlternative[];
  sources?: SourceRow[];
  recent_averages?: { label: string; value: number; native_value?: number; native_currency?: string }[];
}

export interface Identification {
  card_id: string;
  name: string;
  set_id: string;
  set_name: string;
  set_code?: string;
  number: string;
  printed_total?: number | null;
  rarity?: string | null;
  hp?: number | null;
  types?: string[];
  illustrator?: string;
  category?: string;
  release_date?: string | null;
  release_year?: number | null;
  image_url?: string;
  confidence: number;
  selected_finish?: string;
  selected_finish_label?: string;
  selected_edition?: string;
  selected_edition_label?: string;
  market_value?: number | null;
  price_source?: string | null;
  variant: {
    finish_key: string;
    finish_label: string;
    edition_key: string;
    edition_label: string;
    edition_uncertain?: boolean;
    finish_uncertain?: boolean;
  };
  condition: {
    code: string;
    label: string;
    range?: string;
    confidence: number;
    multiplier?: number;
    note?: string;
    source?: string;
  };
  scores: {
    identity: number;
    printing: number;
    edition: number;
    rarity: number;
    condition: number;
  };
  flags?: string[];
  notes?: string[];
  confirmed?: boolean;
  corrected?: boolean;
  model_source?: string;
  candidates?: Candidate[];
  evidence?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface DuplicateInfo {
  group_id?: string | null;
  status: 'unique' | 'repeated_photo' | 'possible_duplicate' | string;
  counted: boolean;
  occurrences?: number;
  root_item_id?: string;
  matched_label?: string;
  score?: number;
  note?: string;
}

export interface CardItem {
  item_id: string;
  label: string;
  photo_id: string;
  photo_index: number;
  crop_url: string;
  enhanced_url: string;
  reference_url: string;
  identified: boolean;
  identification: Identification;
  pricing: CardPricing;
  quality?: Record<string, unknown>;
  counted: boolean;
  duplicate: DuplicateInfo;
}

export interface SealedItem {
  item_id: string;
  kind: 'sealed';
  label: string;
  photo_id: string;
  photo_index: number;
  crop_url: string;
  enhanced_url: string;
  image_url: string;
  identified: true;
  counted: boolean;
  product_id?: number;
  name: string;
  group_name?: string;
  product_url?: string;
  upc?: string;
  confidence?: number;
  pricing: {
    market_value: number | null;
    realistic_resale?: number | null;
    estimated_fees?: number | null;
    net_value?: number | null;
    low_value?: number | null;
    high_value?: number | null;
    price_source?: string;
  };
}

export interface UnidentifiedItem {
  item_id: string;
  kind?: string;
  label: string;
  photo_id: string;
  photo_index: number;
  crop_url: string;
  enhanced_url: string;
  reference_url?: string;
  identified: false;
  reason: string;
  candidates: Candidate[];
  potential_value?: number | null;
  flagged_valuable?: boolean;
  quality?: Record<string, unknown>;
  evidence?: Record<string, unknown>;
}

export interface Photo {
  photo_id: string;
  index: number;
  original_url: string;
  annotated_url: string;
  width: number;
  height: number;
  detection_method?: string;
  detected_count: number;
  flags?: string[];
  detections?: { item_id: string; label: string; kind?: string }[];
}

export interface DuplicateGroup {
  group_id: string;
  card_id?: string;
  card_name?: string;
  set_name?: string;
  number?: string;
  seen: number;
  copies: number;
  status: string;
  note: string;
  items?: string[];
  labels?: string[];
  photo_indices?: number[];
}

export interface Deal {
  rating: string;
  label: string;
  tone?: string;
  headline: string;
  recommended_offer: number | null;
  opening_offer: number | null;
  max_offer: number | null;
  offer_message?: string;
  total_market_value: number;
  realistic_resale_value: number;
  estimated_fees: number;
  net_resale_value: number;
  asking_price?: number | null;
  shipping_cost?: number | null;
  purchase_price?: number | null;
  expected_profit: number | null;
  roi_percent: number | null;
  identified_count: number;
  counted_count: number;
  priced_count?: number;
  detected_count: number;
  unidentified_count: number;
  sealed_count?: number;
  sealed_market_value?: number;
  coverage_percent: number;
  unidentified_potential_value?: number;
  overall_confidence_percent?: number;
  fee_rate_percent?: number;
  fee_fixed?: number;
  quick_sale_factor_percent?: number;
  target_roi_percent?: number;
  assumptions?: string[];
}

export interface Analysis {
  analysis_id: string;
  created_at?: string;
  listing: {
    url?: string;
    title: string;
    listing_price?: number | null;
    shipping_cost?: number;
    notes?: string[];
    demo?: boolean;
  };
  photos: Photo[];
  cards: CardItem[];
  sealed?: SealedItem[];
  unidentified: UnidentifiedItem[];
  duplicates: DuplicateGroup[];
  deal: Deal;
  process?: {
    duration_ms?: number;
    ocr?: string;
    embeddings?: string;
    vision_ai?: { enabled?: boolean; model?: string | null; calls?: number; successful?: number };
    warnings?: string[];
    fx_rate_eur_usd?: number;
  };
}

export interface StatusResponse {
  ok: boolean;
  service: string;
  version: string;
  catalog: { state: string; ready: boolean; cards: number; source?: string; synced_at?: string; error?: string | null };
  ocr: { state: string; engine: string };
  embeddings: { state: string; model?: string | null; local?: boolean; error?: string | null };
  vision_ai: { enabled: boolean; model?: string | null; provider?: string; optional?: boolean };
  pricing: { connected: string[]; sold_listings?: string; ebay_sold_enabled?: boolean; pricecharting_enabled?: boolean };
  limits: { max_photos: number; max_cards: number; max_upload_mb: number };
  assumptions?: Record<string, number>;
}

// --------------------------------------------------------------- requests
async function apiFetch<T>(path: string, init: RequestInit = {}, timeoutMs = 30000): Promise<T> {
  const base = await getServerUrl();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${base}${path}`, { ...init, signal: controller.signal });
    const raw = await res.text();
    let data: unknown = null;
    try {
      data = raw ? JSON.parse(raw) : null;
    } catch {
      data = null;
    }
    if (!res.ok) {
      let detail = '';
      if (data && typeof data === 'object' && 'detail' in data) {
        detail = String((data as { detail?: unknown }).detail ?? '');
      }
      const message = detail || raw.slice(0, 180) || `Request failed (${res.status})`;
      throw new Error(message);
    }
    return data as T;
  } catch (err: unknown) {
    const e = err as { name?: string; message?: string };
    if (e?.name === 'AbortError') throw new Error('The server took too long to answer. Check that it is running and try again.');
    if (String(e?.message || '').includes('Failed to fetch') || String(e?.message || '').includes('Network request failed')) {
      throw new Error(`Can't reach the CardLens server at ${base}. Check that it is running and that the server URL is right.`);
    }
    throw err instanceof Error ? err : new Error(String(err));
  } finally {
    clearTimeout(timer);
  }
}

export function getStatus(): Promise<StatusResponse> {
  return apiFetch<StatusResponse>('/api/status', {}, 12000);
}

export function importListing(url: string): Promise<ImportResult> {
  return apiFetch<ImportResult>(
    '/api/import',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url }) },
    35000,
  );
}

/** One-step flow: read the listing link, collect its photos and start the job. */
export function analyzeLink(
  url: string,
  overrides?: { listing_price?: string; shipping_cost?: string },
): Promise<AnalyzeLinkResult> {
  const body: Record<string, string> = { url };
  if (overrides?.listing_price?.trim()) body.listing_price = overrides.listing_price.trim();
  if (overrides?.shipping_cost?.trim()) body.shipping_cost = overrides.shipping_cost.trim();
  return apiFetch<AnalyzeLinkResult>(
    '/api/analyze-link',
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    120000,
  );
}

export async function analyzePhotos(input: {
  photos: PickedPhoto[];
  listingUrl?: string;
  title?: string;
  price?: string;
  shipping?: string;
  imageUrls?: string[];
}): Promise<Job> {
  const fd = new FormData();
  fd.append('listing_url', (input.listingUrl || '').trim());
  fd.append('title', (input.title || '').trim());
  fd.append('listing_price', (input.price || '').trim());
  fd.append('shipping_cost', (input.shipping || '').trim());
  if (input.imageUrls && input.imageUrls.length) {
    fd.append('image_urls', JSON.stringify(input.imageUrls));
  }
  for (const photo of input.photos) {
    const isVideo = photo.type === 'video';
    const fallbackExt = isVideo ? 'mp4' : 'jpg';
    const name = photo.fileName || `listing_${Date.now()}.${fallbackExt}`;
    if (Platform.OS === 'web') {
      if (photo.file) {
        fd.append('photos', photo.file as Blob, name);
      } else {
        const blob = await (await fetch(photo.uri)).blob();
        fd.append('photos', blob, name);
      }
    } else {
      // Expo SDK 58 fetch reads FormData files through the Blob API; a bare { uri } part fails.
      const file = new ExpoFile(photo.uri);
      fd.append('photos', file as unknown as Blob);
    }
  }
  return apiFetch<Job>('/api/analyze', { method: 'POST', body: fd }, 90000);
}

export function startDemo(): Promise<Job> {
  return apiFetch<Job>('/api/demo', { method: 'POST' }, 20000);
}

export function getJob(jobId: string): Promise<Job> {
  return apiFetch<Job>(`/api/jobs/${encodeURIComponent(jobId)}`, {}, 15000);
}

export function getAnalysis(analysisId: string): Promise<Analysis> {
  return apiFetch<Analysis>(`/api/analyses/${encodeURIComponent(analysisId)}`, {}, 25000);
}

export function overrideCard(
  analysisId: string,
  itemId: string,
  payload: { match_card_id?: string; condition?: string; finish?: string; edition?: string },
): Promise<Analysis> {
  return apiFetch<Analysis>(
    `/api/analyses/${encodeURIComponent(analysisId)}/cards/${encodeURIComponent(itemId)}`,
    { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) },
    45000,
  );
}

export async function searchCatalog(query: string): Promise<{ results: SearchResult[]; catalog_ready?: boolean }> {
  return apiFetch<{ results: SearchResult[]; catalog_ready?: boolean }>(
    `/api/cards/search?q=${encodeURIComponent(query.trim())}&limit=12`,
    {},
    18000,
  );
}
