# DEMOSHORT work log

A running record of what was changed, why, and what is still planned.
Newest entries go at the top of "Log". Update this file whenever code changes.

## Log

### 2026-12-13 — Placement Readiness: Redis Caching, Artist Affinity, Docker & README

- **Redis Caching Layer (`cache.py`, `main.py`, `requirements.txt`)**:
  - Implemented `cache.py` using `redis.Redis.from_url` (`REDIS_URL`) with non-blocking `scan_iter` prefix invalidation and a thread-safe in-memory TTL fallback when Redis is unset or unreachable.
  - Wired caching into `/feed`, `/feed/personalized`, `/me/library`, `/genres`, and `/api/songs` with automatic invalidation on interactions (`POST`/`DELETE /interactions`) and catalog changes (`POST`/`PATCH`/`DELETE /songs`, `/songs/ingest`, `/songs/ingest/async`).
  - Updated `GET /health` to report active cache backend (`"redis"` or `"memory"`).
- **Artist Affinity in Hybrid Recommender (`main.py`)**:
  - Extended `get_personalized_feed` content-based scoring to combine **genre affinity** (`+3/-3`) and case-insensitive **artist affinity** (`+2/-2`) alongside **collaborative filtering**.
- **Containerization, Documentation & Seed Cleanup**:
  - Added `Dockerfile` (installing `ffmpeg` for Whisper/Librosa), `docker-compose.yml` (PostgreSQL + Redis + FastAPI), and a complete `README.md` with architecture diagram, API reference, and setup steps.
  - Updated `render.yaml` and `.env.example` with managed Redis (`REDIS_URL`), and replaced `sample_songs.csv` with the 7 verified embed-playable songs.
- **Tests**: Added `test_artist_affinity_boosts_same_artist_even_without_genre` and `test_cache_hit_and_invalidation` in `test_protected_endpoints.py`. All 50 unit tests pass (`OK`).

### 2026-12-13 — Seamless personalized feed continuation (`include_seen=true` fallback)

- **Frontend Feed Continuation (`static/index.html`)**:
  - Updated `loadFeed()` so when a logged-in user finishes or has fewer than 20 unseen personalized clips in `/feed/personalized`, it automatically appends the remaining personalized catalog (`include_seen=true`, deduplicated by `clip_id`) instead of shrinking the feed to 1–12 clips or hitting an empty dead end.
  - Verified logged in as `tanmaywagh17`: feed loads `Clip 1 of 20` prioritizing the unseen clip (*Apna Bana Le*) first, followed seamlessly across *Mere Nishan*, *Yaad Lagla*, *Faded*, and *Aaj Ki Raat*.
  - All 48 unit tests pass (`OK`).

### 2026-12-13 — Fix autoplay mute bug & remove restricted starting songs

- **Audio & Autoplay Fix (`static/index.html`)**:
  - Tracked `userHasInteracted` across `pointerdown`, `keydown`, and `touchstart` so once the user interacts, every subsequent clip explicitly calls `unMute()` and `setVolume(100)` instead of getting muted by the initial autoplay fallback timer.
  - Made the muted-autoplay fallback pill (`🔇 Tap for sound`) prominent (`top: 210px`) only when `!userHasInteracted` and the browser blocks unmuted initial autoplay.
- **Database Cleanup (DB only)**:
  - Removed the 4 embed-restricted starting songs (*Demons*, *Zara Sa*, *Fandry Song*, *Har Kisi Ko Nahi Milta*) and fixed the `"Bolllywood"` typo on *sitaare* -> `"bollywood"`, so Clip 1 (*Aaj Ki Raat*) starts playing immediately with zero skipped-video delays.
- **Verified**: Browser check confirmed Clip 1 plays immediately without error/skip toasts, genre chips show `All`, `Bollywood`, `Electronic`, `Marathi`, and advancing clips plays cleanly unmuted. All 48 unit tests pass (`OK`).

### 2026-12-13 — Diversify feed across songs & expand playable catalog

- **Song Diversification (`main.py`, `static/index.html`, `test_protected_endpoints.py`)**:
  - Added `diversify: bool = False` query support on both `GET /feed` and `GET /feed/personalized` using `ROW_NUMBER() OVER (PARTITION BY song_id ORDER BY id)` with keyset cursor pagination (`rank:clip_id` and `rank:score:clip_id`), ensuring users hear one clip per song before repeating a song.
  - Updated `loadFeed()` in `static/index.html` to request `limit=20&diversify=true`.
  - Added `test_diversified_feed_interleaves_songs` in `test_protected_endpoints.py`; all 48 unit tests pass (`OK`).
- **Catalog Expansion (DB only)**:
  - Ingested and browser-verified 4 additional embed-playable songs across genres: *Apna Bana Le* (`UEvOsQBu1jY`, bollywood), *Yaad Lagla* (`T6w78g0gihM`, marathi), *Faded* (`60ItHLz5WEA`, electronic), and *Tera Yaar Hoon Main* (`TsUS5ddz6cE`, bollywood).

### 2026-12-13 — Isolate 16:9 video frame & clean up YouTube UI clash

- **Player Layout Redesign (`static/index.html`)**:
  - Contained the YouTube IFrame inside a rounded 16:9 `#video-frame-wrapper` positioned cleanly below the frosted header and filter bar (`padding-top: 112px`), preventing YouTube's title/avatar overlay from colliding with the `DemoShorts` logo and genre chips.
  - Added `.video-pause-scrim` (`backdrop-filter: blur(8px)`) when paused or restricted so YouTube's paused `"More videos"` shelf and bottom watermark are cleanly hidden behind the centered `#paused-indicator` play icon.
  - Compacted `.action-sidebar` using `.action-item` wrappers (`44px` buttons) cleanly below the video frame so `Like`, `Save`, `Replay`, `Prev`, and `Next` never overlap the video or bottom metadata/scrubber.
  - Verified visually in live browser testing (both playing and paused states) and ran all 47 unit tests (`OK`).

### 2026-12-12 — Auto-skip owner-restricted YouTube embeds & autoplay fallback

- **Playback Resilience (`static/index.html`)**:
  - Tracked `failedVideoIds` when YouTube's embed player triggers `onError` (e.g. owner-restricted embeds on *Demons*, *Zara Sa*, *Fandry Song*, *Har Kisi Ko Nahi Milta*) and automatically skipped forward to the next playable clip without penalizing user recommendation scores (`skip`).
  - Added a persistent centered play indicator (`#paused-indicator`) when paused, a `#status-toast` during auto-skipping, and a muted-autoplay fallback + `#unmute-pill` (`Tap for sound`) if a browser blocks unmuted autoplay on initial load.
  - Verified in live browser testing: fresh load on `http://127.0.0.1:8000/` auto-skipped the restricted tracks and started playing *Aaj Ki Raat* (`ri1Ar5nEq4s`).

### 2026-12-12 — Library, Real Interaction Toggles, Genre/Search Filters, Admin Studio & Deployment Config

- **User Library & Real Interaction Toggles (`main.py`, `schemas.py`, `static/index.html`)**:
  - Added `DELETE /interactions?clip_id=...&action=...` so users can genuinely unlike or unsave clips.
  - Added `GET /me/library` returning a user's saved/liked clips in reverse chronological order with `liked` and `saved` flags.
  - Included `liked` and `saved` booleans in `/feed` and `/feed/personalized` items so UI buttons stay accurate when navigating back (`Prev`) or replaying clips.
  - Added the **My Library** modal (`Saved` and `Liked` tabs) with one-click playback and removal, and fixed `slideReel("next")` so liked/saved/completed clips are not penalized with a `skip`.
- **Genre Filtering, Search & Watch-Again Loop (`main.py`, `static/index.html`)**:
  - Added `GET /genres`, case-insensitive `genre` and `q` (search) filters to both `/feed` and `/feed/personalized`, and `include_seen=true` support on `/feed/personalized`.
  - Added a scrollable genre chip bar, debounced search input, and **Watch Again (All Clips)** / **Clear Filters** recovery actions on the empty state.
- **Admin Studio, Async Ingestion & Audio Cleanup (`main.py`, `models.py`, `ingestion/ingest_song.py`, `static/index.html`)**:
  - Added `PATCH /songs/{song_id}`, `DELETE /songs/{song_id}` (with safe cascade cleanup of interactions & clips), and `clips_count` on `GET /api/songs`.
  - Added `POST /songs/ingest/async` + `GET /songs/ingest/jobs/{job_id}` backed by `BackgroundTasks` so slow Whisper/LLM ingestion jobs no longer block or time out HTTP requests.
  - Updated `ingest_song` to clean up temporary auto-downloaded `.mp3`/`.wav` files in `finally:` and removed leftover audio files from the repo root.
- **Deployment Readiness (`main.py`, `requirements.txt`, `Procfile`, `render.yaml`, `.env.example`)**:
  - Added `GET /health` (DB connectivity check), `CORSMiddleware`, `requirements.txt`, `Procfile`, `render.yaml`, and `.env.example`.
- **Tests**: 47 tests pass (`venv\Scripts\python.exe -u -m unittest discover -s . -p "test_*.py" -v`).

### 2026-11-16 — Interactive Timeline Scrubber & Seek Controls

- **Timeline Scrubber (`static/index.html`)**:
  - Replaced the passive 4px progress line with an interactive `.progress-container` (28px touch/click target) and animated `.progress-thumb`.
  - Added pointer event tracking (`pointerdown`, `pointermove`, `pointerup`, `pointercancel`) with pointer capture so users can click or drag horizontally along the progress bar to scrub backward and forward through the clip.
  - Added real-time timer update (`#clip-timer`) and filled bar update during scrubbing for zero-latency visual feedback.
  - Added keyboard `ArrowRight` (+3s forward) and `ArrowLeft` (-3s backward) seeking shortcuts.
  - Stopped event propagation on the scrubber so horizontal seeking does not conflict with vertical reel swiping.

### 2026-11-16 — Instagram Reels / TikTok Touchpad Swiping & Vertical Scroll

- **Touchpad & Touch Gestures (`static/index.html`)**:
  - Implemented a dedicated `#gesture-surface` overlay sitting at `z-index: 22` directly above the YouTube iframe to prevent the cross-origin iframe from swallowing touchpad scroll and drag events.
  - Added physical pointer drag (`pointerdown`, `pointermove`, `pointerup`, `pointercancel`) so clips follow mouse/touchpad drag with real-time `translateY` offset and rubber-band boundary resistance.
  - Added two-finger touchpad `wheel` scroll listener with accumulator and threshold `28px` to seamlessly slide between candidate clips on laptop touchpads.
  - Implemented Instagram Reels card sliding transitions: current clip slides up/down out of view, and incoming clip slides in smoothly from opposite edge with layout reflow.
  - Added Instagram double-tap heart burst animation with floating heart and automatic like interaction.
  - Added single-tap play/pause toggle with animated center pulse feedback.
  - Added `Prev` button and keyboard navigation (Arrow Up / Arrow Down / Page Up / Page Down).
  - Added subtle swipe & scroll guidance badge.


### 2026-11-11 — Re-ingested six songs into the reset database (data only, no code change)

- Removed the leftover test rows (4 songs, 4 clips, 3 users, 5 interactions).
- Ingested the six songs with cached transcripts; 18 clips saved. First live Groq run of the new pipeline.
  Titles/artists came from YouTube; genres were assigned by hand and should be checked.

  | YouTube ID | Title | Artist | Genre | Clips |
  |---|---|---|---|---|
  | `-8C_2BBVWk8` | Zara Sa | KK | bollywood | 4 |
  | `FxGvi8O3mxM` | Fandry Song | Ajay-Atul | marathi | 1 |
  | `crOA1iriypE` | Har Kisi Ko Nahi Milta | Arijit Singh, Neeti Mohan | bollywood | 3 |
  | `mWRsgZuwf_8` | Demons | Imagine Dragons | rock | 4 |
  | `ri1Ar5nEq4s` | Aaj Ki Raat | Sachin-Jigar, Madhubanti Bagchi, Divya Kumar | bollywood | 3 |
  | `wqaF_so8RJs` | Mere Nishan | Mohammed | (none) | 3 |

- Problems seen in this run (not fixed):
  - Groq often returns clips shorter than asked. Several were rejected as under 25 s
    (Fandry Song kept 1 of 4, Mere Nishan kept 1 of 3) and several kept clips are 25–29 s.
  - Aaj Ki Raat has a clip ending at 285 s but the video is 278 s long. Without an audio file
    the song length is unknown, so the end is not clamped.
  - Demons has two clips that overlap by 5 s (12–40 and 35–71).
- No users exist yet: register, then `python make_admin.py <username>`.

### 2026-11-11 — Admin role for song creation

- `models.py`: new `is_admin` column on `users` (false by default).
- `auth.py`: new `get_current_admin` dependency; non-admins get 403 "Admin access required".
- `main.py`: `POST /songs` now requires an admin.
- New `make_admin.py`: `python make_admin.py <username>` grants admin, `--revoke` removes it.
  Registration can never grant it.
- Local database: ran `ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE`.
  Any other copy of the database (a teammate's, a server) needs the same statement, because
  there are no migrations yet.
- Tests: 33 pass, 1 new plus the song-creation test extended.
- Not covered: the ingestion CLI writes to the database directly and is not behind the admin check.

### 2026-11-11 — Clip length changed to 30–60 s (Tanmay's decision)

- `ingestion/settings.py`: target 30–60 s, accepted 25–65 s (5 s tolerance so a complete
  section is not rejected for being slightly outside). Audio windows now target 45 s.
- Two candidates sharing 15 s or more count as the same section (was 12 s).
- Tests updated to the new lengths; 32 pass.
- The entry below says 20–30 s; this entry replaces that.

### 2026-11-11 — Backend fixes (branch `fix/backend-pipeline-and-feed`)

**Incident: the local database was reset by the test suite.**
Running the whole suite with `python -m unittest` made `test_collaborative_feed.py` drop and
recreate every table in the real `demoshorts_db` (it reused the application's database
connection, which pointed at PostgreSQL once another test file had been loaded first).
The database now holds only that test's sample rows (3 users without names, 4 sample songs,
4 clips, 5 interactions). Anything stored before is gone and must be re-ingested / re-registered.
Fixed so it cannot happen again: every test file now forces in-memory SQLite before importing
project code, and that test uses its own private engine.

**Setup**
- `database.py`: no password in code any more. `DATABASE_URL` is read from `.env`
  (the same value was added to `.env`); the app stops with a clear message if it is missing.
  The old password is still visible in git history.
- `.gitignore`: added `transcript_cache/`. The six `*_transcript.txt` files moved from the repo
  root into `transcript_cache/` and are no longer tracked by git (still on disk).

**Ingestion pipeline**
- New `ingestion/settings.py`: one place for clip rules. Target 20–30 s, accepted 15–35 s,
  at most 5 clips per song. The prompt, validator and pipeline all read from it.
- Whisper fallback is now used: `ingest_song` calls `get_transcript_with_fallback`
  (cache, then YouTube captions, then Whisper). `--no-whisper` turns it off. Model is `small`.
  Whisper is imported only when needed; yt-dlp is run through the venv's Python.
- Captions: prefers human-written captions over auto-generated ones.
- Audio analysis also runs when `<video_id>.mp3` already exists in the project folder
  (e.g. downloaded by the Whisper fallback), not only with `--audio`.
- `audio_analysis/analyzer.py`: `load_audio_features` converts and loads the audio once
  (it was done three times per song); removed the old demo script at the bottom and the
  unused matplotlib import.
- `ingestion/candidate_merger.py` rewritten, lyrics-first: when a Groq clip and an audio window
  cover the same section, the Groq start/end are kept and the clip is tagged `both`. Energy is
  used only to rank. If a song has more than 5 candidates, keep `both`, then `groq`, then
  `audio`, louder first.
- Removed `clip_selection/` (old 30–60 s selector, superseded by `ingestion/llm.py`).

**API (`main.py`, `schemas.py`)**
- `/feed/personalized`: every unseen clip is now a candidate, so a new user gets a feed
  (clip order) instead of an empty list. Scored clips come first, disliked genres last.
- `POST /interactions`: repeating the same action on the same clip returns the existing record.
- New interaction `save` (scored like `like`).
- `POST /songs` now needs a login. Any logged-in user can add a song; there is no admin role yet.
- Removed broken `POST /api/songs`; fixed `GET /api/songs` (it failed as soon as a song existed).

**Tests**: 32 pass (`venv\Scripts\python.exe -m unittest`), 8 new. They use SQLite only.
Also checked by hand: audio analysis and merging on a real local mp3; the app imports and
connects with the `.env` settings.
**Not run**: a real Groq call, a real Whisper transcription, a live YouTube caption fetch.

### 2026-11-16 — Batch ingestion verification, make_admin creation support, live server launch & Reels navigation

- **Instagram Reels / Shorts Vertical Gestures**: Added smooth vertical swipe and mouse-wheel scrolling to the web player (`static/index.html`):
  - Scroll down / swipe up moves to the next clip with slide-up transition animation.
  - Scroll up / swipe down moves to the previous clip with slide-down transition animation.
  - Added dedicated `Prev` (`⏮️`) button in the action sidebar.
  - Added keyboard navigation (`ArrowDown` / `PageDown` for next, `ArrowUp` / `PageUp` for prev, `Space` for play/pause).
- **Batch Ingestion Execution**: Ran `ingestion/batch_ingest.py` on `sample_songs.csv`. Ingestion pipeline confirmed 18 clips across 6 songs (Imagine Dragons, KK, Ajay-Atul, Arijit Singh, Sachin-Jigar, Mohammed) correctly populated in PostgreSQL without redundant LLM token consumption.
- **Admin Management CLI**: Enhanced `make_admin.py` with `--password` option allowing direct creation of admin users without requiring prior manual API registration.
- **Tests**: Added tests in `test_auth.py` verifying admin creation, promotion, and revocation. 43 tests pass across the repository.
- **Server Deployment**: FastAPI server running live at `http://127.0.0.1:8000` serving the vertical short-form video player and personalized feed API.

### 2026-11-15 — Backend features, admin ingestion API, metadata extraction, database constraints & migrations

**Authentication & User Profile**
- Added `GET /auth/me` endpoint in `main.py` protected by `auth.get_current_user`. Returns user ID, username, and admin status (`schemas.UserProfileResponse`).
- Added tests in `test_auth_endpoints.py` covering authenticated profile fetch and 401 on missing/invalid token.

**Database & Integrity**
- Added `UniqueConstraint("user_id", "clip_id", "action", name="uq_interaction_user_clip_action")` to `models.Interaction`.
- Initialized Alembic migrations (`alembic init alembic`), configured `alembic/env.py` to auto-load `.env`, `models.Base.metadata`, and enabled `compare_type=True`.
- Autogenerated and applied initial migration (`63c551151221_initial_schema_with_admin_and_constraints`) enforcing the interaction constraint in PostgreSQL.
- Converted `models.Clip.start_time` and `models.Clip.end_time` from integer seconds to `Float` columns for sub-second beat alignment and snapping precision.
- Autogenerated and applied migration `1b24c02b4552_change_clip_timestamps_to_float` modifying columns in PostgreSQL.
- Added database-level duplicate interaction test in `test_protected_endpoints.py` verifying `IntegrityError`.

**Ingestion, Beat Snapping & Batch Processing**
- Added `fetch_video_metadata` in `ingestion/transcript.py` using `yt-dlp --dump-json --skip-download` to extract song title, artist/channel name, and total duration.
- Updated `ingestion/ingest_song.py` to auto-populate title and artist when not manually specified, and to clamp candidate clip durations to the true song length.
- Updated `audio_analysis/analyzer.py` and `ingestion/candidate_merger.py` to preserve sub-second float precision (e.g. 2 decimal places) for refined beat snapping boundaries instead of truncating to integers.
- Created `ingestion/batch_ingest.py` supporting bulk ingestion from CSV (with flexible column headers) or plain TXT files with polite rate-limiting, progress indicators, non-blocking failure recovery, and aggregated reporting.
- Created `sample_songs.csv` pre-populated with YouTube IDs from the cached transcripts for easy batch testing.
- Added admin-protected `POST /songs/ingest` endpoint in `main.py` using `auth.get_current_admin`. Accepts YouTube URL, optional genre, title, artist, audio file, and whisper toggle; returns detailed ingestion and clip summary (`schemas.SongIngestResponse`).
- Built an interactive, mobile-responsive vertical web player at `static/index.html` served at `GET /`:
  - Official YouTube IFrame Player API embedding with automatic start/end timestamp precision looping.
  - Full interaction controls: Like, Save, Replay, Skip, and automatic watch completion dispatch.
  - JWT Authentication modal (Register, Login, current user display, and admin ingestion drawer).
  - Cursor-based infinite scroll / pagination loading `GET /feed/personalized` (or candidate fallback).
- Added permissions, execution, and frontend endpoint tests in `test_protected_endpoints.py`.
- Added tests in `test_ingestion.py` verifying metadata extraction, clip duration clamping, sub-second float candidate validation & persistence, and CSV/TXT batch ingestion with error isolation.

**Tests**: 42 pass (`venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"`).

### 2026-11-11 — Review of the project, no code changed

- Read every source file except the tests and compared the code with the project write-up.
- Created branch `fix/backend-pipeline-and-feed` from `main`.
- Added this file.

## Still to do

### Needs a decision from Tanmay

- **Playback.** Clips are YouTube IDs plus timestamps, so playback means the visible YouTube
  embed with start/end times. An audio-only feed from YouTube sources is not allowed by
  YouTube's terms. Alternative: host audio we have rights to (e.g. Creative Commons catalogues).

### Follow-ups

- **Re-ingest songs** into a fresh database using `sample_songs.csv`.
- **Make yourself admin**: register a user, then run `python make_admin.py <username>`.
- Externalize background ingestion jobs from FastAPI `BackgroundTasks` to a dedicated Celery/RQ worker if scaling to multiple app replicas.

### Write-up corrections

- Personalized feed (genre + collaborative scoring) and cursor pagination on both feeds are
  implemented; the write-up lists them as planned.
- The LLM sees only the transcript, not audio features.
- Clip length, Whisper model and the interaction list should match the entries above.
