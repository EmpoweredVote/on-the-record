# Web Meeting Review — Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Review and fix any meeting's speakers in the browser, with review files kept permanently in a private Supabase bucket, so no review needs the Mac GUI.

**Architecture:** The pipeline uploads each meeting's review files (`diarization.json`, `embeddings.json`, `name_suggestions.json`, `quality.json`) to a private bucket `meeting-review/<meeting_uuid>/`. A new table `meetings.speaker_reviews` holds per-speaker review state; reviewers write proposals there through new ev-accounts routes, and an admin's approval copies approved identities into `meetings.speakers` / `meetings.segments`. The web admin page gets a Review mode with speaker cards. Summaries use `[[LABEL]]` speaker tags that the API resolves to current names.

**Tech Stack:** ev-accounts `backend/` (Express 5, TypeScript, vitest + supertest, `pg` pool, `supabaseAdmin` storage client); on-the-record (Python 3, pytest, psycopg2, `requests`); on-the-record `web/` (Next.js static export, vitest).

**Spec:** `docs/superpowers/specs/2026-12-05-web-meeting-review-design.md` (on-the-record). Read it before any task. Phase 2 (voice profiles in the cloud) and Phase 3 (cloud processing) are **out of scope** here.

## Global Constraints

- Two repos. API + migration in `~/Documents/GitHub/ev-accounts` (default branch `master`); pipeline + `web/` in `~/Documents/GitHub/on-the-record` (default branch `main`). Work in worktrees under `~/Documents/GitHub/_worktrees/<repo>/<short-name>/`. Never commit at `~/Documents/GitHub`.
- on-the-record is a **public** repo: no emails, keys, or personal paths in code or tests.
- Bucket name exactly `meeting-review`, **private** (`public = false`). Object paths `<meeting_uuid>/<file>`.
- Storage HTTP calls with an `sb_secret_` key send **both** `Authorization: Bearer <key>` and `apikey: <key>`.
- Role slug exactly `meeting_reviewer`. Admins (`public.admin_users`) pass every reviewer check. Only admins approve, merge-immediately, or publish.
- Review status values exactly `unreviewed` | `proposed` | `approved`. Speaker status values exactly `null` | `unidentified` | `non_speaker` (as `src/models.py::SpeakerMapping.speaker_status`).
- Every mutating route calls `logAdminAction(actorId, action, null, details)`; action names start with `meeting_review_`.
- Merge similarity bands copied from `src/review.py`: `MERGE_SIM_MISMATCH = 0.42`, `MERGE_SIM_CONFIDENT = 0.60`; `null` similarity is "unknown" and never blocks.
- Summary speaker tag format exactly `[[<diarization label>]]`, e.g. `[[SPEAKER_03]]`. Fallback display text exactly `Unidentified speaker`.
- No political-party text or partisan colors anywhere in the UI (ev-cto CONSTRAINTS.md #5).
- ev-accounts migrations: reserve a slot with `npm run steward --prefix backend -- slot CC --purpose "..."` (never count by hand); dry-run with `backend/scripts/dry-run-migration.mjs`, apply with `backend/scripts/apply-migration-file.mjs`. Read `backend/migrations/CLAUDE.md` first.
- Python: `.venv/bin/python`; tests `pytest`. TypeScript: `npm test --prefix backend`; web: `npm test --prefix web`.

## Review Focus

1. **A Mac re-publish after web review** must keep web-approved names (spec "Builder-check answers"). Test in Task 9: approved review for `SPEAKER_01` survives `publish_meeting` with a different local name.
2. **A re-diarized meeting whose labels changed** must not attach old approvals to new voices. Test in Task 9: labels absent from the new run reset to `proposed`, meeting goes back to `draft`.
3. **A meeting with no review files in the bucket** (old meeting not yet backfilled, failed upload) must still open in Review mode with names editable; only clips-from-suggestions and merge-check degrade. Test in Task 4.
4. **Two speakers approved with the same name** must be refused at approval, as `publish.py::duplicate_named_speakers` refuses today (CREC-only groups exempt). Test in Task 6.
5. **A non-admin reviewer calling admin routes** (`approve`, admin merge) gets 403 and nothing changes. Test in Task 5 and Task 6.

---

## File map

ev-accounts `backend/`
- `migrations/<SLOT>_meeting_review.sql` — tables, role row, bucket (Task 1)
- `src/middleware/requireMeetingReviewer.ts` (+ test) — role gate, `isAdminUser` (Task 2)
- `src/lib/meetingReview/reviewStore.ts` (+ test) — `speaker_reviews` / `pending_merges` SQL (Task 3)
- `src/lib/meetingReview/reviewFiles.ts` (+ test) — bucket read/write/backup/signed URL (Task 4)
- `src/lib/meetingReview/merge.ts` (+ test) — similarity, verdict, merge math (Task 6)
- `src/lib/meetingReview/approve.ts` (+ test) — approval transaction (Task 6)
- `src/lib/meetingReview/speakerTags.ts` (+ test) — `[[LABEL]]` resolution (Task 7)
- `src/routes/adminMeetingReview.ts` (+ test) — all review routes (Tasks 4–6)
- `src/index.ts` — mount router (Task 4)
- `src/lib/meetingsService.ts` — resolve tags in summaries (Task 7)

on-the-record
- `src/review_cloud.py` (+ `tests/test_review_cloud.py`) — upload review files, read approved reviews (Tasks 8–9)
- `src/publish.py` — upload after commit; re-apply approvals (Tasks 8–9)
- `src/summarize.py` — tag prompts (Task 10)
- `scripts/backfill_review_cloud.py` (+ test) — one-time upload + seed (Task 11)
- `scripts/convert_summary_tags.py` (+ test) — one-time summary conversion (Task 12)
- `src/voice_policy.py` (+ test) — enrollment rule (Task 13)
- `run_local.py` — `--enroll-approved` (Task 13)
- `.github/workflows/house-floor-weekly.yml` — secrets for upload (Task 8)
- `web/lib/reviewQueries.ts`, `web/lib/reviewTypes.ts` (+ tests) (Task 14)
- `web/app/admin/meetings/[meetingId]/SpeakerReviewPanel.tsx`, `SpeakerCard.tsx`, `AdminMeetingClient.tsx`, `web/app/meetings/[meetingId]/MeetingView.tsx` (Task 15)
- `web/app/admin/review/page.tsx`, `ReviewQueueClient.tsx` (Task 16)

---

### Task 1: Migration — review tables, role, private bucket

**Files:**
- Create: `ev-accounts/backend/migrations/<SLOT>_meeting_review.sql` (slot from steward)

**Interfaces:**
- Produces tables:
  - `meetings.speaker_reviews(id uuid pk default gen_random_uuid(), meeting_id uuid not null references meetings.meetings(id) on delete cascade, label text not null, status text not null default 'unreviewed' check (status in ('unreviewed','proposed','approved')), speaker_status text check (speaker_status in ('unidentified','non_speaker')), display_name text, politician_id uuid, politician_slug text, local_slug text, learn_voice boolean not null default true, accepted_suggestion boolean not null default false, proposed_by text, proposed_at timestamptz, approved_by text, approved_at timestamptz, updated_at timestamptz not null default now(), unique (meeting_id, label))`
  - `meetings.pending_merges(id uuid pk default gen_random_uuid(), meeting_id uuid not null references meetings.meetings(id) on delete cascade, source_label text not null, target_label text not null, similarity double precision, verdict text not null, proposed_by text not null, proposed_at timestamptz not null default now(), applied_at timestamptz, check (source_label <> target_label))`
  - `public.roles` row `slug='meeting_reviewer'`, name `Meeting Reviewer` (copy the other required columns from an existing reviewer row such as `staging_reviewer`; `required_tier` same as `staging_reviewer`).
  - `storage.buckets` row `id='meeting-review', name='meeting-review', public=false`.
- Both tables: `ENABLE ROW LEVEL SECURITY`, no policies; `REVOKE ALL ... FROM anon, authenticated`.

- [ ] **Step 1:** Reserve the slot: `npm run steward --prefix backend -- slot CC --purpose "meeting review tables, meeting_reviewer role, private meeting-review bucket"`. Name the file with the returned slot.
- [ ] **Step 2:** Write the migration as above, idempotent (`IF NOT EXISTS`, `ON CONFLICT DO NOTHING`), in one `BEGIN/COMMIT`, ending in a `DO $$` post-verify block that RAISEs unless: both tables exist with RLS on, the role row exists, and the bucket exists with `public = false`.
- [ ] **Step 3:** Dry-run: `node backend/scripts/dry-run-migration.mjs backend/migrations/<file>`. Expected: post-verify passes, rolled back. Confirm afterwards with a read-only query that the tables do **not** exist yet (the tool once committed while printing "rolled back").
- [ ] **Step 4:** Apply: `node backend/scripts/apply-migration-file.mjs backend/migrations/<file>`. Verify with read-only `psql`: tables present, `select public from storage.buckets where id='meeting-review'` → `f`.
- [ ] **Step 5:** Verify anon cannot read: `curl -s "$SUPABASE_URL/rest/v1/speaker_reviews" -H "apikey: $SUPABASE_ANON_KEY" -H "Accept-Profile: meetings"` returns an error or `[]`, never rows. Commit.

### Task 2: `requireMeetingReviewer` middleware

**Files:**
- Create: `backend/src/middleware/requireMeetingReviewer.ts`, `backend/src/middleware/requireMeetingReviewer.test.ts`

**Interfaces:**
- Produces: `requireMeetingReviewer(req, res, next): Promise<void>` (admin OR active `meeting_reviewer` role; 403 `{ error: 'Meeting reviewer access required' }` otherwise); `isAdminUser(userId: string): Promise<boolean>`; `requireAdminOnly` is the existing `requireAdmin`.
- Pattern: copy `requireStagingReviewer.ts` (admin fast path, then `user_roles` join with `revoked_at IS NULL`).

- [ ] **Step 1: Tests** (mock `pool.query`): `admin passes without role lookup`; `role holder passes`; `revoked role → 403`; `neither → 403 with body { error: 'Meeting reviewer access required' }`; `isAdminUser returns false for unknown user`.
- [ ] **Step 2:** Run `npm test --prefix backend -- requireMeetingReviewer` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → PASS. Commit.

### Task 3: Review store (SQL)

**Files:**
- Create: `backend/src/lib/meetingReview/reviewStore.ts`, `reviewStore.test.ts`

**Interfaces:**
- Produces:
  ```ts
  export type ReviewStatus = 'unreviewed' | 'proposed' | 'approved';
  export type SpeakerStatus = 'unidentified' | 'non_speaker' | null;
  export interface SpeakerReview {
    meetingId: string; label: string; status: ReviewStatus; speakerStatus: SpeakerStatus;
    displayName: string | null; politicianId: string | null; politicianSlug: string | null;
    localSlug: string | null; learnVoice: boolean; acceptedSuggestion: boolean;
    proposedBy: string | null; proposedAt: string | null; approvedBy: string | null; approvedAt: string | null;
  }
  export type ReviewPatch = Partial<Pick<SpeakerReview,
    'speakerStatus' | 'displayName' | 'politicianId' | 'politicianSlug' | 'localSlug' | 'learnVoice' | 'acceptedSuggestion'>>;
  export async function listReviews(meetingId: string): Promise<SpeakerReview[]>;
  export async function proposeChange(meetingId: string, label: string, patch: ReviewPatch, actor: string): Promise<SpeakerReview>;
  export interface PendingMerge { id: string; meetingId: string; sourceLabel: string; targetLabel: string; similarity: number | null; verdict: string; proposedBy: string; appliedAt: string | null; }
  export async function addPendingMerge(m: Omit<PendingMerge, 'id' | 'appliedAt'>): Promise<PendingMerge>;
  export async function listPendingMerges(meetingId: string): Promise<PendingMerge[]>; // applied_at IS NULL only
  ```
- `proposeChange` upserts on `(meeting_id, label)`, sets `status='proposed'`, `proposed_by`, `proposed_at=now()`, `updated_at=now()`, and clears `approved_by/approved_at`. Setting a politician clears `local_slug` and vice versa (one identity at a time, as the GUI's link / make-local-person do).

- [ ] **Step 1: Tests** (mock `pool.query`, assert SQL params): `proposeChange sets status proposed and actor`; `linking a politician nulls localSlug`; `setting localSlug nulls politician fields`; `listPendingMerges excludes applied`.
- [ ] **Step 2–4:** FAIL → implement → PASS. Commit.

### Task 4: Review files + `GET /review` + reviewer routes

**Files:**
- Create: `backend/src/lib/meetingReview/reviewFiles.ts` (+ test), `backend/src/routes/adminMeetingReview.ts` (+ test)
- Modify: `backend/src/index.ts` — `app.use('/api/admin/meetings', adminMeetingReviewRouter)` mounted **before** `adminMeetingsRouter` so `/:id/review*` is matched here. Attach `requireAuth, requireMeetingReviewer` **per route** (not `router.use`), so requests for other `/api/admin/meetings/*` paths fall through to the existing router untouched.

**Interfaces:**
- Produces (`reviewFiles.ts`, using `supabaseAdmin.storage.from('meeting-review')`):
  ```ts
  export type ReviewFileName = 'diarization.json' | 'embeddings.json' | 'name_suggestions.json' | 'quality.json';
  export async function readReviewJson<T>(meetingId: string, name: ReviewFileName): Promise<T | null>; // null when absent
  export async function writeReviewJson(meetingId: string, name: ReviewFileName, data: unknown): Promise<void>; // copies the current object to `<name minus .json>.<ISO timestamp>.json` first
  export async function signedAudioUrl(meetingId: string): Promise<string | null>; // `audio.opus`, 1 hour, null when absent
  ```
- Produces route `GET /api/admin/meetings/:id/review` → `ReviewPayload`:
  ```ts
  interface ReviewSpeaker {
    label: string;
    current: { displayName: string | null; politicianId: string | null; politicianSlug: string | null; localSlug: string | null; idMethod: string | null; confidence: number | null };
    review: SpeakerReview | null;
    clips: Array<{ start: number; end: number }>;   // up to 3 longest segments of this label, from meetings.segments
    segmentCount: number;
    suggestion: { name: string; source: string; politicianId?: string | null; localSlug?: string | null } | null;
    canLearnVoice: boolean;                          // Task 13 rule mirrored: politician, or local person whose role <> 'public_comment'
  }
  interface ReviewPayload {
    meetingId: string; status: string; eventKind: string | null; playbackKind: string | null;
    gate: { verdict: string | null; coverage: number | null };   // processing_metadata.gate_verdict / gate_coverage
    audioUrl: string | null;                                      // signedAudioUrl, only when playback has no online source
    filesPresent: boolean;                                         // diarization.json exists in the bucket
    speakers: ReviewSpeaker[]; pendingMerges: PendingMerge[];
    viewerIsAdmin: boolean;
  }
  ```
- Produces reviewer routes (all `requireAuth, requireMeetingReviewer`; each returns the updated `SpeakerReview`; each logs `meeting_review_<verb>`):
  - `POST /:id/review/speakers/:label/name` `{ name: string }` (non-empty, ≤ 200 chars; clears politician and local)
  - `POST /:id/review/speakers/:label/link` `{ politicianId: uuid, politicianSlug: string, name: string }`
  - `POST /:id/review/speakers/:label/unlink`
  - `POST /:id/review/speakers/:label/local-person` `{ localSlug: string, name: string }` (must exist in `meetings.local_people`, else 422)
  - `POST /:id/review/speakers/:label/clear-local-person`
  - `POST /:id/review/speakers/:label/mark` `{ status: 'unidentified' | 'non_speaker' | null }`
  - `POST /:id/review/speakers/:label/learn` `{ learn: boolean }`
  - `POST /:id/review/speakers/:label/accept-suggestion` (422 when no suggestion)
  - `POST /:id/review/accept-suggestions` → `{ accepted: string[] }` (labels)
  - `GET  /api/admin/meetings/review/local-people?q=` → `[{ slug, name, role }]`, ≤ 20, `ILIKE` on name (registered before `/:id`)
- Unknown label (not in `meetings.speakers` and not in segments) → 404 `{ code: 'NOT_FOUND' }`. Bad UUID → 422 `INVALID_ID` (copy `UUID_REGEX` handling from `adminMeetings.ts`).
- Politician search: the web calls the existing `GET /api/essentials/candidates/search-by-name?q=`; no new route.

- [ ] **Step 1: Tests** (`reviewFiles.test.ts`, mock storage client): `readReviewJson returns null on not-found`; `writeReviewJson copies existing object to a timestamped name before upload`.
- [ ] **Step 2: Tests** (`adminMeetingReview.test.ts`, supertest, mocks like `adminMeetings.test.ts`): `GET review merges current speakers, reviews and suggestions`; `GET review with no bucket files → 200, filesPresent false, suggestion null, names present` (Review Focus 3); `clips are the 3 longest segments`; `canLearnVoice false for public_comment local person and for free-text name`; `name route rejects empty name with 422`; `local-person with unknown slug → 422`; `unknown label → 404`; `non-reviewer → 403`; `each mutation calls logAdminAction with meeting_review_*`.
- [ ] **Step 3–5:** FAIL → implement → PASS. Commit.

### Task 5: Merge — check, propose, admin apply

**Files:**
- Create: `backend/src/lib/meetingReview/merge.ts` (+ test)
- Modify: `backend/src/routes/adminMeetingReview.ts` (+ test)

**Interfaces:**
- Produces (`merge.ts`), ported from `on-the-record/src/review.py`:
  ```ts
  export const MERGE_SIM_MISMATCH = 0.42; export const MERGE_SIM_CONFIDENT = 0.60;
  export function voiceSimilarity(emb: Record<string, number[]>, a: string, b: string): number | null; // null on missing, NaN, zero-norm, shape mismatch
  export function mergeVerdict(sim: number | null): 'unknown' | 'mismatch' | 'uncertain' | 'match';
  export function combineEmbeddings(emb: Record<string, number[]>, speech: Record<string, number>, source: string, target: string): Record<string, number[]>; // speech-time weighted; mean when total 0; carry source if target missing; drop source
  export async function applyMerge(client: PoolClient, meetingId: string, source: string, target: string): Promise<{ movedSegments: number }>;
  ```
- `applyMerge` (inside the caller's transaction): reassign `meetings.segments.speaker_id` from source speaker row to target, set segment `speaker_name` to target's name (adopt source name if target unnamed, as `merge_speakers` does), delete the source `meetings.speakers` row and its `speaker_reviews` row, rewrite `embeddings.json` via `combineEmbeddings` and `diarization.json` labels via `writeReviewJson` (backups kept), set `pending_merges.applied_at`.
- Routes:
  - `GET /:id/review/merge-check?source=&target=` → `{ similarity, verdict, blocked: verdict === 'mismatch' }` (reviewer)
  - `POST /:id/review/merge` `{ source, target, confirmMismatch?: boolean }` → reviewer: records a pending merge, 202; admin: applies at once in a transaction, 200 `{ movedSegments }`. `mismatch` without `confirmMismatch: true` → 409 `{ code: 'VOICE_MISMATCH' }` for both.

- [ ] **Step 1: Tests** (`merge.test.ts`): `similarity null on NaN vector`; `similarity null on zero vector`; `verdict bands at 0.42 → mismatch, 0.5 → uncertain, 0.6 → match, null → unknown`; `combine weights by speech time` (e.g. target [1,0] 30 s, source [0,1] 10 s → [0.75, 0.25]); `combine carries source when target missing`.
- [ ] **Step 2: Tests** (routes): `reviewer merge stores pending, does not touch segments`; `admin merge applies`; `mismatch without confirm → 409`; `reviewer cannot bypass via confirmMismatch to apply` (Review Focus 5).
- [ ] **Step 3–5:** FAIL → implement → PASS. Commit.

### Task 6: Approve (admin only)

**Files:**
- Create: `backend/src/lib/meetingReview/approve.ts` (+ test)
- Modify: `backend/src/routes/adminMeetingReview.ts` (+ test)

**Interfaces:**
- Produces:
  ```ts
  export interface ApproveOptions { publish: boolean; forceGate: boolean; actor: string }
  export type ApproveResult =
    | { ok: true; approvedLabels: string[]; mergesApplied: number; status: string }
    | { ok: false; code: 'GATE_BLOCKED'; verdict: string | null }
    | { ok: false; code: 'DUPLICATE_NAMES'; groups: Record<string, string[]> };
  export async function approveMeeting(meetingId: string, opts: ApproveOptions): Promise<ApproveResult>;
  ```
- Route `POST /:id/review/approve` `{ publish: boolean, forceGate?: boolean }` — `requireAdmin` on top of reviewer gate. 200 on ok; 409 with the result body otherwise. Logs `meeting_review_approve` with `{ approvedLabels, mergesApplied, publish, forcedGate }`.
- One transaction: apply pending merges (Task 5 `applyMerge`) → for each `proposed` review, write identity to `meetings.speakers` (`display_name, politician_id, politician_slug, local_slug, id_method='human_review', confidence=1.0`) and to that speaker's segments (`speaker_name, politician_slug`); `non_speaker` → `display_name = NULL` and keep the row; set reviews `approved` (+ `approved_by/at`) → duplicate-name check over the resulting speakers (normalize lowercase/trim; skip groups whose every row has `id_method='congressional_record'`) → if `publish`: refuse when `processing_metadata.gate_verdict` is not `pass` unless `forceGate`, else set `status='published'`. Any refusal rolls back everything.

- [ ] **Step 1: Tests:** `approve writes proposed identities to speakers and segments`; `approve applies pending merges first`; `duplicate non-CREC names → DUPLICATE_NAMES and nothing written` (Review Focus 4); `two CREC labels same member allowed`; `gate verdict 'review' + publish without force → GATE_BLOCKED`; `with forceGate → published and log has forcedGate true`; `reviewer (non-admin) → 403` (Review Focus 5).
- [ ] **Step 2–4:** FAIL → implement → PASS. Commit.

### Task 7: Speaker tags in summaries (API)

**Files:**
- Create: `backend/src/lib/meetingReview/speakerTags.ts` (+ test)
- Modify: `backend/src/lib/meetingsService.ts` (`getSummaryByMeetingId`); check `agendaItemsService.ts` and `topicsService.ts` — they do not return summary prose today (verified 2026-12-05); if that changed, resolve there too.

**Interfaces:**
- Produces: `export function resolveSpeakerTags(text: string, names: Record<string, string | null>): string` — replaces every `[[LABEL]]` (`/\[\[([A-Za-z0-9_]+)\]\]/g`) with the name, or `Unidentified speaker` when missing/null.
- `getSummaryByMeetingId` loads `label, display_name` from `meetings.speakers` for the meeting and resolves `executive_summary`, every `highlights[]`, and every `sections[].content` and `sections[].title`.

- [ ] **Step 1: Tests:** `resolves known label`; `unknown label → Unidentified speaker`; `text without tags unchanged`; `getSummaryByMeetingId resolves sections content`.
- [ ] **Step 2–4:** FAIL → implement → PASS. Commit. **Open the ev-accounts PR for Tasks 1–7 here** (squash-merge only, ev-cto 0028).

### Task 8: Pipeline uploads review files

**Files:**
- Create: `on-the-record/src/review_cloud.py`, `tests/test_review_cloud.py`
- Modify: `src/publish.py::publish_meeting` (after the DB commit), `.github/workflows/house-floor-weekly.yml` (env)

**Interfaces:**
- Produces:
  ```python
  REVIEW_BUCKET = "meeting-review"
  REVIEW_FILES = ("diarization.json", "embeddings.json", "name_suggestions.json", "quality.json")
  def upload_review_files(meeting_dir: Path, meeting_uuid: str) -> list[str]:  # names uploaded; missing files skipped
  def upload_review_audio(audio_path: Path, meeting_uuid: str) -> bool:        # audio.opus, content-type audio/ogg
  ```
- HTTP like `src/storage.py::upload_thumbnail` but private bucket, `x-upsert: true`, **both** `Authorization` and `apikey` headers. Raises `ReviewUploadError` on HTTP failure (not silent: a meeting without review files cannot be reviewed). `publish_meeting` catches it, prints a clear warning naming the meeting, and records `processing_metadata.review_files_uploaded = false` (true on success) in a second small UPDATE.
- Workflow: add `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` from repo secrets to the job env. **Ask Chris to add the two repo secrets** (values from `ev-accounts/backend/.env`); do not print them. Keep the artifact step for now (spec: removed after parity).

- [ ] **Step 1: Tests** (mock `requests.post`): `uploads only existing files`; `sends both Authorization and apikey headers`; `raises ReviewUploadError on 400`; `publish_meeting records review_files_uploaded false on upload error and still returns`.
- [ ] **Step 2–4:** FAIL → implement → PASS (`.venv/bin/python -m pytest tests/test_review_cloud.py -v`). Commit.

### Task 9: Re-publish keeps web approvals

**Files:**
- Modify: `src/review_cloud.py`, `src/publish.py` (`publish_meeting`, before `_upsert_speakers`), `tests/test_review_cloud.py`

**Interfaces:**
- Produces:
  ```python
  def apply_approved_reviews(cur, meeting: "Meeting", meeting_uuid: str) -> dict:
      """Overlay approved speaker_reviews onto meeting.speakers before upsert.
      Returns {"applied": [labels], "reset": [labels], "back_to_draft": bool}."""
  ```
- For each `approved` review whose label is in `meeting.speakers`: overwrite the mapping's name / politician / local fields and `speaker_status`, `id_method='human_review'`. For each review whose label is **not** in the new run: set it `proposed` (keep old picks as hints) and return `back_to_draft=True`; `publish_meeting` then publishes with `status='draft'`. Meetings with no review rows: no change.

- [ ] **Step 1: Tests** (fake cursor): `approved name survives a different local name` (Review Focus 1); `vanished label resets to proposed and forces draft` (Review Focus 2); `no reviews → unchanged`.
- [ ] **Step 2–4:** FAIL → implement → PASS. Run the full suite `.venv/bin/python -m pytest -q` → no new failures. Commit.

### Task 10: Summaries written with speaker tags

**Files:**
- Modify: `src/summarize.py` (`_condensed_transcript`, `_full_section_transcript`, and the system prompts for discussion, interview topic, and executive summary), `tests/test_summarize*.py` (existing or new `tests/test_summarize_tags.py`)

**Interfaces:**
- Transcript lines become `[[{seg.speaker_label}]] ({seg.speaker_name or 'unnamed'}): text`. Each prose-producing prompt gains this instruction, verbatim: `Refer to every speaker only by their tag exactly as written, for example [[SPEAKER_03]]. Never write a speaker's name or a description such as "an unidentified speaker" instead of the tag.`
- Produces: `def untagged_speaker_mentions(text: str, names: list[str]) -> list[str]` — names from `names` that appear in `text` outside a tag (used by Task 12 and as a post-generation warning).

- [ ] **Step 1: Tests:** `condensed transcript uses tag and name`; `prompts contain the tag instruction`; `untagged_speaker_mentions finds a bare name`.
- [ ] **Step 2–4:** FAIL → implement → PASS. Commit. **Deploy order:** this must not reach production before Task 7 is live in `ev-accounts-api`, or new summaries show raw `[[SPEAKER_xx]]` tags.

### Task 11: One-time backfill to the cloud

**Files:**
- Create: `scripts/backfill_review_cloud.py`, `tests/test_backfill_review_cloud.py`

**Interfaces:**
- CLI: `.venv/bin/python scripts/backfill_review_cloud.py [--dry-run] [--limit N] [--only SLUG]`. Default dry-run **off** only with `--apply`; without it, print the plan and change nothing.
- Produces: `def classify_meeting(local_speakers: dict, db_speakers: dict, db_status: str) -> dict[str, str]` → per label `approved` | `proposed` | `unreviewed`:
  - `db_status == 'draft'` → never `approved` (`proposed` where local has a name/status, else `unreviewed`).
  - local identity == DB identity → `approved`; differs (incl. `speaker_status`) → `proposed` with the local values.
- For each local folder whose slug exists in `meetings.meetings`: upload review files (Task 8); upload `audio.opus` only when `meetings.audio_source` is a local path (starts with `/`); seed `speaker_reviews` with `ON CONFLICT DO NOTHING`; print a summary table (meetings, files, audio uploads, approved/proposed/unreviewed counts, skipped with reason).

- [ ] **Step 1: Tests:** `draft meeting never approved`; `matching identity approved`; `local non_speaker mark differing from DB → proposed`; `audio uploaded only for local-path audio_source`; `dry-run makes no calls`.
- [ ] **Step 2–4:** FAIL → implement → PASS. Commit.
- [ ] **Step 5 (ops, with Chris watching):** run without `--apply`, show Chris the summary, then run with `--apply`. Record counts in the PR description.

### Task 12: One-time summary tag conversion

**Files:**
- Create: `scripts/convert_summary_tags.py`, `tests/test_convert_summary_tags.py`

**Interfaces:**
- Produces: `def tag_text(text: str, names_by_label: dict[str, str | None]) -> str` — replaces exact whole-word occurrences of each label's current name and each raw `SPEAKER_\d+` label with `[[LABEL]]`. A name claimed by two labels is **not** replaced (ambiguous) and is reported.
- Produces: `VAGUE_PATTERNS = (r"\bunidentified speaker\b", r"\bunknown speaker\b", r"\ban? (?:public )?commenter\b", r"\bSpeaker \d+\b")` and `def vague_mentions(text: str) -> list[str]`.
- CLI: `--apply` to write `meetings.meetings.summary`; always writes a report `reports/summary-tags-<date>.csv` (gitignored folder or scratch) listing meetings with vague mentions or ambiguous names.

- [ ] **Step 1: Tests:** `name replaced by tag`; `raw label replaced`; `ambiguous name untouched and reported`; `vague mention detected`; `partial word not replaced` (e.g. name "Ann" in "Annual").
- [ ] **Step 2–4:** FAIL → implement → PASS. Commit.
- [ ] **Step 5 (ops):** run, show Chris the report, `--apply` after he agrees. Must run **after** Task 7 is live, or public summaries would show raw tags.

### Task 13: Enrollment rule + temporary Mac enroll command

**Files:**
- Create: `src/voice_policy.py`, `tests/test_voice_policy.py`
- Modify: `run_local.py` (new flag), `src/review_cloud.py` (reader)

**Interfaces:**
- Produces: `def may_enroll(politician_id: str | None, local_role: str | None, local_slug: str | None, speaker_status: str | None, learn_voice: bool) -> bool` — True only when `learn_voice` and `speaker_status is None` and (`politician_id` or (`local_slug` and `local_role != 'public_comment'`)). The TS `canLearnVoice` (Task 4) must agree; copy these test cases into the TS test.
- Produces: `def fetch_approved_for_enroll(since: str | None) -> list[dict]` (approved reviews with `learn_voice` and the meeting's `embeddings.json` from the bucket).
- `run_local.py --enroll-approved [--since YYYY-MM-DD]`: for each approved, eligible speaker, call `src.enroll._enroll_mapping` with the bucket embedding; idempotent per meeting (same check as `gui/review_api.py::apply_enroll`). Prints enrolled / skipped-by-rule / already-enrolled counts. This is the Phase 1 bridge; Phase 2 replaces it.

- [ ] **Step 1: Tests:** `politician enrolls`; `public_comment local person never enrolls`; `free-text name never enrolls`; `learn_voice false never enrolls`; `non_speaker never enrolls`.
- [ ] **Step 2–4:** FAIL → implement → PASS. Commit. **Open the on-the-record PR for Tasks 8–13.**

### Task 14: Web — review API client

**Files:**
- Create: `web/lib/reviewTypes.ts` (mirror `ReviewPayload`, `ReviewSpeaker`, `SpeakerReview`, `PendingMerge`, `ApproveResult` from Tasks 3–6), `web/lib/reviewQueries.ts`, `web/lib/reviewQueries.test.ts`

**Interfaces:**
- Produces (all via `authedFetch` from `web/lib/adminAuth.ts`; throw `Error` with the API `code` on non-2xx):
  ```ts
  fetchReview(id: string): Promise<ReviewPayload>
  setName(id: string, label: string, name: string): Promise<SpeakerReview>
  linkPolitician(id: string, label: string, p: { politicianId: string; politicianSlug: string; name: string }): Promise<SpeakerReview>
  unlinkPolitician(id: string, label: string): Promise<SpeakerReview>
  setLocalPerson(id: string, label: string, p: { localSlug: string; name: string }): Promise<SpeakerReview>
  clearLocalPerson(id: string, label: string): Promise<SpeakerReview>
  markSpeaker(id: string, label: string, status: 'unidentified' | 'non_speaker' | null): Promise<SpeakerReview>
  setLearn(id: string, label: string, learn: boolean): Promise<SpeakerReview>
  acceptSuggestion(id: string, label: string): Promise<SpeakerReview>
  acceptAllSuggestions(id: string): Promise<{ accepted: string[] }>
  mergeCheck(id: string, source: string, target: string): Promise<{ similarity: number | null; verdict: string; blocked: boolean }>
  mergeSpeakers(id: string, source: string, target: string, confirmMismatch?: boolean): Promise<{ pending: boolean; movedSegments?: number }>
  approve(id: string, opts: { publish: boolean; forceGate?: boolean }): Promise<ApproveResult>
  searchPoliticians(q: string): Promise<Array<{ politicianId: string; politicianSlug: string; name: string; office: string }>>
  searchLocalPeople(q: string): Promise<Array<{ slug: string; name: string; role: string | null }>>
  ```
- [ ] **Step 1: Tests** (mock `authedFetch`): `setName posts JSON body { name }`; `approve returns GATE_BLOCKED body on 409 instead of throwing`; `mergeSpeakers maps 202 to pending true`; `error code surfaced`.
- [ ] **Step 2–4:** FAIL → implement → PASS (`npm test --prefix web`). Commit.

### Task 15: Web — Review mode on the admin meeting page

**Files:**
- Modify: `web/app/meetings/[meetingId]/MeetingView.tsx` — add optional prop `onPlayerReady?: (adapter: PlayerAdapter) => void`, called from the existing `onAdapter` callback (no other behavior change).
- Create: `web/app/admin/meetings/[meetingId]/SpeakerReviewPanel.tsx`, `SpeakerCard.tsx`, `SpeakerCard.test.tsx`
- Modify: `web/app/admin/meetings/[meetingId]/AdminMeetingClient.tsx` — toggle "Transcript | Review"; Review shows the panel beside the player; action bar shows **Approve & publish** and **Approve (keep draft)** when `viewerIsAdmin`, else **Submit for approval** (no-op save; reviews are already stored — shows "Saved. An admin will approve."). Back link goes to `/admin/review`.
- Styles in the existing global CSS with existing tokens; no party text or partisan colors.

**Interfaces:**
- `SpeakerCard` props: `{ meetingId: string; speaker: ReviewSpeaker; otherLabels: string[]; onPlay: (start: number) => void; onChanged: (r: SpeakerReview) => void }`. Shows: label, segment count, up to 3 clip buttons (seek via `onPlay(start)` + play), current/proposed name with status chip (`unreviewed` / `proposed by X` / `approved`), suggestion with Accept, name search box (politicians + local people + free text), Mark menu (Unidentified / Not a speaker / Clear), Merge-into menu (runs `mergeCheck` first; mismatch asks to confirm), **Learn this voice** checkbox shown only when `canLearnVoice`.
- When `audioUrl` is set (local-only audio), the panel uses a plain `<audio>` element for clips instead of the meeting player.
- Gate: when approving with `publish` and the result is `GATE_BLOCKED`, show the verdict and a confirm "Publish anyway" that retries with `forceGate: true`.

- [ ] **Step 1: Tests** (`SpeakerCard.test.tsx`, testing-library if present in `web/`, else render to string): `hides Learn checkbox when canLearnVoice false`; `clip button calls onPlay with clip start`; `accept suggestion calls acceptSuggestion and onChanged`; `merge with mismatch asks for confirm before calling mergeSpeakers(…, true)`.
- [ ] **Step 2–4:** FAIL → implement → PASS. `npm run build --prefix web` succeeds. Commit.

### Task 16: Web — review queue for every meeting kind

**Files:**
- Create: `web/app/admin/review/page.tsx`, `web/app/admin/review/ReviewQueueClient.tsx`
- Modify: `render.yaml` only if a rewrite is needed (static route, no sentinel needed); `web/app/admin/floor/FloorQueueClient.tsx` — link "All meetings to review →".

**Interfaces:**
- Consumes `fetchDraftMeetings(status)` (existing) for drafts of any `event_kind`; adds a search box over published meetings using the existing public meetings list fetcher filtered client-side by title/date.
- Rows: title, date, kind, gate verdict, speakers named/linked (from existing counts), "Review" link to `/admin/meetings/<id>`.

- [ ] **Step 1:** Implement (UI-only; covered by build + manual check).
- [ ] **Step 2:** `npm run build --prefix web` succeeds; `npm test --prefix web` passes. Commit. **Open the web PR (or include in the on-the-record PR).**

### Task 17: Ship and verify end to end

- [ ] **Step 1:** Merge ev-accounts PR; confirm deploy of `ev-accounts-api`; `GET /api/admin/meetings/<draft id>/review` with an admin token → 200.
- [ ] **Step 2:** Chris adds `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` repo secrets to on-the-record; merge the on-the-record PR.
- [ ] **Step 3:** Run Task 11 backfill (dry-run → Chris → apply) and Task 12 conversion (report → Chris → apply).
  - Note: `convert_summary_tags.py` only updates the database. A later re-publish from the Mac rewrites the summary from the local `summary.json` (plain names), so re-run the conversion after any Mac re-publish of a converted meeting, or regenerate that summary.
- [ ] **Step 4:** Re-process the six expired floor sessions (2026-09-02, 09-14, 09-15, 09-03, 09-16, 11-10) with the normal floor command used by `house-floor-weekly.yml` (`--max-sessions` limited to these dates); confirm each has `review_files_uploaded = true`.
- [ ] **Step 5 (acceptance, with Chris):** review and publish one House-floor draft and one YouTube debate entirely in the browser; a test account holding only `meeting_reviewer` can propose but gets 403 on approve; `curl` the bucket object with the anon key → refused; run `run_local.py --enroll-approved` and confirm counts.
- [x] **Step 6 (done 2026-12-07):** After Chris confirms parity on real meetings: remove the artifact upload + `bench/stage_floor_artifacts.py` + `gui/floor_import.py`, and retire the GUI review routes (keep processing routes). Mark ev-cto watchlist #111 resolved. Separate small PR.
