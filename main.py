import os
import threading
import uuid
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from sqlalchemy import case, func, literal, or_, select, text
from sqlalchemy.orm import Session, sessionmaker

import auth
import cache
import models
import schemas
from database import engine, SessionLocal, get_db


# Create database tables
models.Base.metadata.create_all(bind=engine)

app = FastAPI(title="DemoShorts API")

cors_origins_env = os.getenv("CORS_ORIGINS", "*")
cors_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

POSITIVE_ACTIONS = ("like", "save", "replay", "complete")

_ingest_jobs: dict[str, dict] = {}
_ingest_jobs_lock = threading.Lock()


def _run_ingest_job(job_id: str, req: schemas.SongIngestRequest, bind) -> None:
    """Executes song ingestion in a background thread and updates job status."""
    from ingestion.ingest_song import ingest_song

    with _ingest_jobs_lock:
        _ingest_jobs[job_id]["status"] = "running"

    JobSession = sessionmaker(autocommit=False, autoflush=False, bind=bind)
    db = JobSession()
    try:
        result = ingest_song(
            youtube_url_or_id=req.url,
            title=req.title,
            artist=req.artist,
            genre=req.genre,
            use_whisper=req.use_whisper,
            db=db,
        )
        with _ingest_jobs_lock:
            _ingest_jobs[job_id]["status"] = "completed"
            _ingest_jobs[job_id]["result"] = result
        cache.invalidate_catalog_caches()
    except Exception as exc:
        with _ingest_jobs_lock:
            _ingest_jobs[job_id]["status"] = "failed"
            _ingest_jobs[job_id]["error"] = str(exc)
    finally:
        db.close()


def _serialize_clip_item(
    clip: models.Clip,
    song: models.Song,
    liked: bool = False,
    saved: bool = False,
) -> dict:
    """Builds a consistent feed/library clip payload."""
    return {
        "clip_id": clip.id,
        "song_id": clip.song_id,
        "title": song.title,
        "artist": song.artist,
        "youtube_id": song.youtube_id,
        "start_time": clip.start_time,
        "end_time": clip.end_time,
        "genre": song.genre,
        "liked": liked,
        "saved": saved,
    }


def _get_user_like_save_map(
    db: Session,
    user_id: int,
    clip_ids: list[int],
) -> dict[int, dict[str, bool]]:
    """Returns per-clip liked/saved flags for the given user."""
    if not clip_ids:
        return {}
    rows = (
        db.query(models.Interaction.clip_id, models.Interaction.action)
        .filter(
            models.Interaction.user_id == user_id,
            models.Interaction.clip_id.in_(clip_ids),
            models.Interaction.action.in_(("like", "save")),
        )
        .all()
    )
    flags: dict[int, dict[str, bool]] = {}
    for cid, act in rows:
        entry = flags.setdefault(cid, {"like": False, "save": False})
        entry[act] = True
    return flags


def _apply_song_filters(query, genre: str | None = None, q: str | None = None):
    """Applies optional case-insensitive genre and search filters on Song."""
    if genre is not None and isinstance(genre, str) and genre.strip():
        query = query.filter(func.lower(models.Song.genre) == genre.strip().lower())
    if q is not None and isinstance(q, str) and q.strip():
        pattern = f"%{q.strip().lower()}%"
        query = query.filter(
            or_(
                func.lower(models.Song.title).like(pattern),
                func.lower(models.Song.artist).like(pattern),
                func.lower(func.coalesce(models.Song.genre, "")).like(pattern),
            )
        )
    return query


# Frontend player endpoint
@app.get("/", response_class=HTMLResponse)
def index():
    html_file = STATIC_DIR / "index.html"
    if html_file.is_file():
        return HTMLResponse(content=html_file.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>DemoShorts API is running</h1>")


# Test & Health endpoints
@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return {
        "status": "ok",
        "database": "connected",
        "cache": cache.cache_backend_name(),
    }


@app.get("/api/test")
def say_hello():
    return {
        "message": "Hello from FastAPI! The Python server is running in the cs code as backend."
    }


# Authentication endpoints
@app.post("/auth/register", response_model=schemas.UserRegisterResponse, status_code=201)
def register(
    user_data: schemas.UserRegisterRequest,
    db: Session = Depends(get_db),
):
    existing_user = (
        db.query(models.User)
        .filter(models.User.username == user_data.username)
        .first()
    )
    if existing_user is not None:
        raise HTTPException(status_code=409, detail="Username already exists")

    db_user = models.User(
        username=user_data.username,
        hashed_password=auth.hash_password(user_data.password),
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user


@app.post("/auth/login", response_model=schemas.TokenResponse)
def login(
    login_data: schemas.UserLoginRequest,
    db: Session = Depends(get_db),
):
    user = (
        db.query(models.User)
        .filter(models.User.username == login_data.username)
        .first()
    )
    if user is None or not auth.verify_password(
        login_data.password, user.hashed_password or ""
    ):
        raise HTTPException(
            status_code=401, detail="Invalid username or password"
        )

    access_token = auth.create_access_token(
        data={"sub": str(user.id), "username": user.username}
    )
    return schemas.TokenResponse(access_token=access_token, token_type="bearer")


@app.get("/auth/me", response_model=schemas.UserProfileResponse)
def get_current_user_profile(
    current_user: models.User = Depends(auth.get_current_user),
):
    return current_user


# GET: Get all songs
@app.get("/api/songs", response_model=list[schemas.SongListResponse])
def get_songs(db: Session = Depends(get_db)):
    cached = cache.cache_get_json("songs:list")
    if cached is not None:
        return [schemas.SongListResponse(**s) for s in cached]

    rows = (
        db.query(models.Song, func.count(models.Clip.id).label("clips_count"))
        .outerjoin(models.Clip, models.Clip.song_id == models.Song.id)
        .group_by(models.Song.id)
        .order_by(models.Song.id)
        .all()
    )
    items = [
        {
            "id": song.id,
            "youtube_id": song.youtube_id,
            "title": song.title,
            "artist": song.artist,
            "genre": song.genre,
            "clips_count": clips_count,
        }
        for song, clips_count in rows
    ]
    cache.cache_set_json("songs:list", items, ttl_seconds=120)
    return [schemas.SongListResponse(**s) for s in items]


@app.post("/songs", response_model=schemas.SongCreateResponse)
def create_song(
    song: schemas.SongCreateRequest,
    current_admin: models.User = Depends(auth.get_current_admin),
    db: Session = Depends(get_db),
):
    existing_song = (
        db.query(models.Song)
        .filter(models.Song.youtube_id == song.youtube_id)
        .first()
    )
    if existing_song is not None:
        raise HTTPException(status_code=409, detail="YouTube ID already exists")

    db_song = models.Song(**song.model_dump())
    db.add(db_song)
    db.commit()
    db.refresh(db_song)
    cache.invalidate_catalog_caches()
    return db_song


@app.patch("/songs/{song_id}", response_model=schemas.SongListResponse)
def update_song(
    song_id: int,
    payload: schemas.SongUpdateRequest,
    current_admin: models.User = Depends(auth.get_current_admin),
    db: Session = Depends(get_db),
):
    song = db.query(models.Song).filter(models.Song.id == song_id).first()
    if song is None:
        raise HTTPException(status_code=404, detail="Song not found")

    if payload.title is not None and payload.title.strip():
        song.title = payload.title.strip()
    if payload.artist is not None and payload.artist.strip():
        song.artist = payload.artist.strip()
    if payload.genre is not None:
        cleaned_genre = payload.genre.strip()
        song.genre = cleaned_genre if cleaned_genre else None

    db.commit()
    db.refresh(song)
    cache.invalidate_catalog_caches()
    clips_count = (
        db.query(func.count(models.Clip.id))
        .filter(models.Clip.song_id == song.id)
        .scalar()
        or 0
    )
    return schemas.SongListResponse(
        id=song.id,
        youtube_id=song.youtube_id,
        title=song.title,
        artist=song.artist,
        genre=song.genre,
        clips_count=clips_count,
    )


@app.delete("/songs/{song_id}", response_model=schemas.SongDeleteResponse)
def delete_song(
    song_id: int,
    current_admin: models.User = Depends(auth.get_current_admin),
    db: Session = Depends(get_db),
):
    song = db.query(models.Song).filter(models.Song.id == song_id).first()
    if song is None:
        raise HTTPException(status_code=404, detail="Song not found")

    clip_ids = [
        cid
        for (cid,) in db.query(models.Clip.id).filter(models.Clip.song_id == song_id).all()
    ]
    if clip_ids:
        db.query(models.Interaction).filter(
            models.Interaction.clip_id.in_(clip_ids)
        ).delete(synchronize_session=False)

    db.delete(song)
    db.commit()
    cache.invalidate_catalog_caches()
    return {"deleted": True, "song_id": song_id}


@app.post("/songs/ingest", response_model=schemas.SongIngestResponse)
def ingest_song_endpoint(
    req: schemas.SongIngestRequest,
    current_admin: models.User = Depends(auth.get_current_admin),
    db: Session = Depends(get_db),
):
    from ingestion.ingest_song import ingest_song

    try:
        result = ingest_song(
            youtube_url_or_id=req.url,
            title=req.title,
            artist=req.artist,
            genre=req.genre,
            use_whisper=req.use_whisper,
            db=db,
        )
        cache.invalidate_catalog_caches()
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {e}")


@app.post(
    "/songs/ingest/async",
    response_model=schemas.AsyncIngestJobResponse,
    status_code=202,
)
def ingest_song_async_endpoint(
    req: schemas.SongIngestRequest,
    background_tasks: BackgroundTasks,
    current_admin: models.User = Depends(auth.get_current_admin),
    db: Session = Depends(get_db),
):
    job_id = uuid.uuid4().hex
    with _ingest_jobs_lock:
        _ingest_jobs[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "result": None,
            "error": None,
        }
    background_tasks.add_task(_run_ingest_job, job_id, req, db.get_bind())
    return _ingest_jobs[job_id]


@app.get(
    "/songs/ingest/jobs/{job_id}",
    response_model=schemas.AsyncIngestJobResponse,
)
def get_ingest_job_status(
    job_id: str,
    current_admin: models.User = Depends(auth.get_current_admin),
):
    with _ingest_jobs_lock:
        job = _ingest_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Ingest job not found")
    return job


@app.get("/songs/{song_id}/clips")
def get_song_clips(song_id: int, db: Session = Depends(get_db)):

    song = (
        db.query(models.Song)
        .filter(models.Song.id == song_id)
        .first()
    )

    if song is None:
        raise HTTPException(
            status_code=404,
            detail="Song not found"
        )

    clips = (
        db.query(models.Clip)
        .filter(models.Clip.song_id == song_id)
        .all()
    )

    return [
        {
            "id": clip.id,
            "song_id": clip.song_id,
            "start_time": clip.start_time,
            "end_time": clip.end_time
        }
        for clip in clips
    ]


@app.get("/genres")
def get_genres(db: Session = Depends(get_db)):
    cached = cache.cache_get_json("genres:all")
    if cached is not None:
        return cached

    rows = (
        db.query(models.Song.genre)
        .filter(models.Song.genre.isnot(None), models.Song.genre != "")
        .distinct()
        .all()
    )
    genres = sorted({g.strip() for (g,) in rows if g and g.strip()}, key=str.lower)
    payload = {"genres": genres}
    cache.cache_set_json("genres:all", payload, ttl_seconds=120)
    return payload


@app.get("/feed")
def get_feed(
    limit: int = Query(default=10, ge=1, le=20),
    cursor: str | None = Query(default=None),
    genre: str | None = Query(default=None),
    q: str | None = Query(default=None),
    diversify: bool = False,
    db: Session = Depends(get_db),
):
    cache_key = (
        f"feed:public:{limit}:{cursor or ''}:{(genre or '').strip().lower()}:"
        f"{(q or '').strip().lower()}:{int(bool(diversify))}"
    )
    cached = cache.cache_get_json(cache_key)
    if cached is not None:
        return cached

    if diversify:
        ranked_clips = (
            db.query(
                models.Clip.id.label("clip_id"),
                func.row_number()
                .over(partition_by=models.Clip.song_id, order_by=models.Clip.id)
                .label("song_rank"),
            )
            .subquery()
        )
        query = (
            db.query(models.Clip, models.Song, ranked_clips.c.song_rank)
            .join(models.Song, models.Clip.song_id == models.Song.id)
            .join(ranked_clips, models.Clip.id == ranked_clips.c.clip_id)
            .order_by(ranked_clips.c.song_rank, models.Clip.id)
        )
        query = _apply_song_filters(query, genre=genre, q=q)

        if cursor is not None and isinstance(cursor, str):
            try:
                c_rank, c_id = map(int, cursor.split(":", 1))
            except ValueError as error:
                raise HTTPException(status_code=422, detail="Invalid cursor") from error
            query = query.filter(
                or_(
                    ranked_clips.c.song_rank > c_rank,
                    (ranked_clips.c.song_rank == c_rank) & (models.Clip.id > c_id),
                )
            )

        rows = query.limit(limit + 1).all()
        has_next_page = len(rows) > limit
        rows = rows[:limit]

        items = [_serialize_clip_item(clip, song) for clip, song, _rank in rows]
        payload = {
            "items": items,
            "next_cursor": f"{rows[-1][2]}:{rows[-1][0].id}" if has_next_page else None,
        }
        cache.cache_set_json(cache_key, payload, ttl_seconds=60)
        return payload

    query = (
        db.query(models.Clip, models.Song)
        .join(models.Song, models.Clip.song_id == models.Song.id)
        .order_by(models.Clip.id)
    )

    query = _apply_song_filters(query, genre=genre, q=q)

    if cursor is not None:
        try:
            cursor_int = int(cursor)
        except ValueError as error:
            raise HTTPException(status_code=422, detail="Invalid cursor") from error
        if cursor_int < 1:
            raise HTTPException(status_code=422, detail="Invalid cursor")
        query = query.filter(models.Clip.id > cursor_int)

    feed_items = query.limit(limit + 1).all()
    has_next_page = len(feed_items) > limit
    feed_items = feed_items[:limit]

    items = [
        _serialize_clip_item(clip, song)
        for clip, song in feed_items
    ]

    payload = {
        "items": items,
        "next_cursor": items[-1]["clip_id"] if has_next_page else None,
    }
    cache.cache_set_json(cache_key, payload, ttl_seconds=60)
    return payload


@app.post("/interactions", response_model=schemas.InteractionResponse)
def create_interaction(
    interaction: schemas.InteractionCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    clip = db.query(models.Clip).filter(models.Clip.id == interaction.clip_id).first()
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found")

    # Repeating the same action on the same clip returns the existing record,
    # so repeat likes/replays cannot inflate recommendation scores.
    existing = (
        db.query(models.Interaction)
        .filter(
            models.Interaction.user_id == current_user.id,
            models.Interaction.clip_id == interaction.clip_id,
            models.Interaction.action == interaction.action,
        )
        .first()
    )
    if existing is not None:
        return existing

    db_interaction = models.Interaction(
        user_id=current_user.id,
        clip_id=interaction.clip_id,
        action=interaction.action,
    )
    db.add(db_interaction)
    db.commit()
    db.refresh(db_interaction)
    cache.invalidate_user_caches(current_user.id)
    return db_interaction


@app.delete("/interactions", response_model=schemas.InteractionDeleteResponse)
def delete_interaction(
    clip_id: int = Query(...),
    action: schemas.InteractionAction = Query(...),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    deleted_count = (
        db.query(models.Interaction)
        .filter(
            models.Interaction.user_id == current_user.id,
            models.Interaction.clip_id == clip_id,
            models.Interaction.action == action,
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    cache.invalidate_user_caches(current_user.id)
    return {
        "deleted": deleted_count > 0,
        "clip_id": clip_id,
        "action": action,
    }


@app.get("/me/library")
def get_user_library(
    action: Literal["like", "save"] | None = Query(default=None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    cache_key = f"library:user:{current_user.id}:{action or 'all'}"
    cached = cache.cache_get_json(cache_key)
    if cached is not None:
        return cached

    target_actions = (action,) if action is not None else ("like", "save")
    rows = (
        db.query(models.Interaction, models.Clip, models.Song)
        .join(models.Clip, models.Interaction.clip_id == models.Clip.id)
        .join(models.Song, models.Clip.song_id == models.Song.id)
        .filter(
            models.Interaction.user_id == current_user.id,
            models.Interaction.action.in_(target_actions),
        )
        .order_by(models.Interaction.created_at.desc(), models.Interaction.id.desc())
        .all()
    )

    clip_ids = list(dict.fromkeys(clip.id for _inter, clip, _song in rows))
    flags = _get_user_like_save_map(db, current_user.id, clip_ids)

    seen_clips: set[int] = set()
    items = []
    for _inter, clip, song in rows:
        if clip.id in seen_clips:
            continue
        seen_clips.add(clip.id)
        clip_flags = flags.get(clip.id, {})
        items.append(
            _serialize_clip_item(
                clip,
                song,
                liked=clip_flags.get("like", False),
                saved=clip_flags.get("save", False),
            )
        )

    payload = {"items": items}
    cache.cache_set_json(cache_key, payload, ttl_seconds=60)
    return payload


@app.get("/feed/personalized")
def get_personalized_feed(
    limit: int = Query(default=10, ge=1, le=20),
    cursor: str | None = Query(default=None),
    genre: str | None = None,
    q: str | None = None,
    include_seen: bool = False,
    diversify: bool = False,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    user_id = current_user.id
    cache_key = (
        f"feed:user:{user_id}:{limit}:{cursor or ''}:{(genre or '').strip().lower()}:"
        f"{(q or '').strip().lower()}:{int(bool(include_seen))}:{int(bool(diversify))}"
    )
    cached = cache.cache_get_json(cache_key)
    if cached is not None:
        return cached

    action_score = case(
        (models.Interaction.action == "like", 3),
        (models.Interaction.action == "save", 3),
        (models.Interaction.action == "replay", 2),
        (models.Interaction.action == "complete", 2),
        (models.Interaction.action == "skip", -3),
        else_=0,
    )
    genre_scores = (
        db.query(
            models.Song.genre.label("genre"),
            func.sum(action_score).label("score"),
        )
        .join(models.Clip, models.Clip.song_id == models.Song.id)
        .join(
            models.Interaction,
            models.Interaction.clip_id == models.Clip.id,
        )
        .filter(
            models.Interaction.user_id == user_id,
            models.Song.genre.isnot(None),
        )
        .group_by(models.Song.genre)
        .subquery()
    )

    artist_action_score = case(
        (models.Interaction.action == "like", 2),
        (models.Interaction.action == "save", 2),
        (models.Interaction.action == "replay", 1),
        (models.Interaction.action == "complete", 1),
        (models.Interaction.action == "skip", -2),
        else_=0,
    )
    artist_scores = (
        db.query(
            func.lower(models.Song.artist).label("artist"),
            func.sum(artist_action_score).label("score"),
        )
        .join(models.Clip, models.Clip.song_id == models.Song.id)
        .join(
            models.Interaction,
            models.Interaction.clip_id == models.Clip.id,
        )
        .filter(
            models.Interaction.user_id == user_id,
            models.Song.artist.isnot(None),
        )
        .group_by(func.lower(models.Song.artist))
        .subquery()
    )

    current_positive_clip_ids = (
        select(models.Interaction.clip_id)
        .where(
            models.Interaction.user_id == user_id,
            models.Interaction.action.in_(POSITIVE_ACTIONS),
        )
    )
    similar_users = (
        db.query(
            models.Interaction.user_id.label("user_id"),
            func.count(func.distinct(models.Interaction.clip_id)).label(
                "similarity"
            ),
        )
        .filter(
            models.Interaction.user_id != user_id,
            models.Interaction.action.in_(POSITIVE_ACTIONS),
            models.Interaction.clip_id.in_(current_positive_clip_ids),
        )
        .group_by(models.Interaction.user_id)
        .subquery()
    )
    collaborative_action_score = case(
        (models.Interaction.action == "like", 3),
        (models.Interaction.action == "save", 3),
        (models.Interaction.action == "replay", 2),
        (models.Interaction.action == "complete", 2),
        else_=0,
    )
    collaborative_scores = (
        db.query(
            models.Interaction.clip_id.label("clip_id"),
            func.sum(
                collaborative_action_score * similar_users.c.similarity
            ).label("score"),
        )
        .join(
            similar_users,
            models.Interaction.user_id == similar_users.c.user_id,
        )
        .filter(
            models.Interaction.action.in_(POSITIVE_ACTIONS),
        )
        .group_by(models.Interaction.clip_id)
        .subquery()
    )

    total_score = (
        func.coalesce(genre_scores.c.score, literal(0))
        + func.coalesce(artist_scores.c.score, literal(0))
        + func.coalesce(collaborative_scores.c.score, literal(0))
    )

    ranked_clips = (
        db.query(
            models.Clip.id.label("clip_id"),
            func.row_number()
            .over(partition_by=models.Clip.song_id, order_by=models.Clip.id)
            .label("song_rank"),
        )
        .subquery()
    )

    if diversify:
        query = (
            db.query(
                models.Clip,
                models.Song,
                total_score.label("score"),
                ranked_clips.c.song_rank,
            )
            .join(models.Song, models.Clip.song_id == models.Song.id)
            .join(ranked_clips, models.Clip.id == ranked_clips.c.clip_id)
            .outerjoin(genre_scores, models.Song.genre == genre_scores.c.genre)
            .outerjoin(
                artist_scores,
                func.lower(models.Song.artist) == artist_scores.c.artist,
            )
            .outerjoin(
                collaborative_scores,
                models.Clip.id == collaborative_scores.c.clip_id,
            )
        )
    else:
        query = (
            db.query(
                models.Clip,
                models.Song,
                total_score.label("score"),
            )
            .join(models.Song, models.Clip.song_id == models.Song.id)
            .outerjoin(genre_scores, models.Song.genre == genre_scores.c.genre)
            .outerjoin(
                artist_scores,
                func.lower(models.Song.artist) == artist_scores.c.artist,
            )
            .outerjoin(
                collaborative_scores,
                models.Clip.id == collaborative_scores.c.clip_id,
            )
        )

    if not include_seen:
        interacted_clip_ids = (
            db.query(models.Interaction.clip_id)
            .filter(models.Interaction.user_id == user_id)
        )
        # Every unseen clip is a candidate. Clips with no genre or collaborative
        # signal score 0, so a new user still gets a feed (in clip order) and an
        # established user sees scored clips first, then the rest, then disliked genres.
        query = query.filter(~models.Clip.id.in_(interacted_clip_ids))

    query = _apply_song_filters(query, genre=genre, q=q)

    if diversify:
        query = query.order_by(
            ranked_clips.c.song_rank.asc(),
            total_score.desc(),
            models.Clip.id,
        )
    else:
        query = query.order_by(
            total_score.desc(),
            models.Clip.id,
        )

    if cursor is not None and isinstance(cursor, str):
        if diversify:
            try:
                c_rank, c_score, c_id = map(int, cursor.split(":", 2))
            except ValueError as error:
                raise HTTPException(status_code=422, detail="Invalid cursor") from error
            query = query.filter(
                or_(
                    ranked_clips.c.song_rank > c_rank,
                    (ranked_clips.c.song_rank == c_rank) & (total_score < c_score),
                    (ranked_clips.c.song_rank == c_rank)
                    & (total_score == c_score)
                    & (models.Clip.id > c_id),
                )
            )
        else:
            try:
                cursor_score, cursor_clip_id = map(int, cursor.split(":", 1))
            except ValueError as error:
                raise HTTPException(status_code=422, detail="Invalid cursor") from error

            query = query.filter(
                or_(
                    total_score < cursor_score,
                    (total_score == cursor_score) & (models.Clip.id > cursor_clip_id),
                )
            )

    feed_items = query.limit(limit + 1).all()
    has_next_page = len(feed_items) > limit
    feed_items = feed_items[:limit]

    clip_ids = [row[0].id for row in feed_items]
    flags = _get_user_like_save_map(db, user_id, clip_ids)

    items = [
        _serialize_clip_item(
            row[0],
            row[1],
            liked=flags.get(row[0].id, {}).get("like", False),
            saved=flags.get(row[0].id, {}).get("save", False),
        )
        for row in feed_items
    ]

    if has_next_page:
        last_row = feed_items[-1]
        next_cursor = (
            f"{last_row[3]}:{last_row[2]}:{last_row[0].id}"
            if diversify
            else f"{last_row[2]}:{last_row[0].id}"
        )
    else:
        next_cursor = None

    payload = {
        "items": items,
        "next_cursor": next_cursor,
    }
    cache.cache_set_json(cache_key, payload, ttl_seconds=45)
    return payload
