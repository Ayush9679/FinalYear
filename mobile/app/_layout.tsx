import 'react-native-url-polyfill/auto';
import { Stack } from 'expo-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { readSession } from '@/api/session';
import '@/api/navigationTask';
import { useAuth } from '@/state/auth';
import { colors } from '@/theme';

const client = new QueryClient({ defaultOptions: { queries: { staleTime: 20_000, retry: (count, error) => count < 2 && !(error instanceof Error && 'status' in error && (error as { status: number }).status < 500) }, mutations: { retry: false } } });
export default function RootLayout() {
  const [ready, setReady] = useState(false);
  const setSession = useAuth(s => s.setSession);
  useEffect(() => { readSession().then(session => { if (session) setSession(session); }).finally(() => setReady(true)); }, [setSession]);
  if (!ready) return null;
  return <SafeAreaProvider><QueryClientProvider client={client}><StatusBar style="dark" /><Stack screenOptions={{ headerShown: false, headerShadowVisible: false, headerStyle: { backgroundColor: colors.cream }, headerTitleStyle: { color: colors.ink, fontWeight: '600' }, contentStyle: { backgroundColor: colors.cream } }}><Stack.Screen name="(tabs)" /><Stack.Screen name="auth" options={{ presentation: 'modal', headerShown: true, title: 'Account', headerTintColor: colors.ink }} /><Stack.Screen name="settings" options={{ presentation: 'modal', headerShown: true, title: 'Settings', headerTintColor: colors.ink }} /><Stack.Screen name="pura" options={{ presentation: 'modal', headerShown: true, title: 'Departure window', headerTintColor: colors.ink }} /></Stack></QueryClientProvider></SafeAreaProvider>;
}
