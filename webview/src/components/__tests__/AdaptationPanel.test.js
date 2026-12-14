import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AdaptationPanel from '../AdaptationPanel';
import { api } from '../../api';

jest.mock('../../api', () => ({
  api: {
    chapters: jest.fn(),
    listJobs: jest.fn(),
    listOutput: jest.fn(),
    triggerStage: jest.fn(),
    outputFileUrl: jest.fn(),
  },
}));

test('submits a local adaptation request with the chosen chapter and settings', async () => {
  api.chapters.mockResolvedValue([{ number: 12, title: 'Synthetic chapter' }]);
  api.listJobs.mockResolvedValue([]);
  api.listOutput.mockResolvedValue({ kinds: { adaptations: [] } });
  api.triggerStage.mockResolvedValue({});

  render(<AdaptationPanel novelId="synthetic" />);
  await screen.findByRole('option', { name: /12 Synthetic chapter/ });
  fireEvent.change(screen.getByLabelText('Quality'), { target: { value: 'high' } });
  fireEvent.change(screen.getByLabelText('Backend'), { target: { value: 'klein' } });
  fireEvent.change(screen.getByLabelText('Format'), { target: { value: 'comic' } });
  fireEvent.click(screen.getByRole('checkbox', { name: /Resume matching run/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Create adaptation' }));

  await waitFor(() => expect(api.triggerStage).toHaveBeenCalledWith('synthetic', 'adapt', {
    chapter: 12, quality: 'high', backend: 'klein', format: 'comic', resume: true,
  }));
});

test('shows factual checklist mismatches and unavailable audits without implying verification', async () => {
  api.chapters.mockResolvedValue([{ number: 1, title: 'Synthetic' }]);
  api.listJobs.mockResolvedValue([]);
  api.listOutput.mockResolvedValue({ kinds: { adaptations: [
    { path: 'adaptations/ch1/v1/comic/page-1.png', source_verification: 'verified', visual_verification: 'unverified',
      factual_visual_audit_status: 'checked', factual_visual_mismatch_count: 2, factual_visual_abstention_count: 1 },
    { path: 'adaptations/ch1/v2/comic/page-1.png', source_verification: 'verified', visual_verification: 'unverified',
      factual_visual_audit_status: 'unavailable' },
    { path: 'adaptations/ch1/v3/comic/page-1.png', source_verification: 'verified', visual_verification: 'unverified',
      factual_visual_audit_status: 'checked', factual_visual_calibration_status: 'failed_multi_person_sentinel',
      factual_visual_mismatch_count: 3 },
  ] } });

  render(<AdaptationPanel novelId="synthetic" />);
  expect(await screen.findByText(/local checklist: 2 mismatches, 1 abstention; not identity or artistic verification/)).toBeTruthy();
  expect(screen.getByText(/local checklist unavailable; not visually verified/)).toBeTruthy();
  expect(screen.getByText(/local checklist failed cast-count calibration; observations need independent review/)).toBeTruthy();
  expect(screen.queryByText(/local checklist: 3 mismatches/)).toBeNull();
});
