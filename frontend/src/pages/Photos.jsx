import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, qs } from "../api.js";
import AlbumCards from "../AlbumCards.jsx";
import FilterBar, { useFilters } from "../FilterBar.jsx";
import Mosaic from "../Mosaic.jsx";
import Viewer from "../Viewer.jsx";
import ShareDialog from "../ShareDialog.jsx";
import { fmtMonth } from "../ui.jsx";
import useViewerHistory from "../useViewerHistory.js";

/** Année et mois en deux menus déroulants (au lieu d'une rangée de boutons par année). */
function Timeline({ months, filters, set }) {
  if (!months.length) return null;
  const years = [...new Set(months.map((m) => m.y))];
  const count = (y) => months.filter((m) => m.y === y).reduce((n, m) => n + m.n, 0);
  const last = (y, m) => String(new Date(y, m, 0).getDate()).padStart(2, "0");
  // année / mois actuellement sélectionnés d'après la période de l'adresse (vide si période personnalisée)
  const cur = (() => {
    const f = filters.date_from, t = filters.date_to;
    if (!f || !t) return { y: "", m: "" };
    const y = f.slice(0, 4), m = f.slice(5, 7);
    if (f === `${y}-01-01` && t === `${y}-12-31`) return { y, m: "" };
    if (f.endsWith("-01") && f.slice(0, 7) === t.slice(0, 7) && t.endsWith("-" + last(+y, +m))) return { y, m };
    return { y: "", m: "" };
  })();
  const pickYear = (y) => set(y ? { date_from: `${y}-01-01`, date_to: `${y}-12-31` } : { date_from: "", date_to: "" });
  const pickMonth = (m) => set(m ? { date_from: `${cur.y}-${m}-01`, date_to: `${cur.y}-${m}-${last(+cur.y, +m)}` } : { date_from: `${cur.y}-01-01`, date_to: `${cur.y}-12-31` });
  return (
    <span className="tl">
      <select className={cur.y ? "on" : ""} value={cur.y} onChange={(e) => pickYear(e.target.value)} aria-label="Année">
        <option value="">Année</option>
        {years.map((y) => <option key={y} value={y}>{y} ({count(y).toLocaleString("fr-FR")})</option>)}
      </select>
      {cur.y && (
        <select className={cur.m ? "on" : ""} value={cur.m} onChange={(e) => pickMonth(e.target.value)} aria-label="Mois">
          <option value="">Toute l’année</option>
          {months.filter((m) => String(m.y) === cur.y).sort((a, b) => a.m - b.m).map((m) => (
            <option key={m.m} value={String(m.m).padStart(2, "0")}>{fmtMonth(m.y, m.m)} ({m.n.toLocaleString("fr-FR")})</option>))}
        </select>
      )}
    </span>
  );
}

export default function Photos() {
  const [f, set] = useFilters();
  const [items, setItems] = useState([]);
  const [count, setCount] = useState(null);
  const [months, setMonths] = useState([]);
  const [selMode, setSelMode] = useState(false);
  const [sel, setSel] = useState(new Set());
  const [share, setShare] = useState(null);
  const [folders, setFolders] = useState([]);
  const [foldersTotal, setFoldersTotal] = useState(0);
  const moreRef = useRef(null);
  const key = JSON.stringify(f);

  const fetchPage = useCallback((off) => api("/api/media?" + qs({ ...f, offset: off, limit: 120 })), [key]); // eslint-disable-line
  useEffect(() => { api("/api/timeline?" + qs({ ...f, date_from: "", date_to: "" })).then((d) => setMonths(d.months)).catch(() => {}); }, [f.q, f.type, f.scope, f.hide_wa]); // eslint-disable-line
  // Les dossiers dont le nom correspond, montrés au-dessus des photos. Les dates et les autres filtres
  // ne s'y appliquent pas : un dossier n'a pas de type ni de propriétaire.
  useEffect(() => {
    if (!f.q.trim()) { setFolders([]); setFoldersTotal(0); return; }
    let live = true;
    api("/api/albums/search?" + qs({ q: f.q })).then((d) => {
      if (live) { setFolders(d.albums || []); setFoldersTotal(d.total || 0); }
    }).catch(() => { if (live) { setFolders([]); setFoldersTotal(0); } });
    return () => { live = false; };
  }, [f.q]);
  // Bouton « retour » du téléphone : il ferme la visionneuse au lieu de quitter la page
  const { view, setView, open: openView, close: closeView, leave } = useViewerHistory();

  const toggle = (it) => setSel((s) => { const n = new Set(s); n.has(it.id) ? n.delete(it.id) : n.add(it.id); return n; });
  const stopSel = () => { setSelMode(false); setSel(new Set()); };

  return (
    <div className="page">
      <header className="pagehead">
        <h1>Photos</h1>
        <span className="muted">{count != null && `${count.toLocaleString("fr-FR")} élément${count > 1 ? "s" : ""}`}</span>
        <span className="spacer" />
        {selMode
          ? <><span>{sel.size} sélectionné{sel.size > 1 ? "s" : ""}</span>
              <button className="btn" disabled={!sel.size} onClick={() => setShare({ media: [...sel] })}>Partager</button>
              <button className="btn ghost" onClick={stopSel}>Annuler</button></>
          : <button className="btn ghost" onClick={() => setSelMode(true)}>Sélectionner</button>}
      </header>
      <FilterBar filters={f} set={set} extra={<Timeline months={months} filters={f} set={set} />} />
      {folders.length > 0 && (
        <section className="foundFolders">
          <h2>Dossiers <small className="muted">{foldersTotal.toLocaleString("fr-FR")}</small></h2>
          <AlbumCards albums={folders} />
          {foldersTotal > folders.length &&
            <p className="muted">Les {folders.length} plus récents sur {foldersTotal.toLocaleString("fr-FR")}.</p>}
          <h2>Photos</h2>
        </section>
      )}
      <Mosaic fetchPage={fetchPage} resetKey={key} selectable={selMode} selected={sel} onToggle={toggle}
        onOpen={openView} onItems={setItems} onCount={setCount} moreRef={moreRef}
        empty={folders.length ? "Aucune photo pour cette recherche, mais des dossiers portent ce nom."
          : f.q || f.type || f.scope || f.date_from ? "Aucun résultat pour cette recherche." : "Pas encore de photos : lancez une analyse dans Administration, ou importez-en."} />
      {view != null && <Viewer items={items} index={view} onIndex={setView} onClose={closeView} onLeave={leave}
        onNeedMore={() => moreRef.current && moreRef.current()} onShare={(it) => setShare({ media: [it.id] })} />}
      {share && <ShareDialog mediaIds={share.media} onClose={() => { setShare(null); stopSel(); }} />}
    </div>
  );
}
