import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ResearchPanel } from './ResearchPanel';
import type { Claim } from './types';

const claim: Claim = {
  id: 'claim',
  recording_id: 'recording',
  segment_id: 'segment',
  start_char: 0,
  end_char: 50,
  quote: 'In 2020 kwam de artiest eerst.',
  text: 'Echo Vale stond wereldwijd als eerste op Spotify',
  query: 'Spotify artiesten wereldwijde ranglijst',
  reason: 'Controleer het officiële rapport.',
  origin: 'ollama',
  status: 'investigating',
  notes: '',
  sources: [],
  anchor_stale: false,
};

const source = {
  url: 'https://newsroom.spotify.com/example',
  title: 'Spotify Wrapped 2020',
  provider: 'Web',
  query: 'Spotify Wrapped 2020',
  retrieved_at: '2026-12-07',
  fetch_error: null,
  publisher_match: true,
};

const result = {
  id: 'run',
  phase: 'completed',
  statement: claim.text,
  stale: false,
  label: 'contradicting',
  sources: [source],
  blocks: [{ id: 'B1', source, heading: 'Global artists', text: '1. Nova Beat\n2. Echo Vale' }],
  findings: [
    {
      block_id: 'B1',
      relation: 'contradicting',
      reason: 'Echo Vale staat tweede (blok B1).',
      entity: 'match',
      period: 'match',
      region: 'match',
      metric: 'match',
    },
  ],
  assumptions: ['Wereldwijde ranglijst.'],
  warnings: [],
  queries: ['Spotify Wrapped 2020'],
  error: null,
  retryable: false,
};

function reply(run: object | null) {
  return new Response(JSON.stringify({ run, web_enabled: false, ai_enabled: true }), {
    status: 200,
  });
}

describe('Brononderzoek', () => {
  it('houdt een oudere meting zichtbaar als tijdscontext', async () => {
    const historical = {
      ...result,
      label: 'insufficient',
      summary: 'De bronnen geven geen uitsluitsel over de periode in de claim.',
      explanation: 'De passage gaat over een andere periode.',
      findings: [{ ...result.findings[0], relation: 'temporal_context', coverage: 'partial' }],
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => reply(historical));
    render(<ResearchPanel claim={claim} />);
    expect(await screen.findByText('Onvoldoende', { selector: '.research-verdict' })).toBeVisible();
    expect(screen.getByText('Context uit een andere of onduidelijke periode')).toBeVisible();
    expect(screen.getByText('De passage gaat over een andere periode.')).toBeVisible();
    expect(screen.getByText('1. Nova Beat 2. Echo Vale')).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('toont gedeeltelijke steun en maakt het analysebereik zichtbaar', async () => {
    const partial = {
      ...result,
      label: 'insufficient',
      summary: 'Een onderdeel is onderbouwd.',
      explanation: 'De rest van de claim vraagt aanvullend bewijs.',
      blocks: [...result.blocks, { ...result.blocks[0], id: 'B2', text: 'Andere gelezen tekst.' }],
      submitted_ids: ['B1'],
      findings: [
        {
          ...result.findings[0],
          relation: 'supporting',
          coverage: 'partial',
          excerpt: '1. Nova Beat',
        },
      ],
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => reply(partial));
    render(<ResearchPanel claim={claim} />);
    expect(await screen.findByText('Onvoldoende', { selector: '.research-verdict' })).toBeVisible();
    expect(screen.getByText('Gedeeltelijk ondersteunend')).toBeVisible();
    expect(screen.getByText('1. Nova Beat')).toBeVisible();
    expect(screen.queryByText('Andere gelezen tekst.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Zoekgeschiedenis en technische details'));
    expect(
      screen.getByText(/2 uitgelezen fragmenten · 1 aan de lokale AI voorgelegd/),
    ).toBeVisible();
  });

  it('laat een validatiefout zien als technische fout', async () => {
    const failed = {
      ...result,
      phase: 'failed',
      label: null,
      outcome: 'model_error',
      error: 'De bewijsanalyse kon geen modelbeoordeling valideren.',
      findings: [],
      submitted_ids: ['B1'],
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => reply(failed));
    render(<ResearchPanel claim={claim} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Bewijsanalyse mislukt');
    expect(screen.getByText('Aan de analyse voorgelegd')).toBeVisible();
    expect(screen.queryByText('Onvoldoende', { selector: '.research-verdict' })).toBeNull();
  });

  it('vraagt toestemming opnieuw als de contextreferentie wijzigt', async () => {
    let subject = 'Eastport Transit';
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      async () =>
        new Response(
          JSON.stringify({
            run: null,
            web_enabled: true,
            ai_enabled: true,
            draft_queries: [subject + ' opening'],
            context_hint: subject,
            run_consent_available: true,
          }),
        ),
    );
    const view = render(<ResearchPanel claim={claim} />);
    expect(await screen.findByText('Eastport Transit opening')).toBeVisible();
    const checkbox = screen.getByRole('checkbox', { name: /Lees ook publieke websites/ });
    fireEvent.click(checkbox);
    expect(checkbox).toBeChecked();
    subject = 'Winfield Rail';
    view.rerender(<ResearchPanel claim={{ ...claim, spans: [] }} />);
    expect(await screen.findByText('Winfield Rail opening')).toBeVisible();
    expect(checkbox).not.toBeChecked();
  });

  it('toont het letterlijke bewijs en verbergt het oordeel bij een gewijzigde claim', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => reply(result));
    const view = render(<ResearchPanel claim={claim} />);
    expect(
      await screen.findByText('Tegensprekend', { selector: '.research-verdict' }),
    ).toBeVisible();
    expect(screen.getByText('1. Nova Beat 2. Echo Vale')).toBeVisible();
    expect(screen.getByText('Echo Vale staat tweede.')).toHaveClass('research-answer');
    expect(screen.queryByText(/blok B1/)).not.toBeInTheDocument();
    expect(
      within(screen.getByLabelText('Letterlijke bewijsfragmenten')).getByRole('link', {
        name: 'Spotify Wrapped 2020',
      }),
    ).toHaveAttribute('href', source.url);
    expect(fetch).toHaveBeenCalledWith(
      '/api/claims/claim/research',
      expect.objectContaining({ signal: expect.anything() }),
    );
    view.rerender(<ResearchPanel claim={{ ...claim, text: 'Een nieuwere bewering' }} />);
    expect(screen.getByText(/Verouderd onderzoek/)).toBeVisible();
    expect(screen.queryByText('Tegensprekend', { selector: '.research-verdict' })).toBeNull();
  });

  it('hergebruikt de opgehaalde fragmenten bij een mislukte modelaanvraag', async () => {
    const failed = {
      ...result,
      phase: 'failed',
      findings: [],
      label: null,
      error: 'Tijdslimiet bereikt.',
      retryable: true,
    };
    const fetch = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async (_, init) =>
        init?.method === 'POST'
          ? new Response(JSON.stringify({ ...failed, phase: 'analyzing' }), { status: 202 })
          : reply(failed),
      );
    render(<ResearchPanel claim={claim} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Tijdslimiet bereikt.');
    expect(screen.queryByLabelText('Tweede webzoekterm (optioneel)')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Analyse opnieuw proberen' }));
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        '/api/claims/claim/research',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ retry_analysis: true }),
        }),
      ),
    );
  });
  it('verstuurt de zichtbare zoektermen pas na bevestiging en vraagt apart toestemming voor websites', async () => {
    const draft = {
      run: null,
      web_enabled: true,
      ai_enabled: true,
      draft_queries: ['wereldwijde streamingranglijst 2020', 'jaaroverzicht muziekdienst 2020'],
      topic: 'web',
      run_consent_available: true,
    };
    const fetch = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(
        async (_, init) => new Response(JSON.stringify(init?.method === 'POST' ? result : draft)),
      );
    render(<ResearchPanel claim={claim} />);
    const button = await screen.findByRole('button', { name: 'Onderzoek claim' });
    expect(screen.getByText(draft.draft_queries[0])).toBeVisible();
    expect(screen.getByText(new RegExp(draft.draft_queries[1]))).toBeVisible();
    expect(screen.getByRole('checkbox', { name: /Lees ook publieke websites/ })).not.toBeChecked();
    expect(screen.getByLabelText('Zoekterm voor brononderzoek')).not.toBeVisible();
    expect(fetch.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
    fireEvent.click(button);
    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith(
        '/api/claims/claim/research',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({
            queries: draft.draft_queries,
            allow_discovered_hosts: false,
            topic: 'web',
          }),
        }),
      );
    });
  });
});
