import React, { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, qs } from "../api.js";
import PlacePicker from "../PlacePicker.jsx";
import { useAuth } from "../auth.jsx";
import { Icon, fmtSize } from "../ui.jsx";

const CHUNK = 8 * 1024 * 1024;
const OK_EXT = /\.(jpe?g|png|webp|gif|tiff?|bmp|mp4|mov|m4v|avi|mkv|webm|3gp|mts)$/i;
const today = () => new Date().toISOString().slice(0, 10);

/** Envoi par morceaux de 8 Mo : reprend où il s'était arrêté si la connexion (4G) est coupée. */
async function sendFile(albumId, file, onSent) {
  let { offset } = await api(`/api/albums/${albumId}/upload?` + qs({ name: file.name, size: file.size }));
  const headers = { "X-File-Name": encodeURIComponent(file.name), "X-Total-Size": String(file.size), "Content-Type": "application/octet-stream" };
  let fails = 0;
  for (;;) {
    const end = Math.min(offset + CHUNK, file.size);
    try {
      const r = await api(`/api/albums/${albumId}/upload`, { method: "POST", raw: true, body: file.slice(offset, end), headers: { ...headers, "X-Offset": String(offset) } });
      fails = 0;
      if (r.done) { onSent(file.size); return r; }
      offset = r.offset; onSent(offset);
    } catch (e) {
      if (e.status === 409) { offset = e.data.offset; continue; }
      if (e.status && e.status < 500 && e.status !== 429) throw e;
      if (++fails > 6) throw e;
      await new Promise((ok) => setTimeout(ok, 1500 * fails));
      ({ offset } = await api(`/api/albums/${albumId}/upload?` + qs({ name: file.name, size: file.size })).catch(() => ({ offset })));
    }
  }
}

export default function Upload() {
  const { user } = useAuth();   // seul l'administrateur choisit le lieu sur la carte
  const [sp] = useSearchParams();
  const [album, setAlbum] = useState(null);
  const [roots, setRoots] = useState([]);
  const [mode, setMode] = useState("new");
  const [date, setDate] = useState(today());
  const [label, setLabel] = useState("");
  const [results, setResults] = useState([]);
  const [place, setPlace] = useState(null);
  const [searching, setSearching] = useState(false);
  const [err, setErr] = useState("");
  const [files, setFiles] = useState([]);
  const [drag, setDrag] = useState(false);
  const running = useRef(false);

  useEffect(() => {
    const id = sp.get("album");
    if (id) api(`/api/albums/${id}`).then((d) => d.album && setAlbum({ id: d.album.id, name: d.album.name })).catch(() => {});
    api("/api/albums/root").then((d) => setRoots(d.children)).catch(() => {});
  }, []); // eslint-disable-line

  const search = async () => {
    if (!label.trim()) return;
    setSearching(true); setErr(""); setPlace(null);
    try { const d = await api("/api/geocode?" + qs({ q: label })); setResults(d.results); if (!d.results.length) setErr("Aucun lieu trouvé : précisez (« Lisbonne, Portugal ») ou cliquez sur la carte."); else if (d.results.length === 1) setPlace(d.results[0]); }
    catch (e) { setErr(e.message); } finally { setSearching(false); }
  };
  const create = async () => {
    setErr("");
    try {
      const body = { date, place: label ? { label, ...(place && user.is_admin ? { lat: place.lat, lon: place.lon, display_name: place.display_name } : {}) } : null };
      setAlbum(await api("/api/albums", { method: "POST", body }));
    } catch (e) { setErr(e.message); }
  };

  const add = (list) => {
    const arr = [...list].map((f) => ({ id: Math.random().toString(36).slice(2), file: f, status: OK_EXT.test(f.name) ? (f.size ? "wait" : "err") : "err", sent: 0,
      msg: !OK_EXT.test(f.name) ? (/\.raf$/i.test(f.name) ? "RAW ignoré" : "Format non pris en charge") : !f.size ? "Fichier vide" : "" }));
    setFiles((o) => [...o, ...arr]);
  };
  const patch = (id, p) => setFiles((o) => o.map((x) => (x.id === id ? { ...x, ...p } : x)));
  useEffect(() => {
    if (!album || running.current) return;
    const next = files.find((x) => x.status === "wait");
    if (!next) return;
    running.current = true; patch(next.id, { status: "up" });
    sendFile(album.id, next.file, (n) => patch(next.id, { sent: n }))
      .then((r) => patch(next.id, { status: r.duplicate ? "dup" : "done", sent: next.file.size, msg: r.duplicate ? "Déjà présent" : "" }))
      .catch((e) => patch(next.id, { status: "err", msg: e.message }))
      .finally(() => { running.current = false; setFiles((o) => [...o]); });
  }, [files, album]); // eslint-disable-line

  const total = files.filter((f) => f.status !== "err" || f.sent).reduce((s, f) => s + f.file.size, 0);
  const sent = files.reduce((s, f) => s + (f.status === "done" || f.status === "dup" ? f.file.size : f.sent), 0);
  const pending = files.some((f) => f.status === "wait" || f.status === "up");

  if (!album) return (
    <div className="page narrow">
      <header className="pagehead"><h1>Importer</h1></header>
      <div className="tabs">
        <button className={mode === "new" ? "on" : ""} onClick={() => setMode("new")}>Nouveau dossier</button>
        <button className={mode === "old" ? "on" : ""} onClick={() => setMode("old")}>Dossier existant</button>
      </div>
      {mode === "old" ? (
        <div className="form"><label className="field">Dossier
          <select onChange={(e) => { const a = roots.find((r) => String(r.id) === e.target.value); a && setAlbum({ id: a.id, name: a.name }); }} defaultValue="">
            <option value="" disabled>Choisir…</option>{roots.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select></label>
          <p className="muted">Pour un sous-dossier, ouvrez-le dans Albums puis « Importer ici ».</p></div>
      ) : (
        <div className="form">
          <label className="field">Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
          <label className="field">Lieu
            <span className="inline"><input value={label} onChange={(e) => { setLabel(e.target.value); setPlace(null); setResults([]); }} onKeyDown={(e) => user.is_admin && e.key === "Enter" && (e.preventDefault(), search())} placeholder="Lisbonne" />
              {user.is_admin && <button className="btn ghost" onClick={search} disabled={searching}>{searching ? "…" : "Chercher"}</button>}</span></label>
          {results.length > 1 && <ul className="plain pick">{results.map((r, i) => (
            <li key={i}><label className="check-row"><input type="radio" name="pl" checked={place === r} onChange={() => setPlace(r)} /> {r.display_name}</label></li>))}</ul>}
          {(results.length > 0 || place) && <PlacePicker candidates={results} value={place && !results.includes(place) ? place : null} selected={results.indexOf(place)}
            onPick={(p) => setPlace(p.index != null ? results[p.index] : { ...p, display_name: p.display_name || label })} />}
          {place && <p className="muted">Position retenue : {place.display_name || `${place.lat.toFixed(4)}, ${place.lon.toFixed(4)}`}</p>}
          <p className="preview">Dossier : <strong>{date}{label && ` ${label}`}</strong></p>
          {err && <p className="error">{err}</p>}
          <button className="btn" onClick={create}>Créer le dossier et choisir les photos</button>
          <p className="muted">{user.is_admin ? "Sans lieu précisé, le site le cherchera tout seul d’après le nom du dossier." : "Le site cherchera le lieu tout seul d’après le nom du dossier ; en cas de doute, l’administrateur le confirmera."}</p>
        </div>
      )}
    </div>
  );

  return (
    <div className="page narrow">
      <header className="pagehead"><div><h1>Importer</h1><p className="muted">Dossier : {album.name}</p></div></header>
      <label className={"drop" + (drag ? " over" : "")} onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files); }}>
        <Icon n="upload" size={28} />
        <strong>Déposez vos photos et vidéos ici</strong>
        <span className="muted">ou touchez pour choisir · les fichiers RAW (.RAF) sont ignorés</span>
        <input type="file" multiple accept="image/*,video/*" hidden onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
      </label>
      {files.length > 0 && <>
        <div className="progress"><div style={{ width: `${total ? (100 * sent) / total : 0}%` }} /></div>
        <p className="muted">{fmtSize(sent)} / {fmtSize(total)}{pending ? " — gardez cette page ouverte" : " — terminé"}</p>
        <ul className="uploads">{files.map((f) => (
          <li key={f.id} className={f.status}>
            <span className="fname">{f.file.name}</span>
            <small className="muted">{fmtSize(f.file.size)}</small>
            <span className="st">{f.status === "wait" ? "En attente" : f.status === "up" ? `${Math.round((100 * f.sent) / f.file.size)} %` : f.status === "done" ? "Envoyé" : f.status === "dup" ? "Déjà présent" : f.msg}</span>
          </li>))}</ul>
      </>}
      <div className="actions"><Link className="btn" to={`/albums/${album.id}`}>Voir le dossier</Link>
        <button className="btn ghost" onClick={() => { setAlbum(null); setFiles([]); setLabel(""); setResults([]); setPlace(null); }}>Autre dossier</button></div>
    </div>
  );
}
