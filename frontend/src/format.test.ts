import { describe, expect, it } from "vitest";

import { formatDateTime, formatValue } from "./format";

describe("formatDateTime", () => {
  it("shows a dash when the timestamp is missing", () => {
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime(undefined)).toBe("—");
  });

  it("converts UTC to Europe/Rome", () => {
    // 23:00 UTC on 31 Dec is already 1 Jan in Rome (UTC+1 in winter).
    expect(formatDateTime("2025-12-31T23:00:00Z")).toContain("01/01/2026");
    // Summer time: UTC+2.
    expect(formatDateTime("2025-07-01T10:30:00Z")).toContain("12:30");
  });
});

describe("formatValue", () => {
  it("shows a dash for missing values", () => {
    expect(formatValue(null, "MW")).toBe("—");
  });

  it("rounds MW to integers with Italian grouping", () => {
    expect(formatValue(12345.6, "MW")).toBe("12.346");
  });

  it("keeps two decimals for small non-MW values", () => {
    expect(formatValue(3.14159, "%")).toBe("3,14");
  });
});

describe("formatValue for temperatures", () => {
  it("keeps one decimal", () => {
    expect(formatValue(23.456, "°C")).toBe("23,5");
  });
});
