# DemoShorts — Short-Form Music Discovery Platform

DemoShorts is a vertical, Reels-style music discovery web application built with **FastAPI**, **PostgreSQL**, **SQLAlchemy**, **Redis**, and an automated **Groq LLM + Whisper + Librosa** clip-extraction pipeline.

Instead of manually timestamping song highlights, DemoShorts ingests full-length YouTube tracks, extracts 30–60 second hook/chorus clips, serves them in a diversified vertical feed with touchpad/swipe gestures, and personalizes recommendations using hybrid content-based and collaborative filtering.

---

## Key Features

- **Automated Clip Ingestion Pipeline (`ingestion/`)**
  - Extracts YouTube video metadata (`yt-dlp`) and timestamped lyrics via `youtube-transcript-api` (preferring human captions), falling back to `faster-whisper` (`small` model) speech-to-text when captions are unavailable.
  - Uses **Groq LLM** reasoning (`llama-3.1-8b-instant` / configurable model) with strict token/JSON validation to identify meaningful **30–60 second segments** (`25–65s` tolerance).
  - Runs **Librosa** RMS energy & beat-snapping analysis when audio is available, then merges, deduplicates, and ranks candidates (`both` > `groq` > `audio`).
  - Supports both synchronous (`POST /songs/ingest`), asynchronous background jobs (`POST /songs/ingest/async` + job polling), and CSV/TXT batch ingestion (`ingestion/batch_ingest.py`).
- **Hybrid Recommendation Engine (`main.py`)**
  - **Content-Based Filtering**: Weighted affinity scores across both **genre** (`like/save: +3, replay/complete: +2, skip: -3`) and **artist** (`like/save: +2, replay/complete: +1, skip: -2`).
  - **Collaborative Filtering**: Computes user-item overlap similarity against peers sharing positive interactions (`like`, `save`, `replay`, `complete`).
  - **Song Diversification & Cursor Pagination**: `diversify=true` uses SQL `ROW_NUMBER() OVER (PARTITION BY song_id ORDER BY id)` with keyset cursor pagination so different songs interleave without repeating consecutively.
- **Redis Caching with Graceful Fallback (`cache.py`)**
  - Caches public feeds, personalized feeds, user libraries, genre lists, and song catalogs in Redis (`REDIS_URL`), with automatic prefix invalidation on interactions and catalog updates, and a thread-safe in-memory TTL fallback when Redis is unavailable.
- **Interactive Vertical Web Player (`static/index.html`)**
  - Two-finger touchpad vertical scroll, touch/pointer drag transitions, double-tap heart burst likes, interactive timeline scrubbing, keyboard navigation, genre chips, search, **My Library** (Saved/Liked), and an **Admin Studio** to ingest, edit, and delete songs.
- **JWT Authentication & Admin RBAC (`auth.py`, `make_admin.py`)**
  - Bcrypt password hashing, HS256 JWT bearer authentication, and database-enforced unique interaction constraints (`uq_interaction_user_clip_action`).

---

## Architecture

```text
+--------------------+      HTTP / JSON       +-------------------------------+
|  Vertical Web UI   | <--------------------> |        FastAPI (main.py)      |
| (static/index.html)|                        |  Auth | Feed | Library | Admin |
+--------------------+                        +-------+-----------+-----------+
                                                      |           |
                             +------------------------+           +--------------------+
                             v                                                         v
              +-----------------------------+                           +-----------------------------+
              |   Redis Cache (cache.py)    |                           | PostgreSQL + SQLAlchemy     |
              | Feed, Library & Genre TTLs  |                           | Alembic Migrations (alembic)|
              +-----------------------------+                           +-----------------------------+
                                                                                       ^
                                                                                       |
              +------------------------------------------------------------------------+
              |                Automated Clip Ingestion Pipeline (ingestion/)
              |  yt-dlp Metadata -> Captions / Whisper -> Groq LLM + Librosa -> Merge & Save
              +------------------------------------------------------------------------+
```

---

## API Endpoints

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/` | Public | Serves the vertical Reels discovery player |
| `GET` | `/health` | Public | Database & cache health status |
| `POST` | `/auth/register` | Public | Register a new user account |
| `POST` | `/auth/login` | Public | Authenticate and receive a JWT bearer token |
| `GET` | `/auth/me` | User | Fetch current user profile and admin status |
| `GET` | `/genres` | Public | List available song genres (cached) |
| `GET` | `/feed` | Public | Cursor-paginated clip feed (`genre`, `q`, `diversify`) |
| `GET` | `/feed/personalized` | User | Hybrid personalized feed (`include_seen`, `diversify`, `genre`, `q`) |
| `POST` | `/interactions` | User | Record `like`, `save`, `replay`, `complete`, or `skip` (idempotent) |
| `DELETE` | `/interactions` | User | Remove a `like` or `save` interaction |
| `GET` | `/me/library` | User | Fetch user's Saved or Liked clips |
| `GET` | `/api/songs` | Public | List ingested songs with clip counts |
| `POST` | `/songs` | Admin | Manually create a song record |
| `PATCH` | `/songs/{song_id}` | Admin | Update song title, artist, or genre |
| `DELETE` | `/songs/{song_id}` | Admin | Delete song and cascade clips/interactions |
| `POST` | `/songs/ingest` | Admin | Synchronously ingest a song from YouTube URL/ID |
| `POST` | `/songs/ingest/async` | Admin | Queue background song ingestion job (`202 Accepted`) |
| `GET` | `/songs/ingest/jobs/{job_id}` | Admin | Poll background ingestion job status |

---

## Local Setup

### 1. Prerequisites
- Python 3.11+
- PostgreSQL
- `ffmpeg` on system PATH (required for Whisper fallback & Librosa `.wav` conversion)
- Optional: Redis (falls back to an in-memory TTL cache if `REDIS_URL` is omitted)

### 2. Configure Environment

```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
```

Update `.env` with your PostgreSQL `DATABASE_URL`, `JWT_SECRET_KEY`, `GROQ_API_KEY`, and optional `REDIS_URL`.

### 3. Run Database Migrations & Seed Songs

```bash
alembic upgrade head
python ingestion/batch_ingest.py sample_songs.csv
```

Grant admin privileges to a user:

```bash
python make_admin.py <username> --password <password>
```

### 4. Start the Server

```bash
uvicorn main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser.

---

## Docker Setup (App + PostgreSQL + Redis)

```bash
cp .env.example .env
# Set JWT_SECRET_KEY and GROQ_API_KEY in .env
docker compose up --build
```

---

## Running Tests

```bash
python -m unittest discover -s . -p "test_*.py" -v
```
