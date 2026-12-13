import type { SessionState } from './types';

export function keepLatestSessionState(current: SessionState | undefined, incoming: SessionState): SessionState {
  if (!current) return incoming;
  if (incoming.state_revision < current.state_revision || incoming.route_revision < current.route_revision) return current;
  return incoming;
}
