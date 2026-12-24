import { expect, it } from 'vitest';
import { mergeResearchCards } from './copilot-research-card';

it('merges delayed callbacks and ignores stale pending snapshots', () => {
  const pending = { task_id: 'abc', status: 'pending' };
  const done = { task_id: 'abc', status: 'succeeded', report_id: 'report' };
  expect(mergeResearchCards([pending, done, done, pending])).toEqual([done]);
});
