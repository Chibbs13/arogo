import hashlib
import re

from .models import SkillDraft


def encode(draft: SkillDraft) -> tuple[str, str]:
    """Canonical stored text and its SHA-256 digest; the digest detects silent edits."""
    text = draft.model_dump_json()
    return text, hashlib.sha256(text.encode()).hexdigest()


def split_ref(ref: str) -> tuple[str, int | None]:
    skill_id, _, revision = ref.partition("@")
    return skill_id, int(revision) if revision else None


def active(draft: SkillDraft, message: str) -> bool:
    """Deterministic activation: an explicit #skill-id or a whole-word keyword phrase."""
    if re.search(rf"(?<![\w-])#{re.escape(draft.id)}(?![\w-])", message, re.IGNORECASE):
        return True
    words = f" {' '.join(re.findall(r'[a-z0-9]+', message.lower()))} "
    return any(f" {keyword} " in words for keyword in draft.keywords)
