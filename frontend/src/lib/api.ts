// Thin client for the GoldSeeker backend. All calls go through the Next.js
// /api proxy, so the httpOnly session cookie is sent automatically.

import { validationMessage } from "./errors";

export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function messageFrom(detail: unknown): { message: string; code?: string } {
  if (typeof detail === "string") return { message: detail };
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: string; code?: string };
    return { message: d.message, code: d.code };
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
    res = await fetch(path, { ...init, method, headers, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError(0, "Δεν υπάρχει σύνδεση με το GoldSeeker. Έλεγξε ότι η εφαρμογή είναι ανοιχτή και δοκίμασε ξανά.", "network");
  }
  if (!res.ok) {
    let detail: unknown = `Το GoldSeeker δεν μπόρεσε να απαντήσει (σφάλμα ${res.status}). Δοκίμασε ξανά σε λίγο.`;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* not JSON */
    }
    const { message, code } = messageFrom(detail);
    throw new ApiError(res.status, message, code);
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
