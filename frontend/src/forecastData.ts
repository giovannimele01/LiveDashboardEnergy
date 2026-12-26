/** Data preparation for the forecast page: no metric is computed here, only reshaped. */
import type {
  Check,
  DailyScore,
  Detection,
  ForecastPoint,
  MlRun,
  ModelsResponse,
  TrueDrift,
} from "./api/client";
import { formatPercent } from "./format";

export type Page = "dashboard" | "forecast";

export function pageFromHash(hash: string): Page {
  return hash.replace(/^#\/?/, "") === "previsione" ? "forecast" : "dashboard";
}

export const PAGE_HASH: Record<Page, string> = { dashboard: "#dashboard", forecast: "#previsione" };

// ---- Dates: the API speaks UTC timestamps and local (Europe/Rome) days ------------------

const romeParts = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Rome",
  hourCycle: "h23",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

/** Offset of Rome from UTC at `ms`, in ms. */
function romeOffset(ms: number): number {
  const p = Object.fromEntries(romeParts.formatToParts(new Date(ms)).map((x) => [x.type, x.value]));
  const asUtc = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute);
  return asUtc - Math.floor(ms / 60_000) * 60_000;
}

/** UTC ms of midnight in Rome of the local day "YYYY-MM-DD". */
export function romeMidnight(day: string): number {
  const [y, m, d] = day.split("-").map(Number);
  const guess = Date.UTC(y, m - 1, d);
  const first = guess - romeOffset(guess);
  return guess - romeOffset(first);
}

/** The local (Rome) day "YYYY-MM-DD" of the instant `ms`. */
export function romeDay(ms: number): string {
  const p = Object.fromEntries(romeParts.formatToParts(new Date(ms)).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}`;
}

/** The local day "YYYY-MM-DD" after `day`. */
export function nextDay(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + 1)).toISOString().slice(0, 10);
}

// ---- Load chart ---------------------------------------------------------------------------

export interface LoadRow {
  t: number;
  actual: number | null;
  forecast: number | null;
  naive: number | null;
  /** The benchmark was published in place of the model (missing or bad inputs). */
  fallback: boolean;
  degraded: boolean;
}

export function loadRows(points: ForecastPoint[]): LoadRow[] {
  return points.map((p) => ({
    t: Date.parse(p.ts),
    actual: p.actual_mw,
    forecast: p.forecast_mw,
    naive: p.naive_mw,
    fallback: p.kind === "fallback",
    degraded: p.degraded,
  }));
}

const HOUR_MS = 3_600_000;

/** Periods to highlight: consecutive hours published with the benchmark (fallback) or with
 * degraded inputs, as [x1, x2) ranges. */
export function flaggedRanges(rows: LoadRow[]): { x1: number; x2: number; fallback: boolean }[] {
  const ranges: { x1: number; x2: number; fallback: boolean }[] = [];
  for (const r of rows) {
    if (!r.fallback && !r.degraded) continue;
    const last = ranges[ranges.length - 1];
    if (last && last.x2 === r.t && last.fallback === r.fallback) last.x2 = r.t + HOUR_MS;
    else ranges.push({ x1: r.t, x2: r.t + HOUR_MS, fallback: r.fallback });
  }
  return ranges;
}

/** Local midnights inside [from, to]: the day ticks of a time axis. */
export function dayTicks(from: number, to: number): number[] {
  const ticks: number[] = [];
  let day = romeDay(from);
  for (let t = romeMidnight(day); t <= to; t = romeMidnight(day)) {
    if (t >= from) ticks.push(t);
    day = nextDay(day);
  }
  return ticks;
}

// ---- Daily scores -------------------------------------------------------------------------

export interface ScoreRow {
  t: number;
  day: string;
  mape: number | null;
  naiveMape: number | null;
  /** Skills in % (the API gives fractions). */
  skill7: number | null;
  skill28: number | null;
}

const pct = (v: number | null) => (v === null ? null : v * 100);

export function scoreRows(scores: DailyScore[]): ScoreRow[] {
  return scores.map((s) => ({
    t: romeMidnight(s.target_day),
    day: s.target_day,
    mape: s.mape,
    naiveMape: s.naive_mape,
    skill7: pct(s.skill_7d),
    skill28: s.days_28d >= 14 ? pct(s.skill_28d) : null,
  }));
}

/** Round ticks every 20 points covering the values and at least [low, high]. */
export function percentTicks(values: (number | null)[], low: number, high: number): number[] {
  const known = values.filter((v): v is number => v !== null && Number.isFinite(v));
  const min = Math.floor(Math.min(low, ...known) / 20) * 20;
  const max = Math.ceil(Math.max(high, ...known) / 20) * 20;
  const ticks: number[] = [];
  for (let t = min; t <= max; t += 20) ticks.push(t);
  return ticks;
}

// ---- True drifts (optional view) ----------------------------------------------------------

export interface Onset {
  x: number;
  family: string;
  subtype: string;
  /** False when another marker is too close: its label would overlap. */
  labeled: boolean;
}

const LABEL_GAP_MS = 3 * 86_400_000;

/** Families of drift that change the load (supply drifts do not: no alarm expected). */
export const LOAD_DRIFT_FAMILIES = ["concept", "covariate", "forecast"];

/** Start of every load drift inside [from, to): a drift lasts weeks, its onset is the event. */
export function driftOnsets(drifts: TrueDrift[], from: number, to: number): Onset[] {
  let lastLabel = -Infinity;
  return drifts
    .filter((d) => LOAD_DRIFT_FAMILIES.includes(d.family))
    .map((d) => ({ x: romeMidnight(d.start), family: d.family, subtype: d.subtype }))
    .filter((o) => o.x >= from && o.x < to)
    .sort((a, b) => a.x - b.x)
    .map((o) => {
      const labeled = o.x - lastLabel >= LABEL_GAP_MS;
      if (labeled) lastLabel = o.x;
      return { ...o, labeled };
    });
}

/** Family of the true drift each alarm is attributed to ("" = false alarm). */
export function alarmExplanations(detection: Detection | undefined): Map<string, string> {
  const map = new Map<string, string>();
  for (const a of detection?.alarms ?? []) map.set(`${a.day}|${a.name}`, a.explained_by ?? "");
  return map;
}

// ---- Monitoring checks --------------------------------------------------------------------

export const CHECK_ORDER = [
  "skill_28d",
  "page_hinkley",
  "ks_temp_fc",
  "ks_temp_err",
  "ks_load_rel_d1",
  "input_quality",
];

/** The latest value of every check, in a fixed order. */
export function latestChecks(checks: Check[]): Check[] {
  const latest = new Map<string, Check>();
  for (const c of checks) {
    const seen = latest.get(c.name);
    if (!seen || c.day > seen.day) latest.set(c.name, c);
  }
  const rank = (name: string) => {
    const i = CHECK_ORDER.indexOf(name);
    return i < 0 ? CHECK_ORDER.length : i;
  };
  return [...latest.values()].sort((a, b) => rank(a.name) - rank(b.name));
}

/** Value of a check in its unit: skill in %, fallback hours, KS and Page-Hinkley statistics. */
export function formatCheckValue(name: string, value: number | null): string {
  if (value === null) return "—";
  if (name === "skill_28d") return formatPercent(value * 100, 1);
  if (name === "input_quality") return `${value} ore`;
  return value.toLocaleString("it-IT", { maximumFractionDigits: 2 });
}

// ---- Model versions -----------------------------------------------------------------------

export interface VersionRow {
  version: string;
  createdAt: string;
  reason: string;
  /** promoted | rejected | initial */
  status: string;
  champion: boolean;
  /** MAPE of the version on its evaluation (backfill for the first one, challenge after). */
  mape: number | null;
  /** MAPE of the published forecasts on the same days (challengers only). */
  publishedMape: number | null;
}

export function versionRows(models: ModelsResponse): VersionRow[] {
  return [...models.versions]
    .sort((a, b) => Number(b.version) - Number(a.version))
    .map((v) => ({
      version: v.version,
      createdAt: v.created_at,
      reason: v.tags.reason ?? "",
      status: v.tags.status ?? (v.tags.reason === "initial" ? "initial" : ""),
      champion: v.version === models.champion,
      mape: v.metrics.challenger_mape ?? v.metrics.mape ?? null,
      publishedMape: v.metrics.published_mape ?? null,
    }));
}

/** Local day until which automatic promotions are paused by a manual rollback, if any. */
export function promotionsPausedUntil(runs: MlRun[], today: string | null): string | null {
  const rollback = runs.find((r) => r.kind === "rollback" && r.status === "success");
  const until = rollback?.details?.pause_until;
  if (typeof until !== "string") return null;
  return today === null || until > today ? until : null;
}

/** The latest successful live forecast. */
export function lastForecast(runs: MlRun[]): MlRun | undefined {
  return runs.find((r) => r.kind === "forecast" && r.status === "success");
}

// ---- Labels -------------------------------------------------------------------------------

const CHECKS: Record<string, string> = {
  skill_28d: "Skill a 28 giorni",
  page_hinkley: "Page-Hinkley sull'errore",
  ks_temp_fc: "KS temperatura prevista",
  ks_temp_err: "KS errore della previsione meteo",
  ks_load_rel_d1: "KS carico del giorno prima",
  input_quality: "Qualità degli input",
};

export function describeCheck(name: string): string {
  return CHECKS[name] ?? name;
}

const REASONS: Record<string, string> = {
  initial: "primo addestramento",
  weekly: "riaddestramento settimanale",
  page_hinkley: "allarme Page-Hinkley",
  skill_28d: "allarme skill",
  manual: "rollback manuale",
};

export function describeReason(reason: string): string {
  return REASONS[reason] ?? reason;
}

const SHORT_FAMILIES: Record<string, string> = {
  concept: "concept",
  covariate: "temperatura",
  forecast: "meteo",
};

/** Short label of a drift marker on a chart. */
export function shortDriftFamily(family: string): string {
  return SHORT_FAMILIES[family] ?? family;
}

const FAMILIES: Record<string, string> = {
  concept: "concept (relazione carico-meteo)",
  covariate: "covariate (temperatura)",
  forecast: "previsioni meteo",
  supply: "offerta rinnovabile",
};

export function describeDriftFamily(family: string): string {
  return FAMILIES[family] ?? family;
}

const STEPS: Record<string, string> = {
  training: "Primo addestramento del modello",
  backfill: "Storico delle previsioni",
  retraining: "Riaddestramento: valutazione del challenger",
};

export function describeMlStep(step: string): string {
  return STEPS[step] ?? step;
}
