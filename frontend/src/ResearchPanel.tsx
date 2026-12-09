import { useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { api } from './api';
import type { Claim } from './types';

const labels = {
  supporting: 'Ondersteunend',
  contradicting: 'Tegensprekend',
  mixed: 'Gemengd',
  insufficient: 'Onvoldoende',
} as const;

const phases = {
  searching: 'Bronspoor zoekt passende bronnen…',
  reading: 'Bronspoor leest de gevonden pagina’s…',
  analyzing: 'De lokale AI vergelijkt de bronpassages met de claim…',
} as const;

const scopeLabels = {
  match: 'komt overeen',
  not_applicable: 'n.v.t.',
  mismatch: 'wijkt af',
  unknown: 'onduidelijk',
} as const;

const outcomeLabels = {
  provider_failure: 'Zoekproviders onbereikbaar',
  no_results: 'Geen bruikbare treffers',
  extraction_blocked: 'Bron gevonden · uitlezen geblokkeerd',
  extraction_failed: 'Uitlezen mislukt',
  insufficient_evidence: 'Onvoldoende inhoudelijk bewijs',
  model_error: 'Bewijsanalyse mislukt',
  evidence: '',
} as const;

type Source = {
  title: string;
  url: string;
  provider: string;
  query: string;
  retrieved_at: string | null;
  fetch_error: string | null;
  publisher_match: boolean;
};

type Finding = {
  block_id: string;
  relation: 'supporting' | 'contradicting' | 'temporal_context';
  reason: string;
  excerpt?: string;
  coverage?: 'full' | 'partial';
  entity: keyof typeof scopeLabels;
  period: keyof typeof scopeLabels;
  region: keyof typeof scopeLabels;
  metric: keyof typeof scopeLabels;
};

type ResearchRun = {
  id: string;
  phase: keyof typeof phases | 'completed' | 'failed';
  statement: string;
  context_hint?: string | null;
  stale: boolean;
  sources: Source[];
  blocks: { id: string; source: Source; heading: string; text: string }[];
  submitted_ids?: string[] | null;
  findings: Finding[];
  assumptions: string[];
  label: keyof typeof labels | null;
  summary: string;
  explanation?: string;
  next_step?: string;
  warnings: string[];
  error: string | null;
  retryable: boolean;
  queries: string[];
  outcome?: keyof typeof outcomeLabels | null;
  stages_ms?: Record<string, number>;
  searches?: { provider: string; query: string; status: string; hits?: number; ms: number }[];
};

type ResearchView = {
  run: ResearchRun | null;
  web_enabled: boolean;
  ai_enabled: boolean;
  draft_queries?: string[];
  topic?: 'web' | 'science' | 'general';
  run_consent_available?: boolean;
  context_hint?: string;
  permitted_hosts?: string[];
};

function isActive(run: ResearchRun | null | undefined) {
  return run && Object.hasOwn(phases, run.phase);
}

function readerText(text: string) {
  return text
    .replace(/\(\s*(?:blok\s+)?B\d+\s*\)|\b(?:blok|bron|passage)\s+B\d+\b|\bB\d+\b/gi, '')
    .replace(/\s+([,.])/g, '$1')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

export function ResearchPanel({ claim, children }: { claim: Claim; children?: ReactNode }) {
  const privacyId = useId();
  const [query, setQuery] = useState(claim.query || claim.text.slice(0, 300));
  const [second, setSecond] = useState('');
  const [allowHosts, setAllowHosts] = useState(false);
  const [topic, setTopic] = useState<ResearchView['topic']>();
  const appliedDraft = useRef('');
  const [view, setView] = useState<ResearchView>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [pollToken, setPollToken] = useState(0);
  const path = `/claims/${claim.id}/research`;
  const run = view?.run;
  const stale = Boolean(run && (run.stale || run.statement !== claim.text || claim.anchor_stale));

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    async function poll() {
      try {
        const next = await api<ResearchView>(path, { signal: controller.signal });
        if (!active) return;
        const draftKey = JSON.stringify([claim.id, claim.text, next.context_hint]);
        if (appliedDraft.current !== draftKey) {
          appliedDraft.current = draftKey;
          setAllowHosts(false);
          if (next.draft_queries) {
            setQuery(next.draft_queries[0] ?? '');
            setSecond(next.draft_queries[1] ?? '');
          }
          setTopic(next.topic);
        }
        setView(next);
        setError('');
        if (isActive(next.run)) timer = setTimeout(() => void poll(), 1000);
      } catch (failure) {
        if (active)
          setError(failure instanceof Error ? failure.message : 'Onderzoek ophalen mislukt.');
      }
    }
    void poll();
    return () => {
      active = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [path, claim.text, claim.quote, claim.spans, claim.anchor_stale, pollToken]);

  async function submit(retry: boolean) {
    setPending(true);
    setError('');
    try {
      const next = await api<ResearchRun>(path, {
        method: 'POST',
        body: JSON.stringify(
          retry
            ? { retry_analysis: true }
            : {
                queries: [query.trim(), second.trim()].filter(Boolean),
                ...(view?.draft_queries ? { allow_discovered_hosts: allowHosts, topic } : {}),
              },
        ),
      });
      setView((previous) => previous && { ...previous, run: next });
      if (!retry) setAllowHosts(false);
      setPollToken((previous) => previous + 1);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Onderzoek starten mislukt.');
    } finally {
      setPending(false);
    }
  }

  const excerpts =
    run?.blocks.filter((block) =>
      run.findings.length ? run.findings.some((finding) => finding.block_id === block.id) : true,
    ) ?? [];

  const setup = view && !isActive(run) && (
    <details className="research-setup" open={!run || stale}>
      <summary>{run && !stale ? 'Opnieuw onderzoeken' : 'Zoekvoorstel en toestemming'}</summary>
      <form
        className="research-form"
        onSubmit={(event) => {
          event.preventDefault();
          void submit(false);
        }}
      >
        <div className="research-query-preview">
          <strong>Zoekterm</strong>
          <span>{query || 'Voer een zoekterm in bij Zoekinstellingen.'}</span>
          {second.trim() && <small>Bij onvoldoende bewijs: {second}</small>}
          {view.context_hint && (
            <small>Voorgestelde referentie uit de voorafgaande vraag: {view.context_hint}</small>
          )}
        </div>
        <p className="small-notice" id={privacyId}>
          Bronspoor deelt deze zoektermen met{' '}
          {view.web_enabled
            ? 'de ingestelde webzoekdienst, Wikipedia of Crossref'
            : 'Wikipedia of Crossref'}
          , afhankelijk van het zoekprofiel. Standaard leest Bronspoor alleen pagina’s van
          toegestane uitgevers.
          {view.ai_enabled ? ' De analyse draait lokaal.' : ' Lokale AI is uitgeschakeld.'}
        </p>
        {view.run_consent_available && (
          <label className="research-consent">
            <input
              type="checkbox"
              checked={allowHosts}
              onChange={(event) => setAllowHosts(event.target.checked)}
            />
            <span>Lees ook publieke websites uit de resultaten, alleen voor dit onderzoek.</span>
          </label>
        )}
        <details className="research-settings">
          <summary>Zoekinstellingen</summary>
          {view.permitted_hosts && (
            <p className="small-notice">
              Standaard toegestane websites: {view.permitted_hosts.join(', ') || 'geen'}.
            </p>
          )}
          <label>
            Zoekterm voor brononderzoek
            <input
              value={query}
              required
              minLength={2}
              maxLength={300}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          {(view.web_enabled || view.draft_queries) && (
            <label>
              Tweede webzoekterm (optioneel)
              <input
                value={second}
                minLength={2}
                maxLength={300}
                onChange={(event) => setSecond(event.target.value)}
              />
            </label>
          )}
          {view.topic && (
            <label>
              Zoekprofiel
              <select
                value={topic ?? view.topic}
                onChange={(event) => {
                  const next = event.target.value;
                  if (next === 'web' || next === 'science' || next === 'general') setTopic(next);
                }}
              >
                <option value="web">Web en primaire publicaties</option>
                <option value="science">Wetenschappelijke bronnen</option>
                <option value="general">Algemeen onderzoek</option>
              </select>
            </label>
          )}
        </details>
        <button
          type="submit"
          className="button small research-action"
          aria-describedby={privacyId}
          disabled={
            pending || claim.anchor_stale || query.trim().length < 2 || second.trim().length === 1
          }
        >
          {pending ? 'Onderzoek starten…' : 'Onderzoek claim'}
        </button>
      </form>
    </details>
  );

  return (
    <div className="research-panel">
      {claim.text.trim() !== claim.quote.trim() && (
        <p className="research-statement">
          <strong>{claim.origin === 'ollama' ? 'Werkformulering · AI' : 'Werkformulering'}</strong>
          {claim.text}
        </p>
      )}
      {!run && setup}
      {!run && children}
      {!view && !error && <p role="status">Brononderzoek ophalen…</p>}
      {error && (
        <p role="alert">
          {error}{' '}
          <button
            type="button"
            className="text-button"
            onClick={() => setPollToken((previous) => previous + 1)}
          >
            Ververs onderzoek
          </button>
        </p>
      )}
      {run && (
        <>
          {isActive(run) && (
            <p className="research-progress" role="status">
              {phases[run.phase as keyof typeof phases]}
            </p>
          )}
          {stale && (
            <p role="status">
              Verouderd onderzoek. Het transcript of de werkformulering is gewijzigd.
            </p>
          )}
          {run.error && !stale && (
            <p role="alert">
              {run.outcome && <strong>{outcomeLabels[run.outcome]} · </strong>}
              {run.error}
            </p>
          )}
          {run.outcome && run.outcome !== 'evidence' && !run.label && !run.error && !stale && (
            <p role="status">
              <strong>{outcomeLabels[run.outcome]}</strong> {readerText(run.summary)}{' '}
              {run.next_step}
            </p>
          )}
          {run.retryable && view?.ai_enabled && !stale && (
            <button
              type="button"
              className="button small"
              disabled={pending}
              onClick={() => void submit(true)}
            >
              Analyse opnieuw proberen
            </button>
          )}
          {run.label && !stale && (
            <section
              aria-label="Voorlopig onderzoeksantwoord"
              className="research-result"
              data-judgment={run.label}
              aria-live="polite"
            >
              <span className="research-verdict">{labels[run.label]}</span>
              <p className="research-answer">
                {readerText(run.summary || run.findings[0]?.reason || '')}
              </p>
              {(run.explanation || run.assumptions.length > 0) && (
                <p className="research-explanation">
                  {readerText(run.explanation || run.assumptions.join(' '))}
                </p>
              )}
              {run.context_hint && (
                <p className="research-explanation">
                  Aangenomen referentie uit de voorafgaande vraag: {run.context_hint}.
                </p>
              )}
              {run.next_step && <p className="research-explanation">{run.next_step}</p>}
            </section>
          )}
          {excerpts.length > 0 && (
            <div
              className="research-excerpts"
              aria-label={
                run.findings.length && !stale
                  ? 'Letterlijke bewijsfragmenten'
                  : 'Gelezen fragmenten'
              }
            >
              {excerpts.map((block, index) => {
                const finding = stale
                  ? undefined
                  : run.findings.find((item) => item.block_id === block.id);
                const reason = readerText(finding?.reason ?? '');
                const answer = readerText(run.summary || run.findings[0]?.reason || '');
                const excerpt = (
                  <>
                    <a href={block.source.url} target="_blank" rel="noopener noreferrer">
                      {block.source.title}
                    </a>
                    {block.heading && !block.source.title.startsWith(block.heading) && (
                      <small>{block.heading}</small>
                    )}
                    <blockquote>{finding?.excerpt || block.text}</blockquote>
                    {finding &&
                      (finding.coverage === 'partial' ||
                        run.label === 'mixed' ||
                        (reason && !answer.includes(reason))) && (
                        <p className="research-explanation">
                          <strong>
                            {finding.relation === 'temporal_context'
                              ? 'Context uit een andere of onduidelijke periode'
                              : finding.coverage === 'partial'
                                ? 'Gedeeltelijk ' + labels[finding.relation].toLowerCase()
                                : labels[finding.relation]}
                          </strong>
                          {reason && !answer.includes(reason) && ` · ${reason}`}
                        </p>
                      )}
                    {finding && (
                      <details className="research-settings">
                        <summary>Afbakening</summary>
                        <p>
                          Entiteit {scopeLabels[finding.entity]}, periode{' '}
                          {scopeLabels[finding.period]}, regio {scopeLabels[finding.region]},
                          maatstaf {scopeLabels[finding.metric]}.
                        </p>
                      </details>
                    )}
                  </>
                );
                return index === 0 || finding ? (
                  <article key={block.id} className="research-excerpt">
                    {!finding && (
                      <small>
                        {run.submitted_ids?.includes(block.id)
                          ? 'Aan de analyse voorgelegd'
                          : 'Gelezen fragment'}
                      </small>
                    )}
                    {excerpt}
                  </article>
                ) : (
                  <details key={block.id} className="research-excerpt research-settings">
                    <summary>Meer gelezen tekst · {block.source.title}</summary>
                    {excerpt}
                  </details>
                );
              })}
            </div>
          )}
          {children}
          {setup}
          {(run.sources.length > 0 || run.warnings.length > 0 || Boolean(run.searches?.length)) && (
            <details className="research-settings research-history">
              <summary>
                Zoekgeschiedenis en technische details
                {run.warnings.length ? ` · ${run.warnings.length} meldingen` : ''}
              </summary>
              {run.submitted_ids && (
                <p className="small-notice">
                  {run.blocks.length} uitgelezen fragmenten · {run.submitted_ids.length} aan de
                  lokale AI voorgelegd · {run.findings.length} als bewijs aanvaard.
                </p>
              )}
              {run.searches ? (
                <ul>
                  {run.searches.map((attempt, index) => (
                    <li key={index}>
                      {attempt.provider} · {attempt.query} ·{' '}
                      {attempt.status === 'failed' ? 'mislukt' : `${attempt.hits ?? 0} treffers`} ·{' '}
                      {(attempt.ms / 1000).toFixed(1)} s
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="small-notice">{run.queries.join(' · ')}</p>
              )}
              {run.stages_ms && (
                <p className="small-notice">
                  Zoeken {((run.stages_ms.search ?? 0) / 1000).toFixed(1)} s · Uitlezen{' '}
                  {((run.stages_ms.extraction ?? 0) / 1000).toFixed(1)} s · Analyse{' '}
                  {((run.stages_ms.analysis ?? 0) / 1000).toFixed(1)} s
                </p>
              )}
              {run.warnings.map((warning, index) => (
                <p role="status" key={`${index}-${warning}`}>
                  {warning}
                </p>
              ))}
              <ul>
                {run.sources.map((source, index) => (
                  <li key={`${source.url}-${index}`}>
                    <a href={source.url} target="_blank" rel="noopener noreferrer">
                      {source.title}
                    </a>
                    {' · '}
                    {source.provider}
                    {source.publisher_match ? ' · Uitgeverssignaal' : ''}
                    {source.query ? ` · ${source.query}` : ''}
                    {source.fetch_error ? ` · ${source.fetch_error}` : ''}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}
