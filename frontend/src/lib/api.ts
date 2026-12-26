// Thin client for the GoldSeeker backend. All calls go through the Next.js
// /api proxy, so the httpOnly session cookie is sent automatically.

import { validationMessage } from "./errors";
import { ask } from "./phone";
import { PHONE } from "./where";

export class ApiError extends Error {
  status: number;
  code?: string;
  /** Where the next step is done, when it is outside the app. */
  link?: string;
  constructor(status: number, message: string, code?: string, link?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.link = link;
  }
}

function messageFrom(detail: unknown): { message: string; code?: string; link?: string } {
  if (typeof detail === "string") return { message: detail };
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: string; code?: string; link?: string | null };
    return { message: d.message, code: d.code, link: d.link ?? undefined };
  }
  const validation = validationMessage(detail);
  if (validation) return { message: validation, code: "validation" };
  return { message: "Απρόσμενο σφάλμα. Δοκίμασε ξανά." };
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("content-type")) headers.set("content-type", "application/json");
  if (method !== "GET" && method !== "HEAD") headers.set("x-goldseeker-csrf", "1");

  let res: Response;
  try {
    res = PHONE ? await ask(path, { ...init, method, headers }) : await fetch(path, { ...init, method, headers, credentials: "same-origin", cache: "no-store" });
  } catch {
    if (PHONE) throw new ApiError(0, "Το GoldSeeker στο κινητό δεν απάντησε. Κλείσε το και άνοιξέ το ξανά.", "network");
    throw new ApiError(
      0,
      window.location.protocol === "https:"
        ? "Δεν υπάρχει σύνδεση με τον υπολογιστή σου. Έλεγξε το Tailscale εδώ και ότι ο υπολογιστής είναι ανοιχτός."
        : "Δεν υπάρχει σύνδεση με το GoldSeeker. Έλεγξε ότι η εφαρμογή είναι ανοιχτή και δοκίμασε ξανά.",
      "network",
    );
  }
  // Tailscale answers by itself when the computer is on but GoldSeeker is closed (GoldSeeker answers in JSON).
  if (res.status === 502 && window.location.protocol === "https:" && !res.headers.get("content-type")?.includes("json"))
    throw new ApiError(0, "Ο υπολογιστής σου απαντά, αλλά το GoldSeeker εκεί είναι κλειστό.", "network");
  if (!res.ok) {
    let detail: unknown = `Το GoldSeeker δεν μπόρεσε να απαντήσει (σφάλμα ${res.status}). Δοκίμασε ξανά σε λίγο.`;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* not JSON */
    }
    const { message, code, link } = messageFrom(detail);
    throw new ApiError(res.status, message, code, link);
  }
  const type = res.headers.get("content-type") ?? "";
  return (type.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export const get = <T,>(path: string) => api<T>(path);
export const post = <T,>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });
export const patch = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "PATCH", body: JSON.stringify(body) });
export const del = <T,>(path: string) => api<T>(path, { method: "DELETE" });
