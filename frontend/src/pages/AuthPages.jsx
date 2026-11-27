import React, { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";

const Frame = ({ title, children }) => (
  <div className="center-card"><img className="brand big" src="/favicon.svg?v=1" alt="" /><h1>{title}</h1>{children}</div>
);

export function Login() {
  const { refresh } = useAuth();
  const [u, setU] = useState(""), [p, setP] = useState(""), [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  const go = async (e) => {
    e.preventDefault(); setBusy(true); setErr("");
    try { await api("/api/auth/login", { method: "POST", body: { username: u, password: p } }); await refresh(); }
    catch (x) { setErr(x.message); setBusy(false); }
  };
  return (
    <Frame title="Photos de famille">
      <form className="form" onSubmit={go}>
        <label className="field">Identifiant<input autoFocus autoCapitalize="none" autoComplete="username" value={u} onChange={(e) => setU(e.target.value)} /></label>
        <label className="field">Mot de passe<input type="password" autoComplete="current-password" value={p} onChange={(e) => setP(e.target.value)} /></label>
        {err && <p className="error" role="alert">{err}</p>}
        <button className="btn" disabled={busy}>Se connecter</button>
        <Link to="/mot-de-passe-oublie" className="link">Mot de passe oublié ?</Link>
      </form>
    </Frame>
  );
}

export function ForgotPassword() {
  const [v, setV] = useState(""), [sent, setSent] = useState(false), [err, setErr] = useState("");
  const go = async (e) => { e.preventDefault(); try { await api("/api/auth/reset", { method: "POST", body: { identifier: v } }); setSent(true); } catch (x) { setErr(x.message); } };
  return (
    <Frame title="Mot de passe oublié">
      {sent ? <p>Si ce compte a une adresse mail, un lien de réinitialisation vient d’y être envoyé.</p> : (
        <form className="form" onSubmit={go}>
          <label className="field">Identifiant ou adresse mail<input autoFocus value={v} onChange={(e) => setV(e.target.value)} /></label>
          {err && <p className="error">{err}</p>}<button className="btn">Envoyer le lien</button>
        </form>)}
      <Link to="/" className="link">Retour à la connexion</Link>
    </Frame>
  );
}

export function ResetConfirm() {
  const { uid, token } = useParams();
  const nav = useNavigate();
  const [p, setP] = useState(""), [err, setErr] = useState(""), [ok, setOk] = useState(false);
  const go = async (e) => { e.preventDefault(); try { await api("/api/auth/reset/confirm", { method: "POST", body: { uid, token, password: p } }); setOk(true); } catch (x) { setErr(x.message); } };
  return (
    <Frame title="Nouveau mot de passe">
      {ok ? <><p>Mot de passe modifié.</p><button className="btn" onClick={() => nav("/")}>Se connecter</button></> : (
        <form className="form" onSubmit={go}>
          <label className="field">Nouveau mot de passe (8 caractères minimum)<input type="password" autoFocus value={p} onChange={(e) => setP(e.target.value)} /></label>
          {err && <p className="error">{err}</p>}<button className="btn">Enregistrer</button>
        </form>)}
    </Frame>
  );
}

export function Account() {
  const { user, logout } = useAuth();
  const [o, setO] = useState(""), [n, setN] = useState(""), [msg, setMsg] = useState(""), [err, setErr] = useState("");
  const go = async (e) => {
    e.preventDefault(); setErr(""); setMsg("");
    try { await api("/api/auth/password", { method: "POST", body: { old: o, new: n } }); setMsg("Mot de passe modifié."); setO(""); setN(""); } catch (x) { setErr(x.message); }
  };
  return (
    <div className="page narrow">
      <header className="pagehead"><h1>Mon compte</h1></header>
      <p>Connecté en tant que <strong>{user.first_name || user.username}</strong>{user.is_admin && " (administrateur)"}.</p>
      <section className="panel"><h2>Changer de mot de passe</h2>
        <form className="form" onSubmit={go}>
          <label className="field">Mot de passe actuel<input type="password" value={o} onChange={(e) => setO(e.target.value)} autoComplete="current-password" /></label>
          <label className="field">Nouveau mot de passe<input type="password" value={n} onChange={(e) => setN(e.target.value)} autoComplete="new-password" /></label>
          {err && <p className="error">{err}</p>}{msg && <p className="ok">{msg}</p>}
          <div><button className="btn">Modifier</button></div>
        </form></section>
      <button className="btn ghost" onClick={logout}>Se déconnecter</button>
    </div>
  );
}
