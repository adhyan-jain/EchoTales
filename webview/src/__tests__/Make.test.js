import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { MemoryRouter } from 'react-router-dom';

// The guided maker is the only path a non-technical person sees, so these pin the three promises it makes: the
// steps advance with one button each, Share cannot fire unless the server says sharing is on, and the
// advanced tools stay folded away. CRA's `resetMocks: true` means every implementation is set per test.
jest.mock('../api', () => ({
  api: {
    createProject: jest.fn(),
    uploadSource: jest.fn(),
    triggerStage: jest.fn(),
    getJob: jest.fn(),
    gpu: jest.fn(),
    compute: jest.fn(),
    lockBible: jest.fn(),
    chapters: jest.fn(),
    renderGenerate: jest.fn(),
    listOutput: jest.fn(),
    outputFileUrl: jest.fn(),
    shareStatus: jest.fn(),
    shareProject: jest.fn(),
    exportAvailable: jest.fn(),
    exportUrl: jest.fn(),
  },
}));

// eslint-disable-next-line import/first
import { api } from '../api';
// eslint-disable-next-line import/first
import Make from '../pages/Make';
// eslint-disable-next-line import/first
import { AdvancedNav } from '../layouts/ProjectLayout';

function setup() {
  api.createProject.mockResolvedValue({ id: 'my-tale' });
  api.uploadSource.mockResolvedValue({ ingested: true, chapters: 1 });
  api.gpu.mockResolvedValue({ available: true, name: 'NVIDIA RTX 3070', total_mb: 8192, used_mb: 100 });
  api.compute.mockResolvedValue({ mode: 'local-low', default_engine: 'noobai', scenes: { preview: 3, full: 70 }, seconds_per_panel: { noobai: 60 }, images_per_scene: 1 });
  api.outputFileUrl.mockImplementation((_id, p) => `/f/${p}`);
  api.exportAvailable.mockResolvedValue(false);
  api.exportUrl.mockReturnValue('/export');
  api.listOutput.mockResolvedValue({ kinds: { audio: [{ path: 'audio/ch1.wav', mtime: 1 }] } });
  api.shareStatus.mockResolvedValue({ configured: false });
  api.triggerStage.mockResolvedValue({ job_id: 'j1' });
  api.getJob.mockResolvedValue({ status: 'SUCCEEDED' });
  api.lockBible.mockResolvedValue({});
  return render(
    <MemoryRouter>
      <Make />
    </MemoryRouter>
  );
}

test('the wizard moves through its steps, one primary button each', async () => {
  setup();
  const continueBtn = screen.getByRole('button', { name: 'Continue' });
  expect(continueBtn).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Story text'), { target: { value: 'My Tale\nOnce upon a time.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));

  // Title defaults to the first line; the pasted text is wrapped as story.txt.
  await screen.findByRole('heading', { name: 'What do you want?' });
  expect(api.createProject).toHaveBeenCalledWith('my-tale', 'My Tale', 'novel');
  const [, uploaded] = api.uploadSource.mock.calls[0];
  expect(uploaded.name).toBe('story.txt');
  expect(api.triggerStage).not.toHaveBeenCalled(); // .txt is already ingested at upload

  fireEvent.click(screen.getByRole('radio', { name: /Audiobook/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByRole('heading', { name: 'Your computer' });
  expect(await screen.findByText(/NVIDIA RTX 3070/)).toBeInTheDocument();
  expect(screen.getByText(/8 GB/)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Start making it' }));
  await screen.findByRole('heading', { name: 'Your story is ready' });
  expect(api.triggerStage).toHaveBeenCalledWith('my-tale', 'pipeline', {});
  expect(api.triggerStage).toHaveBeenCalledWith('my-tale', 'voice', { engine: 'chatterbox' });
  expect(api.renderGenerate).not.toHaveBeenCalled();
  // No export route yet: the button is disabled and says why.
  expect(screen.getByRole('button', { name: /Download/ })).toBeDisabled();
  expect(await screen.findByText('coming next')).toBeInTheDocument();
});

test('Share stays disabled and explains itself when the server has sharing off', async () => {
  setup();
  fireEvent.change(screen.getByLabelText('Story text'), { target: { value: 'A story.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByRole('heading', { name: 'What do you want?' });
  fireEvent.click(screen.getByRole('radio', { name: /Audiobook/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  const go = await screen.findByRole('button', { name: 'Start making it' });
  await waitFor(() => expect(go).toBeEnabled());
  fireEvent.click(go);
  await screen.findByRole('heading', { name: 'Your story is ready' });

  expect(screen.getByText(/generated media.*manifest/i)).toBeInTheDocument();
  expect(screen.getByText(/source text and narrative knowledge graph are not included/i)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText('I confirm I have the rights to distribute this generated media'));
  expect(screen.getByRole('button', { name: 'Share' })).toBeDisabled();
  expect(await screen.findByText(/Sharing is off/)).toBeInTheDocument();
  expect(api.shareProject).not.toHaveBeenCalled();
});

test('Share needs both the server switch and the rights checkbox', async () => {
  setup();
  api.shareStatus.mockResolvedValue({ configured: true });
  api.shareProject.mockResolvedValue({});
  fireEvent.change(screen.getByLabelText('Story text'), { target: { value: 'A story.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByRole('heading', { name: 'What do you want?' });
  fireEvent.click(screen.getByRole('radio', { name: /Audiobook/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  const go = await screen.findByRole('button', { name: 'Start making it' });
  await waitFor(() => expect(go).toBeEnabled());
  fireEvent.click(go);
  await screen.findByRole('heading', { name: 'Your story is ready' });

  await waitFor(() => expect(api.shareStatus).toHaveBeenCalled());
  const shareBtn = screen.getByRole('button', { name: 'Share' });
  expect(shareBtn).toBeDisabled();
  fireEvent.click(shareBtn);
  expect(api.shareProject).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText('I confirm I have the rights to distribute this generated media'));
  await waitFor(() => expect(shareBtn).toBeEnabled());
  fireEvent.click(shareBtn);
  await waitFor(() => expect(api.shareProject).toHaveBeenCalledWith('a-story', true, undefined));
});

test('Share requires second explicit consent when include_story_database is checked', async () => {
  setup();
  api.shareStatus.mockResolvedValue({ configured: true });
  api.shareProject.mockResolvedValue({});
  fireEvent.change(screen.getByLabelText('Story text'), { target: { value: 'A story.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByRole('heading', { name: 'What do you want?' });
  fireEvent.click(screen.getByRole('radio', { name: /Audiobook/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  const go = await screen.findByRole('button', { name: 'Start making it' });
  await waitFor(() => expect(go).toBeEnabled());
  fireEvent.click(go);
  await screen.findByRole('heading', { name: 'Your story is ready' });

  await waitFor(() => expect(api.shareStatus).toHaveBeenCalled());
  const shareBtn = screen.getByRole('button', { name: 'Share' });
  const dbToggle = screen.getByLabelText(/Include local narrative knowledge database/i);
  expect(dbToggle).not.toBeChecked();
  expect(screen.queryByLabelText(/full imported chapter text.*source-derived evidence and knowledge/i)).not.toBeInTheDocument();

  fireEvent.click(screen.getByLabelText('I confirm I have the rights to distribute this generated media'));
  await waitFor(() => expect(shareBtn).toBeEnabled());

  fireEvent.click(dbToggle);
  expect(dbToggle).toBeChecked();
  expect(screen.queryByText(/raw source text is never included/i)).not.toBeInTheDocument();
  expect(
    screen.getByText(/db\/story\.db snapshot may contain the full imported chapter text.*only share it if you have the rights to distribute all of it/i)
  ).toBeInTheDocument();
  const dbConsent = screen.getByLabelText(/full imported chapter text.*source-derived evidence and knowledge/i);
  expect(dbConsent).not.toBeChecked();
  expect(shareBtn).toBeDisabled();

  fireEvent.click(dbConsent);
  await waitFor(() => expect(shareBtn).toBeEnabled());
  fireEvent.click(shareBtn);
  await waitFor(() =>
    expect(api.shareProject).toHaveBeenCalledWith('a-story', true, {
      includeStoryDatabase: true,
      confirmStoryDatabaseRights: true,
    })
  );
});

test('Share distinguishes storage configured from public catalog configured and reports published status', async () => {
  setup();
  api.shareStatus.mockResolvedValue({ configured: true, catalog_configured: false });
  api.shareProject.mockResolvedValue({
    key: 'community/a-story/1.zip',
    url: 's3://gallery/community/a-story/1.zip',
    published: false,
    warning: 'Bundle uploaded, but no HTTPS public base URL is configured so it was not added to the community catalog.',
  });
  fireEvent.change(screen.getByLabelText('Story text'), { target: { value: 'A story.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByRole('heading', { name: 'What do you want?' });
  fireEvent.click(screen.getByRole('radio', { name: /Audiobook/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  const go = await screen.findByRole('button', { name: 'Start making it' });
  await waitFor(() => expect(go).toBeEnabled());
  fireEvent.click(go);
  await screen.findByRole('heading', { name: 'Your story is ready' });

  await waitFor(() => expect(api.shareStatus).toHaveBeenCalled());
  expect(
    screen.getByText(/Storage is configured, but no HTTPS public catalog URL is set/i)
  ).toBeInTheDocument();

  fireEvent.click(screen.getByLabelText('I confirm I have the rights to distribute this generated media'));
  const shareBtn = screen.getByRole('button', { name: 'Share' });
  await waitFor(() => expect(shareBtn).toBeEnabled());
  fireEvent.click(shareBtn);
  expect(
    await screen.findByText(/Bundle uploaded, but no HTTPS public base URL is configured/i)
  ).toBeInTheDocument();
  expect(screen.queryByText(/Shared and listed in the community catalog/i)).not.toBeInTheDocument();
});

test('Share shows catalog listed message when published is true', async () => {
  setup();
  api.shareStatus.mockResolvedValue({ configured: true, catalog_configured: true });
  api.shareProject.mockResolvedValue({
    key: 'community/a-story/1.zip',
    url: 'https://cdn.example.org/community/a-story/1.zip',
    published: true,
    catalog_key: 'community/catalog.json',
  });
  fireEvent.change(screen.getByLabelText('Story text'), { target: { value: 'A story.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByRole('heading', { name: 'What do you want?' });
  fireEvent.click(screen.getByRole('radio', { name: /Audiobook/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  const go = await screen.findByRole('button', { name: 'Start making it' });
  await waitFor(() => expect(go).toBeEnabled());
  fireEvent.click(go);
  await screen.findByRole('heading', { name: 'Your story is ready' });

  await waitFor(() => expect(api.shareStatus).toHaveBeenCalled());
  expect(screen.getByText(/Storage and public Community catalog are configured\./i)).toBeInTheDocument();

  fireEvent.click(screen.getByLabelText('I confirm I have the rights to distribute this generated media'));
  const shareBtn = screen.getByRole('button', { name: 'Share' });
  await waitFor(() => expect(shareBtn).toBeEnabled());
  fireEvent.click(shareBtn);
  expect(await screen.findByText(/Shared and listed in the community catalog\. Thank you\./i)).toBeInTheDocument();
});

test('Advanced groups Review, Settings and Research and starts folded', () => {
  render(
    <MemoryRouter initialEntries={['/p/toy']}>
      <AdvancedNav />
    </MemoryRouter>
  );
  expect(screen.queryByText('Review')).not.toBeInTheDocument();
  const toggle = screen.getByRole('button', { name: 'Advanced' });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  const group = document.getElementById(toggle.getAttribute('aria-controls'));
  ['Review', 'Settings', 'Research'].forEach((l) => expect(within(group).getByText(l)).toBeInTheDocument());
});
