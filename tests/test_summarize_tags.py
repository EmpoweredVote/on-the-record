"""Speaker tags in summaries: transcripts carry [[LABEL]] tags and prompts demand them."""
from types import SimpleNamespace

from src import summarize
from src.models import Segment, SummarySection


def _seg(i, label, name, text):
    return Segment(segment_id=i, start_time=float(i), end_time=float(i) + 1,
                   speaker_label=label, speaker_name=name, text=text)


class _FakeClient:
    def __init__(self, reply="ok"):
        self.calls = []
        self.messages = self
        self._reply = reply

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(text=self._reply)])


def test_condensed_transcript_uses_tag_and_name():
    out = summarize._condensed_transcript([_seg(0, "SPEAKER_03", "Jane Doe", "Hello")])
    assert "[[SPEAKER_03]] (Jane Doe): Hello" in out


def test_condensed_and_full_transcript_unnamed():
    segs = [_seg(0, "SPEAKER_01", None, "Hi")]
    assert "[[SPEAKER_01]] (unnamed): Hi" in summarize._condensed_transcript(segs)
    assert "[[SPEAKER_01]] (unnamed): Hi" in summarize._full_section_transcript(segs, 0, 0)


def test_full_section_transcript_uses_tag_and_name():
    out = summarize._full_section_transcript([_seg(0, "SPEAKER_03", "Jane Doe", "Hello")], 0, 0)
    assert "[[SPEAKER_03]] (Jane Doe): Hello" in out


def test_prompts_contain_tag_instruction():
    ins = summarize.TAG_INSTRUCTION
    assert ins == ('Refer to every speaker only by their tag exactly as written, for example '
                   '[[SPEAKER_03]]. Never write a speaker\'s name or a description such as '
                   '"an unidentified speaker" instead of the tag.')
    for p in (summarize._SUMMARIZE_DISCUSSION_SYSTEM, summarize._EXECUTIVE_SYSTEM,
              summarize._INTERVIEW_SUMMARIZE_SYSTEM, summarize._INTERVIEW_EXECUTIVE_SYSTEM):
        assert ins in p
    for p in (summarize._CLASSIFY_SYSTEM, summarize._EXTRACT_ROLL_CALL_SYSTEM,
              summarize._EXTRACT_VOTE_SYSTEM, summarize._INTERVIEW_CLASSIFY_SYSTEM):
        assert ins not in p


def test_brief_section_prompt_has_instruction():
    client = _FakeClient()
    summarize._brief_section_summary(client, "opening", "[[SPEAKER_00]] (unnamed): hi", None)
    assert summarize.TAG_INSTRUCTION in client.calls[0]["messages"][0]["content"]


def test_untagged_mentions_finds_bare_name():
    text = "[[SPEAKER_03]] asked a question. Jane Doe replied."
    assert summarize.untagged_speaker_mentions(text, ["Jane Doe", "Bob"]) == ["Jane Doe"]


def test_untagged_mentions_ignores_name_inside_tag_and_empty():
    assert summarize.untagged_speaker_mentions("[[Jane]] spoke", ["Jane"]) == []
    assert summarize.untagged_speaker_mentions("", ["Jane"]) == []
    assert summarize.untagged_speaker_mentions("text", ["", "  "]) == []


def test_untagged_mentions_word_boundary_case_insensitive():
    assert summarize.untagged_speaker_mentions("Janet spoke", ["Jane"]) == []
    assert summarize.untagged_speaker_mentions("then jane spoke", ["Jane"]) == ["Jane"]


def test_resolve_speaker_tags():
    names = {"SPEAKER_03": "Jane Doe"}
    out = summarize.resolve_speaker_tags("[[SPEAKER_03]] spoke; [[SPEAKER_09]] replied.", names)
    assert out == "Jane Doe spoke; Unidentified speaker replied."
    assert summarize.resolve_speaker_tags("", names) == ""


def _meeting(speakers=None):
    from src.models import Meeting
    return Meeting(
        meeting_id="m1", city="Town", date="2026-01-01", meeting_type="Council",
        audio_source="x", duration_seconds=10.0,
        segments=[_seg(0, "SPEAKER_00", "Seg Name", "x"), _seg(1, "SPEAKER_03", "Jane Doe", "y")],
        speakers=speakers or {},
    )


def test_speaker_names_by_label_prefers_meeting_speakers():
    from src.models import SpeakerMapping
    m = _meeting({"SPEAKER_00": SpeakerMapping(speaker_label="SPEAKER_00", speaker_name="Map Name")})
    assert summarize.speaker_names_by_label(m) == {"SPEAKER_00": "Map Name", "SPEAKER_03": "Jane Doe"}


def test_export_summary_resolves_tags(tmp_path):
    from src.export import export_summary_markdown
    from src.models import MeetingSummary
    summary = MeetingSummary(
        executive_summary="[[SPEAKER_03]] led. [[SPEAKER_07]] objected.",
        highlights=["[[SPEAKER_03]] moved"],
        sections=[SummarySection(section_type="discussion", title="T", content="[[SPEAKER_03]] said hi",
                                 start_time=0.0, end_time=0.0)],
    )
    out = export_summary_markdown(summary, _meeting(), tmp_path / "s.md").read_text()
    assert "[[" not in out
    assert "Jane Doe led. Unidentified speaker objected." in out
    assert "- Jane Doe moved" in out and "Jane Doe said hi" in out


def test_classify_prompts_forbid_tags_in_titles():
    for p in (summarize._CLASSIFY_SYSTEM, summarize._INTERVIEW_CLASSIFY_SYSTEM):
        assert summarize.NO_TAG_IN_TITLES in p


def test_extraction_prompts_ask_for_names():
    for p in (summarize._EXTRACT_ROLL_CALL_SYSTEM, summarize._EXTRACT_VOTE_SYSTEM):
        assert summarize.MEMBER_NAME_INSTRUCTION in p


def test_interview_exec_prompt_uses_tag():
    assert "[subject name]" not in summarize._INTERVIEW_EXECUTIVE_SYSTEM
    assert "tag" in summarize._INTERVIEW_EXECUTIVE_SYSTEM.split("Open with")[1].split("\n")[0]
