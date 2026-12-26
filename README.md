# CardLens

CardLens is a mobile app and local server that reads a Pokémon card lot from a Facebook Marketplace link. Paste the link and CardLens opens the listing, collects the photos, finds each card and sealed product, checks the text and artwork against a card database, values the items, removes repeated sightings, and tells you what to pay. If Facebook blocks the link, you can add screenshots, photos or a short video instead.

Built with Expo SDK 58 (React Native + TypeScript) in `mobile/` and Python FastAPI in `server/`. OCR and artwork matching run locally. A paid vision model is optional.

- GitHub repo: https://github.com/IcySilver23/cardlens
- Project site (GitHub Pages): https://icysilver23.github.io/cardlens/
- The GitHub Pages site is a static project page. For the live analyzer on your phone, serve the web build from the CardLens server (see **Website on your phone** below) or deploy the included Dockerfile.

## Features

- **One input, the link:** paste a Facebook Marketplace link. CardLens reads the public listing preview, collects its photos and asking price, and starts the full analysis by itself. No buttons or extra fields are needed. The server endpoint is `POST /api/analyze-link`.
- **Messy listing photos:** detects cards in binders, piles, angled shots, blur and glare. It crops each card, fixes perspective, tries both 180° orientations using the card header, and saves the original photo plus the detected-card overlay. When a full-frame card contour fails, an overlapping tile grid tries to split photos that contain several cards before giving up.
- **Sealed products:** boxes, Elite Trainer Boxes, binder collections, booster bundles, tins, packs and cases are recognized from packaging text plus a CLIP image comparison against TCGplayer product images. It reads TCGplayer market prices from TCGCSV and includes the sealed product in the lot value, fees and offer.
- **No guess values:** a low-confidence card guess never shows a dollar amount or a "possible upside" price. A value appears only after the card passes the match threshold or you confirm a candidate. Unconfirmed sealed products show a value only after a confident product match.
- **Placeholder prices are ignored:** "free", $0, $1, repeated-digit asks like $11, $111 or $9999, and counting asks like $123, $1234, $12345, $4321 or $98765 are treated as placeholders, not real asking prices. Link imports drop them, add a note and ask for the real price. Typed placeholders are rejected with a clear message. Deal math waits for a real asking price.
- **Cards and short videos:** accepts photos and screenshots, and samples up to 6 frames from an uploaded video.
- **Multimodal matching:** uses local OCR (RapidOCR), fuzzy name search, HP, attack text, collector numbers, set hints, CLIP artwork embeddings, perceptual hashing and colour. It keeps alternatives and never needs an AI key.
- **21,439 English printings:** 221 sets from the P-Collector compact catalog with TCGdex set details and prices, cached in SQLite. Reference images are cached locally.
- **Separate confidence scores:** identity, exact printing, edition, rarity and condition are scored separately. Base Set cards without proof of a 1st Edition stamp stay "Unlimited" with low confidence and show Shadowless as an alternative.
- **Repeat detection:** cards seen in more than one photo are counted once; multiple physical copies in the same photo count separately. Weaker cross-photo matches are marked "possible repeat".
- **Valuation and offer math:** market value, realistic resale after a condition multiplier and quick-sale factor, selling fees, net value, total cost, profit, ROI, recommended offer, opening offer and walk-away price.
- **Dashboard and corrections:** deal rating, photos, overlays, cropped cards, reference images, duplicates, unidentified cards, confidence bars, price sources and an editable offer message. You can change condition, finish, edition or the card match; totals and duplicates recalculate.
- **Photo fallback:** Facebook hides some Marketplace listings behind a login. When that happens, CardLens says so clearly and you add photos, screenshots or a video instead.
- **Phone share shortcut:** on a development or release build, CardLens appears in the phone share sheet. Share a Marketplace link from the Facebook app and the link analysis starts by itself. Share one or more screenshots or videos and they are added to the photo list (up to 12) for **Analyze my photos**. The shortcut needs a native development build; Expo Go and the web preview do not show it.

## Project layout

```
mobile/                 Expo SDK 58 app (Expo Router, TypeScript)
  src/app/_layout.tsx   Root stack, share-intent provider and Home redirect
  src/app/index.tsx     Home: link import, phone share handling, photos/video, deal inputs, server settings
  src/app/results/[id].tsx   Lot dashboard
  src/app/card/[analysisId]/[itemId].tsx   Card detail and manual corrections
  src/lib/api.ts        API client and types
  src/lib/share.ts      Share link and shared file parsing
  src/components/ui.tsx Shared UI pieces
server/
  app/                  FastAPI app: catalog, sealed products, imaging, OCR, matching, valuation, jobs
  scripts/sync_catalog.py   Rebuild the compact catalog from P-Collector
  scripts/build_demo.py     Rebuild the synthetic demo photos
  demo_assets/          Demo photos and manifest
  requirements.txt
```

## Run it

Tested on Windows with Git Bash. Python 3.10 and Node 22 were used.

### 1. Server

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r server/requirements.txt

# Optional: only needed if server/data/cardlens.sqlite3 is missing.
.venv/Scripts/python.exe server/scripts/sync_catalog.py

cd server
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8790
```

The API uses port **8790** by default in this setup. Check `http://127.0.0.1:8790/api/status`.

The first OCR/embedding run loads local ONNX models into `server/data/cache/models/`. The FastEmbed CLIP model is downloaded once on first use. The card catalog database is included at `server/data/cardlens.sqlite3` in this workspace.

### 2. Mobile app

```bash
cd mobile
npm install
npx expo start --web --port 8081
```

Open the web preview at `http://127.0.0.1:8081`, or scan the Expo Go QR code with a phone. The app defaults to `http://127.0.0.1:8790` on web/iOS and `http://10.0.2.2:8790` on the Android emulator. You can change the server URL under **Server & engine** on the Home screen.

The **phone share shortcut** uses a native share extension (`expo-share-intent`), so it does not run in Expo Go or the web preview. Build and install the app once to use it:

```bash
cd mobile
npm run android                 # Android device or emulator with Android Studio
npm run ios                     # iOS simulator/device on macOS with Xcode
# or use an EAS cloud build for a phone, including iPhone from Windows
```

`expo run:android` and `expo run:ios` generate the native project and build a development build. Then open the Facebook app, tap **Share** on a Marketplace listing or a screenshot, and pick **CardLens**. A shared link starts the link analysis. Shared screenshots or videos land in the photo list on Home; tap **Analyze my photos** to start. You can share several screenshots one after another before tapping Analyze.

Android development build notes (Windows, tested setup):

- Tools used: JDK 17, Android SDK platform 37, build-tools 37.0.0, NDK 27.1.12297006 and CMake 3.31.6 (`cmake;3.31.6`). Install CMake 3.31.6 with `sdkmanager` when the project path is long; CMake 3.22.1 ships an old Ninja that fails on Windows object paths over 260 characters.
- Add `android.cmakeVersion=3.31.6` to `mobile/android/gradle.properties` after prebuild (`npx expo prebuild --platform android`). Expo's Gradle plugin reads this property.
- Reanimated and Worklets are pinned in `mobile/package.json` to the Expo SDK 58 versions (`react-native-reanimated 4.7.1`, `react-native-worklets 0.13.3`).
- Photo uploads use `expo-file-system` `File` parts in `FormData`, because the Expo SDK 58 `fetch` rejects React Native's bare `{ uri, name, type }` file part with "Unsupported FormDataPart implementation".
- The verified emulator build is an x86_64 debug APK at `mobile/android/app/build/outputs/apk/debug/app-debug.apk`. For a real phone, run `npx expo run:android --device` (builds the phone ABI) or use EAS.

To use a real phone on the same Wi-Fi:

1. Start the API so your phone can reach it, for example `--host 0.0.0.0` on your LAN address.
2. Enter `http://<your-computer-LAN-IP>:8790` under **Server & engine** and tap **Save & test**.

`GET /api/status` shows whether the catalog, sealed products, OCR, embeddings and optional vision AI are ready. Sealed product data and prices come from TCGCSV (free, no key) and sync automatically at server start when older than 7 days; the cache lives in the same SQLite file.

### 3. Website on your phone (one server) and public hosting

The FastAPI server can host the exported web app at the same address as the API. This lets you use CardLens in a phone browser without installing the APK and without mixed-content errors (an HTTPS page cannot call an HTTP API on your computer).

```bash
cd mobile
npx expo export --platform web --output-dir dist
cd ../server
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8790
```

Open `http://<your-computer-LAN-IP>:8790` on a phone on the same Wi-Fi. When `mobile/dist/index.html` exists (or `CARDLENS_WEB_DIR` points to an export), the server serves the site at `/`, keeps API routes under `/api`, and returns `index.html` for app routes such as `/results/<id>`. A production web build uses its own origin for API calls; the Expo dev server on port 8081 still defaults to `http://127.0.0.1:8790`.

Docker (web build plus API in one image):

```bash
docker build -t cardlens .
docker run --rm -p 8790:8790 cardlens
```

The image copies `server/seed/cardlens.sqlite3` (catalog and sealed products) to `server/data/` and serves the exported web app on port 8790 (or `$PORT`). Uploads, analyses, reference images and downloaded models are temporary inside the container. The repo includes `render.yaml` for a Render Blueprint / Web Service with this Dockerfile; the free plan runs with `CARDLENS_EMBEDDINGS=0` (OCR, prices and offers work without CLIP art matching), and a 2 GB plan can set `CARDLENS_EMBEDDINGS=1`.

### Demo

Tap **Try the demo lot instead**. It uses two synthetic listing photos built from public TCGdex scans: six cards in photo 1 (including one upside-down card) and four in photo 2, with two repeated cards across photos.

Latest verified demo result: 10 cards detected, 10 identified, 8 counted after repeats (2 duplicate groups), market value **$733.02**, realistic resale **$539.50**, fees **$73.88**, net **$465.62**, total cost **$365** ($350 + $15 shipping), expected profit **$100.62**, ROI **27.6%**, deal rating **Good deal**, recommended offer **$330**, opening **$295**, walk-away **$360**.

## Configuration

Copy `.env.example` to `.env` at the repository root for optional server settings. The app needs no keys to run.

| Variable | Default | Purpose |
| --- | --- | --- |
| `VISION_API_KEY` (or `BASETEN_API_KEY`) | empty | Optional OpenAI-compatible vision hints. Off when empty. |
| `VISION_BASE_URL` / `VISION_MODEL` | Baseten endpoint / `zai-org/GLM-5.3-Flash` | Optional vision provider. |
| `SELL_FEE_RATE`, `SELL_FEE_FIXED` | `0.1325`, `0.30` | Fee assumptions shown in the dashboard. |
| `QUICK_SALE_FACTOR` | `0.92` | Resale discount for a quick sale. |
| `TARGET_ROI` | `0.30` | Target return used to cap the offer. |
| `CARDLENS_IDENTIFY_THRESHOLD` | `0.52` | Minimum match score before a card is identified. |
| `TCGCSV_API` | `https://tcgcsv.com/tcgplayer` | Sealed product data and TCGplayer market prices source. |
| `EXPO_PUBLIC_API_URL` (in `mobile/.env`) | platform default | Mobile server URL. |

`EBAY_ACCESS_TOKEN` and `PRICECHARTING_TOKEN` are reserved names only; no live eBay sold or PriceCharting client is implemented yet. The app reports them as not connected.

## How one analysis runs

1. **Read inputs:** a link import reads the public listing preview, collects up to 10 listing photos with the title and asking price, and starts the job automatically. A placeholder asking price (free, $1, $1234 and similar patterns) is dropped and noted, so the app asks for a real price instead of using it. Manual photos, uploaded files and imported images also work. Videos are sampled into up to 6 frames with OpenCV. Each photo is kept as the untouched original.
2. **Detect and straighten:** photos without real card quads, and photos with one card-shaped outline that covers at least 60% of the frame, are checked first for a sealed product. A sealed box can look like one large card to contour detection, so the outline crop goes to the CLIP image check and the whole photo goes to packaging text. Packaging text picks candidate TCGplayer products, CLIP ranks their product images, and a strong winner becomes a sealed item with its TCGplayer market price. A large-outline photo becomes a card only when the text reads like card text or the image match is weak, so real single cards stay cards. Other photos with no full-frame quads get an overlapping tile-grid check for several cards. Cards are found with contour/foreground segmentation, split when touching, perspective-warped and cropped. Quality checks record blur, glare, shadow, darkness and low resolution.
3. **Extract evidence:** OCR tokens, header/upside-down check, HP, collector number and total, copyright years, 1st Edition stamp and set hints. An optional vision model can add hints if configured.
4. **Match:** fuzzy Pokémon name search picks candidate names; the shortlist includes every printing for names with a small number of printings and HP- or number-filtered candidates for large names. Each candidate is scored from name text, attack text, HP, number, set hints, CLIP cosine, pHash and colour against cached reference art.
5. **Finalize:** choose the finish and edition, estimate condition conservatively, build the card value and alternatives. Automatic estimates never claim Near Mint. Vintage cards use Lightly Played as the baseline.
6. **Dedupe:** cards with the same ID across different photos are compared by perceptual hash and embedding. Same-photo copies stay separate.
7. **Value the lot:** sum counted cards and sealed products, compute resale, fees, net, profit, ROI and an offer range targeting the configured ROI. Sealed products use TCGplayer market price, the same quick-sale factor and the same fees. Unidentified cards are excluded from totals and show no dollar value until you confirm a match.
8. **Present and edit:** the dashboard shows photos, overlays, crops, references, confidence, sources, duplicates and assumptions. Card detail lets you switch candidates, search the catalog, or change condition, finish and edition.

## API overview

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/status` | Engine, catalog, pricing and limit status. |
| `POST` | `/api/import` | Try to read a Facebook Marketplace share link. |
| `POST` | `/api/analyze-link` | Read the link, collect its photos and start the job in one call. |
| `POST` | `/api/analyze` | Start a job from uploaded files, remote image URLs and listing fields. |
| `POST` | `/api/demo` | Start the built-in demo lot. |
| `GET` | `/api/jobs/{job_id}` | Poll progress and get the analysis id. |
| `GET` | `/api/analyses/{analysis_id}` | Full dashboard data. |
| `PATCH` | `/api/analyses/{analysis_id}/cards/{item_id}` | Override card match, condition, finish or edition. |
| `GET` | `/api/cards/search?q=...` | Search all English printings by name, set or number. |
| `GET` | `/api/cards/{card_id}` | Card detail and cached pricing. |

## Data and limits

- **Prices:** TCGplayer market and Cardmarket trend via TCGdex for cards. Sealed products use TCGplayer market prices via TCGCSV. Cardmarket EUR values are converted with a live FX rate and fallback. Recent averages are Cardmarket averages, not confirmed sold prices.
- **Asking prices:** free, $0, $1, repeated-digit asks and counting asks are placeholders, not real prices. They are never used for total cost, profit, ROI or deal rating. A real amount typed in the same listing title or description is preferred when one exists.
- **Not connected:** eBay sold listings and PriceCharting. No values are fabricated for them.
- **Condition:** automatic condition is a conservative visual estimate. It never assumes Near Mint, and a binder photo cannot prove surface wear.
- **Facebook import:** Marketplace usually requires a logged-in browser session. Import from the public preview works only when Facebook exposes the listing and real image URLs. A public preview usually exposes only the cover photo, and some listings expose nothing. The app never invents photos or prices; when the link is blocked it reports the block and accepts screenshots, photos or video.
- **Videos:** sampled frames need codecs supported by the installed OpenCV build. Screenshots from a video always work.
- **Catalog:** English cards only. Non-English cards are reported as outside the catalog when the optional vision hint flags the language. The sealed product table covers English Pokémon sealed products listed on TCGplayer; unusual or region-only products may not match.
- **Sealed product matching:** the product name and TCGplayer image must both agree. A photo with packaging words and partial text, but no confident image match, is marked "Sealed product not confirmed" and carries no dollar value.
- **Big single outline:** photos with one outline covering at least 60% of the frame also run the sealed check. They switch to a sealed item only when the image check passes and the text reads like packaging, not card text. A single card with such an outline still goes to card matching.
- **Phone share shortcut:** needs a development or release build; Expo Go and web do not show CardLens in the share sheet. The link flow still depends on the same Facebook public preview, and a blocked link still needs shared screenshots. Shared files that are not images or videos are skipped, and duplicates or photos over the 12-photo limit are not added.
- **Demo:** synthetic listing photos built from public TCGdex scans, for testing only.

## Checked

- `npx @expo/agent-cli typecheck` and `lint` on `mobile/`.
- FastAPI `/api/status`, `/api/cards/search` and `/api/demo` over HTTP on port 8790.
- Demo lot through the web app: progress screen → dashboard → card detail → condition override → results refresh.
- Catalog search for "Venusaur ex 198/165" and switching an unidentified card to the correct printing through the web UI.
- Edition override (`Unlimited` → `Shadowless`, value recalculated) and an unidentified → identified override over the API.
- Video upload (Avi with MJPG): 2 frames sampled, 12 cards detected, analysis finished.
- Link-only auto flow in the web app: typing a real public listing link opened the listing, used its $50 price, and reached the dashboard without any button press or fields.
- Sealed product recognition on that real listing photo: identified **30th Celebration Binder Collection** (81% confidence, TCGplayer market $49.89). The dashboard showed the sealed product, market $49.89, resale $45.90, fees $6.38, net $39.52, loss $10.48 at the $50 asking price, and a recommended offer of $28.
- Sealed product test against the 30th Celebration Elite Trainer Box, Pokémon Center Elite Trainer Box and Binder Collection product images: each matched its own product name.
- Big single-outline test: a Binder Collection product image placed on a plain background gave one card-shaped contour covering 72% of the frame. It became sealed **30th Celebration Binder Collection** (97% confidence, market $49.89, offer $28), with no card matching. A Base Set Charizard reference image on the same background gave the same kind of outline and stayed a card (**Charizard**, 99%), not sealed. The real listing photo still matched the Binder Collection (82%).
- Demo lot re-run after the change: same 10 cards detected, 10 identified, 8 counted, market $733.02, offer $330, rating Good deal, with no sealed products.
- Low-confidence unidentified row in the web app: shows "Closest guess" and "Needs review" with no dollar value and no "possible upside" pill. Candidate rows in the unidentified card detail show no prices until a card is confirmed.
- Placeholder price checks: free, $0, $1, $11, $111, $123, $1234, $9999, $12345 and $4321 are flagged; $2, $50, $350, $1250, $2024 and $123.45 are accepted. A synthetic "$1" listing import created a job with no asking price, market value $49.89, no profit or ROI, and the note "Enter the real asking price to judge the deal". A real $45 override on the public listing produced a $5.48 expected loss and the same $28 offer.
- Web app placeholder check: entering "free" in the asking price and re-running the link shows "Free is not a firm asking price" in the app. A blocked Marketplace link returned the documented "blocked, add photos" message and showed a retry option with no fake images.
- Phone share helper checks: Facebook share links, Marketplace links in text, m.facebook links and fb.me links are pulled from shared text; non-Facebook links and plain text are ignored. Shared files map to photos or videos, and duplicates, unsupported files (PDF) and photos over the limit are skipped.
- Android development build: `assembleDebug` succeeded for x86_64 (Expo SDK 58, compileSdk 37, AGP 9.2.1, NDK 27.1.12297006, CMake 3.31.6) and produced an 89 MB debug APK (`com.cardlens.app`, version 1.0.0). `npm run typecheck` and `npm run lint` pass after the upload fix.
- Android emulator setup: API 36 x86_64 AVD, headless, Android share intents sent with `adb` because the Facebook app is not installed on the emulator. The package resolver listed CardLens for `SEND text/plain`, `SEND image/jpeg` and `SEND_MULTIPLE image/jpeg`; the Android share sheet showed CardLens as a target.
- Shared Marketplace link on Android: sent `SEND text/plain` with `https://www.facebook.com/marketplace/item/1498890888277964?ref=share`. The share sheet opened CardLens after tapping **Just once**; the app started the link job by itself and reached the result dashboard: 30th Celebration Binder Collection sealed product, asking $50, market $49.89, expected loss $10.48, recommended offer $28, open at $25, walk away at $30.
- Shared screenshot on Android: sent `SEND image/jpeg` with a Gallery content URI while the results screen was open. CardLens returned to Home, showed "1 shared photo added. Tap Analyze my photos to start.", and after **Analyze my photos** completed the job: 4 counted cards from 1 photo, $634.38 market value, suggested offer $285, and "Asking price needed" because no price was entered.
- Fixed during the Android test: **Analyze my photos** after a share failed with "Unsupported FormDataPart implementation". Photo uploads now use an `expo-file-system` `File` as the `FormData` part. With that change the shared screenshot job ran to completion on the emulator.
- Not checked on a phone: the share sheet was tested on an Android emulator only, not on a physical phone, and only one screenshot share was sent end to end (the `SEND_MULTIPLE` filter was checked with the package query and helper tests). The iOS share extension was not built because Windows cannot build iOS. The built APK is x86_64 for the emulator, not a release or phone-ABI build.
- Same-origin web build: `npx expo export --platform web` produced `mobile/dist`; a local FastAPI server on port 8791 with `CARLENS_WEB_DIR` served `/`, returned `index.html` for `/results/abc123`, served the JS bundle with the right content type, returned 404 for unknown `/api/...` and `/files/...` paths, and reported 21,439 cards with OCR ready and embeddings disabled. In the browser, the page loaded with no console errors, called `GET /api/status` on the same origin (the server URL field showed `http://127.0.0.1:8791`), and a demo job reached `/results/...` with offer and photo requests returning 200. The Docker image and Render deploy were not built or tested here (no Docker or Render login on this machine).
- GitHub repo and Pages: the repo is public at https://github.com/IcySilver23/cardlens and the static project site at https://icysilver23.github.io/cardlens/ returned 200 with the CardLens page after the Pages build finished. The Pages site is a project page, not the Python analyzer.
- Local phone site: the server now runs on `0.0.0.0:8790` with the exported web app in `server/web`. `http://127.0.0.1:8790/` and `http://192.168.1.177:8790/` both returned the HTML page, and `/api/status` reported catalog, sealed products, OCR and embeddings ready. Not checked from a physical phone.
