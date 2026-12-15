import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { MemoryRouter } from 'react-router-dom';
import Community from '../pages/Community';

afterEach(() => {
  jest.restoreAllMocks();
});

function renderCatalog(items) {
  jest.spyOn(global, 'fetch').mockResolvedValue({
    ok: true,
    json: async () => ({ schema_version: 1, items }),
  });
  return render(
    <MemoryRouter>
      <Community />
    </MemoryRouter>
  );
}

test('the public catalog can read same-site community files as well as HTTPS assets', async () => {
  renderCatalog([
    {
      id: 'ri-ch1',
      title: 'Reverend Insanity — Chapter 1',
      format: 'Experimental comic',
      cover_url: '/community/ri-chapter-1-cover.webp',
      read_url: '/community/ri-chapter-1.pdf',
      download_url: '/community/ri-chapter-1.cbz',
    },
  ]);

  const card = await screen.findByRole('heading', { name: 'Reverend Insanity — Chapter 1' });
  expect(card).toBeInTheDocument();
  expect(screen.getByRole('img', { name: 'Reverend Insanity — Chapter 1 cover' })).toHaveAttribute(
    'src',
    '/community/ri-chapter-1-cover.webp'
  );
  expect(screen.getByRole('link', { name: /Read/ })).toHaveAttribute(
    'href',
    '/community/ri-chapter-1.pdf'
  );
  expect(screen.getByRole('link', { name: /Download/ })).toHaveAttribute(
    'href',
    '/community/ri-chapter-1.cbz'
  );
});

test('the public catalog refuses non-HTTPS external URLs and same-site paths outside community assets', async () => {
  renderCatalog([
    { id: 'http', title: 'HTTP is refused', read_url: 'http://example.test/story.pdf' },
    { id: 'escape', title: 'Path is refused', read_url: '/api/private/story.pdf' },
    { id: 'https', title: 'HTTPS is accepted', read_url: 'https://cdn.example.test/story.pdf' },
  ]);

  expect(await screen.findByRole('heading', { name: 'HTTPS is accepted' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'HTTP is refused' })).not.toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Path is refused' })).not.toBeInTheDocument();
});
