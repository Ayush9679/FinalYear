import type { Mode } from '@/api/types';
import { Choice, Row } from '@/ui';
export const modeLabels: Record<Mode, string> = { balanced: 'Balanced', shortest: 'Shortest', fastest: 'Fastest', heat: 'Heat-aware', pollution: 'Pollution-aware', personalized: 'Personalized' };
const modes: Mode[] = ['balanced', 'shortest', 'fastest', 'heat', 'pollution', 'personalized'];
export function ModeChoices({ mode, onChange }: { mode: Mode; onChange: (value: Mode) => void }) { return <Row>{modes.map(m => <Choice key={m} label={modeLabels[m]} active={m === mode} onPress={() => onChange(m)} />)}</Row>; }
