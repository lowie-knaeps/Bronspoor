import { useCallback, useEffect, useRef, useState } from 'react';
import { api, time } from './api';
import { ClaimCard } from './ClaimCard';
import { Icon } from './Icon';
import { Recorder } from './Recorder';
import { Transcript } from './Transcript';
import { claimSpans } from './types';
import type {
  Claim,
  ClaimStatus,
  Health,
  RecordingDetail,
  RecordingSummary,
  Selection,
} from './types';

const statusLabels = {
  queued: 'In de wachtrij',
  transcribing: 'Audio wordt getranscribeerd',
  ready: 'Transcript gereed',
  failed: 'Transcriptie mislukt',
};
const languageNames = new Intl.DisplayNames(['nl-BE'], { type: 'language' });
const filters = [
  ['all', 'Alle claims'],
  ['open', 'Open onderzoek'],
  ['investigating', 'In onderzoek'],
  ['reviewed', 'Afgerond'],
  ['dismissed', 'Terzijde gelegd'],
] as const;

type ClaimFilter = (typeof filters)[number][0];

function matchesFilter(status: ClaimStatus, filter: string) {
  return filter === 'all' || status === filter || (filter === 'open' && status === 'investigating');
}

export default function App() {
  const [recordings, setRecordings] = useState<RecordingSummary[]>([]);
  const [current, setCurrent] = useState<RecordingDetail | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [uploading, setUploading] = useState(false);
  const [suggestingFor, setSuggestingFor] = useState<string | null>(null);
  const [newRecording, setNewRecording] = useState<string | null>(null);
  const [newClaims, setNewClaims] = useState<string[]>([]);
  const [pendingStatuses, setPendingStatuses] = useState<Partial<Record<string, ClaimStatus>>>({});
  const [activeClaim, setActiveClaim] = useState<string | null>(null);
  const [extendingClaim, setExtendingClaim] = useState<string | null>(null);
  const [filter, setFilter] = useState<ClaimFilter>('all');
  const [mobilePanel, setMobilePanel] = useState<'transcript' | 'intelligence'>('transcript');
  const [deleteConfirm, setDeleteConfirm] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const filterControl = useRef<HTMLSelectElement>(null);
  const player = useRef<HTMLAudioElement>(null);
  const currentId = useRef<string | null>(null);
  const loadSequence = useRef(0);
  const readSequence = useRef(0);
  const appliedReadSequence = useRef(0);
  const selectionSequence = useRef(0);
  const statusRequests = useRef(new Set<string>());
  const noteTranscriptSelection = useCallback(() => {
    ++selectionSequence.current;
  }, []);

  const fail = useCallback((message: string) => setError(message), []);
  const isCurrent = useCallback(
    (id: string, view: number) => currentId.current === id && loadSequence.current === view,
    [],
  );
  const refresh = useCallback(
    async (id: string, view: number) => {
      if (!isCurrent(id, view)) return;
      const sequence = ++readSequence.current;
      const result = await api<RecordingDetail>(`/recordings/${id}`);
      // A failed newer read must not discard an otherwise usable refresh.
      if (isCurrent(id, view) && sequence > appliedReadSequence.current) {
        appliedReadSequence.current = sequence;
        setCurrent(result);
      }
    },
    [isCurrent],
  );
  const loadList = useCallback(async () => {
    setRecordings(await api<RecordingSummary[]>('/recordings'));
  }, []);
  const open = useCallback(
    async (id: string) => {
      const sequence = ++loadSequence.current;
      try {
        const result = await api<RecordingDetail>(`/recordings/${id}`);
        if (sequence !== loadSequence.current) return;
        currentId.current = id;
        setCurrent(result);
        setNewRecording(null);
        setNewClaims([]);
        setActiveClaim(null);
        setExtendingClaim(null);
        setNotice('');
        setDeleteConfirm(false);
        setFilter('all');
      } catch (err) {
        if (sequence === loadSequence.current)
          fail(err instanceof Error ? err.message : 'Laden mislukt.');
      }
    },
    [fail],
  );
  useEffect(() => {
    let cancelled = false;
    void Promise.all([api<Health>('/health'), api<RecordingSummary[]>('/recordings')])
      .then(([config, list]) => {
        if (cancelled) return;
        setHealth(config);
        setRecordings(list);
        if (list.length) void open(list[0].id);
      })
      .catch((err) => {
        if (!cancelled)
          fail(
            `Backend niet bereikbaar. Start FastAPI op poort 8000. ${err instanceof Error ? err.message : ''}`,
          );
      });
    return () => {
      cancelled = true;
    };
  }, [open, fail]);
  const processing = current?.status === 'queued' || current?.status === 'transcribing';
  const analyzing = current?.analysis_status === 'queued' || current?.analysis_status === 'running';
  const recordId = current?.id;
  const view = loadSequence.current;
  useEffect(() => {
    if (!recordId || (!processing && !analyzing)) return;
    let cancelled = false;
    let timer: number;
    async function poll() {
      if (!recordId || !isCurrent(recordId, view)) return;
      try {
        await refresh(recordId, view);
        if (processing && !cancelled && isCurrent(recordId, view)) await loadList();
      } catch (err) {
        if (!cancelled && isCurrent(recordId, view))
          fail(err instanceof Error ? err.message : 'Status ophalen mislukt.');
      }
      if (!cancelled) timer = window.setTimeout(() => void poll(), 1200);
    }
    timer = window.setTimeout(() => void poll(), 1200);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [recordId, view, processing, analyzing, refresh, loadList, fail, isCurrent]);

  const refreshView = async () => {
    if (recordId) await refresh(recordId, view);
  };
  const failView = (message: string) => {
    if (recordId && isCurrent(recordId, view)) fail(message);
  };
  async function changeClaimStatus(claimId: string, status: ClaimStatus) {
    if (!recordId || !isCurrent(recordId, view) || statusRequests.current.has(claimId)) return;
    statusRequests.current.add(claimId);
    const selection = selectionSequence.current;
    const card = document.getElementById(`claim-${claimId}`);
    const initiatedInClaim = card?.contains(document.activeElement);
    setPendingStatuses((previous) => ({ ...previous, [claimId]: status }));
    try {
      const saved = await api<{ status: ClaimStatus }>(`/claims/${claimId}`, {
        method: 'PATCH',
        body: JSON.stringify({ status }),
      });
      if (isCurrent(recordId, view)) {
        // Ignore detail requests that began before the PATCH finished.
        appliedReadSequence.current = ++readSequence.current;
        const activeFilter = filterControl.current;
        if (
          activeFilter &&
          !matchesFilter(saved.status, activeFilter.value) &&
          selection === selectionSequence.current &&
          (card?.contains(document.activeElement) ||
            (initiatedInClaim && document.activeElement === document.body))
        ) {
          activeFilter.focus();
        }
        setCurrent((previous) =>
          previous?.id === recordId
            ? {
                ...previous,
                claims: previous.claims.map((claim) =>
                  claim.id === claimId ? { ...claim, status: saved.status } : claim,
                ),
              }
            : previous,
        );
        void refresh(recordId, view).catch(() => failView('Status opgeslagen. Verversen mislukt.'));
      } else if (currentId.current === recordId) {
        const activeView = loadSequence.current;
        await refresh(recordId, activeView).catch(() => {
          if (isCurrent(recordId, activeView)) fail('Status opgeslagen. Verversen mislukt.');
        });
      }
    } finally {
      statusRequests.current.delete(claimId);
      setPendingStatuses((previous) => ({ ...previous, [claimId]: undefined }));
    }
  }

  async function upload(file: File) {
    if (file.size > 100 * 1024 * 1024) {
      fail('Het bestand is groter dan 100 MB.');
      return;
    }
    setUploading(true);
    setError('');
    setNotice('');
    try {
      const form = new FormData();
      form.append('file', file);
      const result = await api<RecordingDetail>('/recordings', { method: 'POST', body: form });
      ++loadSequence.current;
      currentId.current = result.id;
      setCurrent(result);
      setNewRecording(result.id);
      setNewClaims([]);
      setActiveClaim(null);
      setExtendingClaim(null);
      setDeleteConfirm(false);
      setFilter('all');
      setMobilePanel('transcript');
      await loadList();
    } catch (err) {
      fail(err instanceof Error ? err.message : 'Upload mislukt.');
    } finally {
      setUploading(false);
    }
  }
  function reveal(targetId: string, id: string, revision: number, selection: number) {
    window.requestAnimationFrame(() => {
      if (!isCurrent(id, revision) || selection !== selectionSequence.current) return;
      const element = document.getElementById(targetId);
      element?.scrollIntoView?.({ block: 'nearest' });
      element?.focus({ preventScroll: true });
    });
  }
  async function mark(selection: Selection) {
    if (!current || !isCurrent(current.id, view)) return false;
    if (extendingClaim && selectedClaim?.id !== extendingClaim) {
      setExtendingClaim(null);
      fail('De claim voor contextuitbreiding is niet meer geselecteerd. Kies de claim opnieuw.');
      return false;
    }
    const id = current.id;
    const selectionRequest = ++selectionSequence.current;
    const extension = extendingClaim;
    try {
      const result = await api<RecordingDetail>(
        extension ? `/claims/${extension}/context` : `/recordings/${id}/claims`,
        { method: extension ? 'PATCH' : 'POST', body: JSON.stringify(selection) },
      );
      if (!isCurrent(id, view)) return true;
      const linked = result.claims.find((claim) => {
        if (extension) return claim.id === extension;
        const spans = claimSpans(claim);
        return (
          spans.length === selection.spans.length &&
          spans.every((span, index) => {
            const selected = selection.spans[index];
            return (
              span.segment_id === selected.segment_id &&
              span.start_char === selected.start_char &&
              span.end_char === selected.end_char &&
              span.quote === selected.quote
            );
          })
        );
      });
      await refresh(id, view);
      if (!linked || !isCurrent(id, view)) return true;
      if (extension) {
        if (selectionRequest === selectionSequence.current) setExtendingClaim(null);
      } else if (linked.origin !== 'manual') {
        setNotice('Deze passage is al aan een voorstel gekoppeld.');
      } else if (!current.claims.some((claim) => claim.id === linked.id)) {
        setNewClaims((previous) => [...previous, linked.id]);
      }
      if (selectionRequest !== selectionSequence.current) return true;
      setActiveClaim(linked.id);
      setFilter('all');
      setMobilePanel('intelligence');
      reveal(`claim-row-${linked.id}`, id, view, selectionRequest);
      return true;
    } catch (err) {
      if (isCurrent(id, view)) fail(err instanceof Error ? err.message : 'Markeren mislukt.');
      return false;
    }
  }
  function showClaim(id: string) {
    if (!recordId || !isCurrent(recordId, view)) return;
    setActiveClaim(id);
    setExtendingClaim(null);
    setMobilePanel('intelligence');
    if (!visibleClaims.some((claim) => claim.id === id)) setFilter('all');
    reveal(`claim-row-${id}`, recordId, view, ++selectionSequence.current);
  }
  function showPassage(claimId: string, segmentId: string) {
    if (!recordId || !isCurrent(recordId, view)) return;
    setActiveClaim(claimId);
    setMobilePanel('transcript');
    reveal(`segment-${segmentId}`, recordId, view, ++selectionSequence.current);
  }
  async function requestAnalysis() {
    if (!recordId || !isCurrent(recordId, view)) return;
    setSuggestingFor(recordId);
    try {
      await api(`/recordings/${recordId}/suggest`, { method: 'POST' });
      await refresh(recordId, view);
    } catch (err) {
      failView(err instanceof Error ? err.message : 'Analyse starten mislukt.');
    } finally {
      setSuggestingFor((previous) => (previous === recordId ? null : previous));
    }
  }
  const claims = current?.claims ?? [];
  const visibleClaims = claims.filter((claim) => matchesFilter(claim.status, filter));
  const selectedClaim =
    activeClaim === ''
      ? undefined
      : (visibleClaims.find((claim) => claim.id === activeClaim) ?? visibleClaims[0]);
  const segmentsById = new Map(current?.segments.map((segment) => [segment.id, segment]));
  function timestamp(claim: Claim) {
    const spans = claimSpans(claim);
    const first = segmentsById.get(spans[0].segment_id);
    const last = segmentsById.get(spans[spans.length - 1].segment_id);
    if (!first) return '—';
    return spans.length > 1 && last ? `${time(first.start)}–${time(last.end)}` : time(first.start);
  }
  const hasSuggestions = current?.claims.some((claim) => claim.origin !== 'manual');
  const canStartAnalysis =
    current?.status === 'ready' &&
    (current.analysis_status === 'failed' ||
      (current.analysis_status === 'idle' && !hasSuggestions));

  return (
    <>
      <header className="site-header">
        <h1 className="brand">
          <a href="/" aria-label="Bronspoor startpagina">
            Bronspoor
          </a>
        </h1>
        <div className="workspace-tools">
          {recordings.length > 0 && (
            <select
              aria-label="Kies opname"
              value={current?.id ?? ''}
              onChange={(event) => {
                setMobilePanel('transcript');
                void open(event.target.value);
              }}
              disabled={uploading}
            >
              <option value="" disabled>
                Kies een opname
              </option>
              {recordings.map((recording) => (
                <option key={recording.id} value={recording.id}>
                  {recording.name}
                </option>
              ))}
            </select>
          )}
          {current?.status === 'ready' && (
            <a className="text-button" href={`/api/recordings/${current.id}/export`} download>
              <Icon name="download" size={16} /> Exporteer
            </a>
          )}
        </div>
        <div className="button-row header-actions">
          <Recorder onFile={(file) => void upload(file)} disabled={uploading} onError={fail} />
          <button className="button" disabled={uploading} onClick={() => input.current?.click()}>
            <Icon name="upload" /> {uploading ? 'Audio uploaden…' : 'Audio uploaden'}
          </button>
          <input
            ref={input}
            type="file"
            aria-label="Audiobestand kiezen"
            className="visually-hidden"
            accept=".wav,.mp3,.m4a,.mp4,.ogg,.webm,.flac"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void upload(file);
              event.target.value = '';
            }}
          />
        </div>
      </header>
      <main className="app-main">
        {error && (
          <div role="alert" className="notice error">
            <span>{error}</span>
            <button
              className="icon-button"
              aria-label="Foutmelding sluiten"
              onClick={() => setError('')}
            >
              <Icon name="close" />
            </button>
          </div>
        )}
        {notice && (
          <div role="status" className="notice info">
            <span>{notice}</span>
            <button
              className="icon-button"
              aria-label="Melding sluiten"
              onClick={() => setNotice('')}
            >
              <Icon name="close" />
            </button>
          </div>
        )}
        <section className="workspace" aria-label="Journalistieke werkruimte">
          {current ? (
            <div className="audio-strip">
              <div className="audio-label">
                <Icon name="headphones" />
                <div>
                  <strong>{current.name}</strong>
                  <span>
                    {statusLabels[current.status]}
                    {current.duration != null ? ` · ${time(current.duration)}` : ''}
                    {current.language ? ` · Taal: ${languageNames.of(current.language)}` : ''}
                  </span>
                </div>
              </div>
              <audio
                key={current.id}
                ref={player}
                controls
                preload="metadata"
                src={`/api/recordings/${current.id}/audio`}
                aria-label="Audio afspelen"
              />
              {!processing && (
                <button
                  className="text-button muted"
                  onClick={() => setDeleteConfirm(!deleteConfirm)}
                >
                  Verwijderen
                </button>
              )}
            </div>
          ) : (
            <div className="audio-strip audio-empty">
              <Icon name="headphones" />
              <span>Neem audio op of upload een bestand om een transcript te maken.</span>
              <small>WAV, MP3, M4A, MP4, OGG, WebM of FLAC · max. 100 MB / 30 min.</small>
            </div>
          )}
          {deleteConfirm && current && (
            <div className="notice warning">
              <span>
                Deze opname, het transcript en alle bijbehorende claims en bronnen definitief
                verwijderen?
              </span>
              <div className="button-row">
                <button
                  className="button small"
                  onClick={async () => {
                    try {
                      await api(`/recordings/${current.id}`, { method: 'DELETE' });
                      if (!isCurrent(current.id, view)) return;
                      ++loadSequence.current;
                      currentId.current = null;
                      setCurrent(null);
                      setExtendingClaim(null);
                      setDeleteConfirm(false);
                      setMobilePanel('transcript');
                      await loadList();
                    } catch (err) {
                      fail(err instanceof Error ? err.message : 'Verwijderen mislukt.');
                    }
                  }}
                >
                  Verwijderen
                </button>
                <button className="text-button" onClick={() => setDeleteConfirm(false)}>
                  Annuleren
                </button>
              </div>
            </div>
          )}
          {current?.status === 'failed' && (
            <p className="notice error" role="alert">
              {current.error}
            </p>
          )}
          <div className="mobile-panels" role="group" aria-label="Werkruimte kiezen">
            {(['transcript', 'intelligence'] as const).map((panel) => (
              <button
                type="button"
                key={panel}
                aria-pressed={mobilePanel === panel}
                aria-controls={`${panel}-panel`}
                onClick={() => {
                  ++selectionSequence.current;
                  setMobilePanel(panel);
                }}
              >
                {panel === 'transcript' ? 'Transcript' : 'Intelligence'}
              </button>
            ))}
          </div>
          <div className="split-view" data-mobile-panel={mobilePanel}>
            <section
              id="transcript-panel"
              className="transcript-panel"
              aria-labelledby="transcript-heading"
            >
              <div className="panel-header">
                <h2 id="transcript-heading">Transcript</h2>
                {!!current?.segments.length && (
                  <span className="panel-meta">
                    {current.segments.length}{' '}
                    {current.segments.length === 1 ? 'passage' : 'passages'}
                  </span>
                )}
              </div>
              {current?.segments.length ? (
                <Transcript
                  key={current.id}
                  segments={current.segments}
                  claims={claims}
                  activeSegments={
                    selectedClaim && !selectedClaim.anchor_stale
                      ? claimSpans(selectedClaim).map((span) => span.segment_id)
                      : []
                  }
                  extending={extendingClaim !== null}
                  onSelectionChange={noteTranscriptSelection}
                  onCancelExtension={() => {
                    ++selectionSequence.current;
                    setExtendingClaim(null);
                  }}
                  onSelect={showClaim}
                  onSeek={(seconds) => {
                    if (player.current) {
                      player.current.currentTime = seconds;
                      void player.current
                        .play()
                        .catch(() => fail('Afspelen mislukt. Gebruik de audiobediening.'));
                    }
                  }}
                  onMark={mark}
                  refresh={refreshView}
                  onError={failView}
                />
              ) : (
                <div
                  className="empty-state transcript-empty"
                  role={processing ? 'status' : undefined}
                >
                  {processing && <span className="spinner" aria-hidden="true" />}
                  <h3>{processing ? statusLabels[current.status] : 'Geen transcript'}</h3>
                  <p>
                    {processing
                      ? 'Het transcript verschijnt hier zodra de verwerking klaar is.'
                      : current
                        ? 'Upload of neem opnieuw audio op.'
                        : 'Na transcriptie kun je hier passages bewerken en markeren.'}
                  </p>
                </div>
              )}
            </section>
            <section
              id="intelligence-panel"
              className="claims-panel"
              aria-labelledby="claims-heading"
            >
              <div className="panel-header intelligence-header">
                <div>
                  <h2 id="claims-heading">Intelligence</h2>
                  <span className="panel-meta">
                    {visibleClaims.length === claims.length
                      ? claims.length
                      : `${visibleClaims.length} van ${claims.length}`}{' '}
                    {claims.length === 1 ? 'controlepunt' : 'controlepunten'}
                    {current?.analysis_status === 'completed' && ' · Analyse klaar'}
                  </span>
                  <p className="claims-guidance">AI stelt controles voor. Jij beoordeelt.</p>
                </div>
                <select
                  aria-label="Claims filteren"
                  ref={filterControl}
                  value={filter}
                  onChange={(event) => {
                    const nextFilter = filters.find(([key]) => key === event.target.value)?.[0];
                    if (!nextFilter) return;
                    ++selectionSequence.current;
                    setExtendingClaim(null);
                    setFilter(nextFilter);
                  }}
                >
                  {filters.map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
              {(canStartAnalysis ||
                analyzing ||
                current?.analysis_status === 'failed' ||
                (current?.analysis_status === 'completed' && !hasSuggestions)) && (
                <div className="analysis-state">
                  {analyzing && (
                    <p className="analysis-note" role="status">
                      <span className="spinner" aria-hidden="true" />
                      {current.analysis_status === 'queued'
                        ? 'Analyse staat in de wachtrij…'
                        : current.analysis_provider === 'ollama'
                          ? 'AI analyseert het transcript…'
                          : 'Herkenningsregels worden toegepast…'}
                    </p>
                  )}
                  {current?.analysis_status === 'failed' && (
                    <p className="analysis-note warning" role="alert">
                      Analyse mislukt. {current.analysis_error}
                    </p>
                  )}
                  {current?.analysis_status === 'completed' && !hasSuggestions && (
                    <p className="analysis-note" role="status">
                      Geen voorstellen gevonden
                    </p>
                  )}
                  {canStartAnalysis && (
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={suggestingFor === recordId}
                      onClick={() => void requestAnalysis()}
                    >
                      {current.analysis_status === 'failed'
                        ? 'Opnieuw proberen'
                        : 'Analyse starten'}
                    </button>
                  )}
                </div>
              )}
              {claims.length > 0 && (
                <ul
                  className="claim-list"
                  aria-label="Controlepunten"
                  hidden={!visibleClaims.length}
                >
                  {claims.map((claim, index) => (
                    <li key={claim.id} hidden={!visibleClaims.includes(claim)}>
                      <ClaimCard
                        claim={claim}
                        index={index}
                        timestamp={timestamp(claim)}
                        hidden={claim.id !== selectedClaim?.id}
                        researchSupported={health?.research_supported === true}
                        onToggle={() => {
                          if (claim.id === selectedClaim?.id) {
                            ++selectionSequence.current;
                            setExtendingClaim(null);
                            setActiveClaim('');
                          } else {
                            showClaim(claim.id);
                          }
                        }}
                        newInView={newRecording === recordId || newClaims.includes(claim.id)}
                        pendingStatus={pendingStatuses[claim.id]}
                        onShowPassage={() => showPassage(claim.id, claim.segment_id)}
                        onExtendContext={() => {
                          setExtendingClaim(claim.id);
                          showPassage(claim.id, claim.segment_id);
                        }}
                        onChangeStatus={changeClaimStatus}
                        refresh={refreshView}
                        onError={failView}
                      />
                    </li>
                  ))}
                </ul>
              )}
              {!visibleClaims.length && (
                <div className="empty-state claims-empty">
                  <h3>{claims.length ? 'Geen claims in dit filter' : 'Nog geen claims'}</h3>
                  <p>
                    {claims.length
                      ? 'Kies Alle claims om het volledige overzicht te zien.'
                      : current?.status === 'ready'
                        ? 'Markeer tekst in het transcript om een controlepunt toe te voegen.'
                        : 'Controlepunten verschijnen na transcriptie en analyse.'}
                  </p>
                </div>
              )}
            </section>
          </div>
          <footer className="workspace-footer">
            <span>Audio en transcript worden lokaal opgeslagen.</span>
            <span>
              {health?.suggestion_provider === 'ollama'
                ? `Ollama · ${health.ollama_model}`
                : health
                  ? 'Suggesties via herkenningsregels'
                  : ''}
            </span>
          </footer>
        </section>
      </main>
    </>
  );
}
