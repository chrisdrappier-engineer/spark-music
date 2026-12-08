"""Plain-English description -> Settings, via any OpenAI-compatible endpoint.

The model only picks knob values; it never sees or produces audio. Defaults
point at the Spark's local vLLM; override with SPARK_MUSIC_LLM_URL and
SPARK_MUSIC_LLM_MODEL.
"""

from __future__ import annotations

import json
import os
import urllib.request

from .settings import DRUM_KIT_NAMES, FORM_NAMES, NOTE_NAMES, RANGES, SCALES, STAGES, VOICES, Settings

DEFAULT_URL = "http://127.0.0.1:18002/v1"
DEFAULT_MODEL = "gemma-4-26b-a4b-nvfp4"


def _schema() -> dict:
    props: dict = {
        "stage": {"type": "integer", "minimum": 1, "maximum": 4},
        "key": {"type": "string", "enum": NOTE_NAMES},
        "scale": {"type": "string", "enum": list(SCALES)},
        "bars": {"type": "integer", "minimum": 2, "maximum": 32},
        "form": {"type": "string", "enum": FORM_NAMES},
        "section_bars": {"type": "integer", "minimum": 4, "maximum": 16},
        "lead_voice": {"type": "string", "enum": VOICES["lead"]},
        "chord_voice": {"type": "string", "enum": VOICES["chords"]},
        "bass_voice": {"type": "string", "enum": VOICES["bass"]},
        "drum_kit": {"type": "string", "enum": DRUM_KIT_NAMES},
        "reason": {"type": "string"},
    }
    for name, (lo, hi) in RANGES.items():
        if name not in ("bars", "section_bars"):
            props[name] = {"type": "number", "minimum": lo, "maximum": hi}
    return {"type": "object", "properties": props, "required": list(props)}


SYSTEM = f"""You set the controls of a procedural music generator. It makes short
pieces (drums, bass, chords, lead) from synthesis, physical models and sampled
acoustic and electric instruments (a General MIDI SoundFont); it cannot imitate
specific artists or songs, so translate any such reference into general traits.

Pick the closest stage, start from its preset, then set EVERY knob, moving
the ones the description calls for. Knob ranges:
{json.dumps({k: list(v) for k, v in RANGES.items()})}
forms: sampled (drawn from measured song-form statistics for the stage; the default,
use it unless the description asks for a specific form; form_temperature sets how
unusual: 0.3 = the most common forms, 2.5 = anything goes), loop (one section of
`bars` bars, no structure), aaba (32-bar standard),
pop (verse/chorus/bridge), jam (head, solos, breakdown), blues (12-bar choruses),
through (through-composed, no repeats). section_bars = length of a main section;
repetition = how literally motifs come back (high = hooky); arc = how much the
arrangement builds and drops between sections.
instrument voices: {json.dumps(VOICES)}
Synth voices: pluck = plucked string; epiano = FM electric piano; organ = synth
organ; acid = squelchy resonant bass; sub = deep round bass; bowed = bowed string;
fm = FM synth lead; pad = synth pad.
Sampled voices (real instrument recordings): piano, rhodes, guitar/clean_guitar
(clean electric), overdrive and power_guitar (distorted electric), acoustic_guitar,
sax (alto), tenor_sax, muted_trumpet, horn (French horn), trombone, horns (brass
section), violin, strings (string section), hammond (drawbar organ), harmonica,
vibes, choir; basses electric (finger), picked, upright, fretless.
Guitar chord voices are strummed.
drum kits: synth (synthesized drums) or a sampled kit: {json.dumps(DRUM_KIT_NAMES[1:])}
(room = live acoustic room; power = big rock kit; electronic and 808 = drum machines;
jazz and brush = light jazz kits)
scales: {list(SCALES)}  ("neutral" has quarter-tone thirds/sevenths)

Stages follow Lena & Peterson's genre life cycle:
1 avant-garde (unstable, experimental), 2 scene (raw, live, local),
3 industry (polished, on-grid, compressed), 4 traditionalist (heritage, warm).
Stage presets: {json.dumps(STAGES)}

Meanings: syncopation = off-beat emphasis; swing = late off-beat eighths;
tempo_drift = how much the tempo wanders; microtonal_drift_cents = pitch
looseness; brightness = filter openness; fm_index = metallic/bell harshness of
the lead; grit = distortion and hiss; compression = loudness/polish;
melody_wander = leapiness; reverb = room size and wetness. Put a one-sentence rationale in "reason" naming the knobs you moved."""


def describe(text: str, seed: int = 1, timeout: float = 120) -> tuple[Settings, str]:
    url = os.environ.get("SPARK_MUSIC_LLM_URL", DEFAULT_URL).rstrip("/") + "/chat/completions"
    model = os.environ.get("SPARK_MUSIC_LLM_MODEL", DEFAULT_MODEL)
    body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": text}],
        "temperature": 0.4,
        "max_tokens": 1500,
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "settings", "schema": _schema()}},
    }
    req = urllib.request.Request(url, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    content = data["choices"][0]["message"]["content"]
    raw = json.loads(content[content.find("{"): content.rfind("}") + 1])
    reason = str(raw.pop("reason", ""))
    raw["seed"] = seed
    return Settings.from_dict(raw), reason
