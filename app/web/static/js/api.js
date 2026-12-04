// Author: Luke Vogel
//
// API client for the Timberwick Support web app.
//
// The access token lives only in memory (never localStorage), so a script injected into the
// page cannot steal a long-lived credential. The refresh token is an HttpOnly cookie that the
// browser sends to /api/v1/auth only. When the access token expires, the client refreshes it
// once and retries the request.

let accessToken = null;
let refreshing = null;
const listeners = new Set();

export class ApiError extends Error {
  constructor(status, code, message, requestId) {
    super(message);
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function onSessionEnded(callback) {
  listeners.add(callback);
}

export function setAccessToken(token) {
  accessToken = token;
}

export function hasSession() {
  return accessToken !== null;
}

async function parseError(response) {
  try {
    const body = await response.json();
    if (body && body.error) {
      return new ApiError(response.status, body.error.code, body.error.message, body.error.request_id);
    }
  } catch {
    // Not JSON; fall through to a generic error.
  }
  return new ApiError(response.status, "http_error", `Request failed (${response.status}).`, null);
}

async function rawRequest(method, path, body) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  return fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
}

export async function refreshSession() {
  // Share one refresh between concurrent requests that all hit an expired token.
  if (!refreshing) {
    refreshing = (async () => {
      const response = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        accessToken = null;
        return null;
      }
      const data = await response.json();
      accessToken = data.access_token;
      return data;
    })().finally(() => {
      refreshing = null;
    });
  }
  return refreshing;
}

export async function request(method, path, body) {
  let response = await rawRequest(method, path, body);
  const isAuthCall = path.startsWith("/api/v1/auth/");
  if (response.status === 401 && accessToken && !isAuthCall) {
    const refreshed = await refreshSession();
    if (refreshed) {
      response = await rawRequest(method, path, body);
    } else {
      listeners.forEach((callback) => callback());
    }
  }
  if (!response.ok) throw await parseError(response);
  if (response.status === 204) return null;
  return response.json();
}

export const api = {
  get: (path) => request("GET", path),
  post: (path, body) => request("POST", path, body ?? {}),
  put: (path, body) => request("PUT", path, body ?? {}),
  patch: (path, body) => request("PATCH", path, body ?? {}),

  async login(email, password) {
    const data = await request("POST", "/api/v1/auth/login", { email, password });
    accessToken = data.access_token;
    return data;
  },

  async register(email, password, displayName) {
    const data = await request("POST", "/api/v1/auth/register", {
      email,
      password,
      display_name: displayName,
    });
    accessToken = data.access_token;
    return data;
  },

  async logout() {
    try {
      await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" });
    } finally {
      accessToken = null;
    }
  },
};

export function newRequestId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
