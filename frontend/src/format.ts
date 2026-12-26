const dateTime = new Intl.DateTimeFormat("it-IT", {
  timeZone: "Europe/Rome",
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

export function formatDateTime(iso: string | null | undefined): string {
  return iso ? dateTime.format(new Date(iso)) : "—";
}

/** 10 -> "10 s", 60 -> "1 min", 3600 -> "1 ora", 86400 -> "1 giorno". */
export function formatDuration(seconds: number): string {
  if (seconds % 86400 === 0) return seconds === 86400 ? "1 giorno" : `${seconds / 86400} giorni`;
  if (seconds % 3600 === 0) return seconds === 3600 ? "1 ora" : `${seconds / 3600} ore`;
  if (seconds % 60 === 0) return `${seconds / 60} min`;
  return `${seconds} s`;
}

/** How fast simulated time runs when one simulated hour takes `cadenceS` real seconds. */
export function describeCadence(cadenceS: number): string {
  const dayS = cadenceS * 24;
  if (cadenceS === 3600) return "Tempo reale: 1 ora simulata ogni ora";
  if (cadenceS === 1) return "Presentazione: 1 ora simulata al secondo · 1 giorno ogni 24 s";
  return `1 ora simulata ogni ${formatDuration(cadenceS)} · 1 giorno ogni ${formatDuration(dayS)}`;
}

export function formatValue(value: number | null, unit: string): string {
  if (value === null) return "—";
  const digits = unit === "MW" || Math.abs(value) >= 1000 ? 0 : unit === "°C" ? 1 : 2;
  return value.toLocaleString("it-IT", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

const DRIFT_SUBTYPES: Record<string, string> = {
  heat_wave: "ondata di caldo",
  cold_spell: "ondata di freddo",
  climate_shift: "cambio del clima medio",
  cooling_sensitivity: "cambia l'uso dei condizionatori",
  btm_pv: "più fotovoltaico sui tetti",
  load_level: "cambia il livello dei consumi",
  weekday_level: "cambia il profilo settimanale",
  degradation: "previsioni meteo meno precise",
  bias: "previsioni meteo sbilanciate",
  supply: "cambia l'offerta rinnovabile",
};

/** Human description of a drift event subtype. */
export function describeDriftSubtype(subtype: string): string {
  return DRIFT_SUBTYPES[subtype] ?? subtype;
}

const dayFormat = new Intl.DateTimeFormat("it-IT", {
  timeZone: "Europe/Rome",
  day: "2-digit",
  month: "2-digit",
});
const weekdayFormat = new Intl.DateTimeFormat("it-IT", {
  timeZone: "Europe/Rome",
  weekday: "short",
  day: "2-digit",
  month: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

/** Axis tick of a time chart: "12/02" (Rome). */
export function formatTick(ms: number): string {
  return dayFormat.format(new Date(ms));
}

/** Tooltip title of an hourly chart: "gio 12/02, 14:00" (Rome). */
export function formatHour(ms: number): string {
  return weekdayFormat.format(new Date(ms));
}

/** A local day "YYYY-MM-DD" as "12/02/2026". */
export function formatDay(day: string | null | undefined): string {
  if (!day) return "—";
  const [y, m, d] = day.split("-");
  return `${d}/${m}/${y}`;
}

/** 6.1734 -> "6,17%"; null -> "—". */
export function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "—";
  return `${value.toLocaleString("it-IT", { minimumFractionDigits: digits, maximumFractionDigits: digits })}%`;
}
