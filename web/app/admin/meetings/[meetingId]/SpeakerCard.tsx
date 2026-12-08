"use client";

import { useEffect, useState } from "react";
import {
  acceptSuggestion, clearLocalPerson, linkPolitician, markSpeaker, mergeCheck,
  mergeSpeakers, rejectSuggestion, searchLocalPeople, searchPoliticians, setLearn, setLocalPerson,
  setName, unlinkPolitician, unrejectSuggestion,
} from "@/lib/reviewQueries";
import type {
  LocalPersonHit, PoliticianHit, ReviewSpeaker, SpeakerReview, SpeakerStatus,
} from "@/lib/reviewTypes";
import {
  acceptSuggestionFlow, clipStart, clipsToShow, labelChoiceText, learnVoiceChecked, mergeFlow,
  linkText, shouldSearch, searchFailed, showLearnToggle, shownName, speakerChoiceText, statusChip, suggestionLinkText,
  suggestionView,
} from "@/lib/speakerCard";

function fmt(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

export default function SpeakerCard({
  meetingId, speaker, others, onPlay, onChanged, onMerged,
}: {
  meetingId: string;
  speaker: ReviewSpeaker;
  /** Every other speaker in the meeting: the merge targets. */
  others: ReviewSpeaker[];
  onPlay: (start: number) => void;
  onChanged: (r: SpeakerReview) => void;
  /** Called after a merge request succeeds; the panel reloads the whole review. */
  onMerged?: (pending: boolean) => void;
}) {
  const [query, setQuery] = useState("");
  const [pols, setPols] = useState<PoliticianHit[]>([]);
  const [locals, setLocals] = useState<LocalPersonHit[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [searchError, setSearchError] = useState(false);

  const label = speaker.label;
  const name = shownName(speaker);

  useEffect(() => {
    setSearchError(false);
    if (!shouldSearch(query)) { setPols([]); setLocals([]); return; }
    const q = query.trim();
    let stale = false;
    const t = setTimeout(async () => {
      const results = await Promise.allSettled([searchPoliticians(q), searchLocalPeople(q)]);
      if (stale) return;
      const [p, l] = results;
      setPols(p.status === "fulfilled" ? p.value : []);
      setLocals(l.status === "fulfilled" ? l.value : []);
      setSearchError(searchFailed(results));
    }, 250);
    return () => { stale = true; clearTimeout(t); };
  }, [query]);

  async function run(fn: () => Promise<SpeakerReview | void>) {
    setBusy(true);
    setError(null);
    try {
      const r = await fn();
      if (r) onChanged(r);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  const picked = () => { setSearchError(false); setQuery(""); setPols([]); setLocals([]); };

  async function doMerge(target: string) {
    setBusy(true);
    setError(null);
    try {
      const res = await mergeFlow(
        { mergeCheck, mergeSpeakers }, meetingId, label, target,
        (c) => confirm(
          `These voices do not look alike (${c.verdict}). Merge ${speakerChoiceText(speaker)} into ${labelChoiceText(target, others)} anyway?`,
        ),
      );
      if (res) onMerged?.(res.pending);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Merge failed.");
    } finally {
      setBusy(false);
    }
  }

  const sug = suggestionView(speaker);
  const link = linkText(speaker);
  const markValue = speaker.review?.speakerStatus ?? "";

  return (
    <div className="speakerCard">
      <div className="speakerCardHead">
        <strong>{label}</strong>
        <span className="speakerCardMeta">{speaker.segmentCount} segments</span>
        <span className="statusChip">{statusChip(speaker)}</span>
      </div>

      <div className="speakerCardName">{name ?? <em>No name yet</em>}</div>
      {link && <div className="speakerCardMeta">{link}</div>}

      {speaker.clips.length > 0 && (
        <div className="speakerCardClips">
          {clipsToShow(speaker).map((c, i) => (
            <button key={i} type="button" onClick={() => onPlay(clipStart(c))}>
              ▶ {fmt(c.start)}
            </button>
          ))}
        </div>
      )}

      {sug && !sug.rejected && (
        <div className="speakerCardSuggestion">
          Suggested: {sug.name}{" "}
          <span className="speakerCardMeta">({suggestionLinkText(speaker.suggestion!)})</span>{" "}
          <button
            type="button"
            disabled={busy}
            onClick={() => run(() => acceptSuggestionFlow(
              { acceptSuggestion }, meetingId, label, onChanged,
            ))}
          >
            Accept
          </button>{" "}
          <button
            type="button"
            disabled={busy}
            onClick={() => run(() => rejectSuggestion(meetingId, label))}
          >
            Reject
          </button>
        </div>
      )}
      {sug && sug.rejected && (
        <div className="speakerCardSuggestion speakerCardMeta">
          Suggestion rejected: {sug.name}{" "}
          <button
            type="button"
            disabled={busy}
            onClick={() => run(() => unrejectSuggestion(meetingId, label))}
          >
            Undo
          </button>
        </div>
      )}

      <div className="speakerCardSearch">
        <input
          type="search"
          placeholder="Search a name…"
          aria-label={`Name for ${label}`}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {searchError && <p className="speakerCardMeta" role="alert">Search failed. Try again.</p>}
        {shouldSearch(query) && (
          <ul className="speakerCardResults">
            {pols.map((p) => (
              <li key={p.politicianId}>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => run(async () => {
                    const r = await linkPolitician(meetingId, label, {
                      politicianId: p.politicianId, politicianSlug: p.politicianSlug, name: p.name,
                    });
                    picked();
                    return r;
                  })}
                >
                  {p.name} <span className="speakerCardMeta">{p.office}</span>
                </button>
              </li>
            ))}
            {locals.map((p) => (
              <li key={p.slug}>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => run(async () => {
                    const r = await setLocalPerson(meetingId, label, { localSlug: p.slug, name: p.name });
                    picked();
                    return r;
                  })}
                >
                  {p.name} {p.role && <span className="speakerCardMeta">{p.role}</span>}
                </button>
              </li>
            ))}
            <li>
              <button
                type="button"
                disabled={busy}
                onClick={() => run(async () => {
                  const r = await setName(meetingId, label, query.trim());
                  picked();
                  return r;
                })}
              >
                Use &lsquo;{query.trim()}&rsquo; as a name
              </button>
            </li>
          </ul>
        )}
      </div>

      <div className="speakerCardRow">
        <label>
          Mark{" "}
          <select
            value={markValue}
            disabled={busy}
            onChange={(e) => {
              const v = e.target.value;
              run(() => markSpeaker(meetingId, label, (v || null) as SpeakerStatus));
            }}
          >
            <option value="">Clear</option>
            <option value="unidentified">Unidentified</option>
            <option value="non_speaker">Not a speaker</option>
          </select>
        </label>
        {others.length > 0 && (
          <label>
            Merge into{" "}
            <select
              value=""
              disabled={busy}
              onChange={(e) => { if (e.target.value) doMerge(e.target.value); }}
            >
              <option value="">Choose…</option>
              {others.map((o) => (
                <option key={o.label} value={o.label}>{speakerChoiceText(o, { segments: true })}</option>
              ))}
            </select>
          </label>
        )}
      </div>

      {(speaker.review?.politicianId || speaker.review?.localSlug) && (
        <div className="speakerCardRow">
          <button
            type="button"
            disabled={busy}
            onClick={() => run(() =>
              speaker.review?.politicianId
                ? unlinkPolitician(meetingId, label)
                : clearLocalPerson(meetingId, label))}
          >
            Remove link
          </button>
        </div>
      )}

      {showLearnToggle(speaker) && (
        <label className="speakerCardLearn">
          <input
            type="checkbox"
            checked={learnVoiceChecked(speaker)}
            disabled={busy}
            onChange={(e) => run(() => setLearn(meetingId, label, e.target.checked))}
          />{" "}
          Learn this voice
        </label>
      )}

      {error && <p className="adminError" role="alert">{error}</p>}
    </div>
  );
}
