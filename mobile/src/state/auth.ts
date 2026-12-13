import { create } from 'zustand';
import type { AuthSession } from '@/api/session';
type AuthState = { session: AuthSession | null; setSession: (session: AuthSession | null) => void };
export const useAuth = create<AuthState>(set => ({ session: null, setSession: session => set({ session }) }));
