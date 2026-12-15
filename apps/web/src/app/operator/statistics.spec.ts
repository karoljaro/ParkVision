import { expect, it } from 'vitest';
import { chart, total } from './statistics';
import { Dto } from '../core/models';
const row = (occupied: number, free: number, gap: number) =>
  ({ time: { occupied, free, gap, configured: occupied + free + gap } }) as Dto<'HistoryBucket'>;
it('weights elapsed time and excludes gaps', () => {
  const rows = [row(90, 0, 500), row(0, 10, 0)];
  expect(chart(rows, () => 'Mon')[0].rate).toBe(90);
  expect(total(rows).known).toBe(100);
  expect(total(rows).gap).toBe(500);
  expect(total([row(0, 0, 90)]).rate).toBeNull();
  expect(total([]).rate).toBeNull();
});
