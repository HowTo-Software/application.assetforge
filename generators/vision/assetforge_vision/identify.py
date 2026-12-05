"""Open-vocabulary identification of ONE object in an image (no fixed category list).

The vision model names the subject freely ("brown pit bull dog", "WW2 fighter plane", "red motorcycle") and describes it: shape, colours,
materials, notable parts. The coarse ``tier`` (building / vehicle / npc / prop) that the scheduler and the engine table still use internally
is DERIVED here from the model's open ``kind`` and the subject words; nobody has to choose it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .schema import DescriptionError, extract_json

KINDS = ("creature", "person", "vehicle", "aircraft", "watercraft", "building", "weapon", "furniture", "plant", "tool", "container",
         "food", "clothing", "machine", "terrain", "prop", "other")

SYSTEM_IDENTIFY = "You are a precise 3D asset cataloguer. You answer with a single JSON object and nothing else."

USER_IDENTIFY = f"""Look at the image and identify the ONE main object (ignore the background, ground and shadows).
Answer with ONE JSON object with exactly these keys:
- "subject": a short English noun phrase naming it as specifically as you can ("brown pit bull dog", "WW2 fighter plane", "red scooter", "revolver")
- "subject_pt": the same in Brazilian Portuguese
- "kind": one of {list(KINDS)} (use "other" only if nothing fits; "terrain" = flat ground, plots, landscapes)
- "description": 2-4 plain sentences for a 3D artist: overall shape and proportions, pose, main parts, surface details. Only what is visible; do not invent hidden sides
- "colors": list of up to 5 dominant colour names
- "materials": list of up to 4 visible materials (fur, painted metal, wood, glass, cloth...)
- "parts": list of up to 8 distinctive parts or features (e.g. "floppy ears", "propeller", "side mirrors")
- "isolated_object": true ONLY if it is ONE solid object on a plain background; false for scenes, terrain, flat plots, screenshots, text
- "confidence": number 0..1, how sure you are about "subject"
JSON only."""

_WORDS = {
    "vehicle": r"\b(car|truck|van|bus|bike|bicycle|motorcycle|motorbike|scooter|moto|carro|caminhao|onibus|bicicleta|tractor|trator|taxi|jeep|tank|tanque)\b",
    "aircraft": r"\b(plane|airplane|aeroplane|aircraft|jet|helicopter|helicoptero|aviao|glider|drone)\b",
    "watercraft": r"\b(boat|ship|barco|navio|yacht|canoe|submarine|submarino)\b",
    "creature": r"\b(dog|cat|horse|cow|pig|bird|fish|wolf|bear|deer|rabbit|animal|creature|monster|zombie|dragon|cachorro|gato|cavalo|lobo|urso)\b",
    "person": r"\b(man|woman|person|boy|girl|child|character|soldier|npc|human|homem|mulher|pessoa|crianca|soldado)\b",
    "building": r"\b(house|building|apartment|tower|church|school|hospital|shop|store|barn|garage|casa|predio|torre|igreja|escola)\b",
}
_TIER = {"person": "npc", "creature": "npc", "vehicle": "vehicle", "aircraft": "vehicle", "watercraft": "vehicle", "building": "building"}


@dataclass
class Identification:
    subject: str
    subject_pt: str = ""
    kind: str = "prop"
    description: str = ""
    colors: list[str] = field(default_factory=list)
    materials: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    isolated_object: bool = True
    confidence: float = 0.0

    @property
    def tier(self) -> str:
        return tier_of(self.kind, f"{self.subject} {self.subject_pt}")

    def to_dict(self) -> dict[str, Any]:
        return {"subject": self.subject, "subject_pt": self.subject_pt, "kind": self.kind, "tier": self.tier, "description": self.description,
                "colors": self.colors, "materials": self.materials, "parts": self.parts, "isolated_object": self.isolated_object,
                "confidence": self.confidence}


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def kind_from_words(text: str) -> str:
    """Best-effort ``kind`` from free text (used when the model gave none, and for text prompts: 'um cachorro marrom' -> creature)."""
    plain = _plain(text)
    for kind, pattern in _WORDS.items():
        if re.search(pattern, plain):
            return kind
    return "prop"


def tier_of(kind: str, subject: str = "") -> str:
    """The coarse internal tier. The subject words win over a vague model kind ('other'/'prop')."""
    if kind in ("other", "prop", ""):
        kind = kind_from_words(subject)
    return _TIER.get(kind, "prop")


def _strings(value: Any, limit: int, size: int = 40) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(x).strip()[:size] for x in value if str(x).strip()][:limit]


def parse_identification(data: dict[str, Any] | str) -> Identification:
    if isinstance(data, str):
        data = extract_json(data)
    subject = str(data.get("subject", "")).strip()[:100]
    if not subject:
        raise DescriptionError("the model gave no subject")
    kind = _plain(str(data.get("kind", ""))).strip()
    if kind not in KINDS:
        kind = kind_from_words(subject)
    iso = data.get("isolated_object", True)
    try:
        confidence = min(max(float(data.get("confidence", 0.0)), 0.0), 1.0)
    except (TypeError, ValueError):
        confidence = 0.0
    return Identification(subject=subject, subject_pt=str(data.get("subject_pt", "")).strip()[:100], kind=kind,
                          description=str(data.get("description", "")).strip()[:900], colors=_strings(data.get("colors"), 5),
                          materials=_strings(data.get("materials"), 4), parts=_strings(data.get("parts"), 8, 60),
                          isolated_object=iso if isinstance(iso, bool) else True, confidence=confidence)
