import { endNavigationSession } from './navigationActions';
import type { SessionState } from './types';

test('ends the backend session before stopping location and clearing secure navigation state', async () => {
  const events: string[] = [];
  const finalState = { status: 'CANCELLED' } as SessionState;
  const endRequest = jest.fn(async () => { events.push('server-end'); return finalState; });
  const result = await endNavigationSession({ id: 'local-session' }, endRequest, async () => { events.push('stop-location'); }, async () => { events.push('clear-local'); });
  expect(result).toBe(finalState);
  expect(events).toEqual(['server-end', 'stop-location', 'clear-local']);
});

test('preserves local navigation state when the server rejects the end transition', async () => {
  const stopLocation = jest.fn(); const clearLocal = jest.fn();
  await expect(endNavigationSession({ id: 'local-session' }, async () => { throw new Error('already ended'); }, stopLocation, clearLocal)).rejects.toThrow('already ended');
  expect(stopLocation).not.toHaveBeenCalled();
  expect(clearLocal).not.toHaveBeenCalled();
});
