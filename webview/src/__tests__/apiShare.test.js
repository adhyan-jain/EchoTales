import { api } from '../api';

describe('api.shareProject', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  test('sends confirm_rights: true only when explicitly confirmed', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ key: 'community/a-story/1.zip', url: 'https://cdn.example/1.zip' }),
    });

    await api.shareProject('a-story', true);
    expect(global.fetch).toHaveBeenLastCalledWith(
      expect.stringMatching(/\/api\/projects\/a-story\/share$/),
      expect.objectContaining({
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm_rights: true }),
      })
    );

    await api.shareProject('a-story', false);
    expect(global.fetch).toHaveBeenLastCalledWith(
      expect.stringMatching(/\/api\/projects\/a-story\/share$/),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ confirm_rights: false }),
      })
    );

    await api.shareProject('a-story');
    expect(global.fetch).toHaveBeenLastCalledWith(
      expect.stringMatching(/\/api\/projects\/a-story\/share$/),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ confirm_rights: false }),
      })
    );
  });
});
