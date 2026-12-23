const BASE = "/api/v1";
const OFFLINE = "Transcriber is not responding. Check that it is still running, then try again.";

export class ApiError extends Error {
  constructor(code, message, status = 0) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

// Where to go after the key: only an address of this app.
export function localPath(next, origin) {
  try {
    const url = new URL(next ?? "/", origin);
    // "/.//host" is on this origin, but its path "//host" alone would open another site.
    const safe = url.origin === origin && url.pathname !== "/key" && !url.pathname.startsWith("//");
    return safe ? url.pathname + url.search : "/";
  } catch {
    return "/";
  }
}

function toError(status, body) {
  if (body?.error?.code === "key_required") location.assign(`/key?next=${encodeURIComponent(location.pathname + location.search)}`);
  const { code = "unknown", message = `The server answered with error ${status}. Try again.` } = body?.error ?? {};
  return new ApiError(code, message, status);
}

export async function api(path, { method = "GET", json } = {}) {
  let response;
  try {
    response = await fetch(BASE + path, {
      method,
      headers: json ? { "Content-Type": "application/json" } : undefined,
      body: json ? JSON.stringify(json) : undefined,
    });
  } catch {
    throw new ApiError("offline", OFFLINE);
  }
  if (response.status === 204) return null;
  const body = await response.json().catch(() => null);
  if (!response.ok) throw toError(response.status, body);
  return body;
}

export const exportUrl = (id, format, language) => `${BASE}/jobs/${id}/export?format=${format}${language ? `&language=${language}` : ""}`;
export const transcriptPath = (id, language, action = "") => `/jobs/${id}/transcript${action}${language ? `?language=${language}` : ""}`;
export async function exportText(id, language) {
  const response = await fetch(exportUrl(id, "txt", language)).catch(() => { throw new ApiError("offline", OFFLINE); });
  if (!response.ok) throw toError(response.status, await response.json().catch(() => null));
  return response.text();
}
export const mediaUrl = (id) => `${BASE}/jobs/${id}/media`;

// XMLHttpRequest because fetch cannot report upload progress.
export function upload(form, onProgress) {
  const request = new XMLHttpRequest();
  const done = new Promise((resolve, reject) => {
    request.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded, e.total);
    request.onload = () => {
      let body = null;
      try { body = JSON.parse(request.responseText); } catch { /* not JSON: toError has a message */ }
      if (request.status < 300 && body) resolve(body);
      else reject(toError(request.status, body));
    };
    request.onerror = () => reject(new ApiError("offline", OFFLINE));
    request.onabort = () => reject(new ApiError("aborted", "Upload cancelled."));
  });
  request.open("POST", `${BASE}/jobs`);
  request.send(form);
  return { done, abort: () => request.abort() };
}

// Live job events. Reconnects with backoff; meanwhile asks for everything again every 4 s.
// onSync also runs on every connection, because events may have been missed.
export function watch({ onJob, onDeleted, onSync }) {
  const banner = document.getElementById("connection");
  let attempt = 0;
  let polling = null;
  let syncing = 0;
  const waiting = [];

  function handle(event) {
    if (event.type === "job") onJob(event.job);
    else if (event.type === "deleted") onDeleted(event.id);
  }

  // Events that arrive during a sync wait for it, or its older reply would overwrite them.
  async function sync() {
    syncing++;
    try {
      await onSync();
      banner.hidden = true;
    } catch (error) {
      if (error.code !== "offline") return;
      banner.textContent = "Transcriber is not responding. Start it again and this page will reconnect.";
      banner.hidden = false;
    } finally {
      if (!--syncing) for (const event of waiting.splice(0)) handle(event);
    }
  }

  function connect() {
    const socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${BASE}/events`);
    socket.onopen = () => {
      attempt = 0;
      clearInterval(polling);
      polling = null;
      sync();
    };
    socket.onmessage = (message) => {
      const event = JSON.parse(message.data);
      if (syncing) waiting.push(event);
      else handle(event);
    };
    socket.onclose = () => {
      if (!polling) {
        polling = setInterval(sync, 4000);
        sync();
      }
      setTimeout(connect, Math.min(30, 2 ** attempt++) * 1000 * (0.8 + Math.random() * 0.4));
    };
  }
  connect();
}
