import hashlib
import re

from .models import SkillDraft

# Words that fit work in any project, so on their own they never say when a skill applies.
GENERAL = frozenset(
    """a an and as at be by for from in into is it its my new no not of on or that the this to
    with your add build change check create delete edit fix improve list make move read refactor
    remove rename return returns run save set test tests update use using write
    app apps application class code data dir directory docs document error feature file files
    folder function functions js json main md method module modules name output package path
    program proj project projects py python repo repository result results root script scripts
    src system task tasks text tool tools txt work workspace workspaces""".split()
)


def encode(draft: SkillDraft) -> tuple[str, str]:
    """Canonical stored text and its SHA-256 digest; the digest detects silent edits."""
    text = draft.model_dump_json()
    return text, hashlib.sha256(text.encode()).hexdigest()


def split_ref(ref: str) -> tuple[str, int | None]:
    skill_id, _, revision = ref.partition("@")
    return skill_id, int(revision) if revision else None


def has_keyword(message: str, keyword: str) -> bool:
    return f" {keyword} " in f" {' '.join(re.findall(r'[a-z0-9]+', message.lower()))} "


def active(draft: SkillDraft, message: str) -> bool:
    """Deterministic activation: an explicit #skill-id or a whole-word keyword phrase."""
    if re.search(rf"(?<![\w-])#{re.escape(draft.id)}(?![\w-])", message, re.IGNORECASE):
        return True
    return any(has_keyword(message, keyword) for keyword in draft.keywords)
