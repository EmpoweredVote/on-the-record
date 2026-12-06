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
