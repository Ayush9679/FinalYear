import { useState } from 'react';
import { useMutation, useQuery , useQueryClient } from '@tanstack/react-query';
import { Alert, Switch, Text, View } from 'react-native';
import { authApi } from '@/api/endpoints';
import type { PreferencesInput } from '@/api/types';
import { clearSession } from '@/api/session';
import { useAuth } from '@/state/auth';
import { Button, Card, Field, Notice, Screen, Title } from '@/ui';
import { colors } from '@/theme';

const preferenceFields: (keyof PreferencesInput)[] = ['heat_priority', 'pollution_priority', 'time_priority', 'uncertainty_priority', 'walking_speed_kmh', 'max_detour_percent'];
const preferenceLabels: Record<keyof PreferencesInput, string> = { heat_priority: 'Heat priority (0–100)', pollution_priority: 'Pollution priority (0–100)', time_priority: 'Time priority (0–100)', uncertainty_priority: 'Uncertainty priority (0–100)', walking_speed_kmh: 'Walking speed (km/h)', max_detour_percent: 'Maximum detour (0–100)', prefer_shaded_paths: 'Prefer shaded paths' };

export default function SettingsScreen() {
  const queryClient = useQueryClient(); const setSession = useAuth(s => s.setSession);
  const prefs = useQuery({ queryKey: ['preferences'], queryFn: authApi.preferences }); const [values, setValues] = useState<Partial<PreferencesInput>>({}); const [old, setOld] = useState(''), [next, setNext] = useState(''), [confirm, setConfirm] = useState('');
  const saved = useMutation({ mutationFn: () => authApi.updatePreferences(values), onSuccess: () => { setValues({}); void queryClient.invalidateQueries({ queryKey: ['preferences'] }); } });
  const password = useMutation({ mutationFn: () => authApi.changePassword(old, next), onSuccess: async () => { setOld(''); setNext(''); await clearSession(); setSession(null); queryClient.clear(); } });
  const del = useMutation({ mutationFn: () => authApi.deleteAccount(confirm), onSuccess: async () => { await clearSession(); setSession(null); queryClient.clear(); } });
  const prefsValue = { ...prefs.data, ...values };
  return <Screen modal><Title eyebrow="Your account" subtitle="Customize route priorities and manage your security.">Preferences</Title><Card><Text style={{ fontWeight: '800', color: colors.ink }}>Routing preferences</Text>{preferenceFields.map(key => <Field key={key} label={preferenceLabels[key]} value={String(prefsValue[key] ?? '')} keyboardType="numeric" onChangeText={v => setValues(prev => ({ ...prev, [key]: Number(v) }))} />)}<View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}><Text style={{ color: colors.ink, flex: 1 }}>Prefer shaded paths</Text><Switch accessibilityLabel="Prefer shaded paths" trackColor={{ false: colors.line, true: colors.sky }} thumbColor={Boolean(prefsValue.prefer_shaded_paths ?? true) ? colors.green : colors.white} value={Boolean(prefsValue.prefer_shaded_paths ?? true)} onValueChange={v => setValues(prev => ({ ...prev, prefer_shaded_paths: v }))} /></View><Button title="Save preferences" onPress={() => saved.mutate()} disabled={saved.isPending || !Object.keys(values).length} /></Card>
    {saved.isSuccess && <Notice>Preferences saved.</Notice>}{saved.isError && <Notice tone="error">{saved.error.message}</Notice>}
    <Card><Text style={{ fontWeight: '800', color: colors.ink }}>Change password</Text><Field label="Current password" value={old} onChangeText={setOld} secureTextEntry /><Field label="New password (15+ characters)" value={next} onChangeText={setNext} secureTextEntry /><Button title="Change password" onPress={() => password.mutate()} disabled={password.isPending || next.length < 15 || !old} /></Card>
    {password.isSuccess && <Notice>Password changed. Sessions were revoked for security; sign in again if prompted.</Notice>}{password.isError && <Notice tone="error">{password.error.message}</Notice>}
    <Card><Text style={{ fontWeight: '800', color: colors.red }}>Delete account</Text><Text style={{ color: colors.muted }}>This permanently removes the account from the local API after current password confirmation.</Text><Field label="Current password" value={confirm} onChangeText={setConfirm} secureTextEntry /><Button title="Delete my account" tone="danger" onPress={() => Alert.alert('Delete account?', 'This permanently removes your account and revokes its sessions.', [{ text: 'Cancel', style: 'cancel' }, { text: 'Delete account', style: 'destructive', onPress: () => del.mutate() }])} disabled={del.isPending || !confirm} /></Card>
    {del.isSuccess && <Notice>Account deletion completed.</Notice>}
    <Text style={{ color: colors.muted, fontSize: 12 }}>EcoNav sends raw GPS positions only to update the current ephemeral route state. The API reports that raw GPS is not persisted; background location is stopped when a trip ends.</Text>
  </Screen>;
}
