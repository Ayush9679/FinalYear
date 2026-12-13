import { useCallback, useState } from 'react';
import { Text, View, StyleSheet } from 'react-native';
import type { Point } from '@/api/types';
import { MapPicker } from './MapPicker';
import { Button, Card, Choice, Disclosure, Field, Row } from '@/ui';
import { colors } from '@/theme';

type Coordinates = { latitude: string; longitude: string; setLatitude: (s: string) => void; setLongitude: (s: string) => void };
const display = (point: Point | null) => point ? `${point.latitude.toFixed(5)}°, ${point.longitude.toFixed(5)}°` : 'Tap map to choose';
export function JourneyPicker({ origin, destination, start, end, onLocate, showUserLocation, geometry, studyBounds, disabled = false }: { origin: Point | null; destination: Point | null; start: Coordinates; end: Coordinates; onLocate: () => void; showUserLocation: boolean; geometry?: unknown; studyBounds?: [number, number, number, number]; disabled?: boolean }) {
  const [target, setTarget] = useState<'start' | 'end'>('start');
  const { setLatitude: setStartLat, setLongitude: setStartLon } = start;
  const { setLatitude: setEndLat, setLongitude: setEndLon } = end;
  const select = useCallback((p: Point) => {
    if (disabled) return;
    if (target === 'start') { setStartLat(String(p.latitude)); setStartLon(String(p.longitude)); setTarget('end'); }
    else { setEndLat(String(p.latitude)); setEndLon(String(p.longitude)); }
  }, [target, setStartLat, setStartLon, setEndLat, setEndLon, disabled]);
  const swap = () => { if (disabled) return; setStartLat(end.latitude); setStartLon(end.longitude); setEndLat(start.latitude); setEndLon(start.longitude); };
  return <>
    <Row><Choice label="Set start" active={target === 'start'} onPress={() => setTarget('start')} /><Choice label="Set destination" active={target === 'end'} onPress={() => setTarget('end')} /></Row>
    <MapPicker origin={origin} destination={destination} onSelect={select} showUserLocation={showUserLocation} routeGeometry={geometry} studyBounds={studyBounds} />
    <Text style={styles.hint}>Tap the map to place {target === 'start' ? 'your start' : 'your destination'}. Use ◎ to fit the selected points or route. Dashed lines show the mapped bounding extent, not the exact coverage boundary.</Text>
    <Card>
      <View style={styles.heading}><Text style={styles.headingText}>Your journey</Text><Text style={styles.small}>Walking</Text></View>
      <View style={styles.pointRow}><View style={[styles.marker, { backgroundColor: colors.green }]}><Text style={styles.markerText}>A</Text></View><View style={styles.pointText}><Text style={styles.label}>Start</Text><Text style={styles.value}>{display(origin)}</Text></View></View>
      <View style={styles.separator} />
      <View style={styles.pointRow}><View style={[styles.marker, { backgroundColor: colors.ink }]}><Text style={styles.markerText}>B</Text></View><View style={styles.pointText}><Text style={styles.label}>Destination</Text><Text style={styles.value}>{display(destination)}</Text></View></View>
      <Row><View style={{ flex: 1 }}><Button title="Use my location" tone="secondary" disabled={disabled} onPress={() => { setTarget('end'); onLocate(); }} /></View><Button title="⇅ Swap" tone="quiet" disabled={disabled || (!origin && !destination)} onPress={swap} /></Row>
    </Card>
    <Card><Disclosure title="Advanced coordinates"><Row><View style={styles.half}><Field label="Start latitude" value={start.latitude} onChangeText={v => { if (!disabled) setStartLat(v); }} keyboardType="numeric" /></View><View style={styles.half}><Field label="Start longitude" value={start.longitude} onChangeText={v => { if (!disabled) setStartLon(v); }} keyboardType="numeric" /></View></Row><Row><View style={styles.half}><Field label="End latitude" value={end.latitude} onChangeText={v => { if (!disabled) setEndLat(v); }} keyboardType="numeric" /></View><View style={styles.half}><Field label="End longitude" value={end.longitude} onChangeText={v => { if (!disabled) setEndLon(v); }} keyboardType="numeric" /></View></Row><Text style={styles.small}>WGS84 latitude and longitude.</Text></Disclosure></Card>
  </>;
}
const styles = StyleSheet.create({ heading: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }, headingText: { fontSize: 16, fontWeight: '700', color: colors.ink }, small: { fontSize: 12, color: colors.muted }, pointRow: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 44 }, pointText: { flex: 1, gap: 3 }, marker: { width: 26, height: 26, borderRadius: 13, alignItems: 'center', justifyContent: 'center' }, markerText: { color: colors.white, fontSize: 12, fontWeight: '700' }, label: { color: colors.muted, fontSize: 11 }, value: { color: colors.ink, fontSize: 14, fontWeight: '600' }, separator: { height: 1, backgroundColor: colors.line, marginLeft: 38 }, hint: { fontSize: 12, lineHeight: 18, color: colors.muted }, half: { flex: 1, minWidth: 115 } });
