import React, { useCallback, useEffect, useState } from 'react';
import { api } from '../api';

function factualCheckLabel(item) {
  const status = item.factual_visual_audit_status || 'not run';
  if (status === 'checked') {
    if ((item.factual_visual_calibration_status || '').startsWith('failed')) {
      return 'local checklist failed cast-count calibration; observations need independent review';
    }
    const mismatches = item.factual_visual_mismatch_count || 0;
    const abstentions = item.factual_visual_abstention_count || 0;
    return `local checklist: ${mismatches} mismatch${mismatches === 1 ? '' : 'es'}, ${abstentions} abstention${abstentions === 1 ? '' : 's'}; not identity or artistic verification`;
  }
  if (status === 'unavailable') return 'local checklist unavailable; not visually verified';
  if (status === 'skipped') return 'local checklist skipped; not visually verified';
  return `local checklist ${status}; not visually verified`;
}

export default function AdaptationPanel({ novelId }) {
  const [chapters, setChapters] = useState([]);
  const [chapter, setChapter] = useState('');
  const [quality, setQuality] = useState('standard');
  const [backend, setBackend] = useState('stub');
  const [format, setFormat] = useState('both');
  const [resume, setResume] = useState(false);
  const [jobs, setJobs] = useState([]);
  const [exports, setExports] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    try {
      const [j, output] = await Promise.all([api.listJobs(novelId), api.listOutput(novelId)]);
      setJobs(j.filter((item) => item.kind === 'adapt'));
      setExports(output.kinds.adaptations || []);
    } catch (err) { setError(err.message); }
  }, [novelId]);
  useEffect(() => {
    api.chapters(novelId).then((items) => {
      setChapters(items || []);
      setChapter(items && items.length ? String(items[0].number) : '');
    }).catch((err) => setError(err.message));
    refresh();
    const timer = setInterval(refresh, 5000);
    return () => clearInterval(timer);
  }, [novelId, refresh]);
  async function submit(event) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      await api.triggerStage(novelId, 'adapt', { chapter: Number(chapter), quality, backend, format, resume });
      await refresh();
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  return (
    <section aria-labelledby="adapt-title" className="my-8 rounded-2xl border border-border bg-surface p-6">
      <h2 id="adapt-title" className="text-xl font-semibold">Adapt a chapter</h2>
      <p className="my-3 text-sm text-muted">Create comic pages and a scrolling webtoon from a storyboard. Stub images and deterministic storyboards are drafts. Source verification and visual review are separate; generated images are not visually verified.</p>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-4">
        <label>Chapter <select className="block" value={chapter} onChange={(e) => setChapter(e.target.value)}>{chapters.map((c) => <option key={c.number} value={c.number}>{c.number} {c.title || ''}</option>)}</select></label>
        <label>Quality <select className="block" value={quality} onChange={(e) => setQuality(e.target.value)}><option>preview</option><option>standard</option><option>high</option></select></label>
        <label>Backend <select className="block" value={backend} onChange={(e) => setBackend(e.target.value)}><option value="stub">Stub (draft)</option><option value="zimage">Z-Image (local GPU)</option><option value="klein">Klein (local GPU)</option></select></label>
        <label>Format <select className="block" value={format} onChange={(e) => setFormat(e.target.value)}><option value="both">Comic and webtoon</option><option value="comic">Comic</option><option value="webtoon">Webtoon</option></select></label>
        <label><input type="checkbox" checked={resume} onChange={(e) => setResume(e.target.checked)} /> Resume matching run</label>
        <button className="rounded-xl bg-primary px-4 py-2 text-white" disabled={!chapter || busy}>Create adaptation</button>
      </form>
      {error && <p role="alert" className="mt-3">{error}</p>}
      <div aria-live="polite" className="mt-4">{jobs.map((job) => <p key={job.job_id}>{job.status} {job.stage && `— ${job.stage}`} {job.error_summary && `— ${job.error_summary}`}</p>)}</div>
      <h3 className="mt-4 font-semibold">Exports</h3>
      {exports.length ? <ul>{exports.map((item) => <li key={item.path}><a className="text-primary underline" href={api.outputFileUrl(novelId, item.path)}>{item.path}</a> — source: {item.source_verification || 'unknown'}, visual: {item.visual_verification || 'unknown'}, {factualCheckLabel(item)}</li>)}</ul> : <p className="text-sm text-muted">No adaptation exports yet.</p>}
    </section>
  );
}
