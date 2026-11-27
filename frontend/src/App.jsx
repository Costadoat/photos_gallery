import React, { useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./auth.jsx";
import { Icon } from "./ui.jsx";
import Photos from "./pages/Photos.jsx";
import Albums from "./pages/Albums.jsx";
import MapPage from "./pages/MapPage.jsx";
import Upload from "./pages/Upload.jsx";
import Shares from "./pages/Shares.jsx";
import ShareView from "./pages/ShareView.jsx";
import Places from "./pages/Places.jsx";
import Admin from "./pages/Admin.jsx";
import Users from "./pages/Users.jsx";
import { Account, ForgotPassword, Login, ResetConfirm } from "./pages/AuthPages.jsx";

const MAIN = [
  { to: "/", icon: "photos", label: "Photos", end: true },
  { to: "/albums", icon: "albums", label: "Albums" },
  { to: "/carte", icon: "map", label: "Carte" },
  { to: "/importer", icon: "upload", label: "Importer" },
  { to: "/partages", icon: "link", label: "Partages" },
];

function Shell({ children }) {
  const { user, logout } = useAuth();
  const [menu, setMenu] = useState(false);
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  const loc = useLocation();
  const toggle = () => {
    const t = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = t; localStorage.setItem("theme", t); setTheme(t);
  };
  const more = [
    // Choisir les lieux est réservé à l'administrateur
    ...(user.is_admin ? [{ to: "/lieux", icon: "pin", label: "Lieux à confirmer" }, { to: "/admin", icon: "sliders", label: "Administration" }, { to: "/comptes", icon: "users", label: "Comptes" }] : []),
    { to: "/compte", icon: "user", label: "Mon compte" },
  ];
  const Item = ({ n, onClick }) => (
    <NavLink to={n.to} end={n.end} className="navitem" onClick={onClick}><Icon n={n.icon} /><span>{n.label}</span></NavLink>
  );
  return (
    <div className="shell">
      <nav className="rail" aria-label="Navigation principale">
        <img className="brand" src="/favicon.svg?v=1" alt="" />
        {MAIN.map((n) => <Item key={n.to} n={n} />)}
        <button className={"navitem more" + (menu ? " on" : "")} onClick={() => setMenu(!menu)}><Icon n="sliders" /><span>Plus</span></button>
        <div className="spacer" />
        <button className="navitem" onClick={toggle} aria-label="Changer de thème"><Icon n={theme === "dark" ? "sun" : "moon"} /><span>{theme === "dark" ? "Clair" : "Sombre"}</span></button>
      </nav>
      {menu && (
        <div className="menu" onClick={() => setMenu(false)}>
          <div className="menubox" onClick={(e) => e.stopPropagation()}>
            <p className="who">{user.first_name || user.username}</p>
            {more.map((n) => <Item key={n.to} n={n} onClick={() => setMenu(false)} />)}
            <button className="navitem" onClick={toggle}><Icon n={theme === "dark" ? "sun" : "moon"} /><span>Thème {theme === "dark" ? "clair" : "sombre"}</span></button>
            <button className="navitem" onClick={logout}><Icon n="logout" /><span>Se déconnecter</span></button>
          </div>
        </div>
      )}
      <main key={loc.pathname.split("/")[1]}>{children}</main>
    </div>
  );
}

export default function App() {
  const { loading, user } = useAuth();
  const loc = useLocation();
  if (loc.pathname.startsWith("/s/")) return <Routes><Route path="/s/:token" element={<ShareView />} /></Routes>;
  if (loading) return <div className="boot">…</div>;
  if (!user) {
    return (
      <Routes>
        <Route path="/mot-de-passe-oublie" element={<ForgotPassword />} />
        <Route path="/reinit/:uid/:token" element={<ResetConfirm />} />
        <Route path="*" element={<Login />} />
      </Routes>
    );
  }
  const admin = (el) => (user.is_admin ? el : <Navigate to="/" replace />);
  return (
    <Shell>
      <Routes>
        <Route path="/" element={<Photos />} />
        <Route path="/albums" element={<Albums />} />
        <Route path="/albums/:id" element={<Albums />} />
        <Route path="/carte" element={<MapPage />} />
        <Route path="/importer" element={<Upload />} />
        <Route path="/partages" element={<Shares />} />
        <Route path="/lieux" element={admin(<Places />)} />
        <Route path="/admin" element={admin(<Admin />)} />
        <Route path="/comptes" element={admin(<Users />)} />
        <Route path="/compte" element={<Account />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Shell>
  );
}
