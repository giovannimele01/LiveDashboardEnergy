/**
 * Runs `fn` at most once every `intervalMs`: a call inside the interval is postponed to its
 * end, and further calls in the meantime are merged into that one.
 */
export function throttle(
  fn: () => void,
  intervalMs: number,
): { call: () => void; cancel: () => void } {
  let last = -Infinity;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const call = () => {
    const wait = last + intervalMs - Date.now();
    if (wait <= 0) {
      last = Date.now();
      fn();
    } else if (timer === undefined) {
      timer = setTimeout(() => {
        timer = undefined;
        call();
      }, wait);
    }
  };
  const cancel = () => {
    clearTimeout(timer);
    timer = undefined;
  };
  return { call, cancel };
}
