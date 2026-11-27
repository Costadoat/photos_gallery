const csrf = () => (document.cookie.split("; ").find((c) => c.startsWith("csrftoken=")) || "").split("=")[1] || "";

export async function api(url, { method = "GET", body, headers = {}, raw = false, signal } = {}) {
  const opts = { method, credentials: "same-origin", headers: { ...headers }, signal };
  if (method !== "GET") opts.headers["X-CSRFToken"] = csrf();
  if (body !== undefined) {
    if (raw) opts.body = body;
    else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  }
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch { /* corps vide */ }
  if (!r.ok) {
    const e = new Error(data?.error || `Erreur ${r.status}`);
    e.status = r.status; e.data = data;
    throw e;
  }
  return data;
}

export const qs = (o) =>
  new URLSearchParams(Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "" && v !== false)).toString();
