import type { PickedPhoto } from './api';

const LISTING_LINK_RE =
  /https?:\/\/(?:[a-z0-9-]+\.)?(?:facebook\.com|fb\.com|fb\.me|messenger\.com)\/[^\s<>"']*/i;

/** Pull a Facebook Marketplace link out of pasted text or a share message. */
export function extractListingLink(text: string): string {
  const m = String(text || '').match(LISTING_LINK_RE);
  if (!m) return '';
  const url = m[0].replace(/[).,]+$/, '');
  if (!/^https?:\/\/(?:[a-z0-9-]+\.)?(?:facebook\.com|fb\.com|fb\.me|messenger\.com)\/./i.test(url)) return '';
  return url;
}

export interface SharedFileLike {
  path?: string | null;
  fileName?: string | null;
  mimeType?: string | null;
}

export interface SharedPayloadLike {
  text?: string | null;
  webUrl?: string | null;
  files?: SharedFileLike[] | null;
}

/** Get the Marketplace link from a phone share (link share or text with a link). */
export function sharedLinkFromIntent(intent: SharedPayloadLike): string {
  return extractListingLink(`${intent.webUrl || ''}\n${intent.text || ''}`);
}

/** Turn shared images/videos into picked photos, skipping unsupported files and duplicates. */
export function shareFilesToPhotos(
  files: SharedFileLike[],
  existingUris: string[] = [],
  limit = 12
): { photos: PickedPhoto[]; skipped: number } {
  const seen = new Set(existingUris);
  const photos: PickedPhoto[] = [];
  let skipped = 0;
  for (const f of files) {
    const uri = String(f.path || '').trim();
    const mime = String(f.mimeType || '').toLowerCase();
    const isImage = mime.startsWith('image/');
    const isVideo = mime.startsWith('video/');
    if (!uri || (!isImage && !isVideo) || seen.has(uri) || photos.length >= limit) {
      skipped += 1;
      continue;
    }
    seen.add(uri);
    const type = isVideo ? 'video' : 'image';
    const ext = isVideo ? 'mp4' : 'jpg';
    photos.push({
      uri,
      fileName: f.fileName || `shared_${Date.now()}.${ext}`,
      mimeType: f.mimeType || (isVideo ? 'video/mp4' : 'image/jpeg'),
      type,
    });
  }
  return { photos, skipped };
}
