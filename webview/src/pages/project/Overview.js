import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  AudioLines,
  BookOpen,
  CircleCheck,
  CircleDashed,
  Clapperboard,
  Film,
  Hash,
  Images,
  Link2,
  MessageSquareQuote,
  Users,
} from 'lucide-react';
import { api } from '../../api';
import AudiobookPanel from '../../components/AudiobookPanel';
import { ProjectProblem, StatCard } from '../../components/app/Chrome';
import { useNovelData } from '../../lib/ProjectContext';
import { countKind, pickPanels, thumbUrl } from '../../lib/media';

const pct = (x) => (typeof x === 'number' ? `${Math.round(x * 100)}%` : '—');
const num = (x) => (typeof x === 'number' ? new Intl.NumberFormat().format(x) : '—');

/**
 * Project home: where the book stands and where to go next. Numbers are the
 * pipeline's own counts from the novel payload -- how many mentions were
 * linked to a character is a coverage figure, not an accuracy claim, and is
 * labelled that way.
 */
export default function Overview() {
  const { novelId, novel, error, errorStatus, refetch, projects, refreshProjects } = useNovelData();
  const [output, setOutput] = useState(null);
  const project = (projects || []).find((p) => p.id === novelId) || null;

  useEffect(() => {
    let alive = true;
    setOutput(null);
    api
      .listOutput(novelId)
      .then((o) => alive && setOutput(o))
      .catch(() => alive && setOutput({ kinds: {} }));
    return () => {
      alive = false;
    };
  }, [novelId]);

  // The cast, chapter count and "built" state come from the novel payload and the project list, both read before a
  // Build job ran; re-read them when a job finishes.
  const onJobFinished = useCallback(() => {
    refetch();
    if (refreshProjects) refreshProjects();
    api.listOutput(novelId).then(setOutput).catch(() => {});
  }, [refetch, refreshProjects, novelId]);

  const panels = useMemo(() => pickPanels(output, 7), [output]);
  const cast = useMemo(
    () =>
      ((novel && novel.entities) || [])
        .filter((e) => e.is_person !== false)
        .slice()
        .sort((a, b) => b.count - a.count)
        .slice(0, 8),
    [novel]
  );

  if (error) return <ProjectProblem error={error} status={errorStatus} onRetry={refetch} />;

  const s = (novel && novel.stats) || {};
  const title = (project && project.title) || (novel && novel.label) || novelId;
  const maxCount = cast.length ? cast[0].count : 1;

  return (
    <div className="pb-16">
      <section className="relative isolate overflow-hidden border-b border-border">
        {panels[0] ? (
          <img src={thumbUrl(novelId, panels[0], 960)} alt="" className="absolute inset-0 -z-10 h-full w-full object-cover opacity-40 blur-[2px]" />
        ) : null}
        <div className="absolute inset-0 -z-10 bg-gradient-to-r from-bg via-bg/90 to-bg/40" aria-hidden="true" />
        <div className="hero-glow absolute inset-0 -z-10" aria-hidden="true" />
        <div className="mx-auto max-w-6xl px-4 py-14 sm:px-8">
          <div className="text-xs font-semibold uppercase tracking-[0.14em] text-accent">Home</div>
          <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight sm:text-6xl">{title}</h1>
          <p className="mt-3 max-w-xl text-muted">
            {novel
              ? `${num(s.chapters || 0)} chapters, ${num(s.entities || 0)} characters and places tracked across the book.`
              : 'Loading the book…'}
          </p>
          <div className="mt-7 flex flex-wrap gap-3">
            <Link to="read" className="inline-flex h-11 items-center gap-2 rounded-xl bg-primary px-5 text-sm font-semibold text-white shadow-glow transition-colors hover:bg-primary-2">
              <BookOpen className="h-4 w-4" aria-hidden="true" /> Start reading
            </Link>
            <Link to="studio" className="inline-flex h-11 items-center gap-2 rounded-xl border border-border bg-surface/70 px-5 text-sm font-semibold text-text backdrop-blur transition-colors hover:border-accent/60">
              <Clapperboard className="h-4 w-4" aria-hidden="true" /> Create
            </Link>
          </div>
        </div>
      </section>

      <div className="mx-auto max-w-6xl space-y-10 px-4 pt-10 sm:px-8">
        <section aria-label="Book at a glance" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <StatCard icon={BookOpen} label="Chapters" value={num(s.chapters)} hint="How many parts your story is split into." />
          <StatCard
            icon={Users}
            label="Characters"
            value={num(s.entities)}
            hint={s.singleton_rate != null ? `People and places found; ${pct(s.singleton_rate)} are mentioned only once.` : 'People and places found in your story.'}
          />
          <StatCard
            icon={Link2}
            label="Names matched"
            value={pct(s.resolution_rate)}
            hint={`${num(s.resolved)} of ${num(s.mentions)} names in the text were matched to a character.`}
            tone="good"
          />
          <StatCard
            icon={MessageSquareQuote}
            label="Speaking lines found"
            value={pct(s.attribution_rate)}
            hint={
              s.dialogue_anonymous
                ? `Share of spoken lines with a known speaker; ${num(s.dialogue_anonymous)} have no speaker yet.`
                : 'Share of spoken lines where we know who is talking.'
            }
            tone={s.attribution_rate != null && s.attribution_rate < 0.6 ? 'warn' : 'default'}
          />
        </section>

        <div className="grid gap-6 lg:grid-cols-5">
          <section className="rounded-3xl border border-border bg-surface p-6 lg:col-span-2">
            <div className="flex items-center justify-between">
              <h2 className="font-display text-lg font-bold tracking-tight">Main cast</h2>
              <Link to="characters" className="inline-flex items-center gap-1 text-sm text-accent hover:underline">
                All characters <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
            <ul className="mt-5 space-y-3">
              {cast.map((e) => (
                <li key={e.id}>
                  <Link to={`read?focus=${encodeURIComponent(e.id)}`} className="group -m-2 block rounded-xl p-2 transition-colors hover:bg-surface2">
                    <div className="flex items-center gap-3">
                      <span
                        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-bold text-black"
                        style={{ background: e.colour }}
                        aria-hidden="true"
                      >
                        {e.label.slice(0, 1)}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-sm font-medium group-hover:text-accent">{e.label}</span>
                      <span className="text-xs tabular-nums text-muted">{num(e.count)}</span>
                    </div>
                    <div className="ml-11 mt-1.5 h-1 overflow-hidden rounded-full bg-surface2">
                      <div className="h-full rounded-full" style={{ width: `${Math.max(4, (e.count / maxCount) * 100)}%`, background: e.colour }} />
                    </div>
                  </Link>
                </li>
              ))}
              {!cast.length && <li className="text-sm text-muted">{novel ? 'No characters yet.' : 'Loading cast…'}</li>}
            </ul>
          </section>

          <section className="rounded-3xl border border-border bg-surface p-6 lg:col-span-3">
            <div className="flex items-center justify-between">
              <h2 className="font-display text-lg font-bold tracking-tight">Latest pictures</h2>
              <Link to="studio?tab=library" className="inline-flex items-center gap-1 text-sm text-accent hover:underline">
                Everything made <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
            {panels.length > 1 ? (
              <div className="mt-5 grid grid-cols-3 gap-2">
                {panels.slice(1, 7).map((p) => (
                  <div key={p} className="aspect-[3/4] overflow-hidden rounded-xl border border-border bg-surface2">
                    <img src={thumbUrl(novelId, p, 320)} alt="Generated panel" loading="lazy" className="h-full w-full object-cover transition-transform duration-500 hover:scale-105" />
                  </div>
                ))}
              </div>
            ) : (
              <p className="mt-5 text-sm text-muted">No pictures yet. Make some in Create.</p>
            )}
            <div className="mt-5 grid grid-cols-3 gap-3 text-sm">
              <MediaCount icon={Images} label="Panel files" value={countKind(output, 'panels', /\.(png|jpe?g|webp)$/i)} />
              <MediaCount icon={AudioLines} label="Audio clips" value={countKind(output, 'audio', /\.(wav|mp3|ogg|flac)$/i)} />
              <MediaCount icon={Film} label="Videos" value={countKind(output, 'video', /\.(mp4|webm|mov)$/i)} />
            </div>
          </section>
        </div>

        <AudiobookPanel novelId={novelId} project={project} onJobFinished={onJobFinished} />

        <section className="rounded-3xl border border-border bg-surface p-6">
          <h2 className="font-display text-lg font-bold tracking-tight">Progress</h2>
          <ol className="mt-5 grid gap-3 sm:grid-cols-4">
            <Step done={project ? project.source_uploaded : !!novel} label="Story added" />
            <Step
              done={project ? project.ingested : !!novel}
              label="Chapters split"
              detail={project && project.ingested ? `${project.chapter_count} chapters` : null}
            />
            <Step done={(s.entities || 0) > 0} label="Characters found" detail={s.entities ? `${num(s.entities)} found` : null} />
            <Step done={panels.length > 0} label="Pictures and audio made" detail={panels.length ? 'panels on disk' : 'not yet'} />
          </ol>
          {project && project.last_job && (
            <p className="mt-4 flex items-center gap-2 text-sm text-muted">
              <Hash className="h-4 w-4" aria-hidden="true" /> Last job: <span className="font-mono text-text">{project.last_job.kind}</span> ·{' '}
              {project.last_job.status}
            </p>
          )}
        </section>
      </div>
    </div>
  );
}

function MediaCount({ icon: Icon, label, value }) {
  return (
    <div className="rounded-xl bg-surface2 px-3 py-2.5">
      <div className="flex items-center gap-1.5 text-xs text-muted">
        <Icon className="h-3.5 w-3.5" aria-hidden="true" /> {label}
      </div>
      <div className="mt-0.5 font-display text-lg font-bold tabular-nums">{new Intl.NumberFormat().format(value || 0)}</div>
    </div>
  );
}

function Step({ done, label, detail }) {
  const Icon = done ? CircleCheck : CircleDashed;
  return (
    <li className={`flex items-start gap-3 rounded-2xl border px-4 py-3 ${done ? 'border-success/30 bg-success/5' : 'border-border'}`}>
      <Icon className={`mt-0.5 h-5 w-5 shrink-0 ${done ? 'text-success' : 'text-muted'}`} aria-hidden="true" />
      <div>
        <div className="text-sm font-medium">{label}</div>
        {detail && <div className="text-xs text-muted">{detail}</div>}
      </div>
    </li>
  );
}
