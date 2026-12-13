import { Tabs } from 'expo-router';
import { Text, View, StyleSheet } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { colors } from '@/theme';
const icons: Record<string, string> = { index: '◎', plan: '↗', navigate: '➤', account: '◯' };
export default function TabLayout() {
  const insets = useSafeAreaInsets();
  return <Tabs screenOptions={({ route }) => ({ headerShown: false, tabBarActiveTintColor: colors.green, tabBarInactiveTintColor: colors.muted, tabBarHideOnKeyboard: true, tabBarStyle: { height: 60 + Math.max(insets.bottom, 8), paddingBottom: Math.max(insets.bottom, 8), paddingTop: 5, backgroundColor: colors.white, borderTopColor: colors.line, elevation: 0, shadowOpacity: 0 }, tabBarLabelStyle: { fontSize: 11, fontWeight: '600' }, tabBarIcon: ({ color, focused }) => <View style={[styles.icon, focused && { backgroundColor: colors.sky }]}><Text style={{ fontSize: 21, lineHeight: 25, color, fontWeight: '600' }}>{icons[route.name] ?? '•'}</Text></View> })}><Tabs.Screen name="index" options={{ title: 'Explore' }} /><Tabs.Screen name="plan" options={{ title: 'Plan' }} /><Tabs.Screen name="navigate" options={{ title: 'Navigate' }} /><Tabs.Screen name="account" options={{ title: 'Account' }} /></Tabs>;
}
const styles = StyleSheet.create({ icon: { width: 43, height: 29, borderRadius: 9, alignItems: 'center', justifyContent: 'center' } });
