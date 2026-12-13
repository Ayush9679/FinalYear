import * as TaskManager from 'expo-task-manager';
import * as Location from 'expo-location';
import * as SecureStore from 'expo-secure-store';
import { navigationApi } from './endpoints';
import type { SessionState } from './types';
import { latestLocation, locationPayload, requireNavigationPermissions } from './navigationPayload';

const TASK = 'econav-background-navigation-v1';
const NAV_KEY = 'econav.navigation.v1';
export type ActiveNav = { id: string; guestToken?: string; sequence: number; lastObservedAt?: number; state?: SessionState };
export const saveNav = (value: ActiveNav) => SecureStore.setItemAsync(NAV_KEY, JSON.stringify(value), { keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY });
export async function getNav(): Promise<ActiveNav | null> { const raw = await SecureStore.getItemAsync(NAV_KEY); if (!raw) return null; try { return JSON.parse(raw) as ActiveNav; } catch { await SecureStore.deleteItemAsync(NAV_KEY); return null; } }
export const clearNav = () => SecureStore.deleteItemAsync(NAV_KEY);

if (!TaskManager.isTaskDefined(TASK)) TaskManager.defineTask(TASK, async ({ data, error }) => {
  if (error || !data) return;
  const locations = (data as { locations: Location.LocationObject[] }).locations;
  const nav = await getNav();
  if (!nav || !locations?.length) return;
  const newest = latestLocation(locations, nav.lastObservedAt);
  if (!newest) return;
  const nextSequence = nav.sequence + 1;
  const state = await navigationApi.location(nav.id, locationPayload(newest, nextSequence), nav.guestToken).catch(() => null);
  if (state) await saveNav({ ...nav, sequence: nextSequence, lastObservedAt: newest.timestamp, state });
});

export async function beginLocationUpdates(): Promise<void> {
  const fg = await Location.requestForegroundPermissionsAsync();
  requireNavigationPermissions(fg.granted, true);
  const bg = await Location.requestBackgroundPermissionsAsync();
  requireNavigationPermissions(fg.granted, bg.granted);
  if (!(await Location.hasStartedLocationUpdatesAsync(TASK))) await Location.startLocationUpdatesAsync(TASK, { accuracy: Location.Accuracy.Balanced, timeInterval: 5000, distanceInterval: 8, pausesUpdatesAutomatically: false, showsBackgroundLocationIndicator: true, foregroundService: { notificationTitle: 'EcoNav navigation active', notificationBody: 'Location is used to update this walking trip.', killServiceOnDestroy: false } });
}
export async function endLocationUpdates(): Promise<void> { if (await Location.hasStartedLocationUpdatesAsync(TASK)) await Location.stopLocationUpdatesAsync(TASK); }
