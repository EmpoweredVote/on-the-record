// Authenticated client for the meeting-review routes (reviewer + admin).
// Non-2xx responses throw an Error whose message is the API `code`.
import { authedFetch } from "./adminAuth";
import type {
  ApproveResult, LocalPersonHit, PoliticianHit, ReviewPayload, SpeakerReview, SpeakerStatus,
} from "./reviewTypes";

const base = (id: string) => `/api/admin/meetings/${encodeURIComponent(id)}/review`;
const speakerBase = (id: string, label: string) =>
  `${base(id)}/speakers/${encodeURIComponent(label)}`;

async function apiError(res: Response): Promise<Error> {
  let code = `HTTP_${res.status}`;
  try {
    const body = await res.json();
    if (body && typeof body.code === "string") code = body.code;
  } catch {
    /* non-JSON error body */
  }
  return new Error(code);
}

async function send(path: string, body?: unknown): Promise<Response> {
  return authedFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
}

async function postJson<T>(path: string, body?: unknown): Promise<T> {
  const res = await send(path, body);
  if (!res.ok) throw await apiError(res);
  return (await res.json()) as T;
}

export async function fetchReview(id: string): Promise<ReviewPayload> {
  const res = await authedFetch(base(id));
  if (!res.ok) throw await apiError(res);
  return (await res.json()) as ReviewPayload;
}

export const setName = (id: string, label: string, name: string) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/name`, { name });

export const linkPolitician = (
  id: string, label: string,
  p: { politicianId: string; politicianSlug?: string | null; name: string },
) => postJson<SpeakerReview>(`${speakerBase(id, label)}/link`, { ...p, politicianSlug: p.politicianSlug ?? null });

export const unlinkPolitician = (id: string, label: string) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/unlink`);

export const setLocalPerson = (
  id: string, label: string, p: { localSlug: string; name: string },
) => postJson<SpeakerReview>(`${speakerBase(id, label)}/local-person`, p);

export const clearLocalPerson = (id: string, label: string) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/clear-local-person`);

export const markSpeaker = (id: string, label: string, status: SpeakerStatus) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/mark`, { status });

export const setLearn = (id: string, label: string, learn: boolean) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/learn`, { learn });

export const acceptSuggestion = (id: string, label: string) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/accept-suggestion`);

export const rejectSuggestion = (id: string, label: string) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/reject-suggestion`);

export const unrejectSuggestion = (id: string, label: string) =>
  postJson<SpeakerReview>(`${speakerBase(id, label)}/unreject-suggestion`);

export const acceptAllSuggestions = (id: string) =>
  postJson<{ accepted: string[] }>(`${base(id)}/accept-suggestions`);

export async function mergeCheck(
  id: string, source: string, target: string,
): Promise<{ similarity: number | null; verdict: string; blocked: boolean }> {
  const qs = `source=${encodeURIComponent(source)}&target=${encodeURIComponent(target)}`;
  const res = await authedFetch(`${base(id)}/merge-check?${qs}`);
  if (!res.ok) throw await apiError(res);
  return res.json();
}

/** Reviewer: 202 (recorded as pending). Admin: 200 (applied, with movedSegments). */
export async function mergeSpeakers(
  id: string, source: string, target: string, confirmMismatch = false,
): Promise<{ pending: boolean; movedSegments?: number }> {
  const res = await send(`${base(id)}/merge`, { source, target, confirmMismatch });
  if (res.status === 202) return { pending: true };
  if (!res.ok) throw await apiError(res);
  const body = (await res.json()) as { movedSegments?: number };
  return { pending: false, movedSegments: body.movedSegments };
}

/** A refused approval (409 with ok:false) is returned, not thrown, so the UI can show why. */
export async function approve(
  id: string, opts: { publish: boolean; forceGate?: boolean },
): Promise<ApproveResult> {
  const res = await send(`${base(id)}/approve`, {
    publish: opts.publish,
    forceGate: opts.forceGate ?? false,
  });
  if (res.status === 409) {
    const body = await res.json();
    if (body && body.ok === false) return body as ApproveResult;
    throw new Error(typeof body?.code === "string" ? body.code : "HTTP_409");
  }
  if (!res.ok) throw await apiError(res);
  return (await res.json()) as ApproveResult;
}

type FlatPolitician = {
  id: string | null; slug: string | null; full_name: string; office_title: string;
};

/** Public search (needs 2+ characters). Vacant seats (null id) cannot be linked and are dropped; a null slug is kept. */
export async function searchPoliticians(q: string): Promise<PoliticianHit[]> {
  const res = await authedFetch(
    `/api/essentials/candidates/search-by-name?q=${encodeURIComponent(q)}`,
  );
  if (!res.ok) throw await apiError(res);
  const rows = (await res.json()) as FlatPolitician[];
  return rows
    .filter((r) => r.id)
    .map((r) => ({
      politicianId: r.id as string,
      politicianSlug: r.slug ?? null,
      name: r.full_name,
      office: r.office_title,
    }));
}

export async function searchLocalPeople(q: string): Promise<LocalPersonHit[]> {
  const res = await authedFetch(
    `/api/admin/meetings/review/local-people?q=${encodeURIComponent(q)}`,
  );
  if (!res.ok) throw await apiError(res);
  return res.json();
}
