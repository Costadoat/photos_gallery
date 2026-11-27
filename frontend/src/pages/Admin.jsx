import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api.js";
import { fmtDateTime } from "../ui.jsx";

const PHASE = { discover: "Parcours des dossiers", index: "Lecture des métadonnées (EXIF, GPS, vidéos)", cleanup: "Nettoyage" };
const STATUS = { queued: "En attente", running: "En cours", cancelling: "Interruption…", done: "Terminée", cancelled: "Interrompue", error: "Échec" };
const KIND = { exif: "Métadonnées", video: "Vidéo", thumb: "Miniature", transcode: "Conversion", geocode: "Géocodage", orphan: "Fichier orphelin" };

function eta(job) {
  if (job.phase !== "index" || !job.started_at || job.done < 50) return "";
  const el = (Date.now() - new Date(job.started_at)) / 1000, left = (el / job.done) * (job.total - job.done);
  return left < 90 ? "moins d’une minute" : `environ ${Math.round(left / 60)} min`;
}

export default function Admin() {
  const [st, setSt] = useState(null);
  const [cfg, setCfg] = useState(null);
  const [mass, setMass] = useState(false);
  const [issues, setIssues] = useState(null);
  const [kind, setKind] = useState("");
  const [msg, setMsg] = useState("");
  const poll = useCallback(() => api("/api/admin/status").then(setSt).catch(() => {}), []);
  const loadIssues = useCallback(() => api("/api/admin/issues?kind=" + kind).then(setIssues), [kind]);
  useEffect(() => { poll(); const t = setInterval(poll, 2500); return () => clearInterval(t); }, [poll]);
  useEffect(() => { api("/api/admin/settings").then(setCfg); }, []);
  useEffect(() => { loadIssues(); }, [loadIssues]);
  if (!st) return <div className="page"><p className="muted">Chargement…</p></div>;

  const { job, counts } = st;
  const active = job && ["queued", "running", "cancelling"].includes(job.status);
  const launch = async (scope) => { setMsg(""); try { await api("/api/admin/scan", { method: "POST", body: { scope, allow_mass_delete: mass } }); poll(); } catch (e) { setMsg(e.message); } };
  const pct = job && job.total ? Math.min(100, (100 * job.done) / job.total) : 0;
  const saveCfg = async () => { setCfg(await api("/api/admin/settings", { method: "PUT", body: cfg })); setMsg("Réglages enregistrés."); };

  return (
    <div className="page narrow">
      <header className="pagehead"><h1>Administration</h1></header>

      <section className="panel">
        <h2>Analyse des dossiers</h2>
        <div className="actions">
          <button className="btn" disabled={active} onClick={() => launch("all")}>Analyse complète</button>
          <button className="btn ghost" disabled={active} onClick={() => launch("phones")}>Téléphones seulement</button>
          {active && <button className="btn ghost danger" onClick={() => api(`/api/admin/jobs/${job.id}/cancel`, { method: "POST" }).then(poll)}>Interrompre</button>}
          <label className="check-row"><input type="checkbox" checked={mass} onChange={(e) => setMass(e.target.checked)} /> Autoriser les suppressions en masse</label>
        </div>
        {msg && <p className="muted">{msg}</p>}
        {job && (
          <div className="job">
            <p><strong>{STATUS[job.status]}</strong>{job.auto ? " (automatique)" : ""}{job.phase && ` — ${PHASE[job.phase]}`}</p>
            {job.phase === "discover" && <p className="muted">{job.seen.toLocaleString("fr-FR")} fichiers vus · {job.current}</p>}
            {job.phase === "index" && <><div className="progress"><div style={{ width: `${pct}%` }} /></div>
              <p className="muted">{job.done.toLocaleString("fr-FR")} / {job.total.toLocaleString("fr-FR")} ({Math.round(pct)} %) · reste {eta(job) || "à estimer"} · {job.current}</p></>}
            {job.stats?.new != null && <p className="muted">{job.stats.new} nouveaux · {job.stats.updated} modifiés · {job.stats.removed} retirés · {job.stats.errors} erreurs · {job.stats.recent} en cours de copie (repris au prochain passage)</p>}
            {job.message && <p className="warn">{job.message}</p>}
            {job.finished_at && <p className="muted">Terminée le {fmtDateTime(job.finished_at)}</p>}
          </div>
        )}
      </section>

      <section className="panel">
        <h2>État de la galerie</h2>
        <dl className="stats">
          <div><dt>Éléments en base</dt><dd>{counts.media.toLocaleString("fr-FR")}</dd></div>
          <div><dt>Albums</dt><dd>{counts.albums}</dd></div>
          <div><dt>Miniatures à créer</dt><dd>{counts.thumbs_pending.toLocaleString("fr-FR")}</dd></div>
          <div><dt>Vidéos à convertir</dt><dd>{counts.web_pending}</dd></div>
          <div><dt>Lieux à confirmer</dt><dd><Link to="/lieux">{counts.places_review}</Link></dd></div>
          <div><dt>Lieux en recherche</dt><dd>{counts.places_pending}</dd></div>
        </dl>
        <p className="muted">La galerie est utilisable pendant l’analyse : les photos apparaissent dès qu’elles sont lues, les miniatures se créent ensuite en arrière-plan (les plus récentes d’abord).</p>
        {Object.keys(st.unknown_ext || {}).length > 0 && <p className="muted">Extensions ignorées : {Object.entries(st.unknown_ext).map(([k, v]) => `${k} (${v})`).join(", ")}</p>}
      </section>

      {cfg && <section className="panel">
        <h2>Réglages</h2>
        <div className="form">
          <label className="field">Dossiers ignorés (un par ligne)<textarea rows="4" value={cfg.exclude_dirs.join("\n")} onChange={(e) => setCfg({ ...cfg, exclude_dirs: e.target.value.split("\n") })} /></label>
          <label className="field">Analyse automatique des téléphones (minutes, 0 = jamais)<input type="number" min="0" value={cfg.scan_phones_minutes} onChange={(e) => setCfg({ ...cfg, scan_phones_minutes: e.target.value })} /></label>
          <label className="field">Analyse complète automatique (minutes, 0 = jamais)<input type="number" min="0" value={cfg.scan_full_minutes} onChange={(e) => setCfg({ ...cfg, scan_full_minutes: e.target.value })} /></label>
          <div><button className="btn" onClick={saveCfg}>Enregistrer</button></div>
        </div>
      </section>}

      <section className="panel">
        <h2>Erreurs</h2>
        {issues && <>
          <div className="chips">
            <button className={"chip" + (kind === "" ? " on" : "")} onClick={() => setKind("")}>Toutes</button>
            {Object.entries(issues.kinds).map(([k, n]) => <button key={k} className={"chip" + (kind === k ? " on" : "")} onClick={() => setKind(k)}>{KIND[k] || k} <small>{n}</small></button>)}
            {issues.items.length > 0 && <button className="link" onClick={async () => { await api("/api/admin/issues?kind=" + kind, { method: "DELETE" }); loadIssues(); }}>Effacer</button>}
          </div>
          {!issues.items.length ? <p className="muted">Aucune erreur.</p> : <ul className="issues">{issues.items.map((i) => <li key={i.id}><strong>{KIND[i.kind] || i.kind}</strong> {i.path}<br /><small className="muted">{i.message}</small></li>)}</ul>}
        </>}
      </section>
    </div>
  );
}
