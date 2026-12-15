import React, { useEffect, useState } from 'react';
import { ArrowDownToLine, ArrowLeft, BookOpen, ExternalLink } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Logo, PageHeader, ThemeToggle } from '../components/app/Chrome';

function catalogUrl(value) {
  if (!value) return '/community/catalog.json';
  if (value.startsWith('/') && !value.startsWith('//')) return value;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' ? url.href : '/community/catalog.json';
  } catch {
    return '/community/catalog.json';
  }
}

const CATALOG_URL = catalogUrl(process.env.REACT_APP_COMMUNITY_CATALOG_URL);

function safeHttpsUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

function safeCommunityUrl(value) {
  if (typeof value !== 'string') return null;
  if (value.startsWith('/') && !value.startsWith('//')) {
    try {
      const url = new URL(value, window.location.origin);
      return url.origin === window.location.origin && url.pathname.startsWith('/community/')
        ? `${url.pathname}${url.search}${url.hash}`
        : null;
    } catch {
      return null;
    }
  }
  return safeHttpsUrl(value);
}

function publicItems(value) {
  if (!value || value.schema_version !== 1 || !Array.isArray(value.items)) return [];
  return value.items.filter((item) => {
    if (!item || typeof item.id !== 'string' || item.id.length > 120 || typeof item.title !== 'string' || item.title.length > 160) return false;
    if (item.creator != null && (typeof item.creator !== 'string' || item.creator.length > 100)) return false;
    if (item.format != null && (typeof item.format !== 'string' || item.format.length > 50)) return false;
    if (item.description != null && (typeof item.description !== 'string' || item.description.length > 600)) return false;
    return safeCommunityUrl(item.download_url) || safeCommunityUrl(item.read_url);
  });
}

function CommunityCard({ item }) {
  const cover = safeCommunityUrl(item.cover_url);
  const download = safeCommunityUrl(item.download_url);
  const read = safeCommunityUrl(item.read_url);
  return (
    <article className="overflow-hidden rounded-2xl border border-border bg-surface">
      <div className="aspect-[4/3] bg-surface2">
        {cover ? <img src={cover} alt={`${item.title} cover`} loading="lazy" className="h-full w-full object-cover" /> : <div className="flex h-full items-center justify-center"><BookOpen className="h-10 w-10 text-muted" aria-hidden="true" /></div>}
      </div>
      <div className="p-5">
        <p className="text-xs font-medium uppercase tracking-wider text-accent">{item.format || 'Comic'}</p>
        <h2 className="mt-2 font-display text-xl font-bold">{item.title}</h2>
        {item.creator && <p className="mt-1 text-sm text-muted">by {item.creator}</p>}
        {item.description && <p className="mt-3 text-sm text-muted">{item.description}</p>}
        <div className="mt-5 flex flex-wrap gap-3">
          {read && <a href={read} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-xl border border-border px-3 py-2 text-sm font-medium hover:border-accent/60">Read <ExternalLink className="h-4 w-4" aria-hidden="true" /></a>}
          {download && <a href={download} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-xl bg-primary px-3 py-2 text-sm font-semibold text-white hover:bg-primary-2">Download <ArrowDownToLine className="h-4 w-4" aria-hidden="true" /></a>}
        </div>
      </div>
    </article>
  );
}

export default function Community() {
  const [state, setState] = useState({ loading: true, items: [], error: false });
  useEffect(() => {
    let alive = true;
    fetch(CATALOG_URL, { headers: { Accept: 'application/json' } })
      .then((response) => { if (!response.ok) throw new Error('catalog unavailable'); return response.json(); })
      .then((catalog) => { if (alive) setState({ loading: false, items: publicItems(catalog), error: false }); })
      .catch(() => { if (alive) setState({ loading: false, items: [], error: true }); });
    return () => { alive = false; };
  }, []);

  return (
    <main className="min-h-screen bg-bg text-text">
      <header className="border-b border-border/60">
        <nav className="mx-auto flex h-16 max-w-7xl items-center px-4 sm:px-6" aria-label="Main">
          <Logo />
          <div className="ml-auto flex items-center gap-3"><Link to="/" className="text-sm text-muted hover:text-text">Home</Link><ThemeToggle /></div>
        </nav>
      </header>
      <section className="mx-auto max-w-7xl px-4 py-12 sm:px-6">
        <PageHeader eyebrow="Community" title="Stories made with Phantasia" description="Read and download adaptations shared by their creators. Sharing is always optional and happens from the local app." />
        {state.loading ? <p role="status" className="py-12 text-center text-muted">Loading community stories…</p> : state.error ? <p role="alert" className="rounded-xl border border-border bg-surface p-5 text-muted">The community library is temporarily unavailable.</p> : state.items.length ? <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">{state.items.map((item) => <CommunityCard key={item.id} item={item} />)}</div> : <div className="rounded-2xl border border-border bg-surface p-8 text-center"><BookOpen className="mx-auto h-8 w-8 text-accent" aria-hidden="true" /><h2 className="mt-4 font-display text-xl font-semibold">No public stories yet</h2><p className="mx-auto mt-2 max-w-lg text-sm text-muted">Generate a story in the local Phantasia app and choose “Share with the community” if you have the rights to distribute the generated adaptation.</p></div>}
        <Link to="/" className="mt-8 inline-flex items-center gap-2 text-sm text-muted hover:text-text"><ArrowLeft className="h-4 w-4" aria-hidden="true" />Back to Phantasia</Link>
      </section>
    </main>
  );
}
