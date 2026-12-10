import { useSyncExternalStore } from "react";
import { authx, Profile } from "./authxApi";

let current: Profile | null = null;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach(fn => fn());

export function setProfile(next: Profile | null) { current = next; emit(); }
export function patchProfile(patch: Partial<Profile>) { if (current) { current = { ...current, ...patch }; emit(); } }
export function loadProfile(force = false): Promise<void> {
  if (current && !force) return Promise.resolve();
  if (!loading) loading = authx.me().then(setProfile).catch(() => undefined).finally(() => { loading = null; });
  return loading;
}
/** The signed-in person's profile (picture, verified number…), loaded once and kept in step with edits. */
export function useProfile(): Profile | null {
  return useSyncExternalStore(fn => { listeners.add(fn); return () => { listeners.delete(fn); }; }, () => current, () => null);
}
