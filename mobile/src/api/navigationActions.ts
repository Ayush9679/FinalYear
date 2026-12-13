import type { ActiveNav } from './navigationTask';
import type { SessionState } from './types';

type EndRequest = (id: string, action: 'end', guestToken?: string) => Promise<SessionState>;

export async function endNavigationSession(
  nav: Pick<ActiveNav, 'id' | 'guestToken'>,
  endRequest: EndRequest,
  stopLocation: () => Promise<void>,
  clearLocal: () => Promise<void>,
): Promise<SessionState> {
  const finalState = await endRequest(nav.id, 'end', nav.guestToken);
  await stopLocation();
  await clearLocal();
  return finalState;
}
