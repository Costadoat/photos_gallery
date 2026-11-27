import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigationType, useParams } from "react-router-dom";
import { api, qs } from "../api.js";
import { useAuth } from "../auth.jsx";
import Mosaic from "../Mosaic.jsx";
import Viewer from "../Viewer.jsx";
import ShareDialog from "../ShareDialog.jsx";
import AlbumCards from "../AlbumCards.jsx";
import PlaceSearch from "../PlaceSearch.jsx";
import { Dialog, fmtDay, Icon } from "../ui.jsx";
import useViewerHistory from "../useViewerHistory.js";

// Dernier contenu reçu pour chaque dossier : au retour arrière, la liste s'affiche aussitôt, à la même
// hauteur, au lieu de passer par « Chargement… » (la page vide faisait perdre la position).
const cache = new Map();

// Position de défilement par entrée d'historique, gardée le temps de l'onglet (survit au rechargement).
const SCROLL = "albums-scroll:";
const savedY = (key) => { try { return +sessionStorage.getItem(SCROLL + key) || 0; } catch { return 0; } };
const saveY = (key, y) => { try { sessionStorage.setItem(SCROLL + key, String(Math.round(y))); } catch { /* stockage indisponible */ } };

/** Descend à y, en attendant (une seconde au plus) que la page soit assez haute pour l'atteindre. */
function scrollToWhenReady(y) {
  let n = 0;
  const step = () => {
    const max = document.documentElement.scrollHeight - window.innerHeight;
    if (max >= y || n++ > 60) window.scrollTo(0, y);
    else requestAnimationFrame(step);
  };
  step();
}

// Le dossier garde son nom, date comprise : c'est lui qui sert au classement. Le lieu figure en dessous.
const title = (a) => a.name;

function Props({ album, onClose, onSaved }) {
  const { people, user } = useAuth();
  const [desc, setDesc] = useState(album.description || "");
  const [place, setPlace] = useState(album.place_query || "");
  const [chosen, setChosen] = useState(null);   // candidat retenu dans la recherche, le cas échéant
  const [noPlace, setNoPlace] = useState(!!album.no_place);
  const [restricted, setRestricted] = useState(album.restricted);
  const [allowed, setAllowed] = useState(new Set(album.allowed_users || []));
  const [children, setChildren] = useState(true);
  const save = async () => {
    const body = { description: desc };
    if (user.is_admin) Object.assign(body, { place_query: place, no_place: noPlace, restricted, allowed_users: [...allowed], apply_children: children });
    if (user.is_admin && chosen && !noPlace) body.place = chosen;   // lieu choisi à la main : prioritaire
    await api(`/api/albums/${album.id}/update`, { method: "POST", body });
    onSaved();
  };
  return (
    <Dialog title="Propriétés du dossier" onClose={onClose}>
      <div className="form">
        <label className="field">Description<textarea rows="3" value={desc} onChange={(e) => setDesc(e.target.value)} /></label>
        {user.is_admin && <>
          <label className="check-row"><input type="checkbox" checked={noPlace} onChange={(e) => setNoPlace(e.target.checked)} /> Ne pas localiser ce dossier</label>
          {noPlace
            ? <small className="muted">Ne concerne que ce dossier : ses sous-dossiers ne sont pas touchés et gardent leur propre lieu. Les photos de ce dossier n’héritent d’aucune position ; une photo qui contient sa propre position GPS la garde.</small>
            : <>
                <label className="field">Lieu cherché sur la carte<input value={place} onChange={(e) => { setPlace(e.target.value); setChosen(null); }} placeholder="Lisbonne, Portugal" /></label>
                <small className="muted">Laissez vide pour la règle automatique : un dossier daté (« 1990-05-29 Biscarosse ») est cherché d’après son nom, un dossier de classement (« Famille », « Plans ») reprend le lieu de son dossier parent. Tapez un lieu pour imposer le vôtre.</small>
                <PlaceSearch query={place} chosen={chosen} onChosen={setChosen} />
                <small className="muted">Sans recherche, le lieu sera cherché en tâche de fond et pourra demander une confirmation dans Administration. En choisissant ici, il est posé tout de suite.</small></>}
          <label className="check-row"><input type="checkbox" checked={restricted} onChange={(e) => setRestricted(e.target.checked)} /> Restreindre l’accès à certains comptes</label>
          {restricted && <div className="people">{people.map((p) => (
            <label key={p.id} className="check-row"><input type="checkbox" checked={allowed.has(p.id)} onChange={() => setAllowed((s) => { const n = new Set(s); n.has(p.id) ? n.delete(p.id) : n.add(p.id); return n; })} /> {p.name}</label>))}
            <small className="muted">Vous (administrateur) voyez toujours tout.</small></div>}
          <label className="check-row"><input type="checkbox" checked={children} onChange={(e) => setChildren(e.target.checked)} /> Appliquer l’accès à tous les sous-dossiers</label>
        </>}
        {album.cover_manual && (
          <div className="field">Couverture
            <span className="inline"><span>Choisie à la main.</span>
              <button type="button" className="btn small ghost" onClick={async () => { await api(`/api/albums/${album.id}/cover`, { method: "POST", body: { media_id: null } }); onSaved(); }}>Revenir au choix automatique</button></span>
          </div>)}
        <small className="muted">Pour choisir la couverture : ouvrez une photo, puis « Infos » (i) &gt; « Utiliser comme couverture ». Sans choix, le site prend la photo du milieu du dossier.</small>
        <footer><button className="btn ghost" onClick={onClose}>Annuler</button><button className="btn" onClick={save}>Enregistrer</button></footer>
      </div>
    </Dialog>
  );
}

export default function Albums() {
  const { id = "root" } = useParams();
  const { user } = useAuth();
  const [loaded, setLoaded] = useState(null);   // { id, d } : la réponse et le dossier qu'elle concerne
  const [err, setErr] = useState("");
  const [items, setItems] = useState([]);
  const { view, setView, open: openView, close: closeView, leave } = useViewerHistory();
  const [share, setShare] = useState(null);
  const [props, setProps] = useState(false);
  const moreRef = useRef(null);

  // Données du dossier affiché : la réponse si elle le concerne, sinon la dernière connue (cache)
  const data = loaded && loaded.id === id ? loaded.d : cache.get(id) || null;
  const load = useCallback(() => api(`/api/albums/${id}`).then((d) => { cache.set(id, d); setLoaded({ id, d }); setErr(""); })
    .catch((e) => setErr(e.message)), [id]);
  useEffect(() => { setErr(""); load(); }, [load]);

  // Défilement : on note la position de chaque entrée d'historique. En ouvrant un dossier on repart du
  // haut ; en revenant en arrière on retrouve la hauteur du dossier qu'on avait ouvert.
  const location = useLocation();
  const navType = useNavigationType();
  const keyRef = useRef(location.key);
  const pending = useRef(null);
  useLayoutEffect(() => { keyRef.current = location.key; }, [location.key]);
  useEffect(() => {
    const prev = window.history.scrollRestoration;
    window.history.scrollRestoration = "manual";   // c'est nous qui replaçons la page, pas le navigateur
    const onScroll = () => saveY(keyRef.current, window.scrollY);
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => { window.removeEventListener("scroll", onScroll); window.history.scrollRestoration = prev; };
  }, []);
  useLayoutEffect(() => { pending.current = navType === "POP" ? savedY(location.key) : 0; }, [id]); // eslint-disable-line
  useLayoutEffect(() => {
    if (!data || pending.current == null) return;
    scrollToWhenReady(pending.current);
    pending.current = null;
  }, [id, !!data]); // eslint-disable-line

  const fetchPage = useCallback((off) => api("/api/media?" + qs({ album: id, offset: off, limit: 120 })), [id]);
  if (err) return <div className="page"><p className="error">{err}</p></div>;
  if (!data) return <div className="page"><p className="muted">Chargement…</p></div>;
  const a = data.album;

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Fil d’Ariane">
        <Link to="/albums">Albums</Link>
        {data.crumbs.map((c) => <React.Fragment key={c.id}><span>/</span><Link to={`/albums/${c.id}`}>{c.name}</Link></React.Fragment>)}
      </nav>
      <header className="pagehead">
        <div>
          <h1>{a ? title(a) : "Albums"}</h1>
          {a && <p className="muted">{fmtDay(a.date)}{a.date_end && a.date_end !== a.date && ` → ${fmtDay(a.date_end)}`}{a.place && ` · ${a.place.split(",").slice(0, 2).join(",")}`} · {a.count} élément{a.count > 1 ? "s" : ""}{a.restricted && " · accès restreint"}{a.no_place && " · non localisé"}</p>}
          {a?.description && <p>{a.description}</p>}
        </div>
        <span className="spacer" />
        {a && <div className="actions">
          <Link className="btn ghost" to={`/importer?album=${a.id}`}><Icon n="upload" size={16} /> Importer ici</Link>
          <button className="btn ghost" onClick={() => setShare({ albums: [a.id] })}><Icon n="link" size={16} /> Partager</button>
          <a className="btn ghost" href={`/api/albums/${a.id}/zip`}><Icon n="download" size={16} /> ZIP</a>
          {user.is_admin && <button className="btn ghost" onClick={async () => { await api(`/api/albums/${a.id}/scan`, { method: "POST" }); alert("Analyse du dossier programmée : suivez-la dans Administration."); }}><Icon n="refresh" size={16} /> Réanalyser</button>}
          <button className="btn ghost" onClick={() => setProps(true)}>Propriétés</button>
        </div>}
      </header>

      <AlbumCards albums={data.children} />
      {a && <Mosaic fetchPage={fetchPage} resetKey={id} groupByDay={false} onOpen={openView} onItems={setItems} moreRef={moreRef}
        empty={data.children.length ? "" : "Ce dossier ne contient pas encore de photos."} />}
      {!a && !data.children.length && <p className="empty">Aucun album. Importez des photos ou déposez un dossier dans « albums » (par exemple « 2026-10-31 Lisbonne »).</p>}
      {view != null && <Viewer items={items} index={view} onIndex={setView} onClose={closeView} onLeave={leave}
        onNeedMore={() => moreRef.current && moreRef.current()} onShare={(it) => setShare({ media: [it.id] })} />}
      {share && <ShareDialog mediaIds={share.media} albumIds={share.albums} onClose={() => setShare(null)} />}
      {props && <Props album={a} onClose={() => setProps(false)} onSaved={() => { setProps(false); load(); }} />}
    </div>
  );
}
