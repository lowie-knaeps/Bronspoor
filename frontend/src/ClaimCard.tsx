import { useLayoutEffect, useRef, useState } from 'react';
import { api } from './api';
import { ResearchPanel } from './ResearchPanel';
import { SourceCard, SourceForm, SourceReference } from './SourceCard';
import { claimOrigins, claimStatuses } from './types';
import type { Claim, ClaimStatus, ClaimType, SearchResult } from './types';

const claimTypes: Record<ClaimType, string> = {
  statistical: 'Statistisch',
  historical: 'Historisch',
  scientific: 'Wetenschappelijk',
  other: 'Overig feitelijk',
};

type SearchState =
  | { kind: 'idle' | 'loading' }
  | { kind: 'result'; result: SearchResult }
  | { kind: 'error'; message: string };

function claimFields(claim: Claim) {
  return { text: claim.text, reason: claim.reason, query: claim.query, notes: claim.notes };
}

export function ClaimCard({
  claim,
  index,
  timestamp,
  hidden,
  researchSupported,
  onToggle,
  newInView,
  pendingStatus,
  onShowPassage,
  onExtendContext,
  onChangeStatus,
  refresh,
  onError,
}: {
  claim: Claim;
  index: number;
  timestamp: string;
  hidden: boolean;
  researchSupported?: boolean;
  onToggle?: () => void;
  newInView: boolean;
  pendingStatus?: ClaimStatus;
  onShowPassage: () => void;
  onExtendContext: () => void;
  onChangeStatus: (id: string, status: ClaimStatus) => Promise<void>;
  refresh: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [fields, setFields] = useState(() => claimFields(claim));
  const [query, setQuery] = useState(claim.query);
  const [subject, setSubject] = useState('');
  const [busy, setBusy] = useState(false);
  const [statusError, setStatusError] = useState('');
  const [sourcesOpen, setSourcesOpen] = useState(false);

  const [search, setSearch] = useState<SearchState>({ kind: 'idle' });
  const [adding, setAdding] = useState(false);
  const [sourceRefreshError, setSourceRefreshError] = useState(false);
  const originalEditQuery = useRef(claim.query);
  const searchVersion = useRef(0);
  const sourceRefreshVersion = useRef(0);
  const sourcePanelId = `sources-${claim.id}`;

  useLayoutEffect(() => {
    if (hidden)
      setSearch((previous) => (previous.kind === 'loading' ? { kind: 'idle' } : previous));
    return () => {
      ++searchVersion.current;
    };
  }, [hidden]);

  function changeQuery(value: string) {
    ++searchVersion.current;
    setQuery(value);
    setSearch({ kind: 'idle' });
  }

  async function act(action: () => Promise<void>) {
    setBusy(true);
    try {
      await action();
    } catch (error) {
      onError(error instanceof Error ? error.message : 'Aanvraag mislukt.');
    } finally {
      setBusy(false);
    }
  }

  async function saveStatus(status: ClaimStatus) {
    if (pendingStatus || status === claim.status) return;
    setStatusError('');
    try {
      await onChangeStatus(claim.id, status);
    } catch {
      setStatusError('Status opslaan mislukt.');
    }
  }

  async function searchSources() {
    if (hidden || search.kind === 'loading') return;
    const version = ++searchVersion.current;
    setSearch({ kind: 'loading' });
    let result: SearchResult;
    try {
      result = await api<SearchResult>(`/claims/${claim.id}/search`, {
        method: 'POST',
        body: JSON.stringify({ query, subject: subject.trim() || null }),
      });
    } catch (error) {
      if (version === searchVersion.current)
        setSearch({
          kind: 'error',
          message: error instanceof Error ? error.message : 'Probeer opnieuw.',
        });
      return;
    }
    // A late search may have added history. Refresh the recording, but keep
    // counters and feedback scoped to the active search.
    if (version !== searchVersion.current && !result.new_source_ids.length) return;
    if (version === searchVersion.current) setSearch({ kind: 'result', result });
    await refreshSources(
      () => version === searchVersion.current || result.new_source_ids.length > 0,
    );
  }

  async function refreshSources(shouldReport = () => true) {
    const version = ++sourceRefreshVersion.current;
    let failed = false;
    try {
      await refresh();
    } catch {
      failed = true;
    }
    if (version === sourceRefreshVersion.current && (!failed || shouldReport())) {
      setSourceRefreshError(failed);
    }
  }

  const currentSources = new Set(search.kind === 'result' ? search.result.new_source_ids : []);
  const orderedSources = [
    ...claim.sources.filter((source) => currentSources.has(source.id)),
    ...claim.sources.filter((source) => !currentSources.has(source.id)),
  ];

  const editorialControls = (
    <>
      <div className="claim-controls">
        <button type="button" className="text-button passage-link" onClick={onShowPassage}>
          {claim.spans && claim.spans.length > 1 ? 'Toon passages' : 'Toon passage'}
        </button>
        <label className="claim-status-control">
          Onderzoeksstatus
          <select
            aria-label={`Onderzoeksstatus voor claim ${index + 1}`}
            aria-describedby={`research-status-help-${claim.id}`}
            disabled={pendingStatus !== undefined}
            value={pendingStatus ?? claim.status}
            onChange={(event) => {
              const value = event.target.value;
              if (Object.hasOwn(claimStatuses, value)) void saveStatus(value as ClaimStatus);
            }}
          >
            {Object.entries(claimStatuses).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p id={`research-status-help-${claim.id}`} className="visually-hidden">
        Afgerond betekent dat het onderzoek is afgesloten.
      </p>
      {pendingStatus && (
        <p className="small-notice" role="status">
          Status opslaan…
        </p>
      )}
      {statusError && (
        <p className="small-notice warning" role="alert">
          {statusError}
        </p>
      )}
    </>
  );

  return (
    <article
      className="claim-card"
      id={`claim-${claim.id}`}
      aria-labelledby={`claim-title-${claim.id}`}
    >
      <h3 className="claim-summary">
        <button
          id={`claim-row-${claim.id}`}
          type="button"
          className="claim-row"
          aria-expanded={!hidden}
          aria-controls={`claim-study-${claim.id}`}
          onClick={onToggle}
        >
          <span className="claim-text" id={`claim-title-${claim.id}`}>
            {claim.quote}
          </span>
          <span className="claim-row-meta">
            <span className="claim-origin">{claimOrigins[claim.origin]}</span>
            <span>{timestamp}</span>
            {hidden && <span>{claimStatuses[claim.status]}</span>}
            {hidden && claim.anchor_stale && <span className="warning">Transcript gewijzigd</span>}
          </span>
          <span className="claim-toggle-icon" aria-hidden="true">
            {hidden ? '+' : '−'}
          </span>
        </button>
      </h3>
      <div className="claim-study" id={`claim-study-${claim.id}`} hidden={hidden}>
        {!researchSupported && (
          <p className="claim-reason">
            <strong>
              {claim.origin === 'ollama' ? 'Controlevoorstel' : 'Onderzoeksaanwijzing'}
            </strong>
            {claim.reason.trim() || 'Er is geen toelichting opgeslagen.'}
          </p>
        )}
        {claim.anchor_stale && (
          <p className="warning small-notice">
            Transcript gewijzigd: de oorspronkelijke passage is bewaard. Controleer de koppeling.
          </p>
        )}
        {researchSupported
          ? !hidden && <ResearchPanel claim={claim}>{editorialControls}</ResearchPanel>
          : editorialControls}
        <div
          className={
            researchSupported ? 'source-overview manual-source-overview' : 'source-overview'
          }
        >
          <div className="source-heading">
            {!researchSupported && (
              <h4>
                Bronnen <span>{claim.sources.length}</span>
              </h4>
            )}
            <button
              type="button"
              className="button secondary small"
              aria-expanded={sourcesOpen}
              aria-controls={sourcePanelId}
              onClick={() => setSourcesOpen(!sourcesOpen)}
            >
              {researchSupported
                ? sourcesOpen
                  ? 'Bronbeheer sluiten'
                  : 'Bronnen beheren (' + claim.sources.length + ')'
                : sourcesOpen
                  ? 'Bronpaneel sluiten'
                  : claim.sources.length
                    ? 'Alle bronnen'
                    : 'Zoek bronnen'}
            </button>
          </div>
          {!sourcesOpen &&
            (claim.sources.length ? (
              <ul className="source-references" aria-label="Opgeslagen bronnen">
                {orderedSources.slice(0, 2).map((source) => (
                  <li key={source.id}>
                    <SourceReference source={source} recent={currentSources.has(source.id)} />
                  </li>
                ))}
              </ul>
            ) : !researchSupported ? (
              <p className="no-sources">
                {newInView ? 'Nog niet gezocht' : 'Geen bronnen opgeslagen'}
              </p>
            ) : null)}
        </div>
        <section
          className="source-section"
          id={sourcePanelId}
          hidden={!sourcesOpen}
          aria-label="Bronnen bij deze claim"
        >
          <div className="source-heading">
            <h4>Bronnen bij deze claim</h4>
            <button type="button" className="text-button" onClick={() => setAdding(!adding)}>
              Zelf toevoegen
            </button>
          </div>
          <p className="small-notice" id={`source-search-help-${claim.id}`}>
            Je bewerkbare zoekterm gaat naar Wikipedia en Crossref. Het onderwerp helpt de
            resultaten rangschikken.
          </p>
          <form
            className="search-form"
            aria-describedby={`source-search-help-${claim.id}`}
            onSubmit={(event) => {
              event.preventDefault();
              void searchSources();
            }}
          >
            <label>
              Onderwerp (optioneel)
              <input
                value={subject}
                minLength={2}
                maxLength={100}
                placeholder="Bijv. staal"
                onChange={(event) => {
                  ++searchVersion.current;
                  setSubject(event.target.value);
                  setSearch({ kind: 'idle' });
                }}
              />
            </label>
            <label>
              Gerichte zoekterm
              <input
                aria-label={`Zoekterm voor claim ${index + 1}`}
                required
                minLength={2}
                maxLength={300}
                value={query}
                placeholder="Onderwerp en vaktermen"
                onChange={(event) => changeQuery(event.target.value)}
              />
            </label>
            <button
              className="button small"
              disabled={search.kind === 'loading'}
              aria-label={`Zoek bronnen voor claim ${index + 1}`}
            >
              Zoek bronnen
            </button>
          </form>
          {search.kind === 'idle' && claim.sources.length === 0 && (
            <p className="no-sources">
              {newInView ? 'Nog niet gezocht' : 'Geen bronnen opgeslagen'}
            </p>
          )}
          {search.kind === 'loading' && (
            <p role="status" className="search-notice">
              Bronnen zoeken…
            </p>
          )}
          {search.kind === 'error' && (
            <p role="alert" className="search-notice">
              Bronnen zoeken mislukt. {search.message}
            </p>
          )}
          {search.kind === 'result' && (
            <div className="search-notice">
              <p role="status" aria-label="Zoeksamenvatting">
                {search.result.found === 0 &&
                search.result.providers.some((provider) => !provider.error)
                  ? 'Geen voldoende relevante resultaten. '
                  : ''}
                Nieuw opgeslagen: {search.result.new_source_ids.length}.
              </p>
              <ul className="provider-counts" aria-label="Resultaten per provider">
                {search.result.providers.map((provider) => (
                  <li key={provider.provider}>
                    <strong>{provider.provider}</strong> · Zoekterm: {provider.query}
                    {provider.error ? (
                      <p role="alert">{provider.error}</p>
                    ) : (
                      <p>
                        {provider.received} ontvangen kandidaten · {provider.relevant} voldoende
                        relevant · {provider.filtered} gefilterd. Maximaal {provider.requested}{' '}
                        aangevraagd.
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {sourceRefreshError && (
            <div className="search-notice">
              <p role="alert">Opgeslagen bronnen konden niet worden opgehaald.</p>
              <button type="button" className="text-button" onClick={() => void refreshSources()}>
                Bronnenlijst verversen
              </button>
            </div>
          )}
          {orderedSources.length > 0 && (
            <p className="small-notice">
              Bronnen helpen bij je onderzoek. Beoordeel zelf wat ze staven.
            </p>
          )}
          {adding && (
            <SourceForm
              initial={{ title: '', url: '', excerpt: '', notes: '' }}
              onCancel={() => setAdding(false)}
              onSave={async (source) => {
                await api(`/claims/${claim.id}/sources`, {
                  method: 'POST',
                  body: JSON.stringify(source),
                });
                setAdding(false);
                await refresh();
              }}
            />
          )}
          {orderedSources.map((source) => (
            <SourceCard
              key={source.id}
              source={source}
              previouslySaved={!currentSources.has(source.id)}
              refresh={refresh}
              onError={onError}
            />
          ))}
        </section>
        <details className="quote-details">
          <summary>Details en bewerken</summary>
          {researchSupported && claim.reason.trim() && (
            <p className="claim-reason">
              <strong>
                {claim.origin === 'ollama' ? 'Controlevoorstel' : 'Onderzoeksaanwijzing'}
              </strong>
              {claim.reason}
            </p>
          )}
          {!claim.anchor_stale && (
            <button type="button" className="text-button" onClick={onExtendContext}>
              Context uitbreiden
            </button>
          )}
          {claim.text.trim() !== claim.quote.trim() && (
            <div className="working-statement">
              <strong>
                {claim.origin === 'ollama'
                  ? 'Werkformulering · AI-interpretatie'
                  : 'Werkformulering'}
              </strong>
              <p>{claim.text}</p>
              {claim.origin === 'ollama' && (
                <small>
                  Bewerkbare interpretatie bij de AI-selectie. Vergelijk met het citaat.
                </small>
              )}
            </div>
          )}
          {claim.claim_type && <p>Type: {claimTypes[claim.claim_type]}</p>}
          {claim.notes && <p className="journalist-note">{claim.notes}</p>}
          {editing ? (
            <form
              className="edit-form"
              onSubmit={(event) => {
                event.preventDefault();
                void act(async () => {
                  const version = searchVersion.current;
                  const { query: editedQuery, ...narrative } = fields;
                  const queryChanged = editedQuery !== originalEditQuery.current;
                  await api(`/claims/${claim.id}`, {
                    method: 'PATCH',
                    body: JSON.stringify(queryChanged ? fields : narrative),
                  });
                  if (version === searchVersion.current && queryChanged) changeQuery(editedQuery);
                  setEditing(false);
                  await refresh();
                });
              }}
            >
              <label>
                Werkformulering
                <textarea
                  required
                  maxLength={10000}
                  value={fields.text}
                  onChange={(event) => setFields({ ...fields, text: event.target.value })}
                />
              </label>
              <label>
                {claim.origin === 'ollama' ? 'Controlevoorstel' : 'Onderzoeksaanwijzing'}
                <textarea
                  required
                  maxLength={3000}
                  value={fields.reason}
                  onChange={(event) => setFields({ ...fields, reason: event.target.value })}
                />
              </label>
              <label>
                Zoekterm
                <input
                  required
                  minLength={2}
                  maxLength={300}
                  value={fields.query}
                  onChange={(event) => setFields({ ...fields, query: event.target.value })}
                />
              </label>
              <label>
                Jouw notities
                <textarea
                  maxLength={10000}
                  value={fields.notes}
                  onChange={(event) => setFields({ ...fields, notes: event.target.value })}
                />
              </label>
              <div className="button-row">
                <button disabled={busy} className="button small">
                  Opslaan
                </button>
                <button
                  type="button"
                  disabled={busy}
                  className="text-button"
                  onClick={() => setEditing(false)}
                >
                  Annuleren
                </button>
              </div>
            </form>
          ) : (
            <div className="source-actions">
              <button
                type="button"
                className="text-button"
                onClick={() => {
                  originalEditQuery.current = claim.query;
                  setFields(claimFields(claim));
                  setEditing(true);
                }}
              >
                Claim bewerken
              </button>
              <button
                type="button"
                className="text-button muted"
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    await api(`/claims/${claim.id}`, { method: 'DELETE' });
                    await refresh();
                  })
                }
              >
                Verwijderen
              </button>
            </div>
          )}
        </details>
      </div>
    </article>
  );
}
