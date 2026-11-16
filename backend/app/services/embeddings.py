import hashlib
import math
import uuid
from datetime import datetime, timezone

import httpx
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.knowledge import Embedding, KnowledgeItem, KnowledgeVersion

settings = get_settings()


class EmbeddingBudgetError(Exception):
    pass


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _dev_vector(text: str, dim: int) -> list[float]:
    seed = hashlib.sha256(text.encode()).digest()
    raw = []
    while len(raw) < dim:
        seed = hashlib.sha256(seed).digest()
        raw.extend(b / 255.0 for b in seed)
    vec = raw[:dim]
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return dot / (na * nb)


class EmbeddingService:
    """Hash-cached embeddings. openrouter=Qwen3-8B (paid, capped), local=sentence-transformers, dev=hash vectors."""

    def __init__(self):
        self.provider = settings.EMBEDDING_PROVIDER
        self.dim = settings.EMBEDDING_DIM
        self._local_model = None

    @property
    def model_name(self) -> str:
        if self.provider == "local":
            return settings.EMBEDDING_LOCAL_MODEL
        if self.provider == "dev":
            return "dev-hash-vector"
        return settings.EMBEDDING_MODEL

    def _check_budget(self, db: Session, estimated_tokens: int) -> None:
        if self.provider != "openrouter":
            return
        month_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        used = (
            db.query(Embedding)
            .filter(Embedding.created_at >= month_start)
            .with_entities(Embedding.tokens)
            .all()
        )
        total = sum(t[0] for t in used)
        if total + estimated_tokens > settings.EMBEDDING_MAX_TOKENS_PER_MONTH:
            raise EmbeddingBudgetError(
                f"Monthly embedding budget exceeded ({total}+{estimated_tokens} > "
                f"{settings.EMBEDDING_MAX_TOKENS_PER_MONTH} tokens). Switch EMBEDDING_PROVIDER=local or raise cap."
            )

    def embed_texts(self, texts: list[str], db: Session | None = None) -> list[list[float]]:
        if self.provider == "dev":
            return [_dev_vector(t, self.dim) for t in texts]
        if self.provider == "local":
            if self._local_model is None:
                from sentence_transformers import SentenceTransformer

                self._local_model = SentenceTransformer(settings.EMBEDDING_LOCAL_MODEL)
            return self._local_model.encode(texts, normalize_embeddings=True).tolist()
        if not settings.embedding_key:
            raise EmbeddingBudgetError("No embedding API key configured (keystore Argus-Qwen)")
        estimated = sum(max(1, len(t) // 4) for t in texts)
        if db is not None:
            self._check_budget(db, estimated)
        r = httpx.post(
            f"{settings.EMBEDDING_BASE_URL}/embeddings",
            headers={"Authorization": f"Bearer {settings.embedding_key}"},
            json={"model": settings.EMBEDDING_MODEL, "input": texts, "encoding_format": "float"},
            timeout=60,
        )
        r.raise_for_status()
        data = r.json()["data"]
        return [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]

    def embed_version(self, db: Session, version: KnowledgeVersion) -> Embedding:
        text = f"{version.body}\n{version.structured}".strip()
        content_hash = _hash(text)
        existing = (
            db.query(Embedding)
            .filter(Embedding.item_version_id == version.id)
            .first()
        )
        # One row per version is a constraint, so switching providers has to rewrite the stale row
        # rather than leave it: a qwen-4096 vector is not comparable with the active model's query
        # and would otherwise sit there forever counted as un-indexed.
        if existing and existing.model == self.model_name and existing.dim == self.dim:
            return existing
        cached = (
            db.query(Embedding)
            .filter(Embedding.content_hash == content_hash, Embedding.model == self.model_name)
            .first()
        )
        vector = cached.vector if cached else self.embed_texts([text], db=db)[0]
        if existing:
            existing.model = self.model_name
            existing.dim = self.dim
            existing.vector = vector
            existing.content_hash = content_hash
            existing.tokens = 0 if cached else max(1, len(text) // 4)
            db.flush()
            return existing
        emb = Embedding(
            org_id=version.org_id,
            item_version_id=version.id,
            model=self.model_name,
            dim=self.dim,
            vector=vector,
            content_hash=content_hash,
            tokens=0 if cached else max(1, len(text) // 4),
        )
        db.add(emb)
        db.flush()
        return emb

    def search(self, db: Session, org_id: uuid.UUID, query: str, k: int = 8) -> list[tuple[KnowledgeVersion, float]]:
        qvec = self.embed_texts([query], db=db)[0]
        rows = (
            db.query(Embedding, KnowledgeVersion, KnowledgeItem)
            .join(KnowledgeVersion, KnowledgeVersion.id == Embedding.item_version_id)
            .join(KnowledgeItem, KnowledgeItem.id == KnowledgeVersion.item_id)
            .filter(
                Embedding.org_id == org_id,
                KnowledgeItem.status == "APPROVED",
                KnowledgeVersion.superseded.is_(False),
                KnowledgeVersion.version == KnowledgeItem.current_version,
                # Cosine across two different embedding models is meaningless, and _cosine stops at
                # the shorter vector, so a vector written by another provider — or by an earlier
                # width of this one — produces a confident number that is pure noise.
                Embedding.model == self.model_name,
                Embedding.dim == len(qvec),
            )
            .all()
        )
        scored = [(version, _cosine(qvec, emb.vector)) for emb, version, item in rows]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:k]

    def _approved_versions(self, db: Session, org_id: uuid.UUID):
        """The knowledge versions semantic retrieval is allowed to cite today."""
        return (
            db.query(KnowledgeVersion)
            .join(KnowledgeItem, KnowledgeItem.id == KnowledgeVersion.item_id)
            .filter(
                KnowledgeItem.org_id == org_id,
                KnowledgeItem.status == "APPROVED",
                KnowledgeVersion.superseded.is_(False),
                KnowledgeVersion.version == KnowledgeItem.current_version,
            )
        )

    def coverage(self, db: Session, org_id: uuid.UUID) -> dict:
        """How much of the citable set the current provider actually has vectors for."""
        base = self._approved_versions(db, org_id)
        return {"approved": base.count(), "unindexed": self.unindexed(db, org_id)}

    def unindexed(self, db: Session, org_id: uuid.UUID) -> int:
        """Approved knowledge versions with no vector for this provider. They are invisible to
        semantic retrieval, so the count belongs on the screen rather than in a silent gap."""
        return (
            self._approved_versions(db, org_id)
            .outerjoin(Embedding, Embedding.item_version_id == KnowledgeVersion.id)
            .filter(
                sa.or_(Embedding.id.is_(None), Embedding.model != self.model_name,
                       Embedding.dim != self.dim),
            )
            .count()
        )

    def index_approved(self, db: Session, org_id: uuid.UUID, limit: int = 50) -> dict:
        """Embed approved knowledge the current provider has no vector for. Explicit, because the
        paid provider must not be called from a read path; free for provider=dev.

        Returns {"indexed": n, "failed": n, "remaining": n} — a partial run is reported as partial.
        """
        rows = (
            db.query(KnowledgeVersion)
            .join(KnowledgeItem, KnowledgeItem.id == KnowledgeVersion.item_id)
            .outerjoin(Embedding, Embedding.item_version_id == KnowledgeVersion.id)
            .filter(
                KnowledgeItem.org_id == org_id,
                KnowledgeItem.status == "APPROVED",
                KnowledgeVersion.superseded.is_(False),
                KnowledgeVersion.version == KnowledgeItem.current_version,
                sa.or_(Embedding.id.is_(None), Embedding.model != self.model_name,
                       Embedding.dim != self.dim),
            )
            .limit(limit)
            .all()
        )
        indexed = failed = 0
        last_error = ""
        for version in rows:
            try:
                self.embed_version(db, version)
                # One commit per item: a failure part-way through the batch keeps the work already
                # done instead of rolling the whole re-index back.
                db.commit()
                indexed += 1
            except Exception as exc:
                db.rollback()
                failed += 1
                last_error = str(exc)[:300]
                if failed >= 3:
                    break  # the provider or the column shape is broken; do not loop 50 times
        return {"indexed": indexed, "failed": failed, "last_error": last_error,
                "remaining": self.unindexed(db, org_id)}