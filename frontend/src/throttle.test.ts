import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { throttle } from "./throttle";

describe("throttle", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("runs at once, then merges the calls of the interval into one at its end", () => {
    const fn = vi.fn();
    const { call } = throttle(fn, 3000);
    call();
    expect(fn).toHaveBeenCalledTimes(1);
    call();
    call();
    vi.advanceTimersByTime(2999);
    expect(fn).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1);
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("does not delay calls that are far enough apart", () => {
    const fn = vi.fn();
    const { call } = throttle(fn, 3000);
    call();
    vi.advanceTimersByTime(3500);
    call();
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("drops the pending call when cancelled", () => {
    const fn = vi.fn();
    const { call, cancel } = throttle(fn, 3000);
    call();
    call();
    cancel();
    vi.advanceTimersByTime(5000);
    expect(fn).toHaveBeenCalledTimes(1);
  });
});
