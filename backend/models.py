from sqlalchemy import BigInteger, Column, Integer, String, DateTime, Boolean, ForeignKey, Text
from sqlalchemy.orm import relationship
from backend.database import Base
import datetime

class User(Base):
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(255), unique=True, index=True)
    role = Column(String(20), default="user") # 'user' or 'superadmin'
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    events = relationship("Event", back_populates="creator")

class Event(Base):
    __tablename__ = "events"
    
    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String(255), unique=True, index=True)
    name = Column(String(255))
    description = Column(Text, default="")
    start_time = Column(DateTime)
    end_time = Column(DateTime)
    target_wikis = Column(Text, default="commons.wikimedia.org") # Comma-separated list
    # Optional ranking mode. "total_edits" (default, existing behaviour) ranks
    # by total edits; "articles_created" ranks by new pages created in the
    # namespaces listed in article_namespaces during the event period.
    ranking_metric = Column(String(20), default="total_edits")
    # Comma-separated MediaWiki namespace IDs counted for article creation,
    # e.g. "0" = main / article namespace, "0, 118" = main + Draft.
    # Only used when ranking_metric is "articles_created" or "words_created",
    # or the words column is shown.
    article_namespaces = Column(String(50), default="0")
    # Comma-separated leaderboard columns shown on the public event page,
    # e.g. "total_edits,file_uploads,bytes_added,articles_created". NULL
    # means the default for the event's ranking metric (see
    # poller.parse_display_columns): the base three, plus the ranking
    # metric when it is articles_created or words_created.
    display_columns = Column(Text, nullable=True)
    creator_id = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    creator = relationship("User", back_populates="events")
    editors = relationship("EventEditor", back_populates="event", cascade="all, delete-orphan")

class EventEditor(Base):
    __tablename__ = "event_editors"
    
    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("events.id"))
    username = Column(String(255), index=True)
    added_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    # Aggregated Stats for THIS specific event
    total_edits = Column(Integer, default=0)
    file_uploads = Column(Integer, default=0)
    bytes_added = Column(Integer, default=0)
    # New pages created in the event's article_namespaces during the event
    # period. Only populated when the event ranks by articles_created;
    # otherwise 0. Like the other stats, this is summed across ALL of the
    # event's target wikis into this single per-user row, so one user
    # contributing on several projects is counted once, with a combined total.
    articles_created = Column(Integer, default=0)
    # Words in the articles the user created (the last version of each saved
    # before the event's end), counted with Feather's word-count logic
    # (worker/wordcount.py).
    # Only populated when the event ranks by words_created or shows the
    # words column; otherwise 0. Summed across wikis like the other stats.
    words_created = Column(Integer, default=0)
    
    event = relationship("Event", back_populates="editors")

class RevisionWords(Base):
    """Word count of one article revision. Counting needs one page request per
    article and a revision never changes, so each is counted only once."""
    __tablename__ = "revision_words"

    wiki = Column(String(100), primary_key=True)
    revid = Column(BigInteger, primary_key=True, autoincrement=False)
    # wordcount.RULES_VERSION used; counts made with other rules are redone.
    rules = Column(Integer, nullable=False)
    words = Column(Integer, nullable=False)
