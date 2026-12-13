import { useCallback, useMemo, useState } from 'react';
import { Text, View, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { useQuery } from '@tanstack/react-query';
import { environmentApi, mapApi, riskApi } from '@/api/endpoints';
import { bboxFromBounds } from '@/api/coordinates';
import { formatEnvironmentalValue } from '@/api/environmentPresentation';
import { MapPicker } from '@/components/MapPicker';
import { usePoint } from '@/hooks/usePoint';
import { Button, Card, Choice, Disclosure, Metric, Notice, Pill, Row, Screen, Title } from '@/ui';
import { colors } from '@/theme';

type Bounds = { west: number; south: number; east: number; north: number };
type Layer = 'heat' | 'pollution' | 'roads';
type ProviderData = { source?: { attribution?: string }; parameters?: Record<string, { unit: string; values: (number | null)[] }> };
type Provider = { status?: string; data?: { freshness?: string; data?: ProviderData } };
const layerChoices = [{ label: 'Map', value: null }, { label: 'Heat', value: 'heat' }, { label: 'Air quality', value: 'pollution' }, { label: 'Roads', value: 'roads' }] as const;
const labelFor = (key: string) => ({ temperature_2m: 'Temperature', relative_humidity_2m: 'Humidity', apparent_temperature: 'Feels like', pm2_5: 'PM2.5', pm10: 'PM10', us_aqi: 'US AQI' } as Record<string, string>)[key] ?? key.replace(/_/g, ' ');
export default function ExploreScreen() {
  const router = useRouter();
  const location = usePoint();
  const areas = useQuery({ queryKey: ['areas'], queryFn: mapApi.areas });
  const environment = useQuery({ queryKey: ['environment', location.point], queryFn: () => environmentApi.current(location.point!), enabled: !!location.point, retry: false });
  const coverage = useQuery({ queryKey: ['coverage', location.point], queryFn: () => mapApi.coverage(location.point!), enabled: !!location.point, retry: false });
  const [bounds, setBounds] = useState<Bounds | null>(null);
  const [layer, setLayer] = useState<Layer | null>(null);
  const updateBounds = useCallback((b: Bounds) => {
    if (!bboxFromBounds(b)) return;
    const rounded = { west: Number(b.west.toFixed(4)), south: Number(b.south.toFixed(4)), east: Number(b.east.toFixed(4)), north: Number(b.north.toFixed(4)) };
    if (!bboxFromBounds(rounded)) return;
    setBounds(old => old && old.west === rounded.west && old.south === rounded.south && old.east === rounded.east && old.north === rounded.north ? old : rounded);
  }, []);
  const study = coverage.data?.study_area;
  const slug = study?.slug;
  const catalog = useQuery({ queryKey: ['risk-catalog', slug], queryFn: () => riskApi.catalog(slug), enabled: !!slug && !!layer });
  const overlay = useQuery({ queryKey: ['map-overlay', layer, bounds, slug, catalog.data?.snapshot?.id], queryFn: () => {
    const params = { ...bounds!, study_area_id: slug!, snapshot_id: catalog.data?.snapshot?.id, limit: 250 };
    if (layer === 'heat') return riskApi.heat({ ...params, layer: 'ehes' });
    if (layer === 'pollution') return riskApi.pollution({ ...params, layer: 'pm2_5' });
    return riskApi.roads(params);
  }, enabled: !!layer && !!bounds && !!slug && !!catalog.data?.usable_snapshot_available, retry: false });
  const overlayFeatureCollection = useMemo(() => overlay.data && typeof overlay.data === 'object' && Array.isArray((overlay.data as { features?: unknown }).features)
    ? { type: 'FeatureCollection' as const, features: (overlay.data as { features: unknown[] }).features }
    : undefined, [overlay.data]);
  const data = environment.data as { status?: string; weather?: Provider; air_quality?: Provider } | undefined;
  const weather = data?.weather?.data?.data;
  const air = data?.air_quality?.data?.data;
  const parameters = [...Object.entries(weather?.parameters ?? {}).slice(0, 3), ...Object.entries(air?.parameters ?? {}).slice(0, 3)];
  const currentArea = study ?? areas.data?.find(a => a.slug === 'connaught-place') ?? areas.data?.[0];
  return <Screen>
    <View style={styles.top}><View style={{ flex: 1 }}><Title eyebrow="EcoNav AI">Explore your city</Title></View><Pill>{currentArea ? 'Mapped area' : 'Explore'}</Pill></View>
    <Text style={styles.subtitle}>{currentArea?.name ?? 'New Delhi'} · Environmental intelligence</Text>
    <Row>{layerChoices.map(item => <Choice key={item.label} label={item.label} active={layer === item.value} onPress={() => setLayer(item.value)} />)}</Row>
    <MapPicker selected={location.point} onSelect={location.setPoint} onBoundsChange={updateBounds} overlay={layer ? overlayFeatureCollection : undefined} studyBounds={currentArea?.bbox} showUserLocation={location.permissionGranted} />
    <View style={styles.mapCaption}><Text style={styles.subtitle}>Tap anywhere to inspect conditions.</Text><Pill>{areas.data?.length ?? '—'} study areas</Pill></View>
    <Card>
      <View style={styles.sectionHeader}><View style={{ flex: 1, gap: 3 }}><Text style={styles.heading}>Environmental conditions</Text><Text style={styles.subtitle}>{location.point ? `${location.point.latitude.toFixed(4)}°, ${location.point.longitude.toFixed(4)}°` : 'Select a point to check local conditions'}</Text></View><Pill>{coverage.data?.covered ? 'In coverage' : coverage.data ? 'Outside coverage' : 'Point data'}</Pill></View>
      {location.error && <Notice>{location.error}</Notice>}
      {environment.isLoading && <Text style={styles.subtitle}>Checking environmental sources…</Text>}
      {parameters.length > 0 && <View style={styles.metrics}>{parameters.map(([key, value], i) => <View key={`${key}-${i}`} style={styles.metricTile}><Metric label={labelFor(key)} value={formatEnvironmentalValue(value.values[0], value.unit)} /></View>)}</View>}
      {data && <Disclosure title="Source and freshness"><Text style={styles.subtitle}>Weather: {data.weather?.status ?? 'unavailable'}{data.weather?.data ? ` · ${data.weather.data.freshness}` : ''}</Text><Text style={styles.subtitle}>Air quality: {data.air_quality?.status ?? 'unavailable'}{data.air_quality?.data ? ` · ${data.air_quality.data.freshness}` : ''}</Text>{weather?.source?.attribution && <Text style={styles.subtitle}>{weather.source.attribution}</Text>}{air?.source?.attribution && <Text style={styles.subtitle}>{air.source.attribution}</Text>}</Disclosure>}
      {environment.isError && location.point && <Notice tone="warning">Environmental data is unavailable for this point. Try again later.</Notice>}
      {data?.status === 'degraded' && <Notice tone="warning">Some sources are stale or unavailable. Estimates do not measure personal exposure.</Notice>}
      <Button title="Use my location" tone="secondary" onPress={() => void location.locate()} />
      <Button title="Plan a walk →" onPress={() => router.push('/(tabs)/plan')} />
    </Card>
    {layer && <Card><Text style={styles.heading}>{layer === 'heat' ? 'Heat layer' : layer === 'pollution' ? 'Air quality layer' : 'Road exposure layer'}</Text>{!slug ? <Notice>Choose a point inside the mapped area to load this layer.</Notice> : catalog.isLoading || overlay.isLoading ? <Text style={styles.subtitle}>Loading layer…</Text> : catalog.isError || overlay.isError ? <Notice tone="warning">This layer could not be loaded.</Notice> : !catalog.data?.usable_snapshot_available ? <Notice tone="warning">No eligible environmental snapshot is available. No overlay is drawn.</Notice> : <><Text style={styles.subtitle}>Showing {overlayFeatureCollection?.features.length ?? 0} features from the current viewport request (up to 250).</Text>{layer !== 'roads' && <><View style={styles.legend}><View style={[styles.swatch, { backgroundColor: '#CBE9D0' }]} /><View style={[styles.swatch, { backgroundColor: '#F1D27C' }]} /><View style={[styles.swatch, { backgroundColor: '#D57957' }]} /></View><Row><Text style={[styles.subtitle, { flex: 1 }]}>Lower values</Text><Text style={styles.subtitle}>Higher values</Text></Row><Text style={styles.subtitle}>Color scale: 0 to 100+; gray means no numeric value. This is not a health-threshold scale.</Text></>}</>}{catalog.data?.snapshot && <Text style={styles.subtitle}>Snapshot: {catalog.data.snapshot.snapshot_freshness} · {catalog.data.snapshot.attribution.join(' · ')}</Text>}</Card>}
    {areas.isError && <Notice tone="warning">Study area coverage could not be loaded. Check the connection.</Notice>}
    {areas.data?.length === 0 && <Notice tone="warning">No active mapped study areas are available.</Notice>}
    <Disclosure title="About the map and estimates"><Text style={styles.subtitle}>The dashed outline shows the mapped area's bounding extent, not its exact supported boundary. Routing availability is confirmed by the API. Environmental estimates are modeled planning information, not health advice or measured personal dose.</Text></Disclosure>
  </Screen>;
}
const styles = StyleSheet.create({ top: { flexDirection: 'row', alignItems: 'center', gap: 8 }, subtitle: { fontSize: 12, lineHeight: 18, color: colors.muted }, mapCaption: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 }, sectionHeader: { flexDirection: 'row', alignItems: 'flex-start', gap: 8 }, heading: { fontSize: 16, fontWeight: '700', color: colors.ink }, metrics: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 }, metricTile: { flexGrow: 1, flexBasis: '44%', minWidth: 120, backgroundColor: colors.cream, padding: 10, borderRadius: 9 }, legend: { flexDirection: 'row', borderRadius: 4, overflow: 'hidden' }, swatch: { flex: 1, height: 8 } });
