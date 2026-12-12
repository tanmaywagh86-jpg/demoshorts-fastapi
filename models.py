from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import relationship
from database import Base


class Song(Base):
    __tablename__ = "songs"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String)
    artist = Column(String)
    youtube_id = Column(String, unique=True, index=True)
    genre = Column(String)

    clips = relationship(
        "Clip",
        back_populates="song",
        cascade="all, delete-orphan"
    )

class Clip(Base):
    __tablename__ = "clips"

    id = Column(Integer, primary_key=True, index=True)
    song_id = Column(Integer, ForeignKey("songs.id"))
    start_time = Column(Float)
    end_time = Column(Float)

    song = relationship("Song", back_populates="clips")
    interactions = relationship(
        "Interaction",
        back_populates="clip",
        cascade="all, delete-orphan",
    )


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    # Admins may add songs. Granted with make_admin.py, never through the API.
    is_admin = Column(Boolean, nullable=False, default=False, server_default=false())

    interactions = relationship("Interaction", back_populates="user")


class Interaction(Base):
    __tablename__ = "interactions"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "clip_id", "action", name="uq_interaction_user_clip_action"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    clip_id = Column(Integer, ForeignKey("clips.id"))
    action = Column(String)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="interactions")
    clip = relationship("Clip", back_populates="interactions")
