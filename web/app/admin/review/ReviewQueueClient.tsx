"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import AdminGate from "@/components/AdminGate";
import { AuthError } from "@/lib/adminAuth";
import { fetchDraftMeetings, type DraftListItem } from "@/lib/adminQueries";
import { fetchMeetings } from "@/lib/queries";
import { filterPublishedMeetings, reviewRowView } from "@/lib/reviewQueue";
import type { Meeting } from "@/lib/types";

function Drafts() {
  const [rows, setRows] = useState<DraftListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setRows(await fetchDraftMeetings("draft"));
    } catch (err) {
      setError(err instanceof AuthError && err.code === "FORBIDDEN" ? "This account is not an admin." : "Could not load drafts.");
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  if (error) return <div className="adminError"><p>{error}</p><button onClick={load}>Retry</button></div>;
  if (!rows) return <p>Loading drafts…</p>;
  if (rows.length === 0) return <p>No drafts awaiting review.</p>;

  return (
    <table className="adminQueue">
      <thead><tr><th>Date</th><th>Meeting</th><th>Kind</th><th>Gate</th><th>Speakers</th><th></th></tr></thead>
      <tbody>
        {rows.map((r) => {
          const v = reviewRowView(r, { named: r.named, linked: r.linked, gateVerdict: r.processingMetadata?.gate_verdict });
          return (
            <tr key={v.id}>
              <td>{v.date}</td>
              <td><Link href={`/admin/meetings/${v.id}`}>{v.title}</Link></td>
              <td>{v.kind}</td>
              <td>{v.gateVerdict}</td>
              <td>{v.speakers}</td>
              <td><Link href={`/admin/meetings/${v.id}`}>Review</Link></td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Published() {
  const [all, setAll] = useState<Meeting[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    fetchMeetings().then(setAll).catch(() => setError("Could not load published meetings."));
  }, []);

  const shown = useMemo(() => (all ? filterPublishedMeetings(all, query) : []), [all, query]);

  return (
    <>
      <h2>Published meetings</h2>
      <input
        type="search"
        placeholder="Search by title or date (YYYY-MM-DD)"
        aria-label="Search published meetings"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      {error ? <p>{error}</p> : !all ? <p>Loading meetings…</p> : shown.length === 0 ? <p>No matching meetings.</p> : (
        <table className="adminQueue">
          <thead><tr><th>Date</th><th>Meeting</th><th>Kind</th><th>Speakers</th><th></th></tr></thead>
          <tbody>
            {shown.map((m) => {
              const v = reviewRowView(m);
              return (
                <tr key={v.id}>
                  <td>{v.date}</td>
                  <td><Link href={`/admin/meetings/${v.id}`}>{v.title}</Link></td>
                  <td>{v.kind}</td>
                  <td>{v.speakers}</td>
                  <td><Link href={`/admin/meetings/${v.id}`}>Review</Link></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}

export default function ReviewQueueClient() {
  return (
    <AdminGate>
      <h1>Meetings to review</h1>
      <h2>Drafts</h2>
      <Drafts />
      <Published />
    </AdminGate>
  );
}
