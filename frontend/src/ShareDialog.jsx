import React, { useEffect, useState } from "react";
import { api } from "./api.js";
import { Dialog, copyText, fmtDate, Icon } from "./ui.jsx";

/** Créer un lien temporaire, ou ajouter la sélection à un lien existant. */
export default function ShareDialog({ mediaIds = [], albumIds = [], onClose }) {
  const [tab, setTab] = useState("new");
  const [name, setName] = useState("");
  const [days, setDays] = useState("7");
  const [date, setDate] = useState("");
  const [dl, setDl] = useState(true);
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState(null);
  const [existing, setExisting] = useState([]);
  const [copied, setCopied] = useState(false);

  useEffect(() => { if (mediaIds.length && !albumIds.length) api("/api/shares").then((d) => setExisting(d.shares.filter((s) => !s.expired && !s.revoked))).catch(() => {}); }, []); // eslint-disable-line

  const create = async (e) => {
    e.preventDefault(); setBusy(true); setErr("");
    try {
      const body = { name: name || "Partage", media_ids: mediaIds, album_ids: albumIds, allow_download: dl, password: pw };
      if (days === "date") body.expires_date = date; else body.days = Number(days);
      setDone(await api("/api/shares", { method: "POST", body }));
    } catch (x) { setErr(x.message); } finally { setBusy(false); }
  };
  const add = async (s) => {
    setBusy(true);
    try { setDone(await api(`/api/shares/${s.id}/media`, { method: "POST", body: { media_ids: mediaIds } })); }
    catch (x) { setErr(x.message); } finally { setBusy(false); }
  };

  if (done) return (
    <Dialog title="Lien prêt" onClose={onClose}>
      <p>Ce lien donne accès à <strong>{done.count}</strong> élément{done.count > 1 ? "s" : ""} jusqu’au {fmtDate(done.expires_at)}. Les invités ne voient jamais la position GPS.</p>
      <div className="copyrow"><input readOnly value={done.url} onFocus={(e) => e.target.select()} />
        <button className="btn" onClick={async () => { setCopied(await copyText(done.url)); }}>{copied ? "Copié" : "Copier le lien"}</button></div>
      <footer><button className="btn ghost" onClick={onClose}>Fermer</button></footer>
    </Dialog>
  );

  return (
    <Dialog title="Partager" onClose={onClose}>
      <p className="muted">{albumIds.length ? "Le dossier entier, avec ses sous-dossiers." : `${mediaIds.length} élément${mediaIds.length > 1 ? "s" : ""} sélectionné${mediaIds.length > 1 ? "s" : ""}.`}</p>
      {existing.length > 0 && (
        <div className="tabs">
          <button className={tab === "new" ? "on" : ""} onClick={() => setTab("new")}>Nouveau lien</button>
          <button className={tab === "old" ? "on" : ""} onClick={() => setTab("old")}>Ajouter à un lien existant</button>
        </div>
      )}
      {tab === "old" ? (
        <ul className="plain">{existing.map((s) => (
          <li key={s.id}><span><strong>{s.name}</strong><small className="muted"> · jusqu’au {fmtDate(s.expires_at)}</small></span>
            <button className="btn small" disabled={busy} onClick={() => add(s)}>Ajouter</button></li>))}</ul>
      ) : (
        <form onSubmit={create} className="form">
          <label className="field">Nom du partage<input value={name} onChange={(e) => setName(e.target.value)} placeholder="Vacances à Lisbonne" /></label>
          <label className="field">Durée du lien
            <select value={days} onChange={(e) => setDays(e.target.value)}>
              <option value="1">24 heures</option><option value="7">7 jours</option><option value="30">30 jours</option><option value="date">Jusqu’à une date…</option>
            </select></label>
          {days === "date" && <label className="field">Date de fin<input type="date" required value={date} onChange={(e) => setDate(e.target.value)} /></label>}
          <label className="check-row"><input type="checkbox" checked={dl} onChange={(e) => setDl(e.target.checked)} /> Autoriser le téléchargement (photos, vidéos et ZIP du dossier)</label>
          <label className="field">Mot de passe (facultatif)<input type="text" autoComplete="off" value={pw} onChange={(e) => setPw(e.target.value)} /></label>
          {err && <p className="error">{err}</p>}
          <footer><button type="button" className="btn ghost" onClick={onClose}>Annuler</button><button className="btn" disabled={busy}>Créer le lien</button></footer>
        </form>
      )}
      {tab === "old" && err && <p className="error">{err}</p>}
    </Dialog>
  );
}
