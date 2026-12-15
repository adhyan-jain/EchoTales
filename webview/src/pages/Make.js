import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AudioLines, BookOpenText, Check, ChevronDown, Download, Images, Loader2, Upload, X } from 'lucide-react';
import { api } from '../api';
import { PageHeader } from '../components/app/Chrome';
import Button from '../components/ui/Button';
import { AccountShell } from './Projects';
import { describeError } from '../lib/errors';
import { pickPanels, thumbUrl } from '../lib/media';

/**
 * The guided path for someone who has a story and no idea what a pipeline is. It only chains calls the Studio and
 * the audiobook panel already make (createProject, uploadSource, the `pipeline`, `render` and `voice` jobs), so
 * nothing here can drift from what the rest of the app does; the wording is the only new thing.
 */

const STEPS = ['Your story', 'What do you want?', 'Your computer', 'Making it'];

const CHOICES = [
  { id: 'comic', label: 'Comic', icon: Images, text: 'Turns your story into illustrated pages you can scroll through.' },
  { id: 'audio', label: 'Audiobook', icon: AudioLines, text: 'Reads your story aloud with a different voice for each character.' },
  { id: 'both', label: 'Both', icon: BookOpenText, text: 'Makes the pictures and the voices, so you can read and listen.' },
];

const POLL_MS = 2000;
const IN_FLIGHT = new Set(['PENDING', 'RUNNING']);
const CLOUD_ENGINES = new Set(['runpod', 'gemini', 'openrouter']);

const slugify = (s) =>
  s
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// A project id must exist even when the title is all non-Latin script, which slugs to nothing.
const idFor = (title) => slugify(title) || `story-${Date.now().toString(36)}`;

/** Wait for a job to leave PENDING/RUNNING; throws with the server's own reason when it did not succeed. */
async function waitForJob(novelId, jobId, alive) {
  for (;;) {
    const job = await api.getJob(novelId, jobId);
    if (!IN_FLIGHT.has(job.status)) {
      if (job.status !== 'SUCCEEDED' && job.status !== 'PARTIAL') {
        throw new Error(job.error_summary || 'This step did not finish.');
      }
      return job;
    }
    if (!alive()) throw new Error('cancelled');
    await sleep(POLL_MS);
  }
}

function minutesText(seconds) {
  if (seconds == null) return null;
  const m = Math.max(1, Math.round(seconds / 60));
  return m >= 90 ? `${(m / 60).toFixed(1)} hours` : `${m} minutes`;
}

function StepIndicator({ step }) {
  return (
    <ol className="mb-8 flex flex-wrap items-center gap-x-2 gap-y-2" aria-label="Progress">
      {STEPS.map((label, i) => {
        const n = i + 1;
        const done = n < step;
        const current = n === step;
        return (
          <li key={label} className="flex items-center gap-2" aria-current={current ? 'step' : undefined}>
            <span
              className={
                'flex h-7 w-7 items-center justify-center rounded-full border text-xs font-bold ' +
                (done ? 'border-success/40 bg-success/15 text-success' : current ? 'border-accent bg-primary text-white' : 'border-border text-muted')
              }
            >
              {done ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : n}
            </span>
            <span className={`text-sm ${current ? 'font-semibold text-text' : 'text-muted'}`}>
              <span className="sr-only">{done ? 'Done: ' : current ? 'Current step: ' : 'Next: '}</span>
              {label}
            </span>
            {n < STEPS.length && <span className="mx-1 hidden h-px w-6 bg-border sm:block" aria-hidden="true" />}
          </li>
        );
      })}
    </ol>
  );
}

function StoryStep({ text, setText, file, setFile, title, setTitle, titleHint, error, busy, onNext }) {
  const [dragging, setDragging] = useState(false);
  const [fileError, setFileError] = useState(null);

  const take = (f) => {
    if (!f) return;
    if (!/\.(txt|epub)$/i.test(f.name)) {
      setFileError('Please choose a .txt or .epub file.');
      return;
    }
    setFileError(null);
    setFile(f);
  };

  const ready = !!file || text.trim().length > 0;
  return (
    <section aria-labelledby="make-step-1">
      <h2 id="make-step-1" className="font-display text-xl font-bold tracking-tight">Your story</h2>
      <p className="mt-1 text-sm text-muted">Paste it below, or drop a text (.txt) or e-book (.epub) file.</p>

      <label htmlFor="make-text" className="mt-5 block text-xs font-semibold uppercase tracking-[0.14em] text-muted">
        Story text
      </label>
      <textarea
        id="make-text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={!!file}
        rows={9}
        placeholder="Paste your story here..."
        className="mt-2 w-full rounded-2xl border border-border bg-surface p-4 text-sm text-text placeholder:text-muted focus:border-accent focus:outline-none disabled:opacity-50"
      />

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          take(e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]);
        }}
        className={`mt-4 flex flex-wrap items-center gap-3 rounded-2xl border border-dashed px-4 py-4 text-sm ${dragging ? 'border-accent bg-primary/10' : 'border-border'}`}
      >
        <Upload className="h-4 w-4 text-muted" aria-hidden="true" />
        {file ? (
          <>
            <span className="font-medium">{file.name}</span>
            <button
              type="button"
              onClick={() => setFile(null)}
              aria-label="Remove file"
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-muted hover:text-text"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </>
        ) : (
          <>
            <span className="text-muted">Drop a file here, or</span>
            <label className="cursor-pointer font-semibold text-accent hover:underline focus-within:underline">
              choose a file
              <input
                type="file"
                accept=".txt,.epub"
                className="sr-only"
                aria-label="Choose a story file"
                onChange={(e) => take(e.target.files && e.target.files[0])}
              />
            </label>
          </>
        )}
      </div>
      {fileError && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {fileError}
        </p>
      )}

      <label htmlFor="make-title" className="mt-6 block text-xs font-semibold uppercase tracking-[0.14em] text-muted">
        Title
      </label>
      <input
        id="make-title"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        placeholder={titleHint || 'Untitled story'}
        className="mt-2 h-11 w-full rounded-xl border border-border bg-surface px-3 text-sm text-text placeholder:text-muted focus:border-accent focus:outline-none"
      />
      <p className="mt-2 text-xs text-muted">Use text you wrote or that is in the public domain.</p>

      {error && (
        <p role="alert" className="mt-4 rounded-xl border border-danger/40 bg-danger/10 px-4 py-3 text-sm text-danger">
          {error}
        </p>
      )}
      <div className="mt-8">
        <Button size="lg" disabled={!ready || busy} onClick={onNext}>
          {busy ? 'Getting your story ready...' : 'Continue'}
        </Button>
      </div>
    </section>
  );
}

function ChoiceStep({ mode, setMode, onBack, onNext }) {
  return (
    <section aria-labelledby="make-step-2">
      <h2 id="make-step-2" className="font-display text-xl font-bold tracking-tight">What do you want?</h2>
      <div role="radiogroup" aria-label="What to make" className="mt-5 grid gap-3 sm:grid-cols-3">
        {CHOICES.map((c) => {
          const Icon = c.icon;
          const on = mode === c.id;
          return (
            <button
              key={c.id}
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => setMode(c.id)}
              className={
                'rounded-2xl border p-5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ' +
                (on ? 'border-accent bg-primary/15' : 'border-border bg-surface hover:border-accent/60')
              }
            >
              <Icon className={`h-6 w-6 ${on ? 'text-accent' : 'text-muted'}`} aria-hidden="true" />
              <div className="mt-3 font-display text-lg font-bold">{c.label}</div>
              <p className="mt-1 text-sm text-muted">{c.text}</p>
            </button>
          );
        })}
      </div>
      <div className="mt-8 flex gap-3">
        <Button variant="secondary" size="lg" onClick={onBack}>
          Back
        </Button>
        <Button size="lg" disabled={!mode} onClick={onNext}>
          Continue
        </Button>
      </div>
    </section>
  );
}

function ComputerStep({ gpu, compute, loaded, mode, scope, setScope, canPictures, onBack, onNext }) {
  const wantsPictures = mode === 'comic' || mode === 'both';
  const gb = gpu && gpu.total_mb ? Math.round(gpu.total_mb / 1024) : null;
  const engine = (compute && compute.default_engine) || 'stub';
  const scenes = compute && compute.scenes ? compute.scenes[scope] : null;
  const perImage = compute && compute.seconds_per_panel ? compute.seconds_per_panel[engine] : null;
  const perScene = compute && compute.images_per_scene;
  const eta = scenes && perImage != null && perScene ? minutesText(perImage * perScene * scenes) : null;

  return (
    <section aria-labelledby="make-step-3">
      <h2 id="make-step-3" className="font-display text-xl font-bold tracking-tight">Your computer</h2>
      <div className="mt-4 rounded-2xl border border-border bg-surface p-5 text-sm" aria-live="polite">
        {!loaded ? (
          <p className="text-muted">Checking your computer...</p>
        ) : gpu && gpu.available ? (
          <>
            <p>
              Your graphics card: <strong>{gpu.name || 'found'}</strong>
              {gb ? `, ${gb} GB of picture memory` : ''}.
            </p>
            <p className="mt-1 text-muted">
              {eta
                ? `This will take roughly ${eta} per chapter for the pictures.`
                : 'Pictures take a few minutes per chapter; voices take a little less.'}
            </p>
          </>
        ) : (
          <p>
            No graphics card found. An audiobook will still work, but pictures need a graphics card
            {canPictures ? ' (this computer is set up to draw them in the cloud instead).' : '.'}
          </p>
        )}
      </div>

      {wantsPictures && (
        <fieldset className="mt-6">
          <legend className="text-xs font-semibold uppercase tracking-[0.14em] text-muted">How much to make</legend>
          <div className="mt-2 grid gap-3 sm:grid-cols-2">
            {[
              { id: 'preview', label: 'Quick preview', text: 'Just the first 3 scenes, so you can see the style in a few minutes.' },
              { id: 'full', label: 'Full chapter', text: 'Every scene of the chapter. This takes much longer.' },
            ].map((o) => (
              <label
                key={o.id}
                className={`cursor-pointer rounded-2xl border p-4 ${scope === o.id ? 'border-accent bg-primary/15' : 'border-border bg-surface hover:border-accent/60'}`}
              >
                <input type="radio" name="make-scope" value={o.id} checked={scope === o.id} onChange={() => setScope(o.id)} className="sr-only" />
                <div className="font-semibold">{o.label}</div>
                <p className="mt-1 text-sm text-muted">{o.text}</p>
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {wantsPictures && loaded && !canPictures && (
        <p role="alert" className="mt-4 text-sm text-warning">
          Pictures cannot be drawn on this computer. Go back and choose Audiobook instead.
        </p>
      )}

      <div className="mt-8 flex gap-3">
        <Button variant="secondary" size="lg" onClick={onBack}>
          Back
        </Button>
        <Button size="lg" disabled={!loaded || (wantsPictures && !canPictures)} onClick={onNext}>
          Start making it
        </Button>
      </div>
    </section>
  );
}

function SharePanel({ novelId }) {
  const [configured, setConfigured] = useState(null);
  const [catalogConfigured, setCatalogConfigured] = useState(null);
  const [confirmed, setConfirmed] = useState(false);
  const [includeStoryDatabase, setIncludeStoryDatabase] = useState(false);
  const [dbConfirmed, setDbConfirmed] = useState(false);
  const [state, setState] = useState({ busy: false, message: null, ok: false, warning: false });

  useEffect(() => {
    let alive = true;
    api
      .shareStatus()
      .then((s) => {
        if (!alive) return;
        setConfigured(!!(s && s.configured));
        setCatalogConfigured(!!(s && s.catalog_configured));
      })
      .catch(() => {
        if (!alive) return;
        setConfigured(false);
        setCatalogConfigured(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const toggleIncludeStoryDatabase = (checked) => {
    setIncludeStoryDatabase(checked);
    if (!checked) setDbConfirmed(false);
  };

  const share = () => {
    if (!confirmed || (includeStoryDatabase && !dbConfirmed)) return;
    setState({ busy: true, message: null, ok: false, warning: false });
    api
      .shareProject(
        novelId,
        confirmed,
        includeStoryDatabase
          ? { includeStoryDatabase: true, confirmStoryDatabaseRights: dbConfirmed }
          : undefined
      )
      .then((res) => {
        if (res && res.published === true) {
          setState({ busy: false, message: 'Shared and listed in the community catalog. Thank you.', ok: true, warning: false });
          return;
        }
        const warningMessage =
          (res && res.warning) || 'Bundle uploaded, but it was not listed in the public community catalog.';
        setState({ busy: false, message: warningMessage, ok: true, warning: true });
      })
      .catch((err) =>
        setState({
          busy: false,
          ok: false,
          warning: false,
          message: err && err.status === 404 ? 'Sharing is not available on this server yet.' : describeError(err, 'Could not share this story.'),
        })
      );
  };

  return (
    <details className="group mt-8 rounded-2xl border border-border bg-surface">
      <summary className="flex cursor-pointer list-none items-center justify-between px-5 py-4 text-sm font-semibold">
        Share with the community (optional)
        <ChevronDown className="h-4 w-4 text-muted transition-transform group-open:rotate-180" aria-hidden="true" />
      </summary>
      <div className="space-y-3 border-t border-border px-5 py-4 text-sm">
        <p className="text-muted">
          {includeStoryDatabase
            ? 'Sharing uploads an archive of your generated media (panels, video, audio, pages), manifest, and a db/story.db snapshot of your local narrative knowledge database to the community library. That db/story.db snapshot may contain the full imported chapter text plus source-derived evidence and knowledge, so only share it if you have the rights to distribute all of it. Nothing is shared unless you press the button below.'
            : 'Sharing uploads an archive of your generated media (panels, video, audio, pages) and manifest to the community library. By default, your source text and narrative knowledge graph are not included in this archive. Nothing is shared unless you press the button below.'}
        </p>
        <label className="flex items-start gap-2">
          <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} className="mt-0.5 h-4 w-4 accent-[rgb(var(--c-primary))]" />
          <span>I confirm I have the rights to distribute this generated media</span>
        </label>
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            name="include_story_database"
            checked={includeStoryDatabase}
            onChange={(e) => toggleIncludeStoryDatabase(e.target.checked)}
            className="mt-0.5 h-4 w-4 accent-[rgb(var(--c-primary))]"
          />
          <span>Include local narrative knowledge database (optional)</span>
        </label>
        {includeStoryDatabase && (
          <label className="ml-6 flex items-start gap-2 rounded-lg border border-border bg-bg/50 p-2.5">
            <input
              type="checkbox"
              name="confirm_story_database_rights"
              checked={dbConfirmed}
              onChange={(e) => setDbConfirmed(e.target.checked)}
              className="mt-0.5 h-4 w-4 accent-[rgb(var(--c-primary))]"
            />
            <span>
              I confirm I have the rights to distribute the db/story.db snapshot, including the full imported chapter text and source-derived evidence and knowledge it may contain
            </span>
          </label>
        )}
        {configured === false && <p className="text-muted">Sharing is off. You can turn it on in Settings.</p>}
        {configured === true && catalogConfigured === false && (
          <p className="text-muted">
            Storage is configured, but no HTTPS public catalog URL is set. Sharing will upload your bundle without listing it in the public Community catalog.
          </p>
        )}
        {configured === true && catalogConfigured === true && (
          <p className="text-muted">Storage and public Community catalog are configured.</p>
        )}
        <Button variant="secondary" disabled={!configured || !confirmed || (includeStoryDatabase && !dbConfirmed) || state.busy || state.ok} onClick={share}>
          {state.busy ? 'Sharing...' : 'Share'}
        </Button>
        {state.message && (
          <p role="status" className={state.ok ? (state.warning ? 'text-muted' : 'text-success') : 'text-danger'}>
            {state.message}
          </p>
        )}
      </div>
    </details>
  );
}

function Result({ novelId, mode }) {
  const [output, setOutput] = useState(null);
  const [canExport, setCanExport] = useState(null);

  useEffect(() => {
    let alive = true;
    api
      .listOutput(novelId)
      .then((o) => alive && setOutput(o))
      .catch(() => alive && setOutput({ kinds: {} }));
    api
      .exportAvailable(novelId)
      .then((ok) => alive && setCanExport(!!ok))
      .catch(() => alive && setCanExport(true));
    return () => {
      alive = false;
    };
  }, [novelId]);

  const panels = useMemo(() => pickPanels(output, 12), [output]);
  const audio = useMemo(
    () =>
      ((output && output.kinds && output.kinds.audio) || [])
        .filter((f) => /\.(wav|mp3|ogg|m4b)$/i.test(f.path))
        .sort((a, b) => (b.mtime || 0) - (a.mtime || 0))
        .slice(0, 5),
    [output]
  );
  const wantsPictures = mode === 'comic' || mode === 'both';
  const wantsAudio = mode === 'audio' || mode === 'both';

  return (
    <section aria-labelledby="make-done">
      <h2 id="make-done" className="font-display text-xl font-bold tracking-tight">Your story is ready</h2>

      {wantsPictures && (
        <div className="mt-5">
          <h3 className="text-sm font-semibold">Pictures</h3>
          {panels.length ? (
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
              {panels.map((p) => (
                <a key={p} href={api.outputFileUrl(novelId, p)} target="_blank" rel="noreferrer" className="aspect-[3/4] overflow-hidden rounded-xl border border-border bg-surface2">
                  <img src={thumbUrl(novelId, p, 480)} alt="A panel from your adaptation" loading="lazy" className="h-full w-full object-cover" />
                </a>
              ))}
            </div>
          ) : (
            <p className="mt-2 text-sm text-muted">{output ? 'No pictures were found.' : 'Loading...'}</p>
          )}
        </div>
      )}

      {wantsAudio && (
        <div className="mt-5">
          <h3 className="text-sm font-semibold">Audio</h3>
          {audio.length ? (
            <ul className="mt-2 space-y-2">
              {audio.map((f) => (
                <li key={f.path} className="rounded-xl border border-border bg-surface p-3">
                  <div className="mb-1 truncate text-xs text-muted">{f.path.split('/').pop()}</div>
                  <audio controls preload="none" src={api.outputFileUrl(novelId, f.path)} aria-label={`Listen to ${f.path.split('/').pop()}`} className="w-full" />
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-muted">{output ? 'No audio was found.' : 'Loading...'}</p>
          )}
        </div>
      )}

      <div className="mt-8 flex flex-wrap items-center gap-3">
        {canExport ? (
          <a
            href={api.exportUrl(novelId)}
            download
            className="inline-flex h-12 items-center gap-2 rounded-xl bg-primary px-6 text-base font-semibold text-white shadow-glow transition-colors hover:bg-primary-2"
          >
            <Download className="h-5 w-5" aria-hidden="true" /> Download
          </a>
        ) : (
          <>
            <Button size="lg" disabled aria-describedby="make-dl-hint">
              <Download className="h-5 w-5" aria-hidden="true" /> Download
            </Button>
            {canExport === false && (
              <span id="make-dl-hint" className="text-sm text-muted">
                coming next
              </span>
            )}
          </>
        )}
        <Link to={`/p/${encodeURIComponent(novelId)}`} className="text-sm font-semibold text-accent hover:underline">
          Open this story
        </Link>
      </div>

      <SharePanel novelId={novelId} />
    </section>
  );
}

function Progress({ phases, index, failure, onRetry }) {
  const total = phases.length;
  const pct = Math.round((Math.min(index, total) / total) * 100);
  return (
    <section aria-labelledby="make-step-4">
      <h2 id="make-step-4" className="font-display text-xl font-bold tracking-tight">Making it</h2>
      <p className="mt-1 text-sm text-muted">You can leave this page open and do something else. It can take a while.</p>
      <div
        className="mt-5 h-3 overflow-hidden rounded-full bg-surface2"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-label="Progress"
      >
        <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${Math.max(pct, 4)}%` }} />
      </div>
      <ul className="mt-5 space-y-2">
        {phases.map((p, i) => {
          const done = i < index;
          const active = i === index && !failure;
          return (
            <li key={p.label} className={`flex items-center gap-3 text-sm ${done || active ? 'text-text' : 'text-muted'}`}>
              {done ? (
                <Check className="h-4 w-4 text-success" aria-hidden="true" />
              ) : active ? (
                <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden="true" />
              ) : (
                <span className="h-4 w-4 rounded-full border border-border" aria-hidden="true" />
              )}
              {p.label}
              <span className="sr-only">{done ? ' (done)' : active ? ' (in progress)' : ''}</span>
            </li>
          );
        })}
      </ul>
      {failure && (
        <div role="alert" className="mt-5 rounded-xl border border-danger/40 bg-danger/10 px-4 py-3 text-sm text-danger">
          <p>Something went wrong: {failure}</p>
          <Button variant="secondary" size="sm" className="mt-3" onClick={onRetry}>
            Try again
          </Button>
        </div>
      )}
    </section>
  );
}

export default function Make() {
  const [step, setStep] = useState(1);
  const [text, setText] = useState('');
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState('');
  const [mode, setMode] = useState('both');
  const [scope, setScope] = useState('preview');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [novelId, setNovelId] = useState(null);
  const [gpu, setGpu] = useState(null);
  const [compute, setCompute] = useState(null);
  const [checked, setChecked] = useState(false);
  const [phaseIndex, setPhaseIndex] = useState(0);
  const [failure, setFailure] = useState(null);
  const [finished, setFinished] = useState(false);
  const mounted = useRef(true);
  const running = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const firstLine = useMemo(() => {
    const line = text.split('\n').map((l) => l.trim()).find(Boolean) || '';
    return line.slice(0, 60);
  }, [text]);
  const titleHint = file ? file.name.replace(/\.[^.]+$/, '') : firstLine;
  const effectiveTitle = title.trim() || titleHint || 'Untitled story';

  const wantsPictures = mode === 'comic' || mode === 'both';
  const wantsAudio = mode === 'audio' || mode === 'both';
  const phases = useMemo(
    () => [
      { label: 'Reading your story' },
      { label: 'Finding the characters' },
      ...(wantsPictures ? [{ label: 'Drawing the pictures' }] : []),
      ...(wantsAudio ? [{ label: 'Recording voices' }] : []),
    ],
    [wantsPictures, wantsAudio]
  );

  const canPictures = !!((gpu && gpu.available) || (compute && (compute.mode === 'cloud' || CLOUD_ENGINES.has(compute.default_engine))));

  const goStory = async () => {
    setError(null);
    setBusy(true);
    try {
      let id = novelId;
      if (!id) {
        id = idFor(effectiveTitle);
        try {
          await api.createProject(id, effectiveTitle, 'novel');
        } catch (err) {
          // Two stories with the same title are normal for a first-time user; give the second one its own id.
          if (err && err.status === 409) {
            id = `${id}-${Date.now().toString(36).slice(-4)}`;
            await api.createProject(id, effectiveTitle, 'novel');
          } else {
            throw err;
          }
        }
        setNovelId(id);
      }
      const upload = file || new File([text], 'story.txt', { type: 'text/plain' });
      const res = await api.uploadSource(id, upload);
      if (!(res && res.ingested)) {
        // An e-book is only stored at upload; splitting it into chapters is its own job.
        const job = await api.triggerStage(id, 'ingest');
        await waitForJob(id, job.job_id, () => mounted.current);
      }
      if (mounted.current) setStep(2);
    } catch (err) {
      if (mounted.current) setError(describeError(err, 'Could not get your story ready.'));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const goComputer = () => {
    setStep(3);
    if (checked) return;
    Promise.all([api.gpu().catch(() => null), api.compute().catch(() => null)]).then(([g, c]) => {
      if (!mounted.current) return;
      setGpu(g);
      setCompute(c);
      setChecked(true);
    });
  };

  const run = useCallback(async () => {
    if (running.current) return;
    running.current = true;
    setFailure(null);
    const alive = () => mounted.current;
    try {
      const job = await api.triggerStage(novelId, 'pipeline', {});
      await waitForJob(novelId, job.job_id, alive);
      if (alive()) setPhaseIndex(2);

      // Real pictures and voices are drawn from a frozen cast; the Studio asks for this lock first too.
      // A project that cannot be locked still gets its job, which then reports its own refusal.
      try {
        await api.lockBible(novelId);
      } catch {
        /* the render or voice job names the real problem if the lock mattered */
      }

      let next = 2;
      if (wantsPictures) {
        const chapters = (await api.chapters(novelId).catch(() => [])) || [];
        const first = chapters[0] ? Number(chapters[0].number) : 1;
        const started = await api.renderGenerate(novelId, {
          chapters: [first],
          engine: (compute && compute.default_engine) || 'stub',
          tier: scope,
          density: 'beat',
        });
        await waitForJob(novelId, started.job_id, alive);
        next += 1;
        if (alive()) setPhaseIndex(next);
      }
      if (wantsAudio) {
        const started = await api.triggerStage(novelId, 'voice', { engine: 'chatterbox' });
        await waitForJob(novelId, started.job_id, alive);
        next += 1;
        if (alive()) setPhaseIndex(next);
      }
      if (alive()) setFinished(true);
    } catch (err) {
      if (alive() && !(err && err.message === 'cancelled')) setFailure(describeError(err, 'This step did not finish.'));
    } finally {
      running.current = false;
    }
  }, [novelId, wantsPictures, wantsAudio, compute, scope]);

  const startMaking = () => {
    setStep(4);
    setPhaseIndex(0);
    // The first job covers reading and finding characters together, so both labels flip when it ends.
    run();
  };

  return (
    <AccountShell>
      <div className="mx-auto max-w-3xl">
        <PageHeader eyebrow="Make a story" title="Turn your story into a comic or audiobook" />
        <StepIndicator step={step} />
        {step === 1 && (
          <StoryStep
            text={text}
            setText={setText}
            file={file}
            setFile={setFile}
            title={title}
            setTitle={setTitle}
            titleHint={titleHint}
            error={error}
            busy={busy}
            onNext={goStory}
          />
        )}
        {step === 2 && <ChoiceStep mode={mode} setMode={setMode} onBack={() => setStep(1)} onNext={goComputer} />}
        {step === 3 && (
          <ComputerStep
            gpu={gpu}
            compute={compute}
            loaded={checked}
            mode={mode}
            scope={scope}
            setScope={setScope}
            canPictures={canPictures}
            onBack={() => setStep(2)}
            onNext={startMaking}
          />
        )}
        {step === 4 &&
          (finished ? (
            <Result novelId={novelId} mode={mode} />
          ) : (
            <Progress phases={phases} index={phaseIndex} failure={failure} onRetry={run} />
          ))}
      </div>
    </AccountShell>
  );
}
