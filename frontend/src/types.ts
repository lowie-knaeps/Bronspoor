export interface Segment {
  id: string;
  recording_id: string;
  start: number;
  end: number;
  text: string;
}
export interface Source {
  metadata?: {
    authors: string[];
    publication: string | null;
    year: number | null;
    organization: string | null;
    source_type: string | null;
    original_url: string | null;
    search_url?: string | null;
    doi: string | null;
    title_terms: string[];
    abstract_terms: string[];
    relevance?: {
      score: number;
      signals: {
        kind: 'subject' | 'term' | 'relation';
        field: 'title' | 'description';
        match: string;
      }[];
    } | null;
  };
  id: string;
  claim_id: string;
  title: string;
  url: string;
  excerpt: string;
  provider: string;
  query: string;
  retrieved_at: string;
  notes: string;
  provenance: string;
}
export interface ProviderSearchStats {
  provider: 'Wikipedia' | 'Crossref';
  query: string;
  requested: number;
  received: number | null;
  relevant: number | null;
  filtered: number | null;
  error: string | null;
}

export interface SearchResult {
  found: number;
  providers: ProviderSearchStats[];
  new_source_ids: string[];
}
export type ClaimStatus = 'open' | 'investigating' | 'reviewed' | 'dismissed';
export const claimStatuses: Record<ClaimStatus, string> = {
  open: 'Te onderzoeken',
  investigating: 'In onderzoek',
  reviewed: 'Afgerond',
  dismissed: 'Terzijde gelegd',
};
export const claimOrigins: Record<Claim['origin'], string> = {
  manual: 'Handmatig gemarkeerd',
  ollama: 'Door AI geselecteerd',
  heuristic: 'Herkenningsregel',
};
export type ClaimType = 'statistical' | 'historical' | 'scientific' | 'other';
export interface ClaimSpan {
  segment_id: string;
  start_char: number;
  end_char: number;
  quote: string;
}
export interface Claim extends ClaimSpan {
  id: string;
  recording_id: string;
  spans?: ClaimSpan[];
  text: string;
  reason: string;
  query: string;
  origin: 'manual' | 'heuristic' | 'ollama';
  claim_type?: ClaimType | null;
  status: ClaimStatus;
  notes: string;
  anchor_stale: boolean;
  sources: Source[];
}
export function claimSpans(claim: Claim): ClaimSpan[] {
  return claim.spans ?? [claim];
}
export interface RecordingSummary {
  id: string;
  name: string;
  status: 'queued' | 'transcribing' | 'ready' | 'failed';
  error: string | null;
  language: string | null;
  duration: number | null;
  created_at: string;
}
export interface RecordingDetail extends RecordingSummary {
  analysis_status: 'idle' | 'queued' | 'running' | 'completed' | 'failed';
  analysis_provider: Health['suggestion_provider'] | null;
  analysis_error: string | null;
  segments: Segment[];
  claims: Claim[];
}
export interface Health {
  status: string;
  suggestion_provider: 'ollama' | 'heuristic';
  ollama_model: string | null;
  whisper_model: string;
  research_supported?: boolean;
}
export interface Selection {
  spans: ClaimSpan[];
}
