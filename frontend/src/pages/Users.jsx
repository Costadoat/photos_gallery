import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";

export default function Users() {
  const { user: me, refresh } = useAuth();
  const [list, setList] = useState([]);
  const [f, setF] = useState({ username: "", first_name: "", email: "", password: "", is_admin: false });
  const [err, setErr] = useState("");
  const load = useCallback(() => api("/api/admin/users").then((d) => setList(d.users)), []);
  useEffect(() => { load(); }, [load]);
  const patch = async (u, body) => { try { await api(`/api/admin/users/${u.id}`, { method: "PATCH", body }); load(); refresh(); } catch (e) { alert(e.message); } };
  const create = async (e) => {
    e.preventDefault(); setErr("");
    try { await api("/api/admin/users", { method: "POST", body: f }); setF({ username: "", first_name: "", email: "", password: "", is_admin: false }); load(); refresh(); } catch (x) { setErr(x.message); }
  };
  return (
    <div className="page narrow">
      <header className="pagehead"><h1>Comptes</h1></header>
      <ul className="users">{list.map((u) => (
        <li key={u.id} className={u.is_active ? "" : "dead"}>
          <div><strong>{u.first_name || u.username}</strong> <small className="muted">{u.username}{u.is_admin ? " · administrateur" : ""}{!u.is_active ? " · désactivé" : ""}</small>
            <br /><small className="muted">{u.email || "pas d’adresse mail (nécessaire pour « mot de passe oublié »)"}</small></div>
          <div className="actions">
            <button className="btn small ghost" onClick={() => { const v = prompt("Adresse mail :", u.email); if (v !== null) patch(u, { email: v }); }}>Mail</button>
            <button className="btn small ghost" onClick={() => { const v = prompt(`Nouveau mot de passe pour ${u.username} (8 caractères minimum) :`); if (v) patch(u, { password: v }); }}>Mot de passe</button>
            {u.id !== me.id && <button className="btn small ghost" onClick={() => patch(u, { is_active: !u.is_active })}>{u.is_active ? "Désactiver" : "Réactiver"}</button>}
          </div>
        </li>))}</ul>
      <section className="panel"><h2>Nouveau compte</h2>
        <form className="form" onSubmit={create}>
          <label className="field">Identifiant<input required value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} /></label>
          <label className="field">Prénom affiché<input value={f.first_name} onChange={(e) => setF({ ...f, first_name: e.target.value })} /></label>
          <label className="field">Adresse mail<input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
          <label className="field">Mot de passe<input type="password" required minLength="8" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
          <label className="check-row"><input type="checkbox" checked={f.is_admin} onChange={(e) => setF({ ...f, is_admin: e.target.checked })} /> Administrateur</label>
          {err && <p className="error">{err}</p>}
          <div><button className="btn">Créer le compte</button></div>
          <p className="muted">Un dossier <code>telephones/identifiant</code> est créé pour la synchronisation Syncthing de ce compte.</p>
        </form></section>
    </div>
  );
}
