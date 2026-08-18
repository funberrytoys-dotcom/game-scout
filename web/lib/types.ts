/**
 * Типы строк, которые отдаёт БД.
 *
 * Пишутся руками только до первого прогона. Как только миграции применены,
 * заменить на сгенерированные:
 *   npx supabase gen types typescript --project-id <id> > lib/database.types.ts
 */

export type MechanicStatus =
  | "new"
  | "watch"
  | "rising"
  | "strong"
  | "hot"
  | "declining"
  | "dead";

export type DecisionKind = "ignore" | "watch" | "research" | "prototype";

export type PredictionOutcome = "pending" | "correct" | "wrong" | "unresolvable";

export interface RadarRow {
  id: number;
  date: string;
  rank: number;
  title: string;
  opportunity_score: number;
  trend_score: number | null;
  demand_score: number | null;
  buildability_score: number | null;
  clone_score: number | null;
  competition_score: number | null;
  suggested_decision: DecisionKind;
  reasoning: string;
  concept: string | null;
  concept_pitch: string | null;
  evidence: Record<string, unknown>;
  taxonomy_slug: string | null;
  taxonomy_label: string | null;
  mechanic_status: MechanicStatus | null;
  core_loop: string | null;
  abstract_pattern: string | null;
  concepts: CloneConcept[] | null;
  prototype_days_min: number | null;
  prototype_days_max: number | null;
  user_decision: DecisionKind | null;
  user_note: string | null;
  user_decided_at: string | null;
}

export interface CloneConcept {
  title: string;
  pitch: string;
  theme_slug?: string;
  why_different: string;
  prototype_days: string;
}

export interface GameRow {
  game_id: number;
  steam_appid: number;
  name: string;
  url: string | null;
  header_image: string | null;
  release_date: string | null;
  price_cents: number | null;
  steam_tags: string[];
  date: string;
  velocity_24h: number | null;
  velocity_7d: number | null;
  acceleration: number | null;
  velocity_pct: number | null;
  days_since_release: number | null;
  is_anomaly: boolean;
  anomaly_reason: string | null;
  solo_score: number | null;
  reviews_total: number | null;
  positive_percent: number | null;
  followers: number | null;
  ai_disclosure: string | null;
  build_score: number | null;
  solo_fit_score: number | null;
  trend_score: number | null;
  short_desc: string | null;
  developer: string | null;
}

export interface MechanicBoardRow {
  taxonomy_id: number;
  slug: string;
  label: string;
  kind: string;
  build_prior: number | null;
  date: string;
  trend_score: number | null;
  status: MechanicStatus;
  steam_score: number | null;
  reddit_score: number | null;
  google_score: number | null;
  competition_score: number | null;
  steam_games_n: number;
  reddit_mentions: number;
  reddit_demand_n: number;
  is_significant: boolean;
  trend_score_7d_ago: number | null;
  trend_delta_7d: number | null;
  saturation: number | null;
  releases_90d: number | null;
}

export interface MechanicHistoryRow {
  slug: string;
  label: string;
  date: string;
  trend_score: number | null;
  steam_score: number | null;
  reddit_score: number | null;
  google_score: number | null;
  competition_score: number | null;
  reddit_mentions: number;
  steam_games_n: number;
  status: MechanicStatus;
  is_significant: boolean;
}

export interface PredictionRow {
  id: number;
  slug: string;
  label: string;
  made_on: string;
  horizon_days: number;
  resolve_on: string;
  claim: string;
  observable: Record<string, unknown>;
  score_at_making: number | null;
  outcome: PredictionOutcome;
  observed_value: Record<string, unknown> | null;
  resolved_at: string | null;
}

export interface PipelineRunRow {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: "running" | "ok" | "failed";
  stage_stats: Record<string, unknown>;
  llm_cost_usd: number | null;
  error: string | null;
}
