import React from 'react';
import { createBrowserRouter, Link, Navigate, useLocation, useNavigate, useParams } from 'react-router-dom';
import AuthGate from './components/app/AuthGate';
import { CenterMessage } from './components/app/Chrome';
import DesignGallery from './components/DesignGallery';
import NewProject from './components/NewProject';
import ProjectLayout from './layouts/ProjectLayout';
import Landing from './pages/Landing';
import Make from './pages/Make';
import Community from './pages/Community';
import Projects, { AccountShell } from './pages/Projects';
import ResearchPage from './pages/ResearchPage';
import Overview from './pages/project/Overview';
import { Cast, Settings, Studio } from './pages/project/Pages';
import Read from './pages/project/Read';
import Review from './pages/project/Review';

/**
 * Route map (2026-09-26 redesign). The old build picked one of three screens
 * by query param (`?review`, `?gallery`, default viewer) with no real
 * routing, so nothing could be deep-linked and the back button left the
 * app. Old bookmarks still land somewhere sensible via LegacyEntry.
 *
 *   /                          landing (public)
 *   /projects                  library dashboard
 *   /make                      guided "make a story" wizard (no jargon)
 *   /projects/new              new-project wizard
 *   /p/:projectId              overview
 *   /p/:projectId/read/:ch?    reader
 *   /p/:projectId/characters/:self?  characters (/cast/* redirects here)
 *   /p/:projectId/studio       generate + library (?tab=library)
 *   /p/:projectId/review       reviewer desk (?ch=)
 *   /p/:projectId/settings     project settings
 *   /research                  research view: stored name-leakage results + live local-model probe
 *   /design                    internal primitives gallery
 */
function LegacyEntry() {
  const { search } = useLocation();
  const q = new URLSearchParams(search);
  if (q.has('gallery')) return <Navigate to="/design" replace />;
  if (q.has('review')) return <Navigate to="/projects" replace />;
  return <Landing />;
}

// The Characters page lived at /cast until the 2026-09-26 QA pass renamed it
// to match its sidebar label; old /cast links keep working.
function LegacyCastRedirect() {
  const { selfId } = useParams();
  const { search } = useLocation();
  // relative="path" climbs URL segments, so /cast/<id> needs two levels up.
  const to = selfId ? `../../characters/${encodeURIComponent(selfId)}` : '../characters';
  return <Navigate to={`${to}${search}`} relative="path" replace />;
}

function NewProjectPage() {
  const navigate = useNavigate();
  return (
    <AccountShell>
      <NewProject onCreated={(created) => navigate(`/p/${encodeURIComponent(created.id)}/settings`)} />
    </AccountShell>
  );
}

function LocalWorkspaceGate() {
  if (process.env.REACT_APP_PUBLIC_SHOWCASE !== 'true') return <AuthGate />;
  return (
    <main className="flex min-h-screen items-center justify-center bg-bg px-6 text-center text-text">
      <section className="max-w-lg rounded-2xl border border-border bg-surface p-8">
        <h1 className="font-display text-2xl font-bold">Run Phantasia on your computer</h1>
        <p className="mt-3 text-sm text-muted">The hosted site is a public showcase. Importing novels and generating comics run in the local app, where your project files stay under your control.</p>
        <div className="mt-6 flex flex-wrap justify-center gap-3">
          <a href="https://github.com/adhyan-jain/EchoTales" target="_blank" rel="noreferrer" className="rounded-xl bg-primary px-4 py-2 text-sm font-semibold text-white">Install from GitHub</a>
          <Link to="/community" className="rounded-xl border border-border px-4 py-2 text-sm font-medium">Browse community</Link>
        </div>
      </section>
    </main>
  );
}

function NotFound() {
  return (
    <main>
      <CenterMessage title="Page not found">
        <Link to="/" className="text-accent hover:underline">
          Back to Phantasia
        </Link>
      </CenterMessage>
    </main>
  );
}

// A render error inside a project page used to blank the whole app (no
// boundary existed anywhere; React review, 2026-09-26). The layout stays.
function RouteError() {
  return (
    <main>
      <CenterMessage title="This page hit a problem">
        <p>Reloading usually fixes it. Your saved corrections are not affected.</p>
        <Link to="/projects" className="mt-3 inline-block text-accent hover:underline">
          Back to projects
        </Link>
      </CenterMessage>
    </main>
  );
}

export const routes = [
  { path: '/', element: <LegacyEntry /> },
  { path: '/community', element: <Community /> },
  { path: '/design', element: <DesignGallery /> },
  {
    element: <LocalWorkspaceGate />,
    children: [
      { path: '/projects', element: <Projects /> },
      { path: '/make', element: <Make /> },
      { path: '/projects/new', element: <NewProjectPage /> },
      { path: '/research', element: <ResearchPage /> },
      {
        path: '/p/:projectId',
        element: <ProjectLayout />,
        errorElement: <RouteError />,
        children: [
          { index: true, element: <Overview /> },
          { path: 'read', element: <Read /> },
          { path: 'read/:chapter', element: <Read /> },
          { path: 'characters', element: <Cast /> },
          { path: 'characters/:selfId', element: <Cast /> },
          { path: 'cast', element: <LegacyCastRedirect /> },
          { path: 'cast/:selfId', element: <LegacyCastRedirect /> },
          { path: 'studio', element: <Studio /> },
          { path: 'review', element: <Review /> },
          { path: 'settings', element: <Settings /> },
        ],
      },
    ],
  },
  { path: '*', element: <NotFound /> },
];

export const router = createBrowserRouter(routes);
