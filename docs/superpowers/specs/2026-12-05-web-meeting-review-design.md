# Web meeting review — fix speakers in the browser, learn voices in the cloud (design)

Date: 2026-12-05 · Status: approved by Chris 2026-12-05 (Phases 1–2 designed here; Phase 3 scoped, to be designed separately) · Owner: Chris
Repos: `on-the-record` (pipeline, `web/` admin pages, `gui/`) + `ev-accounts` (`backend/` API, migrations)
Related:
- `2026-09-11-house-floor-weekly-automation-design.md` (weekly floor run, drafts)
- `2026-09-13-house-floor-admin-review-panel-design.md` (today's read-only admin panel)
- `2026-10-06-speaker-name-suggestions-review-design.md` (suggestions in the GUI)
- `docs/superpowers/plans/2026-09-13-gui-floor-session-import.md` (the import this replaces)
- ev-cto decisions 0017 (floor run host), 0038 (Supabase disk budget), 0041 (roles from the database)
- ev-cto decision to be added: where voice data lives (see "CTO decision" below)

## Why

Chris reviews meetings in the local Mac GUI: he hears each speaker's clips, picks
the right person, accepts or rejects the system's guesses, and enrolls voices so
the next meeting is identified better. That only works for meetings whose files
are on his Mac.

House-floor sessions are processed in the cloud (GitHub Actions + Modal). The Mac
can only edit them by importing a GitHub Actions artifact, which expires. Ten
sessions sat unreviewed Sep–Dec 2026; by the time anyone looked, six could no
longer be edited without re-processing. The web admin panel can read and publish
a session, but cannot edit speakers.

The fix Chris wants is long-term, not a stopgap:
- **Nothing expires.** Every session stays reviewable for as long as it exists.
- **One source of truth.** No Mac copy and cloud copy that drift apart.
- **Reviews teach the system.** Approved speakers improve voice matching.
- **Works for every meeting kind**, starting with House floor, then council,
  school board, debates, forums, interviews.

## Decisions made with Chris (2026-12-05)

1. **The cloud is the one home** for review data and voice profiles. Built in two
   phases: review files first, voice profiles second.
2. **Web only.** The web admin panel becomes the only place to review. The Mac
   keeps *processing* meetings but its review screens are retired once the web
   reaches parity.
3. **Who can do what.** A new database role, **Meeting Reviewer**, lets a person
   make picks. Admins can do everything a reviewer can. **Only an admin's
   approval publishes the meeting and teaches voices.** A reviewer's picks are
   saved as *proposed* until an admin approves. Today only Chris uses it.
4. **Volunteer scope: permission only (option A).** The role and the "proposed,
   waiting for an admin" state are built now. A queue where volunteers claim
   sessions (like Validation Quests) is a later project.
5. **Whose voices are learned: option B.** Politicians (officials and candidates)
   plus people speaking in a public role: staff, moderators, anchors, and other
   `local_people` whose role is not `public_comment`. **No voiceprints for
   public commenters** or for named speakers with no linked identity. They can
   still be named in the transcript. Chris noted some commenters appear every
   week; a later change may learn a commenter's voice **only with that person's
   recorded consent** (see Later).
6. **End goal: retire the Mac version entirely.** Phases 1–2 remove the Mac from
   review and voice learning. **Phase 3** removes it from processing. Phase 3 is
   part of this plan's scope but gets its own design session once Phase 1 is
   built; Phases 1–2 are prerequisites for it (voice profiles must be in the cloud).

## Calls made by Claude (Chris may correct)

- **Audio plays from where it already lives.** Almost every meeting already plays
  from its online source (measured 2026-12-05: YouTube 155, House `live.house.gov`
  HLS 40, CATS file 7, Buzzsprout 2, IGA HLS 1). We do not store audio for these.
  The ~5 meetings whose `audio_source` is a Mac path get one compressed copy
  (opus, ~5 MB each) uploaded to private storage so they can be played.
- **All past meetings move to the cloud** in a one-time upload (~199 meeting
  folders, ~50 MB of review files), because the web is now the only review place.
- **The six expired floor sessions are re-processed** into the new system
  (Sep 2, 14, 15 ready; Sep 3, 16, Nov 10 failed the quality check). ≈ $0.35–0.70
  GPU each.
- **Learning is automatic on approval**, with a per-speaker "don't learn from this
  one" switch (noisy audio, crosstalk).
- **Learning can be undone.** Every learned sample keeps its source meeting, so a
  wrong one is removed in one click.
- The 30 → 90-day GitHub artifact retention (PR #314, merged 2026-12-05) stays as
  a safety net until Phase 1 is live, then the artifact step can be dropped.

## Goals, non-goals, anti-goals

**Goals**
- Every speaker action the Mac GUI offers today, in the browser (list below).
- Review files for every meeting stored permanently, privately, in one place.
- Voice profiles stored in the cloud; approval updates them; Mac pipeline reads them.
- Works for any `event_kind`, with playback by `playback_kind`.
- Every change records who made it and when.

**Non-goals (this design)**
- *Designing* cloud processing for non-floor meetings (Phase 3 is scoped
  below and designed separately).
- A volunteer queue / assignment flow.
- Changing how the pipeline diarizes or transcribes.
- Learning voices of public commenters.

**Anti-goals (failure even if it "works")**
- A reviewer's mistake silently teaching the system a wrong voice.
- Voice vectors reachable by anyone outside admins and the pipeline (today the
  floor artifacts in a **public** repo are downloadable by any signed-in GitHub
  user; this design ends that).
- Two editable copies of the same meeting (Mac + cloud).
- Any political-party display or partisan color in the review UI (CONSTRAINTS.md).

## Facts this rests on (measured 2026-12-05)

- **Supabase (`E.V Backend`, Pro plan):** database 37 GB (8 GB included, extra
  ≈ $0.125/GB-month); file storage 1.5 GB in 5 buckets (100 GB included, extra
  ≈ $0.021/GB-month). The whole `meetings` schema is 48 MB.
- **Meeting files on the Mac** (`~/CouncilScribe/meetings`, 199 folders):
  `embeddings.json` avg 37 KB (7 MB total), `diarization.json` avg 226 KB (43 MB
  total). Audio kept locally for 21 meetings (1.7 GB) — not uploaded except the
  ~5 with no online source.
- **Voice profiles:** one pickle, `~/CouncilScribe/profiles/speaker_profiles.pkl`,
  4 MB, schema v5 (`src/enroll.py`: `StoredProfile` with a list of
  `EmbeddingRecord{vector, meeting_id, seg_count}`). Keys look like
  `essentials:<uuid>`, `local:<slug>`, or a name slug.
- **The weekly floor run does not use voice profiles** (names come from the
  Congressional Record). It uploads `embeddings.json` etc. as a GitHub artifact
  (`bench/stage_floor_artifacts.py`), ~2.5 MB zipped per run.
- **DB speakers today:** `meetings.speakers` 2,012 rows (928 linked to a
  politician, 120 to a local person, 531 named with no link, 433 unnamed).
  `meetings.local_people` roles include `public_comment` (30), `staff` (9),
  `moderator` (6), anchors, and blank (34).
- **Name suggestions** live only in local `name_suggestions.json`; not in the DB.
  They are skipped for floor sessions.
- **Roles:** `public.roles` + `public.user_roles` already exist (e.g. Staging
  Reviewer, Essentials Data Editor). `ev-accounts/backend/src/middleware/requireStagingReviewer.ts`
  is the pattern (admin OR role). Decision 0041: read roles from the database,
  not the token.
- **Admin API:** `ev-accounts/backend/src/routes/adminMeetings.ts` — list/read +
  `PATCH` status only; `requireAuth` + `requireAdmin`; mutations logged with
  `logAdminAction()`.
- **Admin web:** `on-the-record/web/app/admin/floor/` and
  `web/app/admin/meetings/[meetingId]/` (static-export Next.js, client fetches the
  API, `PlayerAdapter` playback by `playback_kind`).
- `pgvector` is **not** installed in the database today.

## Approaches considered

| | What | Verdict |
|---|---|---|
| 1. Names only on the web | Speaker editing in the admin panel; voices stay on the Mac with a manual "pull fixes and enroll" | Rejected: two sources of truth, learning depends on the Mac |
| 2. Review files in cloud storage | Runs save review files to private storage instead of expiring artifacts | Kept, as Phase 1 |
| **3. Cloud is the one home (2 + voice profiles in the DB)** | Web approval enrolls voices directly; Mac pipeline reads profiles from the cloud | **Chosen** — only option meeting all four goals |
| 4. Host the Mac GUI on a server | Reuse the Jinja GUI behind a login | Rejected: assumes local files and one operator; a second copy; $7–25/month |

Cost of the chosen approach: under $1/month in storage at today's growth (review
files ≈ 0.1–0.3 GB/year; voice vectors a few MB/year). No new vendor: Supabase is
already the database and file-storage vendor.

## Design

### Data — where everything lives

**Private Storage bucket `meeting-review`** (not public; service role and the API
only):
```
meeting-review/<meeting_id>/diarization.json
meeting-review/<meeting_id>/embeddings.json      # per-label voice vectors
meeting-review/<meeting_id>/name_suggestions.json   # when present
meeting-review/<meeting_id>/quality.json            # when present
meeting-review/<meeting_id>/audio.opus              # only when no online source
```
The database stays the source of truth for names and transcript text
(`meetings.speakers`, `meetings.segments`). The bucket holds the larger machine
files the review needs. The builder may move suggestions into a table instead of
a file if that is simpler for the API.

**New table `meetings.speaker_reviews`** (one row per meeting + label), holding
the review state the GUI keeps today in local JSON:
- `meeting_id`, `label`
- `status`: `unreviewed` | `proposed` | `approved`
- `speaker_status` (identified / unidentified / non_speaker, as the GUI uses)
- proposed identity: name, `politician_id`, `local_slug`
- `learn_voice boolean default true` (the "don't learn" switch)
- `proposed_by`, `proposed_at`, `approved_by`, `approved_at`

On approval the approved identity is written to `meetings.speakers` and
`meetings.segments` (as `publish.py::_upsert_speakers` does today), so the public
site reads exactly what it reads now.

**Voice profiles (Phase 2): new tables in a locked schema** (e.g. `voice`):
- `voice.profiles` — `profile_key` (same key format as the pickle), display name,
  `politician_id` / `local_slug`, `consent_ref` (null; reserved for Later).
- `voice.samples` — `profile_key`, vector, `meeting_id`, `label`, `seg_count`,
  `created_by`, `created_at`. One sample per (profile, meeting) — enrollment is
  idempotent per meeting, as `apply_enroll` is today.
- Not exposed to PostgREST / `anon` / `authenticated`; RLS on with no policies;
  read/written only by the API and the pipeline's own database role.
- Vector type: builder's call between `pgvector` (install the extension in its
  own schema per decision 0006) and `real[]`. Matching is done in Python today,
  so `real[]` is enough unless in-database search is wanted.

### Who may enroll (decision 5, enforced in code)

A sample is written only when the approved identity is a politician, or a
`local_people` row whose role is not `public_comment`. Named-but-unlinked
speakers and public commenters are never enrolled, and the "learn" switch is
hidden for them. The rule lives in one function shared by the API and the
pipeline.

### API (ev-accounts) — new routes under `/api/admin/meetings/:id/review`

All behind `requireAuth` + a new `requireMeetingReviewer` (admin OR role
`meeting_reviewer`, same shape as `requireStagingReviewer`). Approval routes
additionally require admin. Every mutation calls `logAdminAction()`.

Reviewer (proposes; writes `speaker_reviews` only):
- `GET  .../review` — speakers, their clips (start/end times), suggestions,
  merge hints, current state
- `POST .../speakers/:label/name` — free-text name
- `POST .../speakers/:label/link` / `unlink` — politician
- `POST .../speakers/:label/local-person` / `clear-local-person`
- `POST .../speakers/:label/mark` — unidentified / non-speaker / clear
- `POST .../speakers/:label/accept-suggestion`, `POST .../accept-suggestions`
- `POST .../speakers/:label/learn` — toggle "don't learn"
- `GET  .../merge-check?source=&target=` and `POST .../merge` — merge two labels
  (voice-similarity check first, as `merge_voice_report` does; a "mismatch" needs
  an explicit confirm)

Admin only:
- `POST .../approve` — writes the approved identities to `speakers`/`segments`,
  enrolls eligible speakers (Phase 2), optionally publishes (status → `published`)
- `DELETE /api/admin/voice/samples/:id` — undo a learned sample (Phase 2)

Politician search reuses the existing politician search the GUI calls.
Voice-similarity for merges needs `embeddings.json`; the builder may compute it
in TypeScript (cosine on two vectors) or keep the existing Python helper behind
a job — builder's call.

### Web (on-the-record `web/app/admin/`)

Extend `admin/meetings/[meetingId]/` with a **Review** mode for any meeting kind:
```
┌ Meeting title · date · status: draft ───────── [Approve & publish] ┐
│ Player (YouTube / HLS / file, existing PlayerAdapter)              │
├────────────────────────────────────────────────────────────────────┤
│ SPEAKER_03  ▶ clip 1  ▶ clip 2  ▶ clip 3      14 segments          │
│ Suggested: Jane Doe (roster)  [Accept] [Reject]                    │
│ Name: [ search politicians / local people … ]  [Mark ▾] [Merge ▾]  │
│ [x] Learn this voice        proposed by Chris · 2m ago             │
├────────────────────────────────────────────────────────────────────┤
│ SPEAKER_04 …                                                       │
└────────────────────────────────────────────────────────────────────┘
```
- Clips seek the existing player to the speaker's segment times.
- The floor queue (`admin/floor/`) gets a sibling **all meetings to review**
  list (drafts of any kind, plus a search to reopen published meetings).
- Reviewers see "Submit for approval"; admins see "Approve & publish" and
  "Approve (keep draft)".
- No party labels or partisan colors anywhere.

### Pipeline (on-the-record)

- **Phase 1:** every run, local or Actions, uploads the review files for each
  meeting it writes to the DB into `meeting-review/<meeting_id>/` (replaces
  `stage_floor_artifacts.py` + the GitHub artifact once stable). Uploads use the
  `apikey` header with the `sb_secret_` key (memory note
  `supabase-storage-sb-secret-apikey`).
- **One-time backfill script:** upload review files for all local meetings that
  exist in the DB; upload `audio.opus` only for meetings with no online source;
  seed `speaker_reviews` as `approved` from current `meetings.speakers`.
- **Re-process** the six expired floor sessions through the normal path.
- **Phase 2:** `src/enroll.py` gains a database-backed profile store with the same
  interface as `load_profiles` / `save_profiles`; the identify step reads it when
  `DATABASE_URL` is set. One-time migration copies the pickle into
  `voice.profiles` / `voice.samples`, **applying the decision-5 rule** (samples for
  public commenters and unlinked names are dropped, and the count is reported).
  The pickle is kept read-only as a backup, then archived.
- Enrollment on approval: the builder decides whether the API writes samples
  directly (vectors are already in `embeddings.json`; enrollment is storing a
  vector, no GPU) or queues a small Python job. Either way it must be the same
  rule and idempotent per meeting.
- **Retire GUI review screens** after Phase 1 parity is confirmed by Chris on
  real meetings. `gui/floor_import.py` and the artifact import go away.

### Summaries follow the approved names (decided with Chris, 2026-12-05)

Summaries name speakers, so a name fixed in the transcript must also be fixed in
the summary, and **only after the names are approved**.

- **Speaker tags.** `src/summarize.py` prompts are changed so the AI refers to
  every speaker, named or not, by an exact tag, e.g. `[[SPEAKER_03]]`, using the
  diarization label. The stored summary keeps the tags.
- **Names are filled in when shown.** The public site and admin pages replace
  each tag with the speaker's current approved display name from
  `meetings.speakers` (fallback: a neutral "Unidentified speaker"). Approving a
  name therefore updates the summary at once, with no AI rerun and no cost.
  Any other consumer of `meetings.summary` (API responses, search, exports,
  prerendered pages per ev-cto decision 0040) must resolve tags the same way;
  the builder lists and covers them.
- **One-time cleanup of existing summaries (~210).** A script converts exact
  matches of each meeting's current speaker names and raw `SPEAKER_xx` labels to
  tags. Summaries still containing vague references ("an unidentified speaker",
  "a commenter") are listed for an admin, who fixes them by hand or triggers a
  single re-summary after approval.
- Chris preferred this over automatic re-summarizing on every approval
  (option A) and over plain find-and-replace (option B), which misses vague
  wording.

### Phases and order

1. **Phase 1 — review in the browser.** Bucket, `speaker_reviews`, role, API
   routes, review UI, pipeline upload, backfill, re-process the six. Learning
   still happens on the Mac in this phase via a temporary "enroll approved
   speakers" command that reads the cloud, so no learning is lost.
2. **Phase 2 — voices in the cloud.** `voice` schema, pickle migration, pipeline
   reads cloud profiles, approval enrolls, undo. Retire the pickle.
3. **Phase 3 — retire the Mac (scoped here, designed later).** An admin starts
   any meeting from the web admin page (paste a link, choose the meeting kind
   and body) and it is processed in the cloud the way the House-floor run is
   today, ending in a draft for web review. Known blockers to resolve in its own
   design:
   - **YouTube downloads** are often blocked from cloud servers.
   - **Name research** for suggestions uses the Mac's login; it needs a cloud
     credential path that passes the CONSTRAINTS.md vendor check.
   - **The job runner**: GitHub Actions (as floor today) vs. a Render worker vs.
     Modal end-to-end — a CTO question.
   - **Repair tools** (`retranscribe_meeting.py`, `relabel_meeting.py`,
     `republish_all.sh`, redo/reingest) need cloud or admin-page equivalents.
   - Retiring `gui/`, the local `~/CouncilScribe` folders and the pickle backup.
   Done when no meeting kind needs the Mac for any step.
4. **Later (separate projects):** volunteer queue; consent-based learning for
   regular commenters.

## Privacy and security

- Voice vectors are treated as biometric data. Some US states regulate voiceprints
  (e.g. Illinois requires written consent before collecting one). **Before Phase 2
  goes live, get a short legal read** on keeping voiceprints of public officials
  and public-role staff from public meetings. Phase 1 does not create new
  voiceprints — it moves existing review files from a public-repo artifact to a
  private bucket.
- Bucket private; `voice` schema not exposed to the public API; only admins and
  Meeting Reviewers can call review routes; only admins approve.
- Every proposal, approval, merge and undo is logged with who and when.
- No new vendor (Supabase already holds this project's data); Modal already sees
  the audio and returns the vectors.

## CTO decision

Where voice data lives is a lasting stack decision. Record it in
`ev-cto/knowledge/decisions/` (next free number) as accepted on Chris's approval
of this spec: "Meeting review data and voice profiles live in Supabase (private
bucket + locked schema); the Mac pickle and GitHub artifacts are retired."

## Acceptance checks

- A House-floor draft can be fully reviewed and published from the browser,
  with no Mac involvement.
- A council meeting and a YouTube debate can be reviewed the same way.
- A session processed 6+ months ago is still reviewable.
- A Meeting Reviewer (non-admin) can propose but cannot approve or publish.
- Approving enrolls eligible speakers only; a public commenter's voice is never
  stored; "don't learn" is respected; one sample can be removed.
- After Phase 2, the Mac pipeline identifies speakers using cloud profiles and no
  local pickle.
- No review file or voice vector is readable with the public `anon` key.

## Builder-check answers (settled by Claude, 2026-12-05)

- **Mac re-runs must not erase web review.** `src/publish.py` rewrites speakers and
  re-inserts segments; so do `republish_all.sh`, `relabel_meeting.py`,
  `retranscribe_meeting.py` and the GUI redo/reingest/continue actions. In
  Phase 1, publishing for a meeting that has any `speaker_reviews` row first
  reads the approved identities from the database and re-applies them to the
  matching labels; it never overwrites an approved identity with a local one.
  When a re-run changes labels (re-diarization), all of that meeting's reviews
  reset to `proposed` with the old picks shown as hints, and the meeting returns
  to draft. Re-runs also re-upload the review files.
- **Merges are proposals.** A reviewer's merge is stored as a pending merge and
  applied only on admin approval (segments relabeled, stored `diarization.json` /
  `embeddings.json` rewritten). An admin's merge applies at once. Before any
  rewrite, the previous file is kept as `<name>.<timestamp>.json` in the same
  folder, so a merge can be undone by hand.
- **Name suggestions.** Phase 1 shows and accepts suggestions that already exist.
  Generating new ones from the web needs the name-research login and moves with
  the cloud-processing project (Later).
- **The one-time upload keeps local work.** For each local meeting: if the local
  names match the database, seed `speaker_reviews` as `approved`. If they differ
  (unpublished picks, marks such as non-speaker, suggestions), seed them as
  `proposed` so nothing is lost and Chris approves them on the web. Every
  meeting still in `draft` starts as `unreviewed` or `proposed`, never `approved`.
- **Floor sessions that failed the quality check** (Sep 3, Sep 16, Nov 10) are
  re-processed as they are. Admin "Approve & publish" shows the quality-check
  result and allows an override only with an explicit confirm, as the GUI's
  `force` does today, and the override is logged.

## Left to the builder

- Exact table columns, indexes, migration names; vector type.
- Whether suggestions live in a file or a table.
- Whether merge similarity and enrollment run in TypeScript or a Python job.
- UI details beyond the sketch, within the existing admin styles.

## Later

- Volunteer queue / assignment.
- Consent-based voice learning for regular public commenters (`consent_ref`).
