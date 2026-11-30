import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('../../api', () => ({
  api: {
    mediaUrl: jest.fn((u) => u || ''),
  },
}));

// eslint-disable-next-line import/first
import CheckpointTimeline from '../ui/CheckpointTimeline';

describe('CheckpointTimeline', () => {
  test('renders empty state when no checkpoints exist', () => {
    render(<CheckpointTimeline checkpoints={[]} characterLabel="Fang Yuan" />);
    expect(screen.getByText('No look checkpoints recorded yet')).toBeInTheDocument();
  });

  test('steps horizontally with Prev/Next and step buttons across transformations', () => {
    const checkpoints = [
      {
        checkpoint_id: 'fy:b0',
        label: 'Past Life',
        kind: 'FLASHBACK_REF',
        story_from: 1,
        story_to: 1,
        learned_chapter: 1,
        age_band: 'middle_aged',
        gender: 'male',
        hair: 'long black hair',
        eyes: 'dark abyssal eyes',
        outfit: 'bloodstained black robe',
        marks: 'severed arm',
        evidence: '500 years on the cliffside.',
        image_url: '/api/novels/ri/assets/candidate/c1/image',
        changes: [],
      },
      {
        checkpoint_id: 'fy:b1',
        label: 'Youth Body',
        kind: 'NEW_CHANGE',
        story_from: 1,
        story_to: 10,
        learned_chapter: 1,
        age_band: 'teen',
        gender: 'male',
        hair: 'short black hair',
        eyes: 'calm dark eyes',
        outfit: 'azure student robes',
        marks: 'healed unscarred hands',
        evidence: 'Reborn back 500 years into his 15-year-old body.',
        image_url: '/api/novels/ri/assets/candidate/c2/image',
        changes: ['age: teen', 'attire: azure student robes'],
      },
    ];

    render(<CheckpointTimeline checkpoints={checkpoints} characterLabel="Fang Yuan" />);
    expect(screen.getByText('1 / 2')).toBeInTheDocument();
    expect(screen.getByText(/500 years on the cliffside\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Prev' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByText('2 / 2')).toBeInTheDocument();
    expect(screen.getByText('NEW_CHANGE')).toBeInTheDocument();
    expect(screen.getByText('age: teen')).toBeInTheDocument();
    expect(screen.getByText(/15-year-old body\./)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Prev' }));
    expect(screen.getByText('1 / 2')).toBeInTheDocument();
  });
});
