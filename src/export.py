"""Stage 6: Export transcripts to JSON, Markdown, and SRT formats."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .models import Meeting, MeetingSummary, Segment
from .summarize import resolve_speaker_tags, speaker_names_by_label


def _format_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _format_srt_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS,mmm for SRT."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _speaker_display(seg: Segment) -> str:
    """Get display name for a segment's speaker."""
    return seg.speaker_name or seg.speaker_label


def _metadata_lines(meeting: Meeting) -> list[str]:
    """Build the metadata block rendered under the H1 of markdown exports.

    Links back to the original video/audio so transcripts can be verified
    against their source. Local file paths render as basename only to avoid
    leaking the operator's filesystem layout.
    """
    lines = []

    source = (meeting.audio_source or "").strip()
    if source.startswith(("http://", "https://")):
        lines.append(f"- **Source:** [{source}]({source})")
    elif source:
        lines.append(f"- **Source file:** {Path(source).name}")

    if meeting.duration_seconds:
        lines.append(f"- **Duration:** {_format_timestamp(meeting.duration_seconds)}")

    if meeting.meeting_id:
        lines.append(f"- **Meeting ID:** {meeting.meeting_id}")

    meta = meeting.processing_metadata
    if meta:
        parts = []
        if meta.transcription_model:
            parts.append(f"whisper {meta.transcription_model}")
        if meta.diarization_model:
            parts.append(meta.diarization_model)
        if meta.pipeline_version:
            parts.append(f"CouncilScribe v{meta.pipeline_version}")
        if parts:
            lines.append(f"- **Pipeline:** {' · '.join(parts)}")

    if lines:
        lines.extend(["", "---"])
    return lines


def export_markdown(meeting: Meeting, output_path: str | Path) -> Path:
    """Export transcript as readable Markdown.

    Format: **[HH:MM:SS] Speaker Name:**\\nText
    """
    output_path = Path(output_path)
    lines = []

    # Header
    title = f"{meeting.city} {meeting.meeting_type}"
    lines.append(f"# {title} — {meeting.date}")
    lines.append("")
    meta_lines = _metadata_lines(meeting)
    if meta_lines:
        lines.extend(meta_lines)
        lines.append("")

    for seg in meeting.segments:
        if not seg.text:
            continue
        ts = _format_timestamp(seg.start_time)
        speaker = _speaker_display(seg)
        lines.append(f"**[{ts}] {speaker}:**")
        lines.append(seg.text)
        lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def export_json(meeting: Meeting, output_path: str | Path) -> Path:
    """Export full meeting data as structured JSON."""
    output_path = Path(output_path)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(meeting.to_dict(), f, indent=2, ensure_ascii=False)
    return output_path


def _split_into_sentences(text: str) -> list[str]:
    """Split text at sentence boundaries for SRT subtitle chunking."""
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p for p in parts if p.strip()]


def export_srt(meeting: Meeting, output_path: str | Path, max_chars: int = 80) -> Path:
    """Export transcript as SRT subtitles.

    Long segments are split at sentence boundaries. Each subtitle
    is prefixed with [Speaker Name].
    """
    output_path = Path(output_path)
    entries = []
    counter = 1

    for seg in meeting.segments:
        if not seg.text:
            continue

        speaker = _speaker_display(seg)
        duration = seg.end_time - seg.start_time

        sentences = _split_into_sentences(seg.text)
        if not sentences:
            continue

        # If the segment is short enough, emit as a single subtitle
        if len(seg.text) <= max_chars or len(sentences) == 1:
            entries.append(
                _srt_entry(counter, seg.start_time, seg.end_time, speaker, seg.text)
            )
            counter += 1
        else:
            # Split across sentences with proportional timing
            total_len = sum(len(s) for s in sentences)
            current_time = seg.start_time
            for sentence in sentences:
                frac = len(sentence) / total_len if total_len > 0 else 1.0
                end_time = current_time + duration * frac
                entries.append(
                    _srt_entry(counter, current_time, end_time, speaker, sentence)
                )
                counter += 1
                current_time = end_time

    output_path.write_text("\n".join(entries), encoding="utf-8")
    return output_path


def _srt_entry(
    index: int, start: float, end: float, speaker: str, text: str
) -> str:
    """Format a single SRT subtitle entry."""
    return (
        f"{index}\n"
        f"{_format_srt_timestamp(start)} --> {_format_srt_timestamp(end)}\n"
        f"[{speaker}] {text}\n"
    )


def export_summary_markdown(summary: MeetingSummary, meeting: Meeting, output_path: str | Path) -> Path:
    """Export meeting summary as readable Markdown."""
    output_path = Path(output_path)
    lines = []
    names = speaker_names_by_label(meeting)

    def resolve(text):
        return resolve_speaker_tags(text, names)

    title = f"{meeting.city} {meeting.meeting_type}"
    lines.append(f"# {title} — {meeting.date}")
    lines.append("")
    meta_lines = _metadata_lines(meeting)
    if meta_lines:
        lines.extend(meta_lines)
        lines.append("")

    # Executive summary
    if summary.executive_summary:
        lines.append("## Executive Summary")
        lines.append("")
        lines.append(resolve(summary.executive_summary))
        lines.append("")

    # Key decisions
    if summary.highlights:
        lines.append("## Highlights")
        lines.append("")
        for decision in summary.highlights:
            lines.append(f"- {resolve(decision)}")
        lines.append("")

    lines.append("---")
    lines.append("")

    # Sections
    for section in summary.sections:
        ts = _format_timestamp(section.start_time)
        if section.end_time > 0:
            ts_end = _format_timestamp(section.end_time)
            lines.append(f"### {resolve(section.title)} [{ts}–{ts_end}]")
        else:
            lines.append(f"### {resolve(section.title)} [{ts}]")
        lines.append("")
        if section.content:
            lines.append(resolve(section.content))
            lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def export_all(meeting: Meeting, export_dir: str | Path) -> dict[str, Path]:
    """Run all exporters. Returns dict of format -> filepath."""
    from .clip import absolutize_meeting_times
    meeting = absolutize_meeting_times(meeting)
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)

    results = {
        "markdown": export_markdown(meeting, export_dir / "transcript.md"),
        "json": export_json(meeting, export_dir / "transcript.json"),
        "srt": export_srt(meeting, export_dir / "subtitles.srt"),
    }

    if meeting.summary:
        results["summary"] = export_summary_markdown(
            meeting.summary, meeting, export_dir / "summary.md"
        )

    return results
