"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import AdminGate from "@/components/AdminGate";
import MeetingView from "@/app/meetings/[meetingId]/MeetingView";
import { usePathParam } from "@/lib/usePathParam";
import { buildOutline } from "@/lib/outline";
import {
  fetchAdminMeeting, fetchAdminSegments, fetchAdminSummary, fetchAdminVotes,
  promoteMeeting, archiveMeeting,
} from "@/lib/adminQueries";
import { approve, fetchReview } from "@/lib/reviewQueries";
import { applySpeakerChange, gateBlockedMessage, nextActionForApprove, shownName } from "@/lib/speakerCard";
import type { ReviewPayload, SpeakerReview } from "@/lib/reviewTypes";
import type { PlayerAdapter } from "@/app/meetings/[meetingId]/players/adapter";
import SpeakerReviewPanel from "./SpeakerReviewPanel";
import type { Meeting, Segment, MeetingSummary, Vote } from "@/lib/types";

function Review({ id }: { id: string }) {
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [summary, setSummary] = useState<MeetingSummary | null>(null);
  const [votes, setVotes] = useState<Vote[]>([]);
  const [state, setState] = useState<"loading" | "ready" | "notfound" | "error">("loading");
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"transcript" | "review">("transcript");
  const [review, setReview] = useState<ReviewPayload | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [notices, setNotices] = useState<string[]>([]);
  const [gateVerdict, setGateVerdict] = useState<{ verdict: string | null; unreviewedLabels: string[]; publish: boolean } | null>(null);
  const [duplicates, setDuplicates] = useState<Record<string, string[]> | null>(null);
  const playerRef = useRef<PlayerAdapter | null>(null);
  const pendingClip = useRef<number | null>(null);
  const startClip = (a: PlayerAdapter, start: number) => {
    a.seekTo(start);
    a.play?.();
  };
  const onPlayerReady = useCallback((a: PlayerAdapter) => {
    playerRef.current = a;
    if (pendingClip.current !== null) {
      startClip(a, pendingClip.current);
      pendingClip.current = null;
    }
  }, []);

  const loadReview = useCallback(async () => {
    setReviewError(null);
    try {
      setReview(await fetchReview(id));
    } catch (e) {
      setReviewError(e instanceof Error ? e.message : "Could not load the review.");
    }
  }, [id]);

  useEffect(() => {
    if (mode === "review" && !review) loadReview();
  }, [mode, review, loadReview]);

  function onSpeakerChanged(r: SpeakerReview) {
    setReview((prev) => prev && {
      ...prev,
      speakers: prev.speakers.map((s) => (s.label === r.label ? applySpeakerChange(s, r) : s)),
    });
  }

  function onMerged(pending: boolean) {
    setNotices([pending ? "Merge recorded. An admin will apply it on approval." : "Speakers merged."]);
    loadReview();
    if (!pending) load();
  }

  function playClip(start: number) {
    if (playerRef.current) {
      startClip(playerRef.current, start);
    } else {
      pendingClip.current = start;
      setNotices(["Player not ready. The clip will play when it loads."]);
    }
  }

  async function runApprove(publish: boolean, forceGate = false) {
    setBusy(true);
    setNotices([]);
    setGateVerdict(null);
    setDuplicates(null);
    try {
      const next = nextActionForApprove(await approve(id, { publish, forceGate }));
      if (next.kind === "done") setNotices(["Approved.", ...next.notices]);
      else if (next.kind === "confirmGate") setGateVerdict({ verdict: next.verdict, unreviewedLabels: next.unreviewedLabels, publish });
      else if (next.kind === "duplicates") setDuplicates(next.groups);
      else setNotices([`Could not approve: ${next.code}`]);
      if (next.kind === "done") await Promise.all([loadReview(), load()]);
    } catch (e) {
      setNotices([e instanceof Error ? e.message : "Approve failed."]);
    } finally {
      setBusy(false);
    }
  }

  const load = useCallback(async () => {
    setState("loading");
    try {
      const m = await fetchAdminMeeting(id);
      if (!m) { setState("notfound"); return; }
      const [seg, sum, vts] = await Promise.all([
        fetchAdminSegments(id), fetchAdminSummary(id), fetchAdminVotes(id),
      ]);
      setMeeting(m); setSegments(seg); setSummary(sum); setVotes(vts);
      setState("ready");
    } catch {
      setState("error");
    }
  }, [id]);

  useEffect(() => { load(); }, [load]);

  async function act(fn: (id: string) => Promise<void>, verb: string) {
    if (!confirm(`${verb} this meeting?`)) return;
    setBusy(true);
    try {
      await fn(id);
      window.location.href = "/admin/floor";
    } catch {
      alert(`Could not ${verb.toLowerCase()} the meeting.`);
      setBusy(false);
    }
  }

  if (state === "loading") return <p>Loading…</p>;
  if (state === "notfound") return <p>Draft not found. <Link href="/admin/floor">Back to queue</Link></p>;
  if (state === "error") return <div className="adminError"><p>Could not load this draft.</p><button onClick={load}>Retry</button></div>;

  const actionBar = (
    <>
      <Link href="/admin/review">← Back</Link>
      <span>Status: {meeting!.status}</span>
      <span className="modeToggle" role="group" aria-label="View">
        <button type="button" aria-pressed={mode === "transcript"} onClick={() => setMode("transcript")}>Transcript</button>
        <button type="button" aria-pressed={mode === "review"} onClick={() => setMode("review")}>Review</button>
      </span>
      {mode === "review" && review?.viewerIsAdmin && (
        <>
          <button disabled={busy} onClick={() => runApprove(true)}>Approve &amp; publish</button>
          <button disabled={busy} onClick={() => runApprove(false)}>Approve (keep draft)</button>
        </>
      )}
      {mode === "review" && review && !review.viewerIsAdmin && (
        <button disabled={busy} onClick={() => setNotices(["Saved. An admin will approve."])}>Submit for approval</button>
      )}
      {mode === "transcript" && (
        <>
          <button disabled={busy} onClick={() => act(promoteMeeting, "Promote")}>Promote to live</button>
          <button disabled={busy} onClick={() => act(archiveMeeting, "Archive")}>Archive</button>
        </>
      )}
    </>
  );

  // Name each unreviewed speaker as the panel shows it (falls back to the raw label).
  const gateMessage = gateVerdict && gateBlockedMessage(
    gateVerdict.verdict,
    review?.gate.coverage ?? null,
    gateVerdict.unreviewedLabels.map((l) => {
      const s = review?.speakers.find((x) => x.label === l);
      return (s && shownName(s)) || l;
    }),
  );

  const notice = (
    <>
      {notices.map((n, i) => <p key={i} className="reviewNotice" role="status">{n}</p>)}
      {gateMessage && (
        <div className="reviewNotice" role="alert">
          <p>{gateMessage.text}</p>
          <button disabled={busy} onClick={() => runApprove(gateVerdict!.publish, true)}>{gateMessage.button}</button>
        </div>
      )}
      {duplicates && (
        <div className="reviewNotice" role="alert">
          <p>Some speakers share a name. Merge them or rename:</p>
          <ul>
            {Object.entries(duplicates).map(([n, labels]) => <li key={n}>{n}: {labels.join(", ")}</li>)}
          </ul>
        </div>
      )}
    </>
  );

  const sidePanel = mode !== "review" ? undefined : reviewError ? (
    <div className="adminError"><p>Could not load the review ({reviewError}).</p><button onClick={loadReview}>Retry</button></div>
  ) : !review ? (
    <p>Loading…</p>
  ) : (
    <SpeakerReviewPanel
      review={review}
      onPlay={playClip}
      onSpeakerChanged={onSpeakerChanged}
      onMerged={onMerged}
      notice={notice}
    />
  );

  return (
    <MeetingView
      onPlayerReady={onPlayerReady}
      sidePanel={sidePanel}
      meeting={meeting!}
      segments={segments}
      outline={buildOutline(summary?.sections)}
      votes={votes}
      actionBar={actionBar}
    />
  );
}

export default function AdminMeetingClient() {
  // /admin/meetings/<id> — one segment deeper than the public /meetings/<id>
  // (which reads index 1, see MeetingDetailClient.tsx), so this reads index 2.
  const id = usePathParam(2);
  return <AdminGate>{id ? <Review id={id} /> : <p>Loading…</p>}</AdminGate>;
}
