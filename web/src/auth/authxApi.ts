import { BASE, authFetch } from "../api";
import { setToken } from "../auth";

export type Lookup = { kind: "email" | "phone"; iran: boolean; exists: boolean; name?: string | null; password?: boolean; otp?: "sms" | "email"; sentTo?: string };
export type Sent = { ok: true; otp: "sms" | "email"; sentTo: string; existing?: boolean };
export type Profile = { id: string; email: string; emailVerified: boolean; name: string; phone: string | null; phoneVerified: boolean; image: string | null; password: boolean };
type Session = { access_token: string; refresh_token: string; user: { id: string; email: string; name: string } };

async function parse<T>(response: Response): Promise<T> {
  let data: any = null;
  try { data = await response.json(); } catch { /* an empty or non-JSON body */ }
  if (!response.ok) throw new Error((data && (data.detail || data.error)) || "مشکلی پیش آمد؛ دوباره امتحان کن.");
  return data as T;
}
const json = (method: string, body?: unknown): RequestInit => ({ method, headers: { "content-type": "application/json" }, credentials: "include", body: body === undefined ? undefined : JSON.stringify(body) });
const open = async <T>(path: string, body: unknown) => parse<T>(await fetch(`${BASE}/auth${path}`, json("POST", body)));
const own = async <T>(path: string, body?: unknown, method = "POST") => parse<T>(await authFetch(`${BASE}/auth${path}`, json(method, body)));
async function session(data: Session): Promise<Session> { setToken(data.access_token); return data; }

/** Sign-in and profile calls of the Direct-style account system. */
export const authx = {
  lookup: (id: string) => open<Lookup>("/lookup", { id }),
  sendLogin: (id: string) => open<Sent>("/otp/send", { purpose: "login", id }),
  sendSignup: (b: { email: string; phone: string; name: string }) => open<Sent>("/otp/send", { purpose: "signup", ...b }),
  loginWithCode: async (id: string, code: string) => session(await open<Session>("/otp/login", { id, code })),
  signupWithCode: async (b: { email: string; phone: string; name: string; code: string }) => session(await open<Session>("/otp/signup", b)),
  loginWithPassword: async (id: string, password: string) => session(await open<Session>("/password", { id, password })),

  me: () => own<Profile>("/me", undefined, "GET"),
  setName: (name: string) => own<Profile>("/me/name", { name }),
  sendEmail: (email: string) => own<{ ok: true; sentTo: string }>("/me/email/send", { email }),
  confirmEmail: (email: string, code: string) => own<Profile>("/me/email", { email, code }),
  sendPhone: (phone: string) => own<{ ok: true; otp: "sms" | "email"; sentTo: string }>("/me/phone/send", { phone }),
  confirmPhone: (phone: string, code: string) => own<Profile>("/me/phone", { phone, code }),
  setPassword: (current: string, password: string) => own<Profile>("/me/password", { current, password }),
  async setAvatar(blob: Blob) {
    return parse<{ image: string }>(await authFetch(`${BASE}/auth/me/avatar`, { method: "POST", headers: { "content-type": blob.type || "image/jpeg" }, body: blob }));
  },
  deleteAvatar: () => own<{ image: null }>("/me/avatar", undefined, "DELETE"),
};
