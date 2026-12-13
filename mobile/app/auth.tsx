import { useState } from 'react';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useMutation } from '@tanstack/react-query';
import { Text, View } from 'react-native';
import { ApiError } from '@/api/client';
import { authApi } from '@/api/endpoints';
import { saveSession } from '@/api/session';
import { useAuth } from '@/state/auth';
import { Button, Card, Choice, Field, Notice, Screen, Title } from '@/ui';
import { colors } from '@/theme';

type Mode = 'login' | 'register' | 'verify' | 'forgot' | 'reset';
export default function AuthScreen() {
  const params = useLocalSearchParams<{ mode?: string; token?: string }>(); const router = useRouter(); const setSession = useAuth(s => s.setSession);
  const [mode, setMode] = useState<Mode>(params.mode === 'verify' || params.mode === 'reset' || params.mode === 'forgot' ? params.mode : 'login');
  const [token, setToken] = useState(typeof params.token === 'string' ? params.token : ''); const [email, setEmail] = useState(''), [password, setPassword] = useState(''), [fullName, setFullName] = useState(''), [newPassword, setNewPassword] = useState('');
  const action = useMutation({ mutationFn: async () => {
    if (mode === 'login') return saveSession(await authApi.login({ email, password, device_name: 'EcoNav mobile' }));
    if (mode === 'register') return saveSession(await authApi.register({ email, full_name: fullName.trim(), password, device_name: 'EcoNav mobile' }));
    if (mode === 'verify') return authApi.verify(token);
    if (mode === 'forgot') return authApi.forgot(email);
    return authApi.reset({ token, new_password: newPassword });
  }, onSuccess: (value) => { if (mode === 'login' || mode === 'register') { setSession(value as Awaited<ReturnType<typeof saveSession>>); router.back(); } else if (mode === 'verify' || mode === 'reset') setMode('login'); } });
  const title = mode === 'login' ? 'Welcome back' : mode === 'register' ? 'Create account' : mode === 'verify' ? 'Verify email' : mode === 'forgot' ? 'Reset password' : 'Choose a new password';
  return <Screen modal><Title eyebrow="EcoNav AI" subtitle={mode === "login" ? "Sign in to manage your journey preferences." : mode === "register" ? "Create your personal EcoNav account." : "Manage access to your account."}>{title}</Title>
    <Card><View style={{ flexDirection: 'row', gap: 8 }}>{(['login', 'register'] as const).map(item => <Choice key={item} label={item === 'login' ? 'Sign in' : 'Register'} active={mode === item} onPress={() => { if (!action.isPending) { setMode(item); action.reset(); } }} />)}</View>
      {(mode === 'login' || mode === 'register' || mode === 'forgot') && <Field label="Email" value={email} onChangeText={setEmail} keyboardType="email-address" placeholder="you@example.com" />}
      {mode === 'register' && <Field label="Full name" value={fullName} onChangeText={setFullName} placeholder="Your name" />}
      {(mode === 'login' || mode === 'register') && <Field label="Password" value={password} onChangeText={setPassword} secureTextEntry placeholder={mode === 'register' ? 'At least 15 characters' : 'Password'} />}
      {(mode === 'verify' || mode === 'reset') && <Field label={mode === 'verify' ? 'Verification token' : 'Recovery token'} value={token} onChangeText={setToken} placeholder="Paste the token from your local email" />}
      {mode === 'reset' && <Field label="New password" value={newPassword} onChangeText={setNewPassword} secureTextEntry placeholder="At least 15 characters" />}
      <Button title={action.isPending ? 'Please wait…' : mode === 'login' ? 'Sign in' : mode === 'register' ? 'Create account' : mode === 'verify' ? 'Verify email' : mode === 'forgot' ? 'Send recovery email' : 'Set new password'} onPress={() => action.mutate()} disabled={action.isPending} />
      {mode === 'login' && <Text onPress={() => { setMode('forgot'); action.reset(); }} style={{ color: colors.green, padding: 8, textAlign: 'center' }}>Forgot password?</Text>}
      {mode === 'forgot' && <Text onPress={() => setMode('reset')} style={{ color: colors.green, padding: 8, textAlign: 'center' }}>I have a recovery token</Text>}
      {mode === 'register' && <Text style={{ color: colors.muted, fontSize: 12 }}>Registration requires an email verification step before verified account features are enabled.</Text>}
      {action.isError && <Notice tone="error">{action.error instanceof ApiError && action.error.status >= 500 ? `Account service temporarily unavailable (${action.error.status}). Try again later.` : action.error instanceof ApiError ? action.error.message : 'Could not connect to the account service. Check your connection and retry.'}</Notice>}
      {action.isSuccess && mode !== 'login' && mode !== 'register' && <Notice>{mode === 'forgot' ? 'If this address can receive recovery mail, check your local test inbox.' : mode === 'verify' ? 'Email verified. Sign in to continue.' : 'Password reset; other active sessions were revoked.'}</Notice>}
      {mode === 'register' && action.isSuccess && <Notice>Account created. Check the local Mailpit inbox, then enter the email verification token.</Notice>}
    </Card>
    <Button title="Continue as guest" tone="quiet" disabled={action.isPending} onPress={() => router.back()} />
    {(mode === 'verify' || mode === 'reset') && <Text style={{ color: colors.muted, fontSize: 12 }}>Tokens are handled only on this device and sent to the configured local API. Verification and recovery links use the econav://auth/... deep link.</Text>}
  </Screen>;
}
