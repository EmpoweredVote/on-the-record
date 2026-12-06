"""Stage 5: Meeting summary generation.

Two-pass pipeline (models come from config; calls go through make_llm_client):
  Pass 1 (classify model)   — Classify transcript into sections (roll call, discussion, vote, etc.)
  Pass 2 (synthesize model) — Summarize each substantive section + generate executive summary
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Optional

from . import config
from .event_kinds import INTERVIEW_KINDS as _INTERVIEW_KINDS, summary_subject
from .llm_providers import llm_call_site, make_llm_client
from .models import Meeting, MeetingSummary, Segment, SummarySection
from .summary_sections import normalize_raw_sections


def _framed(template: str, event_kind: Optional[str]) -> str:
    """Fill {subject}/{short_subject} in a prompt with the event-kind noun.

    str.replace, not str.format: the templates contain literal JSON braces.
    Every subject noun starts with a consonant sound, so "a {subject}" reads.
    """
    full, short = summary_subject(event_kind)
    return template.replace("{subject}", full).replace("{short_subject}", short)


def _format_ts(seconds: float) -> str:
    """Format seconds as MM:SS or H:MM:SS."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


# ---------------------------------------------------------------------------
# Transcript formatting helpers
# ---------------------------------------------------------------------------

NO_TAG_IN_TITLES = (
    'Section titles must never contain speaker tags like [[SPEAKER_03]] or the word '
    '"unnamed"; use topic words instead.'
)

MEMBER_NAME_INSTRUCTION = (
    'List members by the name in parentheses after the tag, never the tag itself '
    'and never "unnamed".'
)

TAG_INSTRUCTION = (
    "Refer to every speaker only by their tag exactly as written, for example "
    "[[SPEAKER_03]]. Never write a speaker's name or a description such as "
    "\"an unidentified speaker\" instead of the tag."
)

_TAG_RE = re.compile(r"\[\[[^\]]*\]\]")


def _speaker_tag(seg: Segment) -> str:
    """`[[LABEL]] (name)` — the API resolves the tag to the current display name."""
    return f"[[{seg.speaker_label}]] ({seg.speaker_name or 'unnamed'})"


def untagged_speaker_mentions(text: str, names: list[str]) -> list[str]:
    """Names from `names` that appear in `text` outside a [[tag]] (whole-word, case-insensitive)."""
    outside = _TAG_RE.sub(" ", text or "")
    found = []
    for name in names:
        name = (name or "").strip()
        if not name or name in found:
            continue
        if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", outside, re.IGNORECASE):
            found.append(name)
    return found


UNIDENTIFIED_SPEAKER = "Unidentified speaker"


def speaker_names_by_label(meeting: Meeting) -> dict[str, str]:
    """label -> display name, from meeting.speakers then segments."""
    names = {}
    for seg in meeting.segments:
        if seg.speaker_name:
            names.setdefault(seg.speaker_label, seg.speaker_name)
    for label, m in meeting.speakers.items():
        if getattr(m, "speaker_name", None):
            names[label] = m.speaker_name
    return names


def resolve_speaker_tags(text: str, names_by_label: dict[str, str]) -> str:
    """Replace each [[LABEL]] with that label's name, else "Unidentified speaker"."""
    return re.sub(
        r"\[\[([^\]]*)\]\]",
        lambda m: names_by_label.get(m.group(1).strip()) or UNIDENTIFIED_SPEAKER,
        text or "",
    )


def _condensed_transcript(segments: list[Segment], max_chars_per_seg: int = 120) -> str:
    """Build a condensed transcript for section classification.

    Shows timestamp, speaker, and truncated text for each segment.
    This keeps the input small enough for efficient classification.
    """
    lines = []
    for seg in segments:
        if not seg.text:
            continue
        speaker = _speaker_tag(seg)
        ts = _format_ts(seg.start_time)
        text = seg.text[:max_chars_per_seg]
        if len(seg.text) > max_chars_per_seg:
            text += "..."
        lines.append(f"[{ts}] (seg {seg.segment_id}) {speaker}: {text}")
    return "\n".join(lines)


def chapters_to_segment_hints(
    chapters: list[dict],
    segments: list[Segment],
) -> list[dict]:
    """Map chapter start times to segment indices for use as a classifier prior.

    Each chapter start snaps to the segment that contains it (the last segment
    whose start_time <= the chapter start), or segment 0 when the chapter
    precedes all segments.
    Returns [{start_segment, end_segment, title}] where start_segment/end_segment
    are Segment.segment_id values (matching the classifier's numbering), with
    end_segment inferred from the next chapter's start.
    """
    if not chapters or not segments:
        return []

    def _pos_for(t: float) -> int:
        # Positional index of the last segment starting at or before t;
        # 0 if t precedes all segments.
        idx = 0
        for i, seg in enumerate(segments):
            if seg.start_time <= t:
                idx = i
            else:
                break
        return idx

    starts = [_pos_for(c["start_time"]) for c in chapters]
    hints = []
    for i, chap in enumerate(chapters):
        start_pos = starts[i]
        if i + 1 < len(chapters):
            end_pos = starts[i + 1] - 1
        else:
            end_pos = len(segments) - 1
        if end_pos < start_pos:
            # A later chapter snaps to the same (or earlier) segment, leaving
            # this one no room of its own — drop it to avoid overlapping,
            # contradictory boundary hints.
            continue
        hints.append({
            "start_segment": segments[start_pos].segment_id,
            "end_segment": segments[end_pos].segment_id,
            "title": chap.get("title", ""),
        })
    return hints


def _format_chapter_hint(hints: list[dict]) -> str:
    """Render segment hints as prompt guidance, or '' when there are none."""
    if not hints:
        return ""
    lines = [
        f'- segments {h["start_segment"]}-{h["end_segment"]}: "{h["title"]}"'
        for h in hints
    ]
    listing = "\n".join(lines)
    return (
        "\n\nThe video creator provided these chapter boundaries and titles:\n"
        f"{listing}\n"
        "Strongly prefer these boundaries and titles. Keep each title VERBATIM if "
        "it is neutral and descriptive. Rewrite a title only if it is clickbait, "
        "promotional, or ALL-CAPS hype. Adjust boundaries only if clearly wrong."
    )


def _full_section_transcript(segments: list[Segment], start: int, end: int) -> str:
    """Build full transcript text for a range of segments."""
    lines = []
    for seg in segments:
        if seg.segment_id < start or seg.segment_id > end:
            continue
        if not seg.text:
            continue
        speaker = _speaker_tag(seg)
        ts = _format_ts(seg.start_time)
        lines.append(f"[{ts}] {speaker}: {seg.text}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pass 1: Section classification
# ---------------------------------------------------------------------------

_CLASSIFY_SYSTEM = """You are an expert at analyzing {subject} transcripts.
Your job is to identify the structural sections of the meeting from the transcript.
""" + NO_TAG_IN_TITLES + """

Section types:
- opening: Call to order, procedural opening
- roll_call: Roll call, attendance taking
- consent_agenda: Consent agenda items (usually passed as a batch)
- discussion: Substantive discussion on an agenda item (the most important sections)
- public_comment: Public comment period
- vote: A distinct voting moment (if embedded in a discussion, include it in the discussion section)
- procedural: Motions, seconds, parliamentary procedure, announcements
- closing: Adjournment, closing remarks

Rules:
- Every segment must belong to exactly one section
- Sections are contiguous ranges of segments
- A long discussion on one topic = one section; a new topic = new section
- Give each section a descriptive title (e.g., "Discussion: Affordable Housing Ordinance")
- For roll_call sections, title should be "Roll Call"
- For consent_agenda, title should describe what was on the consent agenda
- Keep the number of sections reasonable (typically 5-20 for a full meeting)

Respond with ONLY valid JSON in this format:
{
  "sections": [
    {"type": "opening", "start_segment": 0, "end_segment": 5, "title": "Call to Order"},
    {"type": "roll_call", "start_segment": 6, "end_segment": 18, "title": "Roll Call"},
    ...
  ]
}"""


@llm_call_site("summarize.classify")
def _classify_sections_chunk(
    client,
    condensed: str,
    chapter_hint: str = "",
    model: Optional[str] = None,
    debug: Optional[list] = None,
    event_kind: Optional[str] = None,
) -> list[dict]:
    """Classify one chunk of transcript into sections.

    model: override for config.SUMMARY_CLASSIFY_MODEL — the eval harness
    (scripts/eval_summary_classify.py) uses this to replay classification with
    a candidate OpenRouter model; production call sites leave it unset.
    debug: optional list the caller can pass to record one {"parsed": bool,
    ...} entry per call, distinguishing a genuine JSON-parse failure from a
    model that legitimately returned zero sections. Unused in production.
    """
    message = client.messages.create(
        model=model or config.SUMMARY_CLASSIFY_MODEL,
        max_tokens=config.SUMMARY_MAX_TOKENS_CLASSIFY,
        system=_framed(_CLASSIFY_SYSTEM, event_kind),
        messages=[{
            "role": "user",
            "content": _framed(
                "Classify this {short_subject} transcript into sections:\n\n", event_kind
            ) + f"{condensed}{chapter_hint}",
        }],
    )

    text = message.content[0].text
    # Extract JSON from response (handle markdown code fences)
    json_match = re.search(r"\{[\s\S]*\}", text)
    if not json_match:
        if debug is not None:
            debug.append({"parsed": False, "reason": "no_json_found"})
        return []

    try:
        data = json.loads(json_match.group())
        sections = data.get("sections", [])
        if debug is not None:
            debug.append({"parsed": True, "n_sections": len(sections)})
        return sections
    except json.JSONDecodeError:
        if debug is not None:
            debug.append({"parsed": False, "reason": "json_decode_error"})
        return []


def classify_sections(
    client,
    segments: list[Segment],
    chapter_hint: str = "",
    model: Optional[str] = None,
    debug: Optional[list] = None,
    event_kind: Optional[str] = None,
) -> list[dict]:
    """Classify the full transcript into sections, chunking if needed.

    model / debug: see _classify_sections_chunk — threaded through unchanged
    for the eval harness; production call sites leave both unset.
    event_kind: names the event in the prompt (see event_kinds.summary_subject).
    """
    chunk_size = config.SUMMARY_CHUNK_SIZE

    if len(segments) <= chunk_size:
        condensed = _condensed_transcript(segments)
        return _classify_sections_chunk(
            client, condensed, chapter_hint=chapter_hint, model=model, debug=debug,
            event_kind=event_kind,
        )

    # Chunked path: hint segment indices span the whole transcript, not a chunk,
    # so we do not inject it here (falls back to today's behavior).
    # Chunks are back-to-back, not overlapping; the merge below joins a section
    # that a chunk boundary split in two.
    all_sections = []
    for i in range(0, len(segments), chunk_size):
        chunk = segments[i : i + chunk_size]
        condensed = _condensed_transcript(chunk)
        chunk_sections = _classify_sections_chunk(
            client, condensed, model=model, debug=debug, event_kind=event_kind
        )
        all_sections.extend(chunk_sections)

    # Merge adjacent sections of the same type at chunk boundaries
    merged = []
    for sec in all_sections:
        if (
            merged
            and merged[-1]["type"] == sec["type"]
            and sec["start_segment"] <= merged[-1]["end_segment"] + 2
        ):
            merged[-1]["end_segment"] = sec["end_segment"]
            # Keep the more descriptive title
            if len(sec.get("title", "")) > len(merged[-1].get("title", "")):
                merged[-1]["title"] = sec["title"]
        else:
            merged.append(sec)

    return merged


# ---------------------------------------------------------------------------
# Pass 2: Section summaries (synthesize model) + structured extraction (classify model)
# ---------------------------------------------------------------------------

_SUMMARIZE_DISCUSSION_SYSTEM = """You are summarizing a section of a {subject} for citizens who want to understand what happened.

Write a clear, informative summary in markdown. Include:
- What topic/item was being discussed
- Key points raised by each speaker (attribute quotes and positions to specific people)
- Any motions or amendments proposed
- The outcome (if a vote occurred, include the result and who voted how)
- Relevant context that helps a citizen understand why this matters

Keep it concise but substantive — aim for 3-8 bullet points or short paragraphs.
Use > blockquote format for notable direct quotes with speaker attribution.
Include timestamps in [MM:SS] format when referencing specific moments.

Respond with ONLY the markdown summary content. Do NOT include a title/heading — just the summary body.
Do not start with "## ..." or "# ..." — the title is added separately.

""" + TAG_INSTRUCTION


_EXTRACT_ROLL_CALL_SYSTEM = """You are extracting roll call information from a {subject} transcript.
""" + MEMBER_NAME_INSTRUCTION + """

Respond with ONLY valid JSON:
{
  "present": ["Name1", "Name2"],
  "absent": ["Name3"],
  "notes": "any relevant notes (e.g., 'arrived late', 'left early')"
}

If you can't determine attendance clearly, include your best interpretation and note uncertainty."""


_EXTRACT_VOTE_SYSTEM = """You are extracting vote information from a {subject} transcript section.
""" + MEMBER_NAME_INSTRUCTION + """

Respond with ONLY valid JSON:
{
  "votes": [
    {
      "resolution": "Resolution 26-04 or descriptive name",
      "description": "Brief description of what was voted on",
      "result": "passed" or "failed" or "tabled",
      "vote_type": "unanimous" or "roll_call" or "voice",
      "yea": ["Name1", "Name2"],
      "nay": ["Name3"],
      "abstain": [],
      "absent": []
    }
  ]
}

If vote details aren't clear, include what you can determine and note uncertainty in the description."""


@llm_call_site("summarize.synthesize")
def _summarize_discussion(
    client,
    section_transcript: str,
    title: str,
    model: Optional[str] = None,
    event_kind: Optional[str] = None,
) -> str:
    """Generate a rich summary of a discussion section (synthesize model).

    model: override for config.SUMMARY_SYNTHESIZE_MODEL — used by the
    synthesis-stage eval harness (scripts/generate_summary_ab.py); unset in
    production.
    """
    message = client.messages.create(
        model=model or config.SUMMARY_SYNTHESIZE_MODEL,
        max_tokens=config.SUMMARY_MAX_TOKENS_SYNTHESIZE,
        system=_framed(_SUMMARIZE_DISCUSSION_SYSTEM, event_kind),
        messages=[{
            "role": "user",
            "content": f"Meeting section: \"{title}\"\n\nTranscript:\n{section_transcript}",
        }],
    )
    return message.content[0].text.strip()


def _brief_section_summary(client, sec_type: str, section_transcript: str, event_kind) -> str:
    """1-2 sentence classify-model summary for opening/closing/procedural sections."""
    with llm_call_site("summarize.brief"):
        msg = client.messages.create(
            model=config.SUMMARY_CLASSIFY_MODEL,
            max_tokens=512,
            messages=[{
                "role": "user",
                "content": _framed(
                    f"Briefly summarize this {sec_type} section of a {{short_subject}} "
                    f"in 1-2 sentences. {TAG_INSTRUCTION}\n\n", event_kind
                ) + section_transcript,
            }],
        )
    return msg.content[0].text.strip()


@llm_call_site("summarize.rollcall")
def _extract_roll_call(
    client, section_transcript: str, event_kind: Optional[str] = None
) -> str:
    """Extract roll call data and format as markdown."""
    message = client.messages.create(
        model=config.SUMMARY_CLASSIFY_MODEL,  # structured extraction
        max_tokens=1024,
        system=_framed(_EXTRACT_ROLL_CALL_SYSTEM, event_kind),
        messages=[{
            "role": "user",
            "content": f"Extract roll call from:\n\n{section_transcript}",
        }],
    )

    text = message.content[0].text
    json_match = re.search(r"\{[\s\S]*\}", text)
    if not json_match:
        return "_Roll call data could not be extracted._"

    try:
        data = json.loads(json_match.group())
    except json.JSONDecodeError:
        return "_Roll call data could not be parsed._"

    lines = []
    if data.get("present"):
        lines.append(f"**Present:** {', '.join(data['present'])}")
    if data.get("absent"):
        lines.append(f"**Absent:** {', '.join(data['absent'])}")
    else:
        lines.append("**Absent:** None")
    if data.get("notes"):
        lines.append(f"\n_{data['notes']}_")
    return "\n".join(lines)


@llm_call_site("summarize.votes")
def _extract_votes(
    client, section_transcript: str, event_kind: Optional[str] = None
) -> tuple[str, list[dict]]:
    """Extract vote data and format as markdown. Returns (markdown, raw_votes)."""
    message = client.messages.create(
        model=config.SUMMARY_CLASSIFY_MODEL,  # structured extraction
        max_tokens=2048,
        system=_framed(_EXTRACT_VOTE_SYSTEM, event_kind),
        messages=[{
            "role": "user",
            "content": f"Extract votes from:\n\n{section_transcript}",
        }],
    )

    text = message.content[0].text
    json_match = re.search(r"\{[\s\S]*\}", text)
    if not json_match:
        return "_Vote data could not be extracted._", []

    try:
        data = json.loads(json_match.group())
    except json.JSONDecodeError:
        return "_Vote data could not be parsed._", []

    votes = data.get("votes", [])
    lines = []
    for v in votes:
        result = v.get("result", "unknown").upper()
        lines.append(f"**{v.get('resolution', 'Motion')}** — {result}")
        if v.get("description"):
            lines.append(f"_{v['description']}_")
        if v.get("vote_type") == "unanimous":
            lines.append("Vote: Unanimous")
        else:
            if v.get("yea"):
                lines.append(f"Yea: {', '.join(v['yea'])}")
            if v.get("nay"):
                lines.append(f"Nay: {', '.join(v['nay'])}")
            if v.get("abstain"):
                lines.append(f"Abstain: {', '.join(v['abstain'])}")
        lines.append("")

    return "\n".join(lines), votes


# ---------------------------------------------------------------------------
# Pass 3: Executive summary (synthesize model)
# ---------------------------------------------------------------------------

_EXECUTIVE_SYSTEM = """You are writing an executive summary of a {subject} for citizens.

You will receive section summaries from the meeting. Write:

1. An "executive_summary": 3-5 sentences capturing the most important things that happened.
   Write for a citizen who wants to know "what happened at last night's meeting" in 60 seconds.

2. A "key_decisions" list: bullet points of concrete outcomes (votes passed/failed, actions directed, etc.)

Respond with ONLY valid JSON:
{
  "executive_summary": "The council...",
  "key_decisions": [
    "Approved Resolution 26-04 renewing the street repair contract (unanimous)",
    "Passed Affordable Housing Ordinance 7-2 with rental property amendment",
    ...
  ]
}

""" + TAG_INSTRUCTION


# ---------------------------------------------------------------------------
# Interview/Media prompts (news_clip, press_conference)
# ---------------------------------------------------------------------------

_INTERVIEW_CLASSIFY_SYSTEM = """You are analyzing a media interview transcript.
""" + NO_TAG_IN_TITLES + """
Identify the main topics or question clusters discussed. For each topic, provide:
- type: always "topic"
- title: a short descriptive label for what was discussed (e.g. "Tax Policy", "Immigration")
- start_segment / end_segment: the segment range

Return JSON:
{"sections": [{"type": "topic", "start_segment": N, "end_segment": M, "title": "..."}]}"""

_INTERVIEW_SUMMARIZE_SYSTEM = """You are summarizing one topic from a media interview for citizens.
Write 2-4 paragraphs in plain language covering:
- What the interviewer asked
- What the subject said (their position, any specific claims or commitments)
- Any notable quotes (use direct quotes sparingly and accurately)
Do not editorialize. Attribute all claims to the speaker.
""" + TAG_INSTRUCTION

_INTERVIEW_EXECUTIVE_SYSTEM = """You are writing an executive summary of a media interview.
Open with: "In an interview with [outlet], [the subject's tag] discussed..." (use the subject's tag, never their name).
Then 2-3 sentences covering the main topics.
Then extract 3-5 key claims or commitments the subject made as bullet points.
Return JSON: {"executive_summary": "...", "highlights": ["...", "..."]}
""" + TAG_INSTRUCTION


@llm_call_site("summarize.exec")
def _generate_executive_summary(
    client,
    sections: list[SummarySection],
    meeting: Meeting,
    model: Optional[str] = None,
) -> tuple[str, list[str]]:
    """Generate executive summary from section summaries (synthesize model).

    model: override for config.SUMMARY_SYNTHESIZE_MODEL — used by the
    synthesis-stage eval harness; unset in production.
    """
    # Build a condensed view of all sections for the executive summary prompt
    section_text = []
    for sec in sections:
        section_text.append(f"### {sec.title} ({sec.section_type}) [{_format_ts(sec.start_time)}]")
        section_text.append(sec.content)
        section_text.append("")

    meeting_header = f"{meeting.city} {meeting.meeting_type} — {meeting.date}"

    message = client.messages.create(
        model=model or config.SUMMARY_SYNTHESIZE_MODEL,
        max_tokens=2048,
        system=_framed(_EXECUTIVE_SYSTEM, meeting.event_kind),
        messages=[{
            "role": "user",
            "content": (
                f"Meeting: {meeting_header}\n"
                f"Duration: {_format_ts(meeting.duration_seconds)}\n\n"
                f"Section summaries:\n\n{''.join(section_text)}"
            ),
        }],
    )

    text = message.content[0].text
    json_match = re.search(r"\{[\s\S]*\}", text)
    if not json_match:
        return "Executive summary could not be generated.", []

    try:
        data = json.loads(json_match.group())
        return data.get("executive_summary", ""), data.get("key_decisions") or data.get("highlights", [])
    except json.JSONDecodeError:
        return "Executive summary could not be parsed.", []


# ---------------------------------------------------------------------------
# Interview/Media classification and executive summary helpers
# ---------------------------------------------------------------------------

@llm_call_site("summarize.classify")
def _classify_sections_interview(
    client,
    segments: list[Segment],
    chapter_hint: str = "",
    model: Optional[str] = None,
    debug: Optional[list] = None,
) -> list[dict]:
    """Classify interview transcript into topic sections (classify model).

    model / debug: see _classify_sections_chunk — threaded through unchanged
    for the eval harness; production call sites leave both unset.
    """
    condensed = _condensed_transcript(segments)
    message = client.messages.create(
        model=model or config.SUMMARY_CLASSIFY_MODEL,
        max_tokens=config.SUMMARY_MAX_TOKENS_CLASSIFY,
        system=_INTERVIEW_CLASSIFY_SYSTEM,
        messages=[{
            "role": "user",
            "content": f"Classify this interview transcript into topic sections:\n\n{condensed}{chapter_hint}",
        }],
    )
    text = message.content[0].text
    json_match = re.search(r"\{[\s\S]*\}", text)
    if not json_match:
        if debug is not None:
            debug.append({"parsed": False, "reason": "no_json_found"})
        return []
    try:
        data = json.loads(json_match.group())
        sections = data.get("sections", [])
        if debug is not None:
            debug.append({"parsed": True, "n_sections": len(sections)})
        return sections
    except json.JSONDecodeError:
        if debug is not None:
            debug.append({"parsed": False, "reason": "json_decode_error"})
        return []


@llm_call_site("summarize.synthesize")
def _summarize_interview_topic(
    client, section_transcript: str, title: str, model: Optional[str] = None
) -> str:
    """Generate a summary of one interview topic (synthesize model).

    Extracted from generate_summary()'s inline interview branch so the
    synthesis-stage eval harness (scripts/generate_summary_ab.py) can call the
    exact same prompt with a candidate model override. Behavior (including the
    empty-transcript -> "" short-circuit) is unchanged from the inline version.
    """
    if not section_transcript.strip():
        return ""
    message = client.messages.create(
        model=model or config.SUMMARY_SYNTHESIZE_MODEL,
        max_tokens=config.SUMMARY_MAX_TOKENS_SYNTHESIZE,
        system=_INTERVIEW_SUMMARIZE_SYSTEM,
        messages=[{
            "role": "user",
            "content": f"Topic: \"{title}\"\n\nTranscript:\n{section_transcript}",
        }],
    )
    return message.content[0].text.strip()


def _show_notes_hint(meeting: Meeting) -> str:
    """A short 'Show notes:' block for interview classification prompts.

    Podcast/radio notes often name the guest and topics, improving section
    classification. Empty string when there are no notes.
    """
    notes = (meeting.processing_metadata.source_description or "").strip()
    if not notes:
        return ""
    return f"\n\nShow notes (context, may name the guest/topics):\n{notes[:2000]}"


def _resolve_outlet(meeting: Meeting) -> str:
    """Interviewer/outlet for the exec summary.

    Resolution order: a human-set event_org, then the captured source channel,
    then a generic fallback. The raw video TITLE is never used — a clickbait
    title must never land in the 'In an interview with ___' slot.
    """
    if meeting.event_orgs:
        return meeting.event_orgs[0]
    if meeting.processing_metadata.source_channel:
        return meeting.processing_metadata.source_channel
    return "the interviewer"


@llm_call_site("summarize.exec")
def _generate_interview_executive_summary(
    client,
    sections: list[SummarySection],
    meeting: Meeting,
    model: Optional[str] = None,
) -> tuple[str, list[str]]:
    """Generate source-attributed executive summary for interview/media events.

    model: override for config.SUMMARY_SYNTHESIZE_MODEL — used by the
    synthesis-stage eval harness; unset in production.
    """
    outlet = _resolve_outlet(meeting)

    section_text = []
    for sec in sections:
        section_text.append(f"### {sec.title}")
        section_text.append(sec.content)
        section_text.append("")

    message = client.messages.create(
        model=model or config.SUMMARY_SYNTHESIZE_MODEL,
        max_tokens=2048,
        system=_INTERVIEW_EXECUTIVE_SYSTEM,
        messages=[{
            "role": "user",
            "content": (
                f"Outlet: {outlet}\n"
                f"Date: {meeting.date}\n\n"
                f"Topic summaries:\n\n{''.join(section_text)}"
            ),
        }],
    )

    text = message.content[0].text
    json_match = re.search(r"\{[\s\S]*\}", text)
    if not json_match:
        return "Executive summary could not be generated.", []

    try:
        data = json.loads(json_match.group())
        return data.get("executive_summary", ""), data.get("highlights", [])
    except json.JSONDecodeError:
        return "Executive summary could not be parsed.", []


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def _warn_untagged(meeting: Meeting, executive: str, decisions: list[str], sections) -> None:
    """Print one warning line listing speaker names written bare instead of as tags."""
    names = sorted({s.speaker_name for s in meeting.segments if s.speaker_name})
    if not names:
        return
    prose = [executive or "", *[str(d) for d in decisions or []]]
    prose += [sec.content for sec in sections if sec.section_type not in ("roll_call", "vote")]
    bare = untagged_speaker_mentions("\n".join(prose), names)
    if bare:
        print(f"    Warning: summary names speakers without tags: {', '.join(bare)}")


def generate_summary(
    meeting: Meeting,
    progress_callback: Optional[callable] = None,
) -> MeetingSummary:
    """Generate a structured meeting summary.

    Pipeline:
      1. Classify transcript into sections (config.SUMMARY_CLASSIFY_MODEL)
      2. Summarize each section (SUMMARY_SYNTHESIZE_MODEL for discussions,
         SUMMARY_CLASSIFY_MODEL for extraction)
      3. Generate executive summary (SUMMARY_SYNTHESIZE_MODEL)

    Requires the active LLM backend's API key (see
    src.llm_providers.make_llm_client / config.LLM_CLIENT_BACKEND).

    Args:
        meeting: Meeting object with named segments.
        progress_callback: Optional function(step_name, current, total) for progress.

    Returns:
        MeetingSummary with executive summary, key decisions, and section summaries.
    """
    client = make_llm_client()

    segments = [s for s in meeting.segments if s.text]
    if not segments:
        return MeetingSummary(
            executive_summary="No transcript segments available.",
            model=config.SUMMARY_CLASSIFY_MODEL,
            generated_at=datetime.now().isoformat(),
        )

    def _progress(step: str, current: int = 0, total: int = 0):
        if progress_callback:
            progress_callback(step, current, total)

    kind = meeting.event_kind
    is_interview = kind in _INTERVIEW_KINDS

    # --- Pass 1: Classify sections ---
    _progress("classifying sections")
    chapter_hint = _format_chapter_hint(
        chapters_to_segment_hints(
            meeting.processing_metadata.source_chapters or [],
            segments,
        )
    )
    if is_interview:
        raw_sections = _classify_sections_interview(
            client, segments, chapter_hint=chapter_hint + _show_notes_hint(meeting)
        )
    else:
        raw_sections = classify_sections(
            client, segments, chapter_hint=chapter_hint, event_kind=kind
        )

    if not raw_sections:
        return MeetingSummary(
            executive_summary="Could not identify meeting sections from transcript.",
            model=config.SUMMARY_CLASSIFY_MODEL,
            generated_at=datetime.now().isoformat(),
        )

    # Both classifier paths return the model's JSON as-is, and neither prompt
    # requires sections to be ordered or well-formed. Normalize before Pass 2 so
    # an inverted range is summarized from a real transcript rather than an empty
    # one, and so list order is document order for every downstream consumer.
    raw_sections, _clamped, _moved = normalize_raw_sections(raw_sections)
    if _clamped or _moved:
        notes = []
        if _moved:
            notes.append("reordered chronologically")
        if _clamped:
            notes.append(f"{_clamped} inverted range(s) clamped")
        print(f"    Section guards: {', '.join(notes)}")

    print(f"    Identified {len(raw_sections)} sections")

    # --- Pass 2: Summarize each section ---
    summary_sections = []
    total_sections = len(raw_sections)

    # Build timestamp lookup from ALL meeting segments (including empty-text ones)
    all_segments = meeting.segments
    seg_start_map = {s.segment_id: s.start_time for s in all_segments}
    seg_end_map = {s.segment_id: s.end_time for s in all_segments}

    for i, sec in enumerate(raw_sections):
        sec_type = sec.get("type", "procedural")
        title = sec.get("title", f"Section {i + 1}")
        start_seg = sec.get("start_segment", 0)
        end_seg = sec.get("end_segment", start_seg)

        # Resolve timestamps from segment data
        start_time = seg_start_map.get(start_seg, 0.0)
        end_time = seg_end_map.get(end_seg, 0.0)

        section_transcript = _full_section_transcript(segments, start_seg, end_seg)

        _progress(f"summarizing: {title}", i + 1, total_sections)

        if is_interview:
            content = _summarize_interview_topic(client, section_transcript, title)
        elif sec_type == "roll_call":
            content = _extract_roll_call(client, section_transcript, event_kind=kind)
        elif sec_type in ("discussion", "public_comment"):
            content = _summarize_discussion(
                client, section_transcript, title, event_kind=kind
            )
        elif sec_type == "consent_agenda":
            # Synthesize model for consent agenda since it benefits from richer summary
            content = _summarize_discussion(
                client, section_transcript, title, event_kind=kind
            )
        elif sec_type == "vote":
            content, _ = _extract_votes(client, section_transcript, event_kind=kind)
        else:
            # Opening, closing, procedural — brief classify-model summary
            if section_transcript.strip():
                content = _brief_section_summary(client, sec_type, section_transcript, kind)
            else:
                content = ""

        summary_sections.append(SummarySection(
            section_type=sec_type,
            title=title,
            content=content,
            start_time=start_time,
            end_time=end_time,
            start_segment=start_seg,
            end_segment=end_seg,
        ))

    # --- Pass 3: Executive summary ---
    _progress("generating executive summary")
    if is_interview:
        executive, decisions = _generate_interview_executive_summary(client, summary_sections, meeting)
    else:
        executive, decisions = _generate_executive_summary(client, summary_sections, meeting)

    _warn_untagged(meeting, executive, decisions, summary_sections)

    return MeetingSummary(
        executive_summary=executive,
        highlights=decisions,
        sections=summary_sections,
        model=f"{config.SUMMARY_CLASSIFY_MODEL}+{config.SUMMARY_SYNTHESIZE_MODEL}",
        generated_at=datetime.now().isoformat(),
    )
