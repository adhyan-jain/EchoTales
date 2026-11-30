import React, { useEffect, useState } from 'react';
import { api } from '../../api';
import Button from './Button';
import Label from './Label';
import { Card, CardBody } from './Card';
import { EmptyState } from './EmptyState';

const KIND_TONE = {
  baseline: 'neutral',
  FLASHBACK_REF: 'warning',
  NEW_CHANGE: 'danger',
  REVERT_OR_HEAL: 'success',
  CLONE_SPLIT: 'accent',
};

function formatRange(from, to) {
  const f = Number.isFinite(from) ? Math.floor(from) : 1;
  if (to != null && Number.isFinite(to) && Math.floor(to) !== f) {
    return `Ch ${f}\u2013${Math.floor(to)}`;
  }
  return `Ch ${f}`;
}

export default function CheckpointTimeline({ checkpoints = [], characterLabel = '' }) {
  const [idx, setIdx] = useState(0);

  useEffect(() => {
    setIdx(0);
  }, [checkpoints]);

  if (!checkpoints || checkpoints.length === 0) {
    return (
      <EmptyState
        title="No look checkpoints recorded yet"
        description="Run knowledge extraction across chapters to track physical transformations, wounds, and clone forms over story time."
      />
    );
  }

  const safeIdx = Math.min(Math.max(idx, 0), checkpoints.length - 1);
  const active = checkpoints[safeIdx];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 overflow-x-auto pb-1">
          {checkpoints.map((cp, i) => {
            const isActive = i === safeIdx;
            return (
              <button
                key={cp.checkpoint_id || `${cp.label}-${i}`}
                type="button"
                onClick={() => setIdx(i)}
                className={`shrink-0 rounded border px-3 py-1.5 text-left text-xs transition ${
                  isActive
                    ? 'border-accent bg-accent/15 font-semibold text-text'
                    : 'border-border bg-surface text-muted hover:text-text'
                }`}
              >
                <div className="font-mono text-[10px] uppercase tracking-wider opacity-80">
                  {formatRange(cp.story_from, cp.story_to)}
                </div>
                <div className="truncate max-w-[11rem]">{cp.label}</div>
              </button>
            );
          })}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={safeIdx <= 0}
            onClick={() => setIdx((v) => Math.max(0, v - 1))}
          >
            Prev
          </Button>
          <span className="font-mono text-xs text-muted">
            {safeIdx + 1} / {checkpoints.length}
          </span>
          <Button
            size="sm"
            variant="secondary"
            disabled={safeIdx >= checkpoints.length - 1}
            onClick={() => setIdx((v) => Math.min(checkpoints.length - 1, v + 1))}
          >
            Next
          </Button>
        </div>
      </div>

      <Card>
        <CardBody className="grid gap-6 md:grid-cols-[200px_1fr]">
          <div className="aspect-[3/4] w-full overflow-hidden rounded bg-surface2 flex items-center justify-center">
            {active.image_url ? (
              <img
                src={api.mediaUrl(active.image_url)}
                alt={`${characterLabel || 'Character'} \u2014 ${active.label}`}
                className="h-full w-full object-cover"
              />
            ) : (
              <span className="px-4 text-center font-mono text-xs text-muted">No snapshot image</span>
            )}
          </div>
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Label tone={KIND_TONE[active.kind] || 'neutral'}>{active.kind}</Label>
              <Label tone="neutral">{formatRange(active.story_from, active.story_to)}</Label>
              {active.learned_chapter != null && (
                <span className="font-mono text-xs text-muted">
                  learned Ch {Math.floor(active.learned_chapter)}
                </span>
              )}
            </div>
            <div>
              <h3 className="text-base font-semibold text-text">{active.label}</h3>
            </div>
            {Array.isArray(active.changes) && active.changes.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {active.changes.map((diff, i) => (
                  <span
                    key={`${diff}-${i}`}
                    className="rounded bg-surface2 px-2 py-0.5 font-mono text-xs text-text border border-border"
                  >
                    {diff}
                  </span>
                ))}
              </div>
            )}
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
              <div>
                <dt className="text-muted">Age band</dt>
                <dd className="font-medium text-text">{active.age_band || '\u2014'}</dd>
              </div>
              <div>
                <dt className="text-muted">Gender</dt>
                <dd className="font-medium text-text">{active.gender || '\u2014'}</dd>
              </div>
              <div>
                <dt className="text-muted">Hair</dt>
                <dd className="font-medium text-text">{active.hair || '\u2014'}</dd>
              </div>
              <div>
                <dt className="text-muted">Eyes</dt>
                <dd className="font-medium text-text">{active.eyes || '\u2014'}</dd>
              </div>
              <div className="col-span-2">
                <dt className="text-muted">Outfit</dt>
                <dd className="font-medium text-text">{active.outfit || '\u2014'}</dd>
              </div>
              {active.marks && (
                <div className="col-span-2">
                  <dt className="text-muted">Distinguishing marks</dt>
                  <dd className="font-medium text-text">{active.marks}</dd>
                </div>
              )}
            </dl>
            {active.evidence && (
              <blockquote className="border-l-2 border-border pl-3 text-xs italic text-muted">
                &ldquo;{active.evidence}&rdquo;
              </blockquote>
            )}
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
