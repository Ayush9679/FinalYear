import { keepLatestSessionState } from './navigationState';
import type { SessionState } from './types';

const state = (state_revision: number, route_revision: number) => ({ state_revision, route_revision }) as SessionState;

test('rejects an older asynchronous response after a newer route has been cached', () => {
  const current = state(8, 3);
  expect(keepLatestSessionState(current, state(7, 2))).toBe(current);
});

test('accepts the first state and equal or newer server revisions', () => {
  const current = state(8, 3);
  expect(keepLatestSessionState(undefined, current)).toBe(current);
  expect(keepLatestSessionState(current, state(9, 4)).state_revision).toBe(9);
});
