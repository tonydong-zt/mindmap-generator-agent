from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, URL, create_engine, delete, event, update
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def uid() -> str:
    return uuid4().hex


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    options: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String, default="queued")
    stage: Mapped[str] = mapped_column(String, default="queued")
    completed: Mapped[int] = mapped_column(default=0)
    total: Mapped[int]
    current: Mapped[str] = mapped_column(String, default="")
    step: Mapped[int] = mapped_column(default=0)
    steps: Mapped[int] = mapped_column(default=0)
    map_ids: Mapped[list] = mapped_column(JSON, default=list)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[str] = mapped_column(String, default=now)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    warnings: Mapped[list] = mapped_column(JSON, default=list)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    locator: Mapped[str] = mapped_column(String)
    page: Mapped[int | None]
    text: Mapped[str] = mapped_column(Text)
    ocr: Mapped[bool]


class Deck(Base):
    __tablename__ = "presentation_decks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, default=now)
    index_status: Mapped[str] = mapped_column(String, default="queued")
    index_error: Mapped[str] = mapped_column(String, default="")
    preview_status: Mapped[str] = mapped_column(String, default="idle")
    preview_error: Mapped[str] = mapped_column(String, default="")
    page_count: Mapped[int] = mapped_column(default=0)

    @property
    def kind(self) -> str:
        return Path(self.name).suffix.lower().lstrip(".")


class Slide(Base):
    __tablename__ = "presentation_slides"

    deck_id: Mapped[str] = mapped_column(ForeignKey("presentation_decks.id"), primary_key=True)
    page: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String)
    section: Mapped[str] = mapped_column(String)
    text: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text)
    hidden: Mapped[bool]


class MindMap(Base):
    __tablename__ = "maps"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    title: Mapped[str] = mapped_column(String)
    preferences: Mapped[dict] = mapped_column(JSON)
    document_ids: Mapped[list] = mapped_column(JSON)
    warnings: Mapped[list] = mapped_column(JSON)
    content: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[str] = mapped_column(String, default=now)
    updated_at: Mapped[str] = mapped_column(String, default=now)


class Revision(Base):
    __tablename__ = "revisions"

    map_id: Mapped[str] = mapped_column(ForeignKey("maps.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    content: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String, default=now)
    kind: Mapped[str] = mapped_column(String)


class Preference(Base):
    __tablename__ = "preferences"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    value: Mapped[dict] = mapped_column(JSON)


class Usage(Base):
    __tablename__ = "usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    stage: Mapped[str] = mapped_column(String)
    model: Mapped[str] = mapped_column(String)
    cached: Mapped[int | None]
    uncached: Mapped[int | None]
    output: Mapped[int | None]
    cost_micro: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, default=now)


def snapshot(model: Base) -> dict[str, Any]:
    return {column.key: getattr(model, column.key) for column in model.__table__.columns}


def remove_maps(session, maps: list[MindMap]) -> None:
    """Keep the usage ledger and remove obsolete result links from the generating jobs."""
    ids = {record.id for record in maps}
    for job_id in {record.job_id for record in maps}:
        job = session.get(Job, job_id)
        if job.status in {"queued", "running"}:
            raise ValueError("生成任务仍在运行，请完成后再删除")
        job.map_ids = [identifier for identifier in job.map_ids if identifier not in ids]
    if ids:
        session.execute(delete(Revision).where(Revision.map_id.in_(ids)))
        session.execute(delete(MindMap).where(MindMap.id.in_(ids)))


class Store:
    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        self.uploads = self.directory / "uploads"
        self.uploads.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(URL.create("sqlite", database=str(self.directory / "mindmap.db")))
        event.listen(self.engine, "connect", self._configure)
        self.session = sessionmaker(self.engine, expire_on_commit=False)
        Base.metadata.create_all(self.engine)

    @staticmethod
    def _configure(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    def change_job(self, job_id: str, **values) -> None:
        with self.session.begin() as session:
            session.execute(update(Job).where(Job.id == job_id).values(**values))

