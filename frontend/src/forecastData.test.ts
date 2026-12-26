import { describe, expect, it } from "vitest";

import type { Check, DailyScore, MlRun, ModelsResponse, TrueDrift } from "./api/client";
import {
  alarmExplanations,
  dayTicks,
  driftOnsets,
  flaggedRanges,
  formatCheckValue,
  latestChecks,
  loadRows,
  pageFromHash,
  percentTicks,
  promotionsPausedUntil,
  romeDay,
  romeMidnight,
  scoreRows,
  versionRows,
} from "./forecastData";

const HOUR = 3_600_000;

describe("pageFromHash", () => {
  it("opens the forecast page only on #previsione", () => {
    expect(pageFromHash("#previsione")).toBe("forecast");
    expect(pageFromHash("#/previsione")).toBe("forecast");
    expect(pageFromHash("")).toBe("dashboard");
    expect(pageFromHash("#altro")).toBe("dashboard");
  });
});

describe("Rome days", () => {
  it("finds local midnight in winter and summer time", () => {
    expect(new Date(romeMidnight("2026-01-15")).toISOString()).toBe("2026-01-14T23:00:00.000Z");
    expect(new Date(romeMidnight("2026-07-15")).toISOString()).toBe("2026-07-14T22:00:00.000Z");
    // The day DST starts (29 March 2026) begins at 23:00 UTC of the day before.
    expect(new Date(romeMidnight("2026-03-29")).toISOString()).toBe("2026-03-28T23:00:00.000Z");
  });

  it("gives the local day of an instant", () => {
    expect(romeDay(Date.parse("2026-01-14T23:30:00Z"))).toBe("2026-01-15");
    expect(romeDay(Date.parse("2026-01-14T22:30:00Z"))).toBe("2026-01-14");
  });

  it("puts a tick on every local midnight, also across DST", () => {
    const ticks = dayTicks(romeMidnight("2026-03-28"), romeMidnight("2026-03-31"));
    expect(ticks.map(romeDay)).toEqual(["2026-03-28", "2026-03-29", "2026-03-30", "2026-03-31"]);
    expect(ticks[2] - ticks[1]).toBe(23 * HOUR); // the short day
  });
});

describe("loadRows and flaggedRanges", () => {
  const point = (ts: string, kind: string, degraded = false) => ({
    ts,
    actual_mw: 30000,
    forecast_mw: 31000,
    naive_mw: 29000,
    model: "1",
    kind,
    degraded,
    quality_notes: null,
    issued_at: ts,
  });

  it("merges consecutive flagged hours into ranges", () => {
    const rows = loadRows([
      point("2026-02-01T00:00:00Z", "live"),
      point("2026-02-01T01:00:00Z", "fallback"),
      point("2026-02-01T02:00:00Z", "fallback"),
      point("2026-02-01T03:00:00Z", "live", true),
      point("2026-02-01T04:00:00Z", "live"),
    ]);
    expect(rows[1]).toMatchObject({ fallback: true, forecast: 31000 });
    const start = Date.parse("2026-02-01T01:00:00Z");
    expect(flaggedRanges(rows)).toEqual([
      { x1: start, x2: start + 2 * HOUR, fallback: true },
      { x1: start + 2 * HOUR, x2: start + 3 * HOUR, fallback: false },
    ]);
  });
});

describe("scoreRows", () => {
  it("turns skills into % and hides the 28-day skill until 14 days are scored", () => {
    const score = (day: string, days28: number): DailyScore => ({
      target_day: day,
      model: "1",
      hours: 24,
      mape: 6.2,
      naive_mape: 9.1,
      mae_mw: 1800,
      peak_error: 5,
      skill: 0.32,
      mape_7d: 6,
      naive_mape_7d: 9,
      skill_7d: 0.333,
      days_7d: 7,
      mape_28d: 6,
      naive_mape_28d: 9,
      skill_28d: 0.35,
      days_28d: days28,
    });
    const rows = scoreRows([score("2026-02-01", 10), score("2026-02-02", 14)]);
    expect(rows[0].t).toBe(romeMidnight("2026-02-01"));
    expect(rows[0].skill7).toBeCloseTo(33.3);
    expect(rows[0].skill28).toBeNull();
    expect(rows[1].skill28).toBeCloseTo(35);
  });
});

describe("percentTicks", () => {
  it("covers the values with round ticks, at least the given range", () => {
    expect(percentTicks([12, null, 35], 0, 50)).toEqual([0, 20, 40, 60]);
    expect(percentTicks([-63, 41], 0, 50)).toEqual([-80, -60, -40, -20, 0, 20, 40, 60]);
    expect(percentTicks([], 0, 50)).toEqual([0, 20, 40, 60]);
  });
});

describe("driftOnsets", () => {
  const drift = (family: string, start: string): TrueDrift => ({
    family,
    subtype: "load_level",
    start,
    end: start,
    detected: false,
    detected_by: null,
    delay_days: null,
  });

  it("marks the start of the load drifts inside the chart", () => {
    const from = romeMidnight("2026-02-01");
    const to = romeMidnight("2026-02-15");
    const onsets = driftOnsets(
      [
        drift("concept", "2026-02-03"),
        drift("supply", "2026-02-05"), // does not change the load
        drift("covariate", "2026-01-20"), // before the chart
        drift("forecast", "2026-02-14"),
      ],
      from,
      to,
    );
    expect(onsets.map((o) => [o.family, romeDay(o.x)])).toEqual([
      ["concept", "2026-02-03"],
      ["forecast", "2026-02-14"],
    ]);
  });

  it("labels only the markers far enough from the previous label", () => {
    const onsets = driftOnsets(
      [drift("concept", "2026-02-03"), drift("covariate", "2026-02-03"), drift("forecast", "2026-02-07")],
      romeMidnight("2026-02-01"),
      romeMidnight("2026-02-15"),
    );
    expect(onsets.map((o) => o.labeled)).toEqual([true, false, true]);
  });
});

describe("alarmExplanations", () => {
  it("maps each alarm to its drift family, false alarms to an empty string", () => {
    const map = alarmExplanations({
      first: "2026-01-01",
      last: "2026-02-01",
      families: [],
      drifts: [],
      alarms: [
        { day: "2026-01-10", name: "page_hinkley", explained_by: "concept" },
        { day: "2026-01-20", name: "skill_28d", explained_by: null },
      ],
      false_alarms: 1,
      supply_drifts: 0,
    });
    expect(map.get("2026-01-10|page_hinkley")).toBe("concept");
    expect(map.get("2026-01-20|skill_28d")).toBe("");
    expect(alarmExplanations(undefined).size).toBe(0);
  });
});

describe("latestChecks and formatCheckValue", () => {
  const check = (day: string, name: string, value: number): Check => ({
    day,
    name,
    family: "data_drift",
    value,
    threshold: 0.5,
    alert: false,
    raised: false,
    details: null,
  });

  it("keeps the latest value of every check, in a fixed order", () => {
    const latest = latestChecks([
      check("2026-02-02", "ks_temp_fc", 0.2),
      check("2026-02-03", "skill_28d", 0.4),
      check("2026-02-03", "ks_temp_fc", 0.3),
      check("2026-02-01", "skill_28d", 0.35),
    ]);
    expect(latest.map((c) => [c.name, c.value])).toEqual([
      ["skill_28d", 0.4],
      ["ks_temp_fc", 0.3],
    ]);
  });

  it("formats a value in the unit of its check", () => {
    expect(formatCheckValue("skill_28d", 0.3)).toBe("30,0%");
    expect(formatCheckValue("input_quality", 3)).toBe("3 ore");
    expect(formatCheckValue("ks_temp_fc", 0.123)).toBe("0,12");
    expect(formatCheckValue("page_hinkley", null)).toBe("—");
  });
});

describe("versionRows and promotionsPausedUntil", () => {
  const models: ModelsResponse = {
    world_id: "w1",
    registry: "load-forecast-demo-w1",
    champion: "2",
    versions: [
      { version: "1", created_at: "2026-01-01T00:00:00Z", metrics: { mape: 6.4 }, tags: { reason: "initial" } },
      {
        version: "3",
        created_at: "2026-01-15T00:00:00Z",
        metrics: { challenger_mape: 6.5, published_mape: 6.2 },
        tags: { reason: "weekly", status: "rejected" },
      },
      {
        version: "2",
        created_at: "2026-01-08T00:00:00Z",
        metrics: { challenger_mape: 6.1, published_mape: 6.4 },
        tags: { reason: "page_hinkley", status: "promoted" },
      },
    ],
    runs: [],
    running: false,
    retraining: false,
    registry_error: null,
  };

  it("lists versions newest first with the champion and their evaluation", () => {
    const rows = versionRows(models);
    expect(rows.map((r) => r.version)).toEqual(["3", "2", "1"]);
    expect(rows[1]).toMatchObject({ champion: true, status: "promoted", mape: 6.1, publishedMape: 6.4 });
    expect(rows[2]).toMatchObject({ status: "initial", mape: 6.4, publishedMape: null });
  });

  it("reports the rollback pause while it lasts", () => {
    const run = (kind: string, details: Record<string, unknown> | null): MlRun => ({
      id: 1,
      kind,
      started_at: "2026-01-20T10:00:00Z",
      finished_at: null,
      status: "success",
      model_version: "1",
      details,
      error: null,
    });
    const runs = [run("forecast", null), run("rollback", { pause_until: "2026-01-27" })];
    expect(promotionsPausedUntil(runs, "2026-01-21")).toBe("2026-01-27");
    expect(promotionsPausedUntil(runs, "2026-01-27")).toBeNull();
    expect(promotionsPausedUntil([run("forecast", null)], "2026-01-21")).toBeNull();
  });
});
