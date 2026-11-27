import React, { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useAuth } from "./auth.jsx";
import { Icon } from "./ui.jsx";

/** Recherche + filtres, stockés dans l'adresse (liens partageables, retour arrière fonctionnel). */
export function useFilters() {
  const [sp, setSp] = useSearchParams();
  // hide_wa : « Masquer WhatsApp » est actif par défaut ; l'adresse ne porte ?wa=1 que si on l'a décoché
  const f = { q: sp.get("q") || "", type: sp.get("type") || "", scope: sp.get("scope") || "", date_from: sp.get("date_from") || "", date_to: sp.get("date_to") || "", hide_wa: sp.get("wa") ? "" : "1" };
  const set = (patch) => {
    const n = new URLSearchParams(sp);
    Object.entries(patch).forEach(([k, v]) => {
      const [key, val] = k === "hide_wa" ? ["wa", v ? "" : "1"] : [k, v];
      val ? n.set(key, val) : n.delete(key);
    });
    setSp(n, { replace: true });
  };
  return [f, set];
}

export default function FilterBar({ filters, set, extra }) {
  const { people } = useAuth();
  const [q, setQ] = useState(filters.q);
  const [open, setOpen] = useState(!!(filters.date_from || filters.date_to));
  useEffect(() => setQ(filters.q), [filters.q]);
  const chip = (key, val, label) => (
    <button key={label} className={"chip" + (filters[key] === val ? " on" : "")} onClick={() => set({ [key]: val })}>{label}</button>
  );
  return (
    <div className="filters">
      <form className="search" onSubmit={(e) => { e.preventDefault(); set({ q: q.trim() }); }} role="search">
        <Icon n="search" size={18} />
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Dossier, lieu, nom, description, « juillet 2023 », 12/05/2024…" aria-label="Rechercher" />
        {q && <button type="button" className="icon" onClick={() => { setQ(""); set({ q: "" }); }} aria-label="Effacer"><Icon n="x" size={16} /></button>}
      </form>
      <div className="chips">
        {chip("scope", "", "Tout")}{chip("scope", "albums", "Albums")}
        {people.map((p) => chip("scope", `phone:${p.id}`, `Téléphone de ${p.name}`))}
        <span className="sep" />
        {chip("type", "", "Photos et vidéos")}{chip("type", "photo", "Photos")}{chip("type", "video", "Vidéos")}
        <button className={"chip" + (open ? " on" : "")} onClick={() => setOpen(!open)}><Icon n="filter" size={14} /> Période</button>
        <label className={"chip toggle" + (filters.hide_wa ? " on" : "")}>
          <input type="checkbox" checked={!!filters.hide_wa} onChange={(e) => set({ hide_wa: e.target.checked ? "1" : "" })} /> Masquer WhatsApp
        </label>
        {extra}
      </div>
      {open && (
        <div className="dates">
          <label>Du <input type="date" value={filters.date_from} onChange={(e) => set({ date_from: e.target.value })} /></label>
          <label>au <input type="date" value={filters.date_to} onChange={(e) => set({ date_to: e.target.value })} /></label>
          {(filters.date_from || filters.date_to) && <button className="link" onClick={() => set({ date_from: "", date_to: "" })}>Effacer la période</button>}
        </div>
      )}
    </div>
  );
}
