import os

# Tests must never touch the real database: force in-memory SQLite before any project import.
os.environ["DATABASE_URL"] = "sqlite://"

import unittest
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import auth
import cache
from database import Base, get_db
from main import app
import models

TEST_DATABASE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    bind=test_engine,
)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


class ProtectedEndpointsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=test_engine)

    def setUp(self):
        cache.clear_cache()
        Base.metadata.drop_all(bind=test_engine)
        Base.metadata.create_all(bind=test_engine)
        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

        db = TestingSessionLocal()
        user_a = models.User(
            username="user_a",
            hashed_password=auth.hash_password("pass_a"),
            is_admin=True,
        )
        user_b = models.User(
            username="user_b",
            hashed_password=auth.hash_password("pass_b"),
        )
        song_pop = models.Song(
            title="Pop Song",
            artist="Pop Artist",
            youtube_id="pop_yt",
            genre="pop",
        )
        song_rock = models.Song(
            title="Rock Song",
            artist="Rock Artist",
            youtube_id="rock_yt",
            genre="rock",
        )
        db.add_all([user_a, user_b, song_pop, song_rock])
        db.flush()

        clip_pop_1 = models.Clip(song_id=song_pop.id, start_time=0, end_time=30)
        clip_pop_2 = models.Clip(song_id=song_pop.id, start_time=30, end_time=60)
        clip_rock = models.Clip(song_id=song_rock.id, start_time=0, end_time=30)
        db.add_all([clip_pop_1, clip_pop_2, clip_rock])
        db.flush()

        # User A likes clip_pop_1 (establishing affinity for 'pop')
        db.add(models.Interaction(user_id=user_a.id, clip_id=clip_pop_1.id, action="like"))
        db.commit()

        self.user_a_id = user_a.id
        self.user_b_id = user_b.id
        self.clip_pop_1_id = clip_pop_1.id
        self.clip_pop_2_id = clip_pop_2.id
        self.clip_rock_id = clip_rock.id
        db.close()

        # Generate JWT tokens
        self.token_a = auth.create_access_token(
            {"sub": str(self.user_a_id), "username": "user_a"}
        )
        self.token_b = auth.create_access_token(
            {"sub": str(self.user_b_id), "username": "user_b"}
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    # 1. Valid token works
    def test_valid_token_allows_interaction_and_feed(self):
        # Post interaction with valid token
        response = self.client.post(
            "/interactions",
            headers={"Authorization": f"Bearer {self.token_a}"},
            json={"clip_id": self.clip_rock_id, "action": "like"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["user_id"], self.user_a_id)
        self.assertEqual(data["clip_id"], self.clip_rock_id)
        self.assertEqual(data["action"], "like")

        # Get personalized feed with valid token
        feed_resp = self.client.get(
            "/feed/personalized",
            headers={"Authorization": f"Bearer {self.token_a}"},
        )
        self.assertEqual(feed_resp.status_code, 200)
        feed_data = feed_resp.json()
        self.assertIn("items", feed_data)

    # 2. Missing token returns 401
    def test_missing_token_returns_401(self):
        # /interactions without Authorization header
        resp_inter = self.client.post(
            "/interactions",
            json={"clip_id": self.clip_pop_2_id, "action": "like"},
        )
        self.assertEqual(resp_inter.status_code, 401)
        self.assertIn("Missing authentication token", resp_inter.json()["detail"])

        # /feed/personalized without Authorization header
        resp_feed = self.client.get("/feed/personalized")
        self.assertEqual(resp_feed.status_code, 401)
        self.assertIn("Missing authentication token", resp_feed.json()["detail"])

    # 3. Invalid / expired token returns 401
    def test_invalid_and_expired_token_returns_401(self):
        # Invalid token
        resp_invalid = self.client.get(
            "/feed/personalized",
            headers={"Authorization": "Bearer invalid.token.value"},
        )
        self.assertEqual(resp_invalid.status_code, 401)
        self.assertIn("Invalid or expired", resp_invalid.json()["detail"])

        # Expired token
        expired_token = auth.create_access_token(
            {"sub": str(self.user_a_id), "username": "user_a"},
            expires_delta=timedelta(seconds=-10),
        )
        resp_expired = self.client.post(
            "/interactions",
            headers={"Authorization": f"Bearer {expired_token}"},
            json={"clip_id": self.clip_pop_2_id, "action": "like"},
        )
        self.assertEqual(resp_expired.status_code, 401)
        self.assertIn("Invalid or expired", resp_expired.json()["detail"])

    # 4. User A cannot submit an interaction as User B
    def test_user_a_cannot_submit_interaction_as_user_b(self):
        # Interaction is bound strictly to authenticated User A
        response = self.client.post(
            "/interactions",
            headers={"Authorization": f"Bearer {self.token_a}"},
            json={"clip_id": self.clip_pop_2_id, "action": "replay"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["user_id"], self.user_a_id)
        self.assertEqual(data["clip_id"], self.clip_pop_2_id)
        self.assertEqual(data["action"], "replay")
        self.assertIn("id", data)

    # 5. Personalized feed uses the authenticated user
    def test_personalized_feed_uses_authenticated_user(self):
        # User A has liked clip_pop_1 (pop). Feed recommends unseen clip_pop_2 (pop) and excludes seen clip_pop_1
        resp_a = self.client.get(
            "/feed/personalized",
            headers={"Authorization": f"Bearer {self.token_a}"},
        )
        self.assertEqual(resp_a.status_code, 200)
        items_a = resp_a.json()["items"]
        recommended_clip_ids_a = [item["clip_id"] for item in items_a]

        # Seen clip is excluded
        self.assertNotIn(self.clip_pop_1_id, recommended_clip_ids_a)
        # Unseen pop clip is recommended based on user A's genre affinity
        self.assertIn(self.clip_pop_2_id, recommended_clip_ids_a)

        # User B has no interactions yet (cold start): they still get every clip, in clip order
        resp_b = self.client.get(
            "/feed/personalized",
            headers={"Authorization": f"Bearer {self.token_b}"},
        )
        self.assertEqual(resp_b.status_code, 200)
        items_b = resp_b.json()["items"]
        self.assertEqual(
            [item["clip_id"] for item in items_b],
            [self.clip_pop_1_id, self.clip_pop_2_id, self.clip_rock_id],
        )

    # 6. Cold-start feed paginates without repeating or losing clips
    def test_cold_start_feed_paginates(self):
        seen = []
        cursor = None
        for _ in range(5):
            params = {"limit": 2}
            if cursor is not None:
                params["cursor"] = cursor
            resp = self.client.get(
                "/feed/personalized",
                headers={"Authorization": f"Bearer {self.token_b}"},
                params=params,
            )
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            seen.extend(item["clip_id"] for item in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(seen, [self.clip_pop_1_id, self.clip_pop_2_id, self.clip_rock_id])

    # 7. Repeating the same action on a clip does not create a second record
    def test_repeated_interaction_is_not_duplicated(self):
        headers = {"Authorization": f"Bearer {self.token_a}"}
        payload = {"clip_id": self.clip_rock_id, "action": "like"}
        first = self.client.post("/interactions", headers=headers, json=payload)
        second = self.client.post("/interactions", headers=headers, json=payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["id"], second.json()["id"])

        db = TestingSessionLocal()
        count = (
            db.query(models.Interaction)
            .filter(
                models.Interaction.user_id == self.user_a_id,
                models.Interaction.clip_id == self.clip_rock_id,
            )
            .count()
        )
        db.close()
        self.assertEqual(count, 1)

    def test_interaction_unique_constraint_at_database_level(self):
        from sqlalchemy.exc import IntegrityError
        db = TestingSessionLocal()
        inter1 = models.Interaction(user_id=self.user_a_id, clip_id=self.clip_rock_id, action="complete")
        inter2 = models.Interaction(user_id=self.user_a_id, clip_id=self.clip_rock_id, action="complete")
        db.add(inter1)
        db.commit()
        db.add(inter2)
        with self.assertRaises(IntegrityError):
            db.commit()
        db.rollback()
        db.close()

    # 8. "save" is accepted and counts as a positive signal for the genre
    def test_save_action_is_accepted_and_boosts_genre(self):
        resp = self.client.post(
            "/interactions",
            headers={"Authorization": f"Bearer {self.token_b}"},
            json={"clip_id": self.clip_pop_1_id, "action": "save"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["action"], "save")

        feed = self.client.get(
            "/feed/personalized",
            headers={"Authorization": f"Bearer {self.token_b}"},
        ).json()["items"]
        self.assertEqual(
            [item["clip_id"] for item in feed], [self.clip_pop_2_id, self.clip_rock_id]
        )

    # 9. Creating a song needs an admin login; listing songs works
    def test_song_creation_requires_admin_and_listing_works(self):
        payload = {"youtube_id": "new_yt_0001", "title": "New", "artist": "Someone"}

        anonymous = self.client.post("/songs", json=payload)
        self.assertEqual(anonymous.status_code, 401)

        # user_b is logged in but not an admin
        non_admin = self.client.post(
            "/songs", headers={"Authorization": f"Bearer {self.token_b}"}, json=payload
        )
        self.assertEqual(non_admin.status_code, 403)
        self.assertIn("Admin access required", non_admin.json()["detail"])

        created = self.client.post(
            "/songs", headers={"Authorization": f"Bearer {self.token_a}"}, json=payload
        )
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["youtube_id"], "new_yt_0001")

        listing = self.client.get("/api/songs")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(
            [song["youtube_id"] for song in listing.json()],
            ["pop_yt", "rock_yt", "new_yt_0001"],
        )

        # The broken legacy creation endpoint is gone
        self.assertEqual(self.client.post("/api/songs", json=payload).status_code, 405)

    # 10. Admin rights come only from make_admin, never from registration
    def test_admin_is_granted_by_script_not_by_registration(self):
        from make_admin import set_admin

        registered = self.client.post(
            "/auth/register",
            json={"username": "sneaky", "password": "pass_s", "is_admin": True},
        )
        self.assertEqual(registered.status_code, 201)
        token = self.client.post(
            "/auth/login", json={"username": "sneaky", "password": "pass_s"}
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        payload = {"youtube_id": "new_yt_0002", "title": "New", "artist": "Someone"}

        self.assertEqual(
            self.client.post("/songs", headers=headers, json=payload).status_code, 403
        )

        db = TestingSessionLocal()
        self.assertFalse(set_admin("nobody_here", True, db=db))
        self.assertTrue(set_admin("sneaky", True, db=db))
        db.close()
        self.assertEqual(
            self.client.post("/songs", headers=headers, json=payload).status_code, 200
        )

        db = TestingSessionLocal()
        self.assertTrue(set_admin("sneaky", False, db=db))
        db.close()
        payload["youtube_id"] = "new_yt_0003"
        self.assertEqual(
            self.client.post("/songs", headers=headers, json=payload).status_code, 403
        )

    # 11. Ingest endpoint requires admin and delegates to ingest_song
    def test_song_ingest_endpoint_permissions_and_execution(self):
        from unittest.mock import patch

        payload = {"url": "https://www.youtube.com/watch?v=ingest_yt_01", "genre": "rock"}

        # Anonymous -> 401
        self.assertEqual(self.client.post("/songs/ingest", json=payload).status_code, 401)

        # Non-admin -> 403
        non_admin_resp = self.client.post(
            "/songs/ingest",
            headers={"Authorization": f"Bearer {self.token_b}"},
            json=payload,
        )
        self.assertEqual(non_admin_resp.status_code, 403)
        self.assertIn("Admin access required", non_admin_resp.json()["detail"])

        # Admin with mock ingestion -> 200
        mock_summary = {
            "song_id": 99,
            "youtube_id": "ingest_yt_01",
            "title": "Ingested Song",
            "artist": "Ingested Artist",
            "genre": "rock",
            "transcript_found": True,
            "groq_candidates_count": 2,
            "audio_candidates_count": 1,
            "total_candidates": 2,
            "saved_clips_count": 2,
            "clips": [
                {
                    "id": 101,
                    "song_id": 99,
                    "start_time": 30,
                    "end_time": 60,
                    "source": "groq",
                    "reason": "Chorus",
                },
                {
                    "id": 102,
                    "song_id": 99,
                    "start_time": 90,
                    "end_time": 120,
                    "source": "both",
                    "reason": "Drop",
                },
            ],
        }

        with patch("ingestion.ingest_song.ingest_song", return_value=mock_summary):
            admin_resp = self.client.post(
                "/songs/ingest",
                headers={"Authorization": f"Bearer {self.token_a}"},
                json=payload,
            )
            self.assertEqual(admin_resp.status_code, 200)
            data = admin_resp.json()
            self.assertEqual(data["song_id"], 99)
            self.assertEqual(data["youtube_id"], "ingest_yt_01")
            self.assertEqual(len(data["clips"]), 2)
            self.assertEqual(data["saved_clips_count"], 2)

    def test_frontend_index_endpoint(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("DemoShorts", resp.text)
        self.assertIn("yt-player-container", resp.text)
        self.assertIn("library-modal", resp.text)
        self.assertIn("genre-chips", resp.text)

    def test_delete_interaction_and_user_library(self):
        headers = {"Authorization": f"Bearer {self.token_a}"}

        # User A already liked clip_pop_1 in setUp; also save clip_rock
        save_resp = self.client.post(
            "/interactions",
            headers=headers,
            json={"clip_id": self.clip_rock_id, "action": "save"},
        )
        self.assertEqual(save_resp.status_code, 200)

        # Library saved tab returns clip_rock
        saved_lib = self.client.get("/me/library?action=save", headers=headers)
        self.assertEqual(saved_lib.status_code, 200)
        saved_items = saved_lib.json()["items"]
        self.assertEqual([i["clip_id"] for i in saved_items], [self.clip_rock_id])
        self.assertTrue(saved_items[0]["saved"])

        # Library liked tab returns clip_pop_1
        liked_lib = self.client.get("/me/library?action=like", headers=headers)
        self.assertEqual(liked_lib.status_code, 200)
        self.assertEqual(
            [i["clip_id"] for i in liked_lib.json()["items"]],
            [self.clip_pop_1_id],
        )

        # Delete the save interaction
        del_resp = self.client.delete(
            f"/interactions?clip_id={self.clip_rock_id}&action=save",
            headers=headers,
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertTrue(del_resp.json()["deleted"])

        # Deleting again is idempotent
        del_again = self.client.delete(
            f"/interactions?clip_id={self.clip_rock_id}&action=save",
            headers=headers,
        )
        self.assertEqual(del_again.status_code, 200)
        self.assertFalse(del_again.json()["deleted"])

        # Saved library is now empty
        saved_after = self.client.get("/me/library?action=save", headers=headers)
        self.assertEqual(saved_after.json()["items"], [])

    def test_genres_search_and_include_seen_feed(self):
        genres_resp = self.client.get("/genres")
        self.assertEqual(genres_resp.status_code, 200)
        self.assertEqual(genres_resp.json()["genres"], ["pop", "rock"])

        # Public feed search & case-insensitive genre filter
        pop_feed = self.client.get("/feed?genre=POP")
        self.assertEqual(pop_feed.status_code, 200)
        self.assertEqual(
            [i["clip_id"] for i in pop_feed.json()["items"]],
            [self.clip_pop_1_id, self.clip_pop_2_id],
        )

        rock_search = self.client.get("/feed?q=rock")
        self.assertEqual(rock_search.status_code, 200)
        self.assertEqual(
            [i["clip_id"] for i in rock_search.json()["items"]],
            [self.clip_rock_id],
        )

        # Personalized feed excludes seen clip_pop_1 unless include_seen=true
        headers = {"Authorization": f"Bearer {self.token_a}"}
        seen_excluded = self.client.get(
            "/feed/personalized?genre=pop", headers=headers
        ).json()["items"]
        self.assertEqual([i["clip_id"] for i in seen_excluded], [self.clip_pop_2_id])

        with_seen = self.client.get(
            "/feed/personalized?genre=pop&include_seen=true", headers=headers
        ).json()["items"]
        self.assertEqual(
            sorted(i["clip_id"] for i in with_seen),
            [self.clip_pop_1_id, self.clip_pop_2_id],
        )
        pop1_item = next(i for i in with_seen if i["clip_id"] == self.clip_pop_1_id)
        self.assertTrue(pop1_item["liked"])
        self.assertFalse(pop1_item["saved"])

    def test_admin_update_and_delete_song_and_health(self):
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        songs = self.client.get("/api/songs").json()
        pop_song_id = next(s["id"] for s in songs if s["youtube_id"] == "pop_yt")
        self.assertEqual(
            next(s["clips_count"] for s in songs if s["id"] == pop_song_id), 2
        )

        # Non-admin cannot patch or delete
        self.assertEqual(
            self.client.patch(
                f"/songs/{pop_song_id}",
                headers={"Authorization": f"Bearer {self.token_b}"},
                json={"title": "Hacked"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(
                f"/songs/{pop_song_id}",
                headers={"Authorization": f"Bearer {self.token_b}"},
            ).status_code,
            403,
        )

        # Admin updates title & genre
        patched = self.client.patch(
            f"/songs/{pop_song_id}",
            headers={"Authorization": f"Bearer {self.token_a}"},
            json={"title": "Updated Pop Song", "genre": "indie"},
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["title"], "Updated Pop Song")
        self.assertEqual(patched.json()["genre"], "indie")

        # Admin deletes song (must cascade clips & interactions without FK error)
        deleted = self.client.delete(
            f"/songs/{pop_song_id}",
            headers={"Authorization": f"Bearer {self.token_a}"},
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["deleted"])

        remaining_ids = [s["youtube_id"] for s in self.client.get("/api/songs").json()]
        self.assertEqual(remaining_ids, ["rock_yt"])

    def test_async_ingest_endpoint(self):
        from unittest.mock import patch

        mock_summary = {
            "song_id": 55,
            "youtube_id": "async_yt_01",
            "title": "Async Song",
            "artist": "Async Artist",
            "genre": "pop",
            "transcript_found": True,
            "groq_candidates_count": 1,
            "audio_candidates_count": 0,
            "total_candidates": 1,
            "saved_clips_count": 1,
            "clips": [
                {
                    "id": 201,
                    "song_id": 55,
                    "start_time": 10.0,
                    "end_time": 40.0,
                    "source": "groq",
                    "reason": "Hook",
                }
            ],
        }
        payload = {"url": "https://www.youtube.com/watch?v=async_yt_01", "genre": "pop"}
        with patch("ingestion.ingest_song.ingest_song", return_value=mock_summary):
            queued = self.client.post(
                "/songs/ingest/async",
                headers={"Authorization": f"Bearer {self.token_a}"},
                json=payload,
            )
            self.assertEqual(queued.status_code, 202)
            job_id = queued.json()["job_id"]

            status_resp = self.client.get(
                f"/songs/ingest/jobs/{job_id}",
                headers={"Authorization": f"Bearer {self.token_a}"},
            )
            self.assertEqual(status_resp.status_code, 200)
            self.assertEqual(status_resp.json()["status"], "completed")
            self.assertEqual(status_resp.json()["result"]["title"], "Async Song")

    def test_diversified_feed_interleaves_songs(self):
        # SetUp has pop (2 clips) then rock (1 clip).
        # With diversify=true, public feed yields 1 clip per song first, then 2nd clip of pop.
        page1 = self.client.get("/feed?limit=2&diversify=true").json()
        self.assertEqual(
            [item["clip_id"] for item in page1["items"]],
            [self.clip_pop_1_id, self.clip_rock_id],
        )
        self.assertIsNotNone(page1["next_cursor"])

        page2 = self.client.get(
            f"/feed?limit=2&diversify=true&cursor={page1['next_cursor']}"
        ).json()
        self.assertEqual(
            [item["clip_id"] for item in page2["items"]],
            [self.clip_pop_2_id],
        )
        self.assertIsNone(page2["next_cursor"])

        # Personalized feed with diversify=true for cold-start user_b also interleaves songs
        headers_b = {"Authorization": f"Bearer {self.token_b}"}
        pers1 = self.client.get(
            "/feed/personalized?limit=2&diversify=true", headers=headers_b
        ).json()
        self.assertEqual(
            [item["clip_id"] for item in pers1["items"]],
            [self.clip_pop_1_id, self.clip_rock_id],
        )
        pers2 = self.client.get(
            f"/feed/personalized?limit=2&diversify=true&cursor={pers1['next_cursor']}",
            headers=headers_b,
        ).json()
        self.assertEqual(
            [item["clip_id"] for item in pers2["items"]],
            [self.clip_pop_2_id],
        )
        self.assertIsNone(pers2["next_cursor"])

    def test_artist_affinity_boosts_same_artist_even_without_genre(self):
        db = TestingSessionLocal()
        song_indie_1 = models.Song(
            title="Track One", artist="Same Artist", youtube_id="indie_a", genre=None
        )
        song_indie_2 = models.Song(
            title="Track Two", artist="same artist", youtube_id="indie_b", genre=None
        )
        song_other = models.Song(
            title="Other Track", artist="Other Artist", youtube_id="other_a", genre=None
        )
        db.add_all([song_indie_1, song_indie_2, song_other])
        db.flush()

        clip_1 = models.Clip(song_id=song_indie_1.id, start_time=0, end_time=30)
        clip_2 = models.Clip(song_id=song_indie_2.id, start_time=0, end_time=30)
        clip_other = models.Clip(song_id=song_other.id, start_time=0, end_time=30)
        db.add_all([clip_1, clip_2, clip_other])
        db.commit()
        clip_1_id = clip_1.id
        clip_2_id = clip_2.id
        clip_other_id = clip_other.id
        db.close()

        headers_b = {"Authorization": f"Bearer {self.token_b}"}
        # User B likes clip_1 (genre=None, artist="Same Artist")
        resp = self.client.post(
            "/interactions",
            headers=headers_b,
            json={"clip_id": clip_1_id, "action": "like"},
        )
        self.assertEqual(resp.status_code, 200)

        items = self.client.get("/feed/personalized", headers=headers_b).json()["items"]
        ids = [i["clip_id"] for i in items]
        self.assertIn(clip_2_id, ids)
        self.assertIn(clip_other_id, ids)
        self.assertLess(ids.index(clip_2_id), ids.index(clip_other_id))

    def test_cache_hit_and_invalidation(self):
        from unittest.mock import MagicMock, patch

        # 1. Public feed & genres warm the cache and invalidate when songs change
        r1 = self.client.get("/genres")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["genres"], ["pop", "rock"])
        self.assertIsNotNone(cache.cache_get_json("genres:all"))

        # Add a song with a new genre -> must invalidate genres:all
        created = self.client.post(
            "/songs",
            headers={"Authorization": f"Bearer {self.token_a}"},
            json={
                "youtube_id": "jazz_yt_99",
                "title": "Jazz Tune",
                "artist": "Jazz Artist",
                "genre": "jazz",
            },
        )
        self.assertEqual(created.status_code, 200)
        self.assertIsNone(cache.cache_get_json("genres:all"))

        r2 = self.client.get("/genres")
        self.assertEqual(r2.json()["genres"], ["jazz", "pop", "rock"])

        # 2. Personalized feed cache is invalidated on user interaction
        headers_b = {"Authorization": f"Bearer {self.token_b}"}
        pers_before = self.client.get("/feed/personalized", headers=headers_b).json()["items"]
        self.assertIn(self.clip_rock_id, [i["clip_id"] for i in pers_before])

        self.client.post(
            "/interactions",
            headers=headers_b,
            json={"clip_id": self.clip_rock_id, "action": "like"},
        )
        pers_after = self.client.get("/feed/personalized", headers=headers_b).json()["items"]
        self.assertNotIn(self.clip_rock_id, [i["clip_id"] for i in pers_after])

        # 3. Verify cache.py uses Redis client when REDIS_URL client is active
        fake_redis = MagicMock()
        fake_redis.get.return_value = '{"cached": true}'
        with patch.object(cache, "_get_redis_client", return_value=fake_redis):
            self.assertEqual(cache.cache_backend_name(), "redis")
            self.assertEqual(cache.cache_get_json("test:key"), {"cached": True})
            cache.cache_set_json("test:key", {"ok": 1}, ttl_seconds=30)
            fake_redis.setex.assert_called_once_with("test:key", 30, '{"ok": 1}')

        # 4. Health reports cache backend
        health = self.client.get("/health").json()
        self.assertIn("cache", health)


if __name__ == "__main__":
    unittest.main()
