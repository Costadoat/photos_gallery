import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api.js";
import PlacePicker from "../PlacePicker.jsx";

/** Tolère l'ancienne forme de l'API, où les dossiers n'étaient qu'une liste de noms : le backend et
 *  le frontend se déploient séparément, et une page blanche serait une punition disproportionnée. */
const dossiersDe = (albums) => (albums || []).map((a) =>
  typeof a === "string" ? { id: null, name: a, path: a } : { id: a.id, name: a.name || "", path: a.path || "" });

function PlaceCard({ p, onDone }) {
  const [sel, setSel] = useState(p.candidates.length === 1 ? 0 : null);
  const [manual, setManual] = useState(null);
  const [label, setLabel] = useState(p.label);
  const [err, setErr] = useState("");
  const dossiers = dossiersDe(p.albums);
  const total = p.albums_total || dossiers.length;
  const validate = async () => {
    try { await api(`/api/places/${p.id}`, { method: "POST", body: manual ? { lat: manual.lat, lon: manual.lon, display_name: p.label } : { candidate: sel } }); onDone(); }
    catch (e) { setErr(e.message); }
  };
  const retry = async () => { await api(`/api/places/${p.id}`, { method: "POST", body: { label } }); onDone(); };
  const noPlace = async () => {
    const n = total;
    if (!window.confirm(`Ne plus chercher de lieu pour « ${p.label} » ?\n\n${n} dossier${n > 1 ? "s" : ""} `
      + `concerné${n > 1 ? "s" : ""}. Leurs photos perdront la position héritée du dossier ; celles qui ont `
      + `leur propre GPS la gardent.`)) return;
    try { await api(`/api/places/${p.id}`, { method: "POST", body: { no_place: true } }); onDone(); }
    catch (e) { setErr(e.message); }
  };
  // Une proposition du voisinage s'applique directement : elle porte déjà des coordonnées établies.
  const useSuggestion = async (sg) => {
    try { await api(`/api/places/${p.id}`, { method: "POST", body: { lat: sg.lat, lon: sg.lon, display_name: sg.display_name } }); onDone(); }
    catch (e) { setErr(e.message); }
  };
  return (
    <li className="placeCard">
      <h3>{p.label} <small className="muted">{p.status === "notfound" ? "introuvable" : p.status === "pending" ? "recherche en cours…" : "plusieurs possibilités"}</small></h3>
      <p className="muted">{p.media.toLocaleString("fr-FR")} photo{p.media > 1 ? "s" : ""} dans {total} dossier{total > 1 ? "s" : ""}</p>
      <ul className="plain paths">{dossiers.map((a, i) => {
        const parents = a.path.replace(/^albums\//, "").split("/").slice(0, -1).join(" / ");
        return (
          <li key={a.id || i}>
            {parents && <small className="muted">{parents} / </small>}
            {a.id ? <Link to={`/albums/${a.id}`}>{a.name}</Link> : a.name}
          </li>);
      })}</ul>
      {total > dossiers.length &&
        <p className="muted">… et {total - dossiers.length} autre{total - dossiers.length > 1 ? "s" : ""}.</p>}
      {p.status !== "pending" && <>
        {(p.suggestions || []).length > 0 && <div className="suggestions">
          <p className="muted">Autour de ce dossier, ces lieux sont déjà établis :</p>
          <div className="inline">{p.suggestions.map((sg, i) => (
            <button key={i} type="button" className="btn small" onClick={() => useSuggestion(sg)}
              title={sg.display_name}>
              {sg.label} <small className="muted">({sg.source}{sg.count > 1 ? ` ×${sg.count}` : ""})</small>
            </button>))}
          </div>
        </div>}
        {p.candidates.length > 0 && <ul className="plain pick">{p.candidates.map((c, i) => (
          <li key={i}><label className="check-row"><input type="radio" checked={sel === i && !manual} onChange={() => { setSel(i); setManual(null); }} /> {c.display_name}</label></li>))}</ul>}
        <PlacePicker candidates={p.candidates} value={manual} selected={manual ? -1 : sel}
          onPick={(c) => (c.index != null ? (setSel(c.index), setManual(null)) : setManual({ lat: c.lat, lon: c.lon }))} />
        <p className="muted">Choisissez un candidat, cliquez sur la carte pour placer le point vous-même,
          ou reformulez le nom cherché puis relancez la recherche.</p>
        <div className="inline">
          <button className="btn" disabled={sel == null && !manual} onClick={validate}>Valider ce lieu</button>
          <button className="btn ghost" onClick={noPlace} title="Ce nom ne désigne aucun lieu">Ne pas localiser</button>
          <input value={label} onChange={(e) => setLabel(e.target.value)} aria-label="Reformuler le lieu" />
          <button className="btn ghost" onClick={retry}>Chercher à nouveau</button>
        </div>
        {err && <p className="error">{err}</p>}
      </>}
    </li>
  );
}

export default function Places() {
  const [list, setList] = useState(null);
  const load = useCallback(async () => {
     try {
       const data = await api("/api/places");
       setList(data.places);
     } catch (error) {
       console.error("Erreur chargement des lieux :", error);
     }
   }, []);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);
  if (!list) return <div className="page"><p className="muted">Chargement…</p></div>;
  return (
    <div className="page narrow">
      <header className="pagehead"><div><h1>Lieux à confirmer</h1>
        <p className="muted">Le site ne devine jamais : quand un nom de dossier est ambigu ou introuvable, c’est ici que vous tranchez. La position est enregistrée pour tout le dossier.</p></div></header>
      {!list.length && <p className="empty">Rien à confirmer, tous les lieux sont placés.</p>}
      <ul className="placeList">{list.map((p) => <PlaceCard key={p.id + p.label + p.status} p={p} onDone={load} />)}</ul>
      {list.length > 20 && <p className="muted">{list.length} lieux à trancher. Les propositions venues du
        dossier parent ou des sous-dossiers règlent les plus faciles en un clic.</p>}
    </div>
  );
}
