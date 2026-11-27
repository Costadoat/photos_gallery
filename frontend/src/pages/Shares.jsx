import React, { useCallback, useEffect, useState } from "react";
import { api, qs } from "../api.js";
import Mosaic from "../Mosaic.jsx";
import { copyText, fmtDate, Icon, relTime } from "../ui.jsx";

function Content({ share, onChanged }) {
  const [sel, setSel] = useState(new Set());
  const [k, setK] = useState(0);
  const fetchPage = useCallback((off) => api("/api/media?" + qs({ share: share.id, offset: off, limit: 120 })), [share.id, k]); // eslint-disable-line
  const toggle = (it) => setSel((s) => { const n = new Set(s); n.has(it.id) ? n.delete(it.id) : n.add(it.id); return n; });
  const remove = async () => {
    await api(`/api/shares/${share.id}/media`, { method: "DELETE", body: { media_ids: [...sel] } });
    setSel(new Set()); setK(k + 1); onChanged();
  };
  return (
    <div className="shareContent">
      <p className="muted">Cochez des éléments pour les retirer du lien. Ceux qui viennent d’un dossier partagé en entier ne peuvent pas être retirés un par un.</p>
      {sel.size > 0 && <button className="btn small danger" onClick={remove}>Retirer {sel.size} élément{sel.size > 1 ? "s" : ""}</button>}
      <Mosaic fetchPage={fetchPage} resetKey={`${share.id}-${k}`} selectable selected={sel} onToggle={toggle} groupByDay={false} target={90} empty="Ce lien est vide." />
    </div>
  );
}

export default function Shares() {
  const [list, setList] = useState(null);
  const [open, setOpen] = useState(null);
  const [copied, setCopied] = useState(null);
  const load = useCallback(() => api("/api/shares").then((d) => setList(d.shares)), []);
  useEffect(() => { load(); }, [load]);
  const patch = async (s, body) => { await api(`/api/shares/${s.id}`, { method: "PATCH", body }); load(); };
  const del = async (s) => { if (confirm(`Supprimer définitivement le lien « ${s.name} » ?`)) { await api(`/api/shares/${s.id}`, { method: "DELETE" }); load(); } };
  if (!list) return <div className="page"><p className="muted">Chargement…</p></div>;
  return (
    <div className="page">
      <header className="pagehead"><h1>Partages</h1><span className="muted">Liens temporaires, ouverts sans compte</span></header>
      {!list.length && <p className="empty">Aucun lien. Sélectionnez des photos (bouton « Sélectionner ») ou ouvrez un album puis « Partager ».</p>}
      <ul className="shares">
        {list.map((s) => {
          const dead = s.expired || s.revoked;
          return (
            <li key={s.id} className={dead ? "dead" : ""}>
              <div className="shead">
                <div><strong>{s.name}</strong>
                  <p className="muted">{s.count} élément{s.count > 1 ? "s" : ""}{s.albums.length ? ` · dossier ${s.albums.join(", ")}` : ""} · {s.visits} visite{s.visits > 1 ? "s" : ""}{s.owner ? ` · par ${s.owner}` : ""}</p>
                  <p className={dead ? "warn" : "muted"}>{s.revoked ? "Désactivé" : s.expired ? `Expiré ${relTime(s.expires_at)}` : `Expire ${relTime(s.expires_at)} (${fmtDate(s.expires_at)})`}
                    {s.has_password && <> · <Icon n="lock" size={13} /> mot de passe</>}{!s.allow_download && " · téléchargement désactivé"}</p></div>
                <div className="actions">
                  <button className="btn small" onClick={async () => { await copyText(s.url); setCopied(s.id); setTimeout(() => setCopied(null), 1800); }}>{copied === s.id ? "Copié" : "Copier le lien"}</button>
                  <button className="btn small ghost" onClick={() => patch(s, { extend_days: 7, revoked: false })}>+ 7 jours</button>
                  <button className="btn small ghost" onClick={() => patch(s, { allow_download: !s.allow_download })}>{s.allow_download ? "Interdire" : "Autoriser"} le téléchargement</button>
                  <button className="btn small ghost" onClick={() => patch(s, { revoked: !s.revoked })}>{s.revoked ? "Réactiver" : "Révoquer"}</button>
                  <button className="btn small ghost" onClick={() => setOpen(open === s.id ? null : s.id)}>Contenu</button>
                  <button className="icon" onClick={() => del(s)} aria-label="Supprimer"><Icon n="trash" size={17} /></button>
                </div>
              </div>
              {open === s.id && <Content share={s} onChanged={load} />}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
