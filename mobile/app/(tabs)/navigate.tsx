import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Text, View } from 'react-native';
import { MapPicker } from '@/components/MapPicker';
import { JourneyPicker } from '@/components/JourneyPicker';
import { ModeChoices } from '@/components/ModeChoices';
import { ApiError } from '@/api/client';
import { parsePoint } from '@/api/coordinates';
import { mapApi, navigationApi } from '@/api/endpoints';
import { beginLocationUpdates, clearNav, endLocationUpdates, getNav, saveNav, type ActiveNav } from '@/api/navigationTask';
import type { Mode, SessionState } from '@/api/types';
import { keepLatestSessionState } from '@/api/navigationState';
import { endNavigationSession } from '@/api/navigationActions';
import { useAuth } from '@/state/auth';
import { usePoint } from '@/hooks/usePoint';
import { Button, Card, Disclosure, Metric, Notice, Pill, Row, Screen, Title } from '@/ui';
import { colors } from '@/theme';

function ExposureValues({ values }: { values: Record<string, unknown> }) { return <>{Object.entries(values).map(([key, value]) => <View key={key} style={{ gap: 3 }}><Text style={{ color: colors.muted, fontSize: 12 }}>{key.replace(/_/g, ' ')}</Text>{value && typeof value === 'object' && !Array.isArray(value) ? <View style={{ paddingLeft: 8 }}><ExposureValues values={value as Record<string, unknown>} /></View> : <Text style={{ color: colors.ink, fontWeight: '600' }}>{value === null || value === undefined ? 'Unavailable' : Array.isArray(value) ? value.map(String).join(', ') : typeof value === 'number' ? (Number.isFinite(value) ? Number(value.toFixed(3)).toString() : 'Unavailable') : String(value)}</Text>}</View>)}</>; }

export default function NavigateScreen() {
  const queryClient = useQueryClient(); const account = useAuth(s => s.session); const loc = usePoint(); const areas = useQuery({ queryKey: ['areas'], queryFn: mapApi.areas }); const [originLat, setOriginLat] = useState(''), [originLon, setOriginLon] = useState(''), [destLat, setDestLat] = useState(''), [destLon, setDestLon] = useState(''), [mode, setMode] = useState<Mode>('balanced'), [nav, setNav] = useState<ActiveNav | null>(null);
  const origin = useMemo(() => parsePoint(originLat, originLon), [originLat, originLon]); const destination = useMemo(() => parsePoint(destLat, destLon), [destLat, destLon]);
  const originCoverage = useQuery({ queryKey: ['nav-origin-coverage', origin], queryFn: () => mapApi.coverage(origin!), enabled: !!origin && !nav, retry: false });
  const destinationCoverage = useQuery({ queryKey: ['nav-destination-coverage', destination], queryFn: () => mapApi.coverage(destination!), enabled: !!destination && !nav, retry: false });
  const originArea = originCoverage.data?.study_area; const destinationArea = destinationCoverage.data?.study_area;
  const sameArea = !!originCoverage.data?.covered && !!destinationCoverage.data?.covered && !!originArea && originArea.slug === destinationArea?.slug;
  const study = sameArea ? originArea.slug : '';
  const canStart = !!origin && !!destination && !!study;
  useEffect(() => { getNav().then(setNav); }, []);
  const active = useQuery({ queryKey: ['nav', nav?.id], queryFn: async () => { const fresh = await navigationApi.state(nav!.id, nav?.guestToken); const current = queryClient.getQueryData<SessionState>(['nav', nav!.id]); return keepLatestSessionState(current, fresh); }, enabled: !!nav, refetchInterval: 4000, retry: false });
  const start = useMutation({ mutationFn: async () => {
    if (!origin || !destination || !study) throw new Error('Choose points inside the same mapped study area.');
    const response = account ? await navigationApi.start({ origin, destination, study_area: study, mode }) : await navigationApi.startGuest({ origin, destination, study_area: study, mode });
    const stored: ActiveNav = { id: response.session_id, guestToken: response.session_access_token, sequence: 0, state: response };
    await saveNav(stored); setNav(stored);
    try { await beginLocationUpdates(); }
    catch (cause) { await navigationApi.transition(stored.id, 'end', stored.guestToken).catch(() => undefined); await clearNav(); setNav(null); throw cause; }
    return stored;
  } });
  const transition = useMutation({ mutationFn: async (action: 'pause' | 'resume' | 'reroute' | 'end') => { if (!nav) throw new Error('No active navigation session.'); if (action === 'end') { const finalState = await endNavigationSession(nav, navigationApi.transition, endLocationUpdates, clearNav); setNav(null); return finalState; } return navigationApi.transition(nav.id, action, nav.guestToken); }, onSuccess: (state, action) => { if (action === 'end') { if (nav) queryClient.removeQueries({ queryKey: ['nav', nav.id] }); return; } if (nav) setNav({ ...nav, state }); void active.refetch(); } });
  const handleUseStart = async () => { const p = await loc.locate(); if (p) { setOriginLat(String(p.latitude)); setOriginLon(String(p.longitude)); } };
  const state = active.data ?? nav?.state;
  const format = (m?: number) => m === undefined ? '—' : m > 999 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m)} m`;
  return <Screen><Title eyebrow={nav ? "Live journey" : "Navigation"} subtitle={nav ? undefined : "Choose your points to start a walking session."}>{nav ? "On your way" : "Ready to walk?"}</Title>
    {!nav ? <><JourneyPicker origin={origin} destination={destination} start={{ latitude: originLat, longitude: originLon, setLatitude: setOriginLat, setLongitude: setOriginLon }} end={{ latitude: destLat, longitude: destLon, setLatitude: setDestLat, setLongitude: setDestLon }} onLocate={() => void handleUseStart()} showUserLocation={loc.permissionGranted} studyBounds={originArea?.bbox ?? areas.data?.[0]?.bbox} disabled={start.isPending} />
      {loc.error && <Notice>{loc.error}</Notice>}<Card><Text style={{ color: colors.ink, fontWeight: '700' }}>Route preference</Text><ModeChoices mode={mode} onChange={setMode} /></Card>
      <Card><Text style={{ color: colors.ink, fontWeight: '800' }}>Mapped coverage</Text>{areas.isLoading && <Text style={{ color: colors.muted }}>Loading active study areas…</Text>}{areas.isError && <Notice tone="error">Study areas could not be loaded. Check the EcoNav connection and retry.</Notice>}{areas.data?.length === 0 && <Notice tone="warning">No active study areas are available. Routes are limited to mapped areas.</Notice>}{((originCoverage.isError && !!origin) || (destinationCoverage.isError && !!destination)) && <Notice tone="error">Mapped coverage could not be checked. Check the EcoNav connection and retry.</Notice>}{origin && originCoverage.data && !originCoverage.data.covered && <Notice tone="warning">Your start is outside the active mapped coverage.</Notice>}{destination && destinationCoverage.data && !destinationCoverage.data.covered && <Notice tone="warning">Your destination is outside the active mapped coverage.</Notice>}{originArea && destinationArea && originArea.slug !== destinationArea.slug && <Notice tone="warning">Start and destination are in different mapped areas. Choose points in the same area.</Notice>}{sameArea && originArea && <><Text style={{ color: colors.muted, fontSize: 12 }}>{originArea.name} · {originArea.coverage_status === 'incomplete' ? 'incomplete mapped coverage' : 'mapped coverage'} · {originArea.attribution}</Text>{originArea.outdated && <Notice tone="warning">The mapped source is outdated; route coverage may have changed.</Notice>}</>}<Button title={start.isPending ? "Starting…" : "Start navigation"} onPress={() => start.mutate()} disabled={!canStart || start.isPending} />{!account && <Text style={{ color: colors.muted, fontSize: 12 }}>Guest mode uses a short-lived navigation token held in secure storage.</Text>}</Card></> : <>
      <Card style={{ backgroundColor: colors.green, borderColor: colors.green }}><Text style={{ color: colors.white, fontSize: 12, fontWeight: '600' }}>ROUTE GUIDANCE</Text><Text style={{ color: colors.white, fontSize: 21, lineHeight: 28, fontWeight: '700' }}>{state?.instructions?.[0]?.text ?? "Follow the planned pedestrian route."}</Text></Card><MapPicker origin={origin} destination={destination} routeGeometry={state?.route.geometry} showUserLocation={loc.permissionGranted} />
      {active.isError && <Notice tone="warning">Live session state could not be refreshed. Check the local API connection before continuing.</Notice>}
      <Card><Row><Pill>{state?.status ?? 'Connecting'}</Pill><Pill>Route revision {state?.route_revision ?? '—'}</Pill></Row><Row><Metric label="Remaining time" value={state ? `${Math.ceil(state.remaining_duration_seconds / 60)} min` : "—"} /><Metric label="Remaining distance" value={format(state?.remaining_distance_m)} /></Row>{state && <><View accessibilityLabel={`${state.progress_percent}% progress`} style={{ height: 5, borderRadius: 3, backgroundColor: colors.sky, overflow: "hidden" }}><View style={{ width: `${Math.max(0, Math.min(100, state.progress_percent))}%`, height: 5, backgroundColor: colors.green }} /></View><Text style={{ color: colors.muted, fontSize: 12 }}>{state.progress_percent}% progress</Text></>}<Row><Button title={state?.status === 'PAUSED' ? 'Resume' : 'Pause'} tone="secondary" disabled={transition.isPending} onPress={() => transition.mutate(state?.status === 'PAUSED' ? 'resume' : 'pause')} /><Button title="Reroute" tone="quiet" disabled={transition.isPending} onPress={() => transition.mutate('reroute')} /></Row><Button title="End walk" tone="danger" disabled={transition.isPending} onPress={() => transition.mutate('end')} /></Card>
      {state && <Card><Disclosure title="Modeled exposure summary"><Text style={{ color: colors.muted }}>{state.exposure_limitations}</Text><Text style={{ color: colors.ink, fontWeight: '700' }}>Accumulated</Text><ExposureValues values={state.accumulated_exposure} /><Text style={{ color: colors.ink, fontWeight: '700' }}>Forecast remaining</Text>{state.remaining_predicted_exposure ? <ExposureValues values={state.remaining_predicted_exposure} /> : <Text style={{ color: colors.muted }}>Unavailable</Text>}<Text style={{ color: colors.muted, fontSize: 12 }}>{state.retention}</Text></Disclosure></Card>}
      <Notice tone="warning">Navigation instructions are generic route-following guidance from this API; they are not turn-by-turn street directions. Keep your surroundings in view.</Notice>
      </>}
    {(start.isError || transition.isError) && <Notice tone="error">{(start.error ?? transition.error) instanceof ApiError ? 'The navigation service could not complete that action. Check mapped coverage and try again.' : 'Navigation could not be completed. Check location permission and the network, then try again.'}</Notice>}
    <Text style={{ color: colors.muted, fontSize: 12 }}>GPS reports are ephemeral. Location updates stop when navigation ends; operating system permission controls background behavior.</Text>
  </Screen>;
}

