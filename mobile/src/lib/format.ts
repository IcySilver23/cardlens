export function money(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
  const n = Number(value);
  if (Math.abs(n - Math.round(n)) < 0.005) return `$${Math.round(n).toLocaleString('en-US')}`;
  return `$${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function pct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
  const n = Number(value);
  const scaled = n <= 1 && n >= 0 ? n * 100 : n;
  return `${Math.round(scaled)}%`;
}

export function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

export function titleCase(value: string | null | undefined): string {
  const s = String(value || '').trim();
  if (!s) return '';
  return s
    .replace(/_/g, ' ')
    .split(/\s+/)
    .map((w) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(' ');
}

export function conditionTone(code: string | null | undefined): 'green' | 'blue' | 'amber' | 'red' | 'purple' {
  switch ((code || '').toUpperCase()) {
    case 'NM':
      return 'green';
    case 'LP':
      return 'blue';
    case 'MP':
      return 'amber';
    case 'HP':
      return 'red';
    default:
      return 'purple';
  }
}

export function ratingTone(rating: string | null | undefined): 'green' | 'blue' | 'amber' | 'red' | 'purple' {
  switch ((rating || '').toLowerCase()) {
    case 'great':
      return 'green';
    case 'good':
      return 'blue';
    case 'fair':
      return 'amber';
    case 'overpriced':
    case 'bad':
      return 'red';
    default:
      return 'purple';
  }
}

export function flagLabel(flag: string): string {
  const map: Record<string, string> = {
    edition_uncertain: 'Edition unsure',
    finish_uncertain: 'Finish unsure',
    weak_visual_match: 'Weak art match',
    blurry: 'Blurry photo',
    strong_glare: 'Strong glare',
    glare: 'Glare',
    low_resolution: 'Low resolution',
    too_dark: 'Too dark',
    overexposed: 'Overexposed',
    manually_corrected: 'Edited by you',
    confirmed_by_user: 'Confirmed by you',
    scene_not_split: 'Photo not split',
    shadow: 'Shadow',
  };
  return map[flag] || titleCase(flag);
}
