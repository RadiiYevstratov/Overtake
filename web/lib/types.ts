/** Response shapes mirroring `overtake/routes/schemas.py`. */

export type Plan = "free" | "pro";
export type Variance = "seek" | "suppress" | "neutral";

export interface Manager {
  entry_id: number;
  player_name: string;
  team_name: string;
  rank: number | null;
  last_rank: number | null;
  total: number;
  event_total: number | null;
}

export interface Odds {
  entry_id: number;
  p_above: number;
  gap_now: number;
  gap_p10: number;
  gap_p50: number;
  gap_p90: number;
  catchable: boolean;
  /**
   * Extra points per gameweek beyond your projected score that would make
   * finishing above this rival a coin flip. 0 when you are already favourite;
   * null when no gameweeks remain.
   */
  points_per_gw_needed: number | null;
  variance: Variance;
}

export interface Provenance {
  n_sims: number;
  seed: number;
  model_version: string;
  projection_mae: number | null;
  projection_gameweeks: number;
  computed_at: string | null;
  /** Identifies the run: the seed repeats on every run, this does not. */
  run_id?: string | null;
  /** False for a first-visit run built before rivals' history was read. */
  history_complete?: boolean;
}

export interface Freshness {
  league_synced_at: string | null;
  simulation_computed_at: string | null;
  is_stale: boolean;
  fpl_api_ok: boolean;
  /** False when the standings moved after these odds were simulated. */
  odds_match_standings?: boolean;
}

export interface LeagueBoardRow {
  manager: Manager;
  is_you: boolean;
  p_win: number;
  expected_total: number;
  odds_vs_you: Odds | null;
}

export interface LeagueBoard {
  league: { id: number; name: string; size: number | null; type: string };
  /** The gameweek the standings and the simulation start from. */
  gameweek: number;
  deadline_utc: string | null;
  /** The gameweek whose deadline `deadline_utc` is. */
  deadline_gameweek?: number | null;
  rows: LeagueBoardRow[];
  you: number | null;
  catchable_count: number | null;
  rivals_above?: number | null;
  rivals_above_without_odds?: number | null;
  total_rivals: number;
  freshness: Freshness;
  provenance: Provenance;
}

export interface Differential {
  player_id: number;
  name: string;
  team: string;
  position: string;
  price: number;
  ep_remaining: number;
}

export interface RivalProfile {
  archetype: string;
  label: string;
  blurb: string;
  hit_rate: number;
  transfers_per_gw: number;
  template_score: number;
  reactivity: number;
  bench_waste: number;
  gameweeks_observed: number;
  is_provisional: boolean;
}

export interface Move {
  key: string;
  label: string;
  kind: "captain" | "transfer";
  p_above_before: number;
  p_above_after: number;
  delta: number;
  cost: number;
  downside_p10: number;
}

export interface Dossier {
  league: { id: number; name: string };
  you: Manager;
  rival: Manager;
  gameweek: number;
  deadline_utc: string | null;
  deadline_gameweek?: number | null;
  odds: Odds;
  gameweeks_left: number;
  their_differentials: Differential[];
  your_differentials: Differential[];
  net_differential_swing: number;
  profile: RivalProfile;
  move: Move | null;
  narrative: Record<string, unknown> | null;
  locked: boolean;
  lock_reason: string | null;
  provenance: Provenance;
  /** Anything but "full" carries the headline odds only; the analysis is never sent. */
  access: "full" | "choose" | "locked" | "signed_out";
}

export interface Limits {
  leagues: number | null;
  dossiers_per_season: number | null;
  gaffer_messages_per_day: number | null;
  gaffer_messages_per_month: number | null;
  scenarios_per_gameweek: number | null;
  brief_regenerations_per_gameweek: number | null;
  deadline_brief: boolean;
  simulator: boolean;
  chip_planner: boolean;
  ask_the_gaffer: boolean;
}

export interface Me {
  user: {
    id: string;
    email: string;
    display_name: string | null;
    fpl_entry_id: number | null;
    age_band: string;
    marketing_opt_in: boolean;
    analytics_consent: boolean;
    created_at: string;
  };
  plan: {
    plan: Plan;
    label: string;
    status: string;
    is_pro: boolean;
    in_grace_period: boolean;
    cancel_at_period_end: boolean;
    current_period_end: string | null;
    season_pass_ends_at: string | null;
    source: string;
  };
  limits: Limits;
  usage: Record<string, number>;
  /** The rival(s) a free account has chosen to see in full this season. */
  free_rivals: { league_id: number; entry_id: number }[];
  csrf_token: string | null;
}

export interface BriefContent {
  headline: string;
  primary_move: { summary: string; reasoning: string; cited_numbers: string[] };
  risk: string;
  do_nothing_case: string;
  confidence: "high" | "medium" | "low";
  generated_by?: string;
  note?: string;
}

export interface Brief {
  gameweek: number;
  content: BriefContent;
  is_fallback: boolean;
  generated_at: string;
  simulation_id: string | null;
  provenance: Provenance;
  regenerations_used: number;
  regenerations_allowed: number;
  /** False while no AI writer is configured: the template reads the same every time. */
  can_regenerate: boolean;
}

export interface TrackedLeague {
  league_id: number;
  name: string;
  is_primary: boolean;
  tracked: boolean;
}

export interface LaunchOffer {
  /** False when there is no code, or its places are gone. Nothing is shown then. */
  active: boolean;
  code: string;
  remaining: number | null;
  total: number | null;
}

export interface GafferTurn {
  role: "user" | "assistant";
  content: string;
}

export interface GafferConversation {
  messages: GafferTurn[];
  /** Null where the plan sets no daily limit. */
  remaining_today: number | null;
  allowed_today: number | null;
}

export interface GafferAnswer {
  gameweek: number;
  answer: string;
  refused: boolean;
  /** The writer could not answer; this did not use a question. */
  is_fallback: boolean;
  remaining_today: number | null;
}

export interface SeasonMeta {
  season: string;
  current_gameweek: number | null;
  next_gameweek: number | null;
  next_deadline_utc: string | null;
  players_tracked: number;
  /** FPL's own count of managers this season. Null before the first ingest. */
  fpl_managers: number | null;
  accuracy: {
    mae: number | null;
    rmse?: number;
    gameweeks: number;
    model_version: string;
    per_gameweek?: { gameweek: number; mae: number; n: number }[];
  };
  simulations: { n_sims: number; seed: number };
}

export interface SquadPlayer {
  player_id: number;
  name: string;
  team: string;
  position: string;
  price: number;
  is_starter: boolean;
  is_captain: boolean;
  is_vice_captain: boolean;
  projected_points: number;
  start_probability: number;
  status: string;
  news: string | null;
}

export interface Squad {
  entry_id: number;
  gameweek: number;
  is_locked: boolean;
  players: SquadPlayer[];
  bank: number | null;
  team_value: number | null;
  /** This gameweek's scenarios so far, as counted by the server. */
  scenarios_used: number;
  /** null means unlimited. */
  scenarios_allowed: number | null;
}

export interface ScenarioResult {
  baseline: Record<string, number>;
  scenarios: {
    key: string;
    label: string;
    p_above: Record<string, number>;
    delta: Record<string, number>;
  }[];
  provenance: Provenance;
  scenarios_used: number | null;
}

export interface PlayerPage {
  player: {
    id: number;
    slug: string;
    name: string;
    full_name: string;
    team: string | null;
    team_short: string | null;
    team_slug: string | null;
    position: string;
    price: number;
    status: string;
    news: string | null;
    selected_by_percent: number;
    total_points: number;
    minutes: number;
    is_set_piece_taker: boolean;
  };
  projection: {
    horizon: number[];
    per_gameweek: { gameweek: number; mu: number; p_start: number }[];
    expected_points_next_6: number;
    start_probability: number | null;
  };
  history: {
    gameweek: number;
    points: number;
    minutes: number;
    goals: number;
    assists: number;
    bonus: number;
  }[];
  fixtures: {
    gameweek: number | null;
    opponent: string | null;
    is_home: boolean;
    difficulty: number | null;
    kickoff_utc: string | null;
  }[];
  /** Same position, comparable price; sent with the player, never fetched apart. */
  comparisons?: { slug: string; name: string; price: number }[];
  accuracy: SeasonMeta["accuracy"];
}

export interface GameweekPage {
  gameweek: {
    id: number;
    name: string;
    deadline_utc: string;
    is_current: boolean;
    is_finished: boolean;
    status?: "finished" | "in_progress" | "upcoming";
    /** Null until the gameweek is finished: FPL reports 0 before anyone plays. */
    average_score: number | null;
  };
  fixtures: {
    home: string | null;
    away: string | null;
    kickoff_utc: string | null;
    home_difficulty: number | null;
    away_difficulty: number | null;
    finished: boolean;
    status?: "finished" | "live" | "upcoming" | "unscheduled";
    score: string | null;
  }[];
  top_projected: ProjectedPlayer[];
  differentials: ProjectedPlayer[];
  captain_picks: ProjectedPlayer[];
  accuracy: SeasonMeta["accuracy"];
}

export interface ComparedPlayer {
  slug: string;
  name: string;
  team: string | null;
  team_short: string | null;
  position: string;
  price: number;
  status: string;
  news: string | null;
  selected_by_percent: number;
  total_points: number;
  minutes: number;
  is_set_piece_taker: boolean;
  expected_points_next_6: number;
  start_probability: number | null;
  per_gameweek: { gameweek: number; mu: number }[];
}

export interface PlayerComparison {
  a: ComparedPlayer;
  b: ComparedPlayer;
  horizon: number[];
  points_delta: number;
  ownership_delta: number;
  verdict: "a" | "b" | "too_close";
  differential_pick: string;
  same_position: boolean;
  accuracy: SeasonMeta["accuracy"];
}

export interface ProjectedPlayer {
  slug: string;
  name: string;
  team_short: string | null;
  position: string;
  price: number;
  projected_points: number;
  selected_by_percent: number;
}

/** The GO/NO-GO scorecard. Admin only; see /app/funnel. */
export interface FunnelThreshold {
  go: number;
  no_go: number;
  value: number | null;
}

export interface FunnelSource {
  source: string;
  visitors: number;
  league_board_viewed: number;
  signup_completed: number;
  checkout_completed: number;
}

export interface FunnelReport {
  window_days: number;
  counts: Record<string, { events: number; uniques: number }>;
  thresholds: {
    aha_rate: FunnelThreshold;
    share_rate: FunnelThreshold;
    paywall_click_through: FunnelThreshold;
    paid_conversion: FunnelThreshold;
  };
  funnel: {
    league_board_viewed: number;
    dossier_viewed: number;
    aha_reached: number;
    signup_completed: number;
    paywall_shown: number;
    checkout_started: number;
    checkout_completed: number;
  };
  /** Events made by admin or exempt accounts, and by any browser that signed in as one. */
  internal: {
    hidden_events: number;
    browsers: number;
    included: boolean;
  };
  by_source: FunnelSource[];
}

/** What each plan costs today; the season pass moves with the gameweeks left. */
export type PlanPrices = {
  monthly: { amount: number; currency: string } | null;
  season: {
    amount: number;
    full_amount: number;
    currency: string;
    prorated: boolean;
    gameweeks_left: number;
    gameweeks_total: number;
  } | null;
};
