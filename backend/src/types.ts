/**
 * Domain types. These mirror the SQLite schema exactly — a row type here that
 * drifts from schema.sql is a bug, so keep them side by side when changing
 * either one.
 */

export type RoleType = 'feature' | 'bugfix' | 'mixed';
export type TaskTier = 'small' | 'medium' | 'large';
export type Confidence = 'high' | 'medium' | 'low';
export type UploadStatus = 'received' | 'scored' | 'failed';
export type StageName = 'narrative' | 'merge' | 'decisions' | 'episode';
export type DecisionKind = 'genuine' | 'passive';
export type ViewerRole = 'leadership' | 'coach';

export const AXIS_KEYS = ['efficiency', 'direction', 'code_quality', 'user_focus', 'planning'] as const;
export type AxisKey = (typeof AXIS_KEYS)[number];
export type Axes = Record<AxisKey, number>;
/** Axes as read back from the database, where an unscored session has nulls. */
export type NullableAxes = Record<AxisKey, number | null>;

/** Weights behind overall_score. Stated here and in the scoring prompt. */
export const AXIS_WEIGHTS: Record<AxisKey, number> = {
  direction: 0.25,
  code_quality: 0.25,
  planning: 0.2,
  efficiency: 0.15,
  user_focus: 0.15,
};

// ------------------------------------------------------------------ db rows

export interface DeveloperRow {
  id: number;
  name: string;
  email: string;
  role_type: RoleType | null;
  created_at: string;
}

export interface ProjectRow {
  id: number;
  name: string;
  description: string | null;
}

export interface SessionRow {
  id: number;
  developer_id: number | null;
  project_id: number | null;
  session_date: string;
  task_tier: TaskTier | null;
  git_commit_ref: string | null;
  transcript_summary: string | null;
  created_at: string;
}

export interface ScoreRow extends NullableAxes {
  id: number;
  session_id: number | null;
  overall_score: number | null;
  confidence: Confidence | null;
  coaching_notes: string | null;
}

export interface UploadRow {
  id: number;
  developer_id: number | null;
  project_id: number | null;
  session_id: number | null;
  source_hash: string;
  collector_version: string | null;
  transcript_turns: number | null;
  lines_changed: number | null;
  status: UploadStatus;
  error: string | null;
  created_at: string;
}

export interface DecisionRow {
  id: number;
  session_id: number | null;
  kind: DecisionKind;
  category: string | null;
  summary: string;
  evidence: string | null;
}

export interface UserRow {
  id: number;
  email: string;
  display_name: string;
  viewer_role: ViewerRole;
  created_at: string;
}

export interface CredentialRow {
  id: number;
  user_id: number;
  credential_id: string;
  public_key: string;
  counter: number;
  transports: string | null;
  device_type: string | null;
  backed_up: number;
  created_at: string;
  last_used_at: string | null;
}

export interface ChallengeRow {
  id: number;
  email: string | null;
  challenge: string;
  kind: 'registration' | 'authentication';
  expires_at: number;
}

// ---------------------------------------------------------------- auth/session

export interface AuthUser {
  id: number;
  email: string;
  displayName: string;
  viewerRole: ViewerRole;
}

// ------------------------------------------------------ scoring pipeline shapes

export interface CoachingNote {
  point: string;
  why_it_matters?: string;
  next_time?: string;
}

export interface NarrativeOutput {
  task_summary: string;
  human_actions: Array<{ action: string; evidence: string }>;
  assistant_actions: Array<{ action: string; supervised: boolean }>;
  observations: string[];
  inferred_work_type: RoleType | 'unclear';
  evidence_quality: Confidence;
  /** Present only on stage-2 merged records. */
  span_notes?: string;
}

export interface ClassifiedDecision {
  kind: DecisionKind;
  category: string;
  summary: string;
  evidence: string;
}

export interface DecisionsOutput {
  decisions: ClassifiedDecision[];
  genuine_count: number;
  passive_count: number;
}

/**
 * Exactly what the `scores` table stores. The scoring pipeline produces more
 * than this (reasoning, standards verdicts), so the db layer asks only for the
 * columns it writes — that is what lets the seed script reuse it.
 */
export interface ScoreInput extends Axes {
  overall_score: number;
  confidence: Confidence;
  coaching_notes: CoachingNote[];
}

export interface EpisodeOutput extends ScoreInput {
  axis_reasoning: Record<AxisKey, string>;
  standards_adherence: Array<{
    standard: string;
    verdict: 'followed' | 'violated' | 'not_applicable' | 'no_evidence';
    evidence: string;
  }>;
}

/** What the pipeline needs to know about the episode it is scoring. */
export interface EpisodeMeta {
  roleType: RoleType;
  projectName: string;
  taskTier: TaskTier;
  developerName?: string;
}

export interface CollectedSession {
  transcript: string;
  git: GitMetadata;
  sessionDate?: string;
}

/** Whatever the collector managed to read from the repo. All optional by design. */
export interface GitMetadata {
  repo?: string;
  branch?: string;
  head?: string | null;
  commits?: Array<{ hash: string; date: string; subject: string }>;
  commit_count?: number;
  files_touched?: string[];
  files_touched_count?: number;
  lines_added?: number;
  lines_removed?: number;
  lines_changed?: number;
  window_days?: number;
  session_file?: string;
}

export interface StageResult<T> {
  output: T;
  usage: { input_tokens?: number; output_tokens?: number } | null;
  model: string;
}
