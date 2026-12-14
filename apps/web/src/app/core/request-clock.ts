/** Both clocks are sampled before fetch and after decoding the body. A server
 * timestamp is bounded using the whole request, never the client's UTC offset. */
export interface RequestTiming {
  wallStart: number;
  monoStart: number;
  wallEnd: number;
  monoEnd: number;
}
export function requestAge(timing: RequestTiming, wall = Date.now(), mono = performance.now()) {
  if (!timing) throw new Error('Missing request clock');
  const wallTransit = timing.wallEnd - timing.wallStart;
  const monoTransit = timing.monoEnd - timing.monoStart;
  const wallAge = wall - timing.wallStart;
  const monoAge = mono - timing.monoStart;
  if (
    [wallTransit, monoTransit, wallAge, monoAge].some((n) => !Number.isFinite(n) || n < 0) ||
    Math.abs(wallTransit - monoTransit) > 1500 ||
    Math.abs(wallAge - monoAge) > 1500 ||
    Math.max(wallAge, monoAge) > 60_000
  )
    throw new Error('Request clock interrupted. Fresh data is required.');
  return Math.max(wallAge, monoAge);
}
