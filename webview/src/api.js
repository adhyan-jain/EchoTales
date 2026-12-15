// A production build is normally served by the backend itself
// (`echotales webview-server --static-dir webview/build`), so it talks to its
// own origin. `npm start` runs on :3000 and needs the backend's :8787.
// REACT_APP_API_BASE overrides both (e.g. a build hosted elsewhere).
const API_BASE =
  process.env.REACT_APP_API_BASE ?? (process.env.NODE_ENV === 'production' ? '' : 'http://localhost:8787');

// Every id segment is encoded. Ids now arrive from the browser URL
// (/p/:projectId, /characters/:selfId) rather than only from a server-populated
// <select>, so a hand-edited URL must not be able to inject `/` or `?` into
// a backend path. Entity ids contain ':' (e.g. "novel:self:4768..."), which
// encodes to %3A and is decoded by the server's router.
const enc = encodeURIComponent;

export const UNAUTHORIZED_EVENT = 'echotales:unauthorized';

// sessionStorage (not localStorage) so the token clears when the tab closes --
// every route but /api/auth/status and /api/auth/login requires it once the
// server has auth_required: true.
const AUTH_TOKEN_KEY = 'echotales_auth_token';

function getAuthToken() {
  try {
    return sessionStorage.getItem(AUTH_TOKEN_KEY);
  } catch {
    return null;
  }
}

function setAuthToken(token) {
  try {
    sessionStorage.setItem(AUTH_TOKEN_KEY, token);
  } catch {
    // sessionStorage unavailable (e.g. private mode edge cases) -- requests
    // just go out unauthenticated and the server will 401.
  }
}

function clearAuthToken() {
  try {
    sessionStorage.removeItem(AUTH_TOKEN_KEY);
  } catch {
    // no-op -- see getAuthToken/setAuthToken.
  }
}

/**
 * An API failure with enough structure for the UI to say something useful.
 * `status` is the HTTP status (0 for a network failure); `serverMessage` is
 * what the backend put in `{error}`. Before this, request() threw a bare
 * Error carrying the server's raw text, so a 500 with a Python traceback was
 * shown to users verbatim, and every failure was indistinguishable from
 * "server down" (2026-09-26 failure-state QA). `describeError` in
 * lib/errors.js turns this into user-facing copy.
 */
export class ApiError extends Error {
  constructor(status, serverMessage) {
    super(serverMessage || (status ? `HTTP ${status}` : 'Network error'));
    this.name = 'ApiError';
    this.status = status;
    this.statusCode = status;
    this.serverMessage = serverMessage || '';
  }
}

async function request(path, options) {
  const token = getAuthToken();
  const opts = { ...options };
  if (token) {
    opts.headers = { ...(options && options.headers), Authorization: `Bearer ${token}` };
  }
  // A server that accepts the connection but never answers used to leave
  // every page on "Loading..." indefinitely (failure-state QA, 2026-09-26).
  // 30 s covers the largest payload (a 9.6 MB novel); a file upload gets 5 min.
  // `timeoutMs` lets one slow call (the Research page's live local-model probe, which can include a cold
  // model load) ask for longer without raising the limit for every other request.
  const timeoutMs = (options && options.timeoutMs) || (options && options.body instanceof FormData ? 300000 : 30000);
  const controller = new AbortController();
  // One timer covers headers *and* body: a server that sends headers and then
  // stalls used to hang `res.json()` forever, because the timer was cleared as
  // soon as fetch() resolved (React review, 2026-09-26).
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  if (options && options.signal) {
    options.signal.addEventListener('abort', () => controller.abort(), { once: true });
  }
  opts.signal = controller.signal;
  try {
    let res;
    try {
      res = await fetch(`${API_BASE}${path}`, opts);
    } catch {
      throw new ApiError(0, '');
    }
    if (!res.ok) {
      if (res.status === 401) {
        // Token is gone/expired/wrong -- clear it and tell AuthGate, so the
        // sign-in screen comes back instead of a "sign in again" message
        // with nowhere to do it.
        clearAuthToken();
        try {
          window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
        } catch {
          // non-browser environment
        }
      }
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body && body.error);
    }
    try {
      return await res.json();
    } catch {
      // A 2xx that is not JSON (a proxy or the SPA fallback answering for the
      // API) used to surface the raw parser message to the user.
      throw new ApiError(res.status || 502, '');
    }
  } finally {
    clearTimeout(timer);
  }
}

function postCorrection(novelId, type, payload) {
  return request(`/api/novels/${enc(novelId)}/corrections`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ type, payload }),
  });
}

export const api = {
  base: API_BASE,
  manifest: () => request('/api/manifest'),
  novel: (id) => request(`/api/novels/${enc(id)}`),
  // Chapter numbers/titles only -- the full novel payload is ~9.4 MB.
  chapters: (id) =>
    request(`/api/novels/${enc(id)}/chapters`).catch((err) => {
      // A backend started before /chapters existed answers 404. Fall back to
      // the full payload (heavier, same numbers) so the Studio still works
      // against an older running server instead of showing "not found".
      if (err && err.status === 404) {
        return request(`/api/novels/${enc(id)}`).then((n) => (n.chapters || []).map((c) => ({ number: c.number, title: c.title || '' })));
      }
      throw err;
    }),
  corrections: (id) => request(`/api/novels/${enc(id)}/corrections`),

  authStatus: () => request('/api/auth/status'),

  // Stores the returned token into sessionStorage on success (in addition to
  // returning it), so callers don't have to remember to do it themselves.
  login: (password) =>
    request('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    }).then((result) => {
      if (result && result.token) {
        setAuthToken(result.token);
      }
      return result;
    }),

  logout: () => {
    clearAuthToken();
  },

  // Optimistic only -- a stale/expired token still reads true here and
  // simply 401s (clearing itself) on the first real request. Used by
  // AuthGate to decide whether to skip the login screen on load.
  hasToken: () => !!getAuthToken(),

  createProject: (id, title, contentType) =>
    request('/api/projects', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, title, content_type: contentType }),
    }),

  characters: (novelId) => request(`/api/novels/${enc(novelId)}/characters`),

  // Phase B review gate: ranked lines worth a human look, a character's
  // per-chapter timeline, and the bible lock (409 when the build is stale).
  reviewLines: (novelId, { chapter, limit = 100 } = {}) =>
    request(
      `/api/novels/${enc(novelId)}/review/lines?limit=${limit}` +
        (chapter ? `&chapter=${enc(chapter)}` : '')
    ),
  characterTimeline: (novelId, selfId) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/timeline`),
  characterCheckpoints: (novelId, selfId) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/checkpoints`),
  getBible: (novelId) => request(`/api/novels/${enc(novelId)}/bible`),
  lockBible: (novelId, note) =>
    request(`/api/novels/${enc(novelId)}/bible/lock`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(note ? { note } : {}),
    }),

  // The cast as known at the end of `chapter` (webview.py::build_reader_cast):
  // labels, aliases and traits the reader has met, never the whole volume's.
  readerCast: (novelId, chapter) =>
    request(`/api/novels/${enc(novelId)}/reader?chapter=${enc(Number(chapter))}`),

  setVoice: (novelId, selfId, speakerId, note) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/voice`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ speaker_id: speakerId, note }),
    }),

  selectReference: (novelId, selfId, candidateId, note) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/reference`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ candidate_id: candidateId, note }),
    }),

  mergeEntities: (novelId, fromId, intoId) =>
    postCorrection(novelId, 'merge_entities', { from_id: fromId, into_id: intoId }),

  // `target` is either an existing entity id, or { new_label: "..." } to
  // found a character that isn't in the list yet -- same shape for both
  // mentions and speakers, so the caller doesn't need two code paths.
  reassignMention: (novelId, mentionId, target) =>
    postCorrection(novelId, 'reassign_mention', {
      mention_id: mentionId,
      target_id: typeof target === 'string' ? target : null,
      new_label: target && target.new_label ? target.new_label : null,
    }),

  // `target` also accepts { anon_slot: 1..4 } -- a distinct voice slot with
  // no identity, same id scheme the pipeline's own anonymous-slot pass uses
  // (speakers/runner.py::_assign_anonymous_slots), so it renders as "Unknown
  // Speaker N" and gets that slot's colour. Lets a reviewer put a line back
  // into a numbered slot instead of only being able to clear it to bare
  // "unattributed" -- including undoing an accidental clear.
  reassignSpeaker: (novelId, spanId, chapter, target) =>
    postCorrection(novelId, 'reassign_speaker', {
      span_id: spanId,
      chapter,
      speaker_id: typeof target === 'string' ? target : null,
      new_label: target && target.new_label ? target.new_label : null,
      anon_slot: target && target.anon_slot ? target.anon_slot : null,
    }),

  // For text the detector never proposed as a mention at all ("old bastard
  // Fang" referring to Fang Yuan) -- `localStart`/`localEnd` are offsets into
  // `span.text`, the same coordinate space `marks[].s`/`.e` already use, so
  // the browser sends exactly what the user selected with no translation.
  createMention: (novelId, spanId, chapter, localStart, localEnd, text, target) =>
    postCorrection(novelId, 'create_mention', {
      span_id: spanId,
      chapter,
      local_start: localStart,
      local_end: localEnd,
      text,
      target_id: typeof target === 'string' ? target : null,
      new_label: target && target.new_label ? target.new_label : null,
    }),

  mergeLines: (novelId, primarySpanId, absorbedSpanId, chapter) =>
    postCorrection(novelId, 'merge_lines', {
      primary_span_id: primarySpanId,
      absorbed_span_id: absorbedSpanId,
      chapter,
    }),

  flag: (novelId, { spanId, mentionId, chapter, note, source }) =>
    postCorrection(novelId, 'flag', {
      span_id: spanId || null,
      mention_id: mentionId || null,
      chapter,
      note,
      source: source || 'human',
    }),

  reassignSpanType: (novelId, spanId, chapter, newType) =>
    postCorrection(novelId, 'reassign_span_type', { span_id: spanId, chapter, new_type: newType }),

  // A reviewer's gender for a character ('male' | 'female' | 'unknown'). Logged as a `set_gender` correction and applied
  // at once: the automatic gender pass never overwrites a reviewer's value, and voice casting reads it on the next run.
  setGender: (novelId, selfId, gender) =>
    postCorrection(novelId, 'set_gender', { self_id: selfId, gender }).then((logged) =>
      request(`/api/novels/${enc(novelId)}/apply`, { method: 'POST' }).then((applied) => {
        const failed = ((applied && applied.applied) || []).find((r) => r.error && r.type === 'set_gender');
        if (failed) throw new ApiError(400, failed.error);
        return logged;
      })
    ),

  // How one quoted line is performed: an emotion (a value of `DELIVERY_EMOTIONS` in lib/delivery.js) and an intensity 1-3. Queued like every
  // other correction; the next voice run reads it once it is applied.
  setDelivery: (novelId, spanId, emotion, intensity) =>
    postCorrection(novelId, 'set_delivery', { span_id: spanId, emotion, intensity }),

  undoCorrection: (novelId, correctionId) =>
    request(`/api/novels/${enc(novelId)}/corrections/${enc(correctionId)}`, { method: 'DELETE' }),
  applyCorrections: (novelId) => request(`/api/novels/${enc(novelId)}/apply`, { method: 'POST' }),

  // -- Product Orchestration track (project lifecycle, jobs, reference
  // search, render preview/generate, output library) -- these wrap real,
  // already-shipped `webview_server.py` routes; see that module's own
  // docstring for the full route list.

  listProjects: () => request('/api/projects'),

  // Whether the server's GPU is free for a real image engine (pipeline/gpu.py).
  gpu: () => request('/api/gpu'),

  // ECHOTALES_COMPUTE mode, providers, enabled engines (with the reason any is refused), tiers and timings (pipeline/compute.py).
  compute: () => request('/api/compute'),

  // The visual genre panels and reference sheets are drawn in (persona/genre.py);
  // null returns the project to the genre detected from its text.
  setGenre: (novelId, genre) =>
    request(`/api/projects/${enc(novelId)}/genre`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ genre }),
    }),
  deleteProject: (novelId) => request(`/api/projects/${enc(novelId)}`, { method: 'DELETE' }),

  uploadSource: (novelId, file) => {
    const form = new FormData();
    form.append('file', file);
    return request(`/api/projects/${enc(novelId)}/source`, { method: 'POST', body: form });
  },

  // `kind` is one of ingest/resolve/appearance/persona/render/voice/
  // refimg_search/reference_gen (`jobs.py::JOB_KINDS`) -- one trigger
  // route per stage, all shaped the same.
  triggerStage: (novelId, kind, params = {}) =>
    request(`/api/projects/${enc(novelId)}/${kind}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    }),

  // Adaptation packs in the project's packs folder: names, sizes and the last import's report -- never server paths.
  listPacks: (novelId) => request(`/api/projects/${enc(novelId)}/packs`),
  uploadPack: (novelId, file) => {
    const form = new FormData();
    form.append('file', file);
    return request(`/api/projects/${enc(novelId)}/packs`, { method: 'POST', body: form });
  },

  // Comic sources uploaded to the project and the motion-comic videos built from them (paths for `outputFileUrl`).
  listComic: (novelId) => request(`/api/projects/${enc(novelId)}/comic`),
  uploadComic: (novelId, file) => {
    const form = new FormData();
    form.append('file', file);
    return request(`/api/projects/${enc(novelId)}/comic`, { method: 'POST', body: form });
  },

  // Queue the `comic_fetch` job: download a chapter link's page images into the project's comic sources. The server
  // refuses a link that is not public http(s); `rightsConfirmed` is stored as the user's own stamp, never enforced.
  fetchComicLink: (novelId, url, rightsConfirmed) =>
    request(`/api/projects/${enc(novelId)}/comic_fetch`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, rights_confirmed: !!rightsConfirmed }),
    }),

  // The built reader companions, and the link that opens one in a new tab (which cannot send an Authorization header,
  // so the session token rides in the query string of this one route, as `outputFileUrl` does).
  listCompanions: (novelId) => request(`/api/projects/${enc(novelId)}/companions`),
  companionUrl: (novelId, through) => {
    const token = getAuthToken();
    const auth = token ? `?access_token=${encodeURIComponent(token)}` : '';
    return `${API_BASE}/api/novels/${enc(novelId)}/companion/through_${enc(through)}/index.html${auth}`;
  },

  // The project's own voices (a person's recording plus a consent record), and the upload. The consent and the details
  // ride in the query string because the upload body is one file part and nothing else.
  listProjectVoices: (novelId) => request(`/api/projects/${enc(novelId)}/voices`),
  uploadProjectVoice: (novelId, file, { name, gender, age, consent }) => {
    const form = new FormData();
    form.append('file', file);
    const q = new URLSearchParams({ name, gender, age: String(age), consent: consent ? 'true' : 'false' });
    return request(`/api/projects/${enc(novelId)}/voices?${q}`, { method: 'POST', body: form });
  },

  // Voice audition. `voiceAudition`: the narrator candidates the last audition shortlisted, with their sample paths and the
  // narrator config.json names now. `voiceSample`: where a finished one-line sample is (404 until its job has run).
  // `setNarrator` writes the one config.json key (voice.narrator); a sample job is queued with
  // `triggerStage(novelId, 'voice_audition', {...})`.
  voiceAudition: (novelId) => request(`/api/projects/${enc(novelId)}/voices/audition`),
  voiceSample: (novelId, { voiceId, emotion, text }) =>
    request(`/api/projects/${enc(novelId)}/voices/sample?${new URLSearchParams({ voice_id: voiceId, emotion, text })}`),
  setNarrator: (novelId, voiceId) =>
    request(`/api/projects/${enc(novelId)}/voices/narrator`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ voice_id: voiceId }),
    }),

  listJobs: (novelId) => request(`/api/projects/${enc(novelId)}/jobs`),
  getJob: (novelId, jobId) => request(`/api/projects/${enc(novelId)}/jobs/${enc(jobId)}`),

  listReferenceCandidates: (novelId, selfId) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/reference/candidates`),

  searchReferences: (novelId, selfId) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/reference/search`, { method: 'POST' }),

  uploadReference: (novelId, selfId, file) => {
    const form = new FormData();
    form.append('file', file);
    return request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/reference/upload`, {
      method: 'POST',
      body: form,
    });
  },

  renderPreview: (novelId, params) =>
    request(`/api/novels/${enc(novelId)}/render/preview?${new URLSearchParams(params)}`),

  renderGenerate: (novelId, body) =>
    request(`/api/novels/${enc(novelId)}/render/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  referenceGenerate: (novelId, body = {}) =>
    request(`/api/novels/${enc(novelId)}/reference/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  listOutput: (novelId) => request(`/api/novels/${enc(novelId)}/output`),

  // -- Research page (research_demo.py): stored study results, the six demo items, and a live local-model probe.
  researchSummary: () => request('/api/research/summary'),
  researchItems: () => request('/api/research/items'),
  researchProbe: (itemId, model, arms) =>
    request('/api/research/probe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId, model, ...(arms ? { arms } : {}) }),
      timeoutMs: 300000,
    }),
  // <img>/<video>/<audio>/<a> cannot send an Authorization header, so when a
  // session exists the token rides in the query string of this one route (the
  // server accepts it nowhere else). Without it every panel and player 401ed
  // on a password-protected server (React review, 2026-09-26).
  outputFileUrl: (novelId, path) => {
    const token = getAuthToken();
    const auth = token ? `&access_token=${encodeURIComponent(token)}` : '';
    return `${API_BASE}/api/novels/${enc(novelId)}/output/file?path=${encodeURIComponent(path)}${auth}`;
  },

  // Community sharing is opt-in on the server: `configured` is false until the owner sets it up, and the guided
  // "Make a story" page keeps its Share button off until then. A server without the route answers 404, which the
  // caller treats as "off" rather than as an error.
  shareStatus: () => request('/api/share/status'),
  shareProject: (novelId, confirmRights, options) => {
    const payload = { confirm_rights: confirmRights === true };
    if (options && options.includeStoryDatabase === true) {
      payload.include_story_database = true;
      payload.confirm_story_database_rights = options.confirmStoryDatabaseRights === true;
    }
    return request(`/api/projects/${enc(novelId)}/share`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  },

  // The zip download is a separate backend route. A HEAD request tells the page whether it exists without pulling
  // the archive; only a 404 means "not built yet", so a server that answers HEAD with 405 still gets a live link.
  exportAvailable: async (novelId) => {
    const token = getAuthToken();
    try {
      const res = await fetch(`${API_BASE}/api/projects/${enc(novelId)}/export`, {
        method: 'HEAD',
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      });
      return res.status !== 404;
    } catch {
      return true;
    }
  },
  exportUrl: (novelId) => {
    const token = getAuthToken();
    const auth = token ? `?access_token=${encodeURIComponent(token)}` : '';
    return `${API_BASE}/api/projects/${enc(novelId)}/export${auth}`;
  },

  // A server-relative picture address (a reference candidate's `image_url`) made loadable by an <img>: the API base,
  // and the session token for a password-protected server. Absolute http(s) addresses pass through untouched.
  mediaUrl: (url) => {
    if (!url || /^https?:\/\//i.test(url)) return url || '';
    const token = getAuthToken();
    const auth = token ? `${url.includes('?') ? '&' : '?'}access_token=${encodeURIComponent(token)}` : '';
    return `${API_BASE}${url}${auth}`;
  },

  // Series-Scale & Studio API Endpoints
  getEpisodeCost: (novelId, episodeId, tier = 'path1') =>
    request(`/api/novels/${enc(novelId)}/episodes/${enc(episodeId)}/cost?tier=${enc(tier)}`),

  getArcAudit: (novelId, start = 1.0, end = 5.0) =>
    request(`/api/novels/${enc(novelId)}/arc/audit?start=${start}&end=${end}`),

  // Returns { items, total, open }; `kind` / `open` narrow the list server-side.
  listReviewItems: (novelId, { kind, open } = {}) => {
    const q = new URLSearchParams();
    if (kind) q.set('kind', kind);
    if (open) q.set('open', '1');
    const qs = q.toString();
    return request(`/api/novels/${enc(novelId)}/review-items${qs ? `?${qs}` : ''}`);
  },

  resolveReviewItem: (novelId, itemId, resolution = 'RESOLVED_MANUAL') =>
    request(`/api/novels/${enc(novelId)}/review-items/${enc(itemId)}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ resolution }),
    }),

  // A resolve_deferred decision: { action: 'link', target_id } | { action: 'new', label } | { action: 'dismiss' }.
  // It queues corrections; nothing reaches the database until Apply.
  decideReviewItem: (novelId, itemId, decision) =>
    request(`/api/novels/${enc(novelId)}/review-items/${enc(itemId)}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(decision),
    }),

  reopenReviewItem: (novelId, itemId) =>
    request(`/api/novels/${enc(novelId)}/review-items/${enc(itemId)}/reopen`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    }),

  listTurnarounds: (novelId, selfId) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/turnarounds`),

  generateTurnaround: (novelId, selfId) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/turnarounds/generate`, {
      method: 'POST',
    }),

  // One sheet per body, drawn from the locked identity sentence (persona/identity_sheet.py).
  generateIdentitySheet: (novelId, selfId) =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/identity-sheet/generate`, {
      method: 'POST',
    }),

  approveEpoch: (novelId, selfId, personaId, note = '') =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/sheets/${enc(personaId)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    }),

  rejectEpoch: (novelId, selfId, personaId, note = '') =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/sheets/${enc(personaId)}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    }),

  approveTurnaround: (novelId, selfId, candidateId, note = '') =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/turnarounds/${enc(candidateId)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    }),

  rejectTurnaround: (novelId, selfId, candidateId, note = '') =>
    request(`/api/novels/${enc(novelId)}/characters/${enc(selfId)}/turnarounds/${enc(candidateId)}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    }),

  listLocations: (novelId) =>
    request(`/api/novels/${enc(novelId)}/locations`),

  listLocationPlates: (novelId, locId) =>
    request(`/api/novels/${enc(novelId)}/locations/${enc(locId)}/plates`),

  generateLocationPlate: (novelId, locId) =>
    request(`/api/novels/${enc(novelId)}/locations/${enc(locId)}/plates/generate`, {
      method: 'POST',
    }),

  approveLocationPlate: (novelId, locId, plateId, note = '') =>
    request(`/api/novels/${enc(novelId)}/locations/${enc(locId)}/plates/${enc(plateId)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    }),

  rejectLocationPlate: (novelId, locId, plateId, note = '') =>
    request(`/api/novels/${enc(novelId)}/locations/${enc(locId)}/plates/${enc(plateId)}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    }),

  listScreenplayEpisodes: (novelId) =>
    request(`/api/novels/${enc(novelId)}/episodes`),

  getScreenplayEpisode: (novelId, episodeId) =>
    request(`/api/novels/${enc(novelId)}/episodes/${enc(episodeId)}`),

  saveScreenplayEpisode: (novelId, episodeId, episode) =>
    request(`/api/novels/${enc(novelId)}/episodes/${enc(episodeId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ episode }),
    }),

  compileScreenplay: (novelId, episodeId, body = {}) =>
    request(`/api/novels/${enc(novelId)}/episodes/${enc(episodeId)}/compile`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  // One panel redrawn (a render job with `panel_id`, `chapter`, optional `direction`/`candidates`), the candidates of every
  // panel in a chapter's newest render, and the pick that pages and videos then use ("original" undoes it).
  redrawPanel: (novelId, body) =>
    request(`/api/projects/${enc(novelId)}/render`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  listPanels: (novelId, chapter) =>
    request(`/api/novels/${enc(novelId)}/panels?chapter=${enc(chapter)}`),

  choosePanelCandidate: (novelId, body) =>
    request(`/api/novels/${enc(novelId)}/panels/choose`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
};

// Mirrors `SpanType` in packages/core/.../enums.py. NON_DIEGETIC and the
// narration types are listed first -- the two retype targets actually asked
// for (Section user request: "every line... option to change it to NON DIEGETIC
// and narrator").
export const SPAN_TYPES = [
  'NON_DIEGETIC',
  'NARRATION_ACTION',
  'NARRATION_DESCRIPTION',
  'NARRATION_EXPOSITION',
  'DIALOGUE',
  'INNER_MONOLOGUE',
  'CROWD_REACTION',
  'SYSTEM_WINDOW',
];
