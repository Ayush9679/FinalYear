import { memo, useCallback, useEffect, useMemo, useRef, type ComponentProps } from 'react';
import { Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Camera, GeoJSONSource, Layer, Map, Marker, UserLocation, type CameraRef } from '@maplibre/maplibre-react-native';
import type { Point } from '@/api/types';
import { MAP_STYLE } from '@/api/mapStyle';
import { routeFeature } from '@/api/routeGeometry';
import { colors } from '@/theme';

type Bounds = { west: number; south: number; east: number; north: number };
const fallback: Point = { latitude: 28.6328, longitude: 77.2197 };
const padding = { top: 42, right: 42, bottom: 42, left: 42 };
const routeStroke = { lineColor: '#FFFFFF', lineWidth: 9, lineCap: 'round', lineJoin: 'round' } as const;
const routeStyle = { lineColor: colors.green, lineWidth: 5, lineCap: 'round', lineJoin: 'round' } as const;
const overlayFill: ComponentProps<typeof Layer>['style'] = { fillColor: ['case', ['==', ['typeof', ['get', 'value']], 'number'], ['interpolate', ['linear'], ['number', ['get', 'value']], 0, '#CBE9D0', 50, '#F1D27C', 100, '#D57957'], '#BFC7C1'], fillOpacity: 0.4, fillOutlineColor: '#ffffff55' };
const overlayLine = { lineColor: colors.green, lineWidth: 2, lineOpacity: .75 };
export const MapPicker = memo(function MapPicker({ origin, destination, selected, onSelect, routeGeometry, overlay, onBoundsChange, showUserLocation = false, height, studyBounds }: { origin?: Point | null; destination?: Point | null; selected?: Point | null; onSelect?: (point: Point) => void; routeGeometry?: unknown; overlay?: unknown; onBoundsChange?: (bounds: Bounds) => void; showUserLocation?: boolean; height?: number; studyBounds?: [number, number, number, number] }) {
  const dimensions = useWindowDimensions();
  const camera = useRef<CameraRef>(null);
  const center = selected ?? origin ?? destination ?? fallback;
  const initial = useRef({ center: [center.longitude, center.latitude] as [number, number], zoom: 15 });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const callback = useRef(onBoundsChange);
  useEffect(() => { callback.current = onBoundsChange; }, [onBoundsChange]);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const route = useMemo(() => routeFeature(routeGeometry), [routeGeometry]);
  const boundsFeature = useMemo(() => { if (!studyBounds) return null; const [w,s,e,n] = studyBounds; return { type: 'Feature' as const, properties: {}, geometry: { type: 'Polygon' as const, coordinates: [[[w,s],[e,s],[e,n],[w,n],[w,s]]] } }; }, [studyBounds]);
  const reportBounds = useCallback((bounds: number[]) => { if (!callback.current || bounds.length < 4 || !bounds.every(Number.isFinite)) return; if (timer.current) clearTimeout(timer.current); const [west,south,east,north] = bounds as [number,number,number,number]; timer.current = setTimeout(() => callback.current?.({ west,south,east,north }), 300); }, []);
  const focus = () => {
    if (route) {
      const points = route.geometry.type === 'LineString' ? route.geometry.coordinates : route.geometry.coordinates.flat();
      let w=180,s=90,e=-180,n=-90; for (const p of points) { w=Math.min(w,p[0]!); e=Math.max(e,p[0]!); s=Math.min(s,p[1]!); n=Math.max(n,p[1]!); }
      if (w<e || s<n) { camera.current?.fitBounds([w,s,e,n], { padding, duration: 280 }); return; }
    }
    if (origin && destination && (origin.longitude !== destination.longitude || origin.latitude !== destination.latitude)) { camera.current?.fitBounds([Math.min(origin.longitude,destination.longitude),Math.min(origin.latitude,destination.latitude),Math.max(origin.longitude,destination.longitude),Math.max(origin.latitude,destination.latitude)], { padding, duration: 280 }); return; }
    camera.current?.easeTo({ center: [center.longitude, center.latitude], zoom: 16, duration: 280 });
  };
  return <View style={[styles.wrap, { height: height ?? Math.max(300, Math.min(490, dimensions.height * .52)) }]}>
    {MAP_STYLE ? <><Map style={StyleSheet.absoluteFill} mapStyle={MAP_STYLE} logo={false} attribution compass onRegionDidChange={event => reportBounds(event.nativeEvent.bounds)} onPress={event => { const c = event.nativeEvent.lngLat; onSelect?.({ latitude: c[1], longitude: c[0] }); }}>
      <Camera ref={camera} initialViewState={initial.current} />
      {boundsFeature && <GeoJSONSource id="study-extent" data={boundsFeature}><Layer id="study-extent-line" type="line" source="study-extent" style={{ lineColor: colors.green, lineWidth: 2, lineDasharray: [3, 2] }} /></GeoJSONSource>}
      {!!overlay && <GeoJSONSource id="environment-overlay" data={overlay as GeoJSON.GeoJSON}><Layer id="environment-overlay-fill" type="fill" source="environment-overlay" filter={['==', ['geometry-type'], 'Polygon']} style={overlayFill} /><Layer id="environment-overlay-lines" type="line" source="environment-overlay" filter={['==', ['geometry-type'], 'LineString']} style={overlayLine} /></GeoJSONSource>}
      {!!route && <GeoJSONSource id="planned-route" data={route}><Layer id="planned-route-outline" type="line" source="planned-route" style={routeStroke} /><Layer id="planned-route-line" type="line" source="planned-route" style={routeStyle} /></GeoJSONSource>}
      {origin && <Marker id="origin" lngLat={[origin.longitude, origin.latitude]}><View style={[styles.dot, { backgroundColor: colors.green }]}><Text style={styles.dotText}>A</Text></View></Marker>}
      {destination && <Marker id="destination" lngLat={[destination.longitude, destination.latitude]}><View style={[styles.dot, { backgroundColor: colors.ink }]}><Text style={styles.dotText}>B</Text></View></Marker>}
      {selected && <Marker id="selected" lngLat={[selected.longitude, selected.latitude]}><View style={[styles.dot, { backgroundColor: colors.green }]} /></Marker>}
      {showUserLocation && <UserLocation animated accuracy />}
    </Map><View style={styles.controls}><Pressable accessibilityRole="button" accessibilityLabel="Fit selected route or point" onPress={focus} style={styles.control}><Text style={styles.controlText}>◎</Text></Pressable><Pressable accessibilityRole="button" accessibilityLabel="Return to Connaught Place" onPress={() => camera.current?.easeTo({ center: [fallback.longitude,fallback.latitude], zoom: 15, duration: 280 })} style={styles.control}><Text style={styles.controlText}>⌂</Text></Pressable></View></> : <View style={styles.noMap}><Text style={styles.noMapTitle}>Map unavailable</Text><Text style={styles.noMapBody}>Map tiles could not be loaded. Please try again later.</Text></View>}
  </View>;
});
const styles = StyleSheet.create({ wrap: { borderRadius: 16, overflow: 'hidden', backgroundColor: '#E1EEE4' }, dot: { width: 28, height: 28, borderRadius: 14, borderWidth: 2, borderColor: 'white', alignItems: 'center', justifyContent: 'center' }, dotText: { color: 'white', fontSize: 12, fontWeight: '700' }, noMap: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 22, gap: 8 }, noMapTitle: { fontWeight: '700', color: colors.ink, fontSize: 17 }, noMapBody: { color: colors.muted, textAlign: 'center' }, controls: { position: 'absolute', top: 12, left: 12, gap: 8 }, control: { width: 46, height: 46, borderRadius: 12, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.white, alignItems: 'center', justifyContent: 'center' }, controlText: { color: colors.green, fontSize: 24, fontWeight: '600' } });
