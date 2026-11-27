import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "./api.js";
import PlaceSearch from "./PlaceSearch.jsx";
import { Dialog, Icon, fmtDateTime, fmtExp, fmtSize } from "./ui.jsx";

const SOURCES = {
  file: "Position venue de la photo elle-même.",
  manual: "Position posée à la main.",
  folder: "Position héritée du lieu du dossier.",
};

/** Place une seule photo sur la carte, ou la rend à la règle automatique. */
function PositionDialog({ id, source, onClose, onSaved }) {
  const [q, setQ] = useState("");
  const [chosen, setChosen] = useState(null);
  const [err, setErr] = useState("");
  const envoyer = async (body) => {
    try { await api(`/api/media/${id}`, { method: "PATCH", body }); onSaved(); }
    catch (e) { setErr(e.message); }
  };
  return (
    <Dialog title="Position de cette photo" onClose={onClose}>
      <div className="form">
        <p className="muted">{SOURCES[source] || "Cette photo n’a aucune position."}</p>
        <label className="field">Lieu à chercher
          <input value={q} autoFocus onChange={(e) => { setQ(e.target.value); setChosen(null); }}
            placeholder="Pic d’Orhy" />
        </label>
        <PlaceSearch query={q} chosen={chosen} onChosen={setChosen} />
        <small className="muted">Une position posée ici ne vaut que pour cette photo, et rien ne l’écrasera —
          ni le géocodage du dossier, ni une nouvelle analyse.</small>
        {err && <p className="error">{err}</p>}
        <footer>
          {source === "manual" && <button className="btn ghost" onClick={() => envoyer({ lat: null, lon: null })}>
            Retirer ma position
          </button>}
          <button className="btn ghost" onClick={onClose}>Annuler</button>
          <button className="btn" disabled={!chosen} onClick={() => envoyer({ lat: chosen.lat, lon: chosen.lon })}>
            Placer ici
          </button>
        </footer>
      </div>
    </Dialog>
  );
}

/**
 * Visionneuse plein écran : flèches/balayage, zoom (molette, double-clic), infos, description, vidéo.
 * token : mode invité (pas de GPS, pas d'infos, chemins /f/s/<token>).
 */
export default function Viewer({ items, index, onClose, onLeave, onIndex, onNeedMore, token, onShare }) {
  const it = items[index];
  const base = token ? `/f/s/${token}` : "/f";
  const [info, setInfo] = useState(null);
  const [showInfo, setShowInfo] = useState(false);
  const [z, setZ] = useState({ s: 1, x: 0, y: 0 });
  const drag = useRef(null);
  const pts = useRef(new Map());    // pointeurs posés : deux doigts = pincement
  const pinch = useRef(null);
  const [desc, setDesc] = useState("");
  const [coverTo, setCoverTo] = useState("");
  const [coverMsg, setCoverMsg] = useState("");
  const [pos, setPos] = useState(false);
  const [tick, setTick] = useState(0);   // force la relecture des infos après un changement de position

  const go = useCallback((d) => {
    const n = index + d;
    if (n >= 0 && n < items.length) onIndex(n);
    if (n >= items.length - 6) onNeedMore && onNeedMore();
  }, [index, items.length, onIndex, onNeedMore]);

  useEffect(() => {
    setZ({ s: 1, x: 0, y: 0 });
    pts.current.clear(); pinch.current = null; drag.current = null;
  }, [index]);
  useEffect(() => {
    if (token || !it) return;
    let live = true; setInfo(null);
    api(`/api/media/${it.id}`).then((d) => { if (live) { setInfo(d); setDesc(d.description || ""); setCoverMsg(""); setCoverTo(String(d.album.crumbs[d.album.crumbs.length - 1]?.id || "")); } }).catch(() => {});
    return () => { live = false; };
  }, [it?.id, token, tick]);

  useEffect(() => {
    const k = (e) => {
      if (e.target.tagName === "TEXTAREA") return;
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowLeft") go(-1);
      else if (e.key === "ArrowRight") go(1);
      else if (e.key === "i" && !token) setShowInfo((v) => !v);
    };
    window.addEventListener("keydown", k);
    document.body.style.overflow = "hidden";
    return () => { window.removeEventListener("keydown", k); document.body.style.overflow = ""; };
  }, [go, onClose, token]);

  if (!it) return null;
  const isVideo = it.k === "V";

  const onWheel = (e) => {
    if (isVideo) return;
    setZ((p) => { const s = Math.min(Math.max(p.s * (e.deltaY < 0 ? 1.15 : 0.87), 1), 6); return s === 1 ? { s, x: 0, y: 0 } : { ...p, s }; });
  };
  /** Les deux doigts posés : écartement et milieu. */
  const deux = () => {
    const [a, b] = [...pts.current.values()];
    return { d: Math.hypot(a.x - b.x, a.y - b.y), cx: (a.x + b.x) / 2, cy: (a.y + b.y) / 2 };
  };

  const down = (e) => {
    pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    e.currentTarget.setPointerCapture?.(e.pointerId);
    if (pts.current.size === 2 && !isVideo) {
      const r = e.currentTarget.getBoundingClientRect();
      const { d, cx, cy } = deux();
      pinch.current = { d, cx, cy, s: z.s, x: z.x, y: z.y,
                        ox: r.left + r.width / 2, oy: r.top + r.height / 2 };
      drag.current = null;      // un pincement ne glisse pas
      return;
    }
    drag.current = { x: e.clientX, y: e.clientY, ox: z.x, oy: z.y, moved: false };
  };

  const move = (e) => {
    if (pts.current.has(e.pointerId)) pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const p = pinch.current;
    if (p && pts.current.size >= 2) {
      const { d, cx, cy } = deux();
      const s = Math.min(Math.max(p.s * (d / (p.d || 1)), 1), 6);
      if (s === 1) { setZ({ s: 1, x: 0, y: 0 }); return; }
      // Le point pincé reste sous les doigts : on le repère dans l'image, puis on replace
      // l'image pour qu'il retombe au milieu des deux doigts après grossissement.
      const lx = (p.cx - p.ox - p.x) / p.s, ly = (p.cy - p.oy - p.y) / p.s;
      setZ({ s, x: cx - p.ox - s * lx, y: cy - p.oy - s * ly });
      return;
    }
    const d = drag.current; if (!d || z.s === 1) return;
    d.moved = true; setZ((q) => ({ ...q, x: d.ox + e.clientX - d.x, y: d.oy + e.clientY - d.y }));
  };

  const up = (e) => {
    pts.current.delete(e.pointerId);
    if (pinch.current) {
      if (pts.current.size < 2) pinch.current = null;
      drag.current = null;      // relâcher un pincement ne doit pas changer de photo
      return;
    }
    const d = drag.current; drag.current = null; if (!d) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (z.s === 1 && Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1);
  };
  const saveDesc = async () => {
    if (!info || desc === (info.description || "")) return;
    await api(`/api/media/${it.id}`, { method: "PATCH", body: { description: desc } });
    setInfo({ ...info, description: desc });
  };

  const setCover = async () => {
    try { await api(`/api/albums/${coverTo}/cover`, { method: "POST", body: { media_id: it.id } }); setCoverMsg("Couverture définie."); }
    catch (e) { setCoverMsg(e.message); }
  };
  const ex = info?.exif || {};
  return (
    <div className="viewer">
      <div className="vbar">
        <button className="icon" onClick={onClose} aria-label="Fermer"><Icon n="x" /></button>
        <span className="vcount">{index + 1} / {items.length}{items.length >= 120 && !token ? "+" : ""}</span>
        <span className="spacer" />
        {!token && onShare && <button className="icon" onClick={() => onShare(it)} aria-label="Partager"><Icon n="link" /></button>}
        {(!token || it.allow !== false) && <a className="icon" href={`${base}/download/${it.id}`} aria-label="Télécharger"><Icon n="download" /></a>}
        {!token && <button className={"icon" + (showInfo ? " on" : "")} onClick={() => setShowInfo((v) => !v)} aria-label="Informations"><Icon n="info" /></button>}
      </div>

      {/* touchAction none : sans ça le navigateur capte le pincement pour zoomer la page entière */}
      <div className="stage" style={{ touchAction: isVideo ? "auto" : "none" }}
        onWheel={onWheel} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
        onDoubleClick={() => !isVideo && setZ((p) => (p.s > 1 ? { s: 1, x: 0, y: 0 } : { s: 2.5, x: 0, y: 0 }))}>
        {isVideo ? (
          <video key={it.id} src={`${base}/video/${it.id}`} poster={`${base}/thumb/${it.id}`} controls autoPlay playsInline />
        ) : (
          <img key={it.id} src={`${base}/preview/${it.id}`} alt={it.name} draggable="false"
            style={{ transform: `translate(${z.x}px, ${z.y}px) scale(${z.s})`, cursor: z.s > 1 ? "grab" : "zoom-in" }} />
        )}
      </div>

      {index > 0 && <button className="nav prev" onClick={() => go(-1)} aria-label="Précédent"><Icon n="left" size={26} /></button>}
      {index < items.length - 1 && <button className="nav next" onClick={() => go(1)} aria-label="Suivant"><Icon n="right" size={26} /></button>}

      {showInfo && !token && (
        <aside className="vinfo">
          <h3>{it.name}</h3>
          {info ? (
            <>
              <p className="when">{fmtDateTime(info.t)}</p>
              {info.place && <p><Icon n="pin" size={15} /> {info.place}{info.gps_source === "file" ? "" : " (position du dossier)"}</p>}
              <p><Link to={`/albums/${info.album.id}`} onClick={onLeave || onClose}>{info.album.kind === "phone" ? `Téléphone de ${info.owner || "—"}` : info.album.name}</Link></p>
              <dl>
                {ex.camera && <><dt>Appareil</dt><dd>{ex.camera}</dd></>}
                {ex.lens && <><dt>Objectif</dt><dd>{ex.lens}</dd></>}
                {(ex.f || ex.t || ex.iso || ex.mm) && <><dt>Réglages</dt><dd>{[ex.mm && `${ex.mm} mm`, ex.f && `f/${ex.f}`, ex.t && fmtExp(ex.t), ex.iso && `ISO ${ex.iso}`].filter(Boolean).join(" · ")}</dd></>}
                {ex.film && <><dt>Simulation</dt><dd>{ex.film}</dd></>}
                {info.w && <><dt>Dimensions</dt><dd>{info.w} × {info.h}</dd></>}
                <dt>Poids</dt><dd>{fmtSize(info.size)}</dd>
              </dl>
              <label className="field">Description
                <textarea rows="3" value={desc} onChange={(e) => setDesc(e.target.value)} onBlur={saveDesc} placeholder="Ajouter une description, retrouvable par la recherche" />
              </label>
              {info.can_place && (
                <div className="field">Position
                  <span className="inline">
                    <span className="muted">{SOURCES[info.gps_source] || "Aucune position."}</span>
                    <button type="button" className="btn small ghost" onClick={() => setPos(true)}>
                      {info.gps_source === "manual" ? "Modifier" : "Placer cette photo"}
                    </button>
                  </span>
                </div>
              )}
              {info.album.kind !== "phone" && info.album.crumbs.length > 0 && (
                <div className="field">Couverture d’album
                  {info.album.crumbs.length > 1 && (
                    <select value={coverTo} onChange={(e) => { setCoverTo(e.target.value); setCoverMsg(""); }}>
                      {info.album.crumbs.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>)}
                  <button className="btn small ghost" onClick={setCover}>Utiliser comme couverture</button>
                  {coverMsg && <small className={coverMsg.endsWith(".") && coverMsg.startsWith("Couverture") ? "ok" : "error"}>{coverMsg}</small>}
                </div>
              )}
            </>
          ) : <p className="muted">Chargement…</p>}
        </aside>
      )}

      {pos && info && <PositionDialog id={it.id} source={info.gps_source} onClose={() => setPos(false)}
        onSaved={() => { setPos(false); setTick((t) => t + 1); }} />}
    </div>
  );
}
