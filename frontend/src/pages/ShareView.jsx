import React, { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api.js";
import Mosaic from "../Mosaic.jsx";
import Viewer from "../Viewer.jsx";
import { fmtDate, Icon } from "../ui.jsx";

/** Page invité : pas de compte, pas de menu, pas de carte, jamais de position GPS. */
export default function ShareView() {
  const { token } = useParams();
  const [info, setInfo] = useState(null);
  const [state, setState] = useState("loading");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [items, setItems] = useState([]);
  const [view, setView] = useState(null);
  const moreRef = useRef(null);

  const load = useCallback(() => api(`/api/s/${token}`).then((d) => { setInfo(d); setState(d.locked ? "locked" : "ok"); })
    .catch((e) => setState(e.status === 410 ? "expired" : "missing")), [token]);
  useEffect(() => { load(); }, [load]);
  const unlock = async (e) => {
    e.preventDefault(); setErr("");
    try { await api(`/api/s/${token}/unlock`, { method: "POST", body: { password: pw } }); load(); } catch (x) { setErr(x.message); }
  };
  const fetchPage = useCallback((off) => api(`/api/s/${token}/items?offset=${off}`).then((d) => ({ ...d, items: d.items.map((i) => ({ ...i, _src: `/f/s/${token}/thumb/${i.id}` })) })), [token]);

  if (state === "loading") return <div className="boot">…</div>;
  if (state === "expired" || state === "missing") return (
    <div className="center-card"><h1>{state === "expired" ? "Ce lien a expiré" : "Lien introuvable"}</h1>
      <p className="muted">{state === "expired" ? "Demandez à la personne qui vous l’a envoyé de le renouveler." : "Vérifiez l’adresse reçue."}</p></div>
  );
  if (state === "locked") return (
    <div className="center-card"><h1>{info.name}</h1><p className="muted">Ce partage est protégé par un mot de passe.</p>
      <form className="form" onSubmit={unlock}><input type="password" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="Mot de passe" autoFocus />
        {err && <p className="error">{err}</p>}<button className="btn">Ouvrir</button></form></div>
  );
  return (
    <div className="guest">
      <header className="pagehead">
        <div><h1>{info.name}</h1><p className="muted">{info.count} élément{info.count > 1 ? "s" : ""} · disponible jusqu’au {fmtDate(info.expires_at)}</p></div>
        <span className="spacer" />
        {info.allow_download && <a className="btn" href={`/f/s/${token}/zip`}><Icon n="download" size={16} /> Tout télécharger (ZIP)</a>}
      </header>
      <Mosaic fetchPage={fetchPage} resetKey={token} groupByDay onOpen={setView} onItems={setItems} moreRef={moreRef} />
      {view != null && <Viewer token={token} items={items.map((i) => ({ ...i, allow: info.allow_download }))} index={view} onIndex={setView}
        onClose={() => setView(null)} onNeedMore={() => moreRef.current && moreRef.current()} />}
    </div>
  );
}
