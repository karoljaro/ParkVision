import { describe, it, expect } from 'vitest';
import { requestAge } from './request-clock';
describe('IR01 request clock bound shared by availability, cards and routes', () => {
  it('uses the entire conservative transit independent of UTC offset', () =>
    expect(
      requestAge(
        { wallStart: 100000, monoStart: 10, wallEnd: 101000, monoEnd: 1010 },
        101200,
        1210,
      ),
    ).toBe(1200));
  it('accounts for a sub-threshold suspend without extending expiry', () =>
    expect(
      requestAge({ wallStart: 100000, monoStart: 10, wallEnd: 101000, monoEnd: 10 }, 101000, 10),
    ).toBe(1000));
  it('rejects suspend after decoding but before consuming the response', () =>
    expect(() =>
      requestAge({ wallStart: 1000, monoStart: 10, wallEnd: 1100, monoEnd: 110 }, 8000, 110),
    ).toThrow());
  it('rejects backwards clocks and expired bounds', () => {
    for (const t of [
      { wallStart: 1000, monoStart: 10, wallEnd: 999, monoEnd: 11 },
      { wallStart: 1000, monoStart: 10, wallEnd: 61001, monoEnd: 60011 },
    ])
      expect(() => requestAge(t, t.wallEnd, t.monoEnd)).toThrow();
  });
});
