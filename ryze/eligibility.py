"""Record current validator approval for the exact learner content and media."""
from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
import json
from pathlib import Path

from .contracts import LessonPackV1, LessonPackV2
from .generation import MAX_AUDIO_BYTES, PackError, _atomic_write, _json_bytes, decode_pack, validate_pack

VALIDATOR_POLICY = "ryze-assessment-nllb-5-teaching-scope"


def _pack_binding(root: Path, payload: bytes, policy: str) -> tuple[LessonPackV1, dict]:
    try:
        pack = decode_pack(json.loads(payload))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PackError("Learner pack manifest cannot be read.") from error
    validate_pack(pack, root)
    audio = [clip.audio for lesson in pack.lessons for clip in (*lesson.clips, lesson.hint)]
    if isinstance(pack, LessonPackV2):
        audio.extend(item.audio for assessment in pack.assessments for item in assessment.items
                     if item.audio is not None)
    references = sorted({pair.get(locale) for pair in audio for locale in ("en", "es")})
    files = {}
    for reference in references:
        with (root / reference).open("rb") as stream:
            data = stream.read(MAX_AUDIO_BYTES + 1)
        if len(data) > MAX_AUDIO_BYTES:
            raise PackError("Required lesson audio is missing or invalid.")
        files[reference] = sha256(data).hexdigest()
    return pack, {"policy": policy, "pack": sha256(payload).hexdigest(), "audio": files}


def issue_eligibility(
    root: Path,
    payload: bytes,
    verify: Callable[[LessonPackV1], bool],
    *,
    policy: str = VALIDATOR_POLICY,
) -> None:
    """Require a current-policy verdict before a pack can be played by a learner."""
    root = Path(root)
    pack, binding = _pack_binding(root, payload, policy)
    if verify(pack) is not True:
        raise PackError("Current-policy verification rejected this pack.")
    if _pack_binding(root, payload, policy)[1] != binding:
        raise PackError("Learner audio changed during verification.")
    receipts = root / "eligibility"
    receipts.mkdir(exist_ok=True)
    _atomic_write(receipts / f"{binding['pack']}.json", _json_bytes(binding))


def require_eligible_pack(
    root: Path, payload: bytes, *, policy: str = VALIDATOR_POLICY
) -> LessonPackV1:
    """Load the pack only while its validator receipt still matches the bytes."""
    root = Path(root)
    pack, binding = _pack_binding(root, payload, policy)
    receipt = root / "eligibility" / f"{binding['pack']}.json"
    try:
        recorded = json.loads(receipt.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        recorded = None
    if recorded != binding:
        raise PackError("This pack needs revalidation before learner playback.")
    return pack
