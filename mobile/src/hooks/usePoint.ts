import { useState } from 'react';
import * as Location from 'expo-location';
import type { Point } from '@/api/types';
export function usePoint() {
  const [point, setPoint] = useState<Point | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [permissionGranted, setPermissionGranted] = useState(false);
  const locate = async () => {
    setError(null);
    const permission = await Location.requestForegroundPermissionsAsync();
    if (!permission.granted) { setError('Location access is off. Enter coordinates or allow location while using the app.'); return null; }
    setPermissionGranted(true);
    try { const result = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced }); const next = { latitude: result.coords.latitude, longitude: result.coords.longitude }; setPoint(next); return next; }
    catch { setError('Could not get a location fix.'); return null; }
  };
  return { point, setPoint, locate, error, permissionGranted };
}
