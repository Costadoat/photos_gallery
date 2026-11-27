import React from "react";
import { Link } from "react-router-dom";
import { Icon } from "./ui.jsx";

const jour = (d) => new Date(d + "T12:00").toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });

/**
 * Vignettes de dossiers, partagées par la page Albums et les résultats de recherche.
 * Le dossier garde son nom complet, date comprise — c'est lui qui sert au classement — et la date
 * comme le lieu figurent en dessous.
 */
export default function AlbumCards({ albums }) {
  if (!albums || !albums.length) return null;
  return (
    <div className="cards">
      {albums.map((c) => (
        <Link key={c.id} to={`/albums/${c.id}`} className="card">
          <div className="cover">
            {c.cover ? <img loading="lazy" src={`/f/thumb/${c.cover}`} alt="" /> : <span className="muted">Vide</span>}
          </div>
          <div className="meta">
            <strong>{c.name}</strong>
            <small className="muted">
              {c.date ? jour(c.date) : ""}
              {c.date_end && c.date_end !== c.date ? ` → ${jour(c.date_end)}` : ""}
              {c.count ? ` · ${c.count}` : ""}
            </small>
            {c.place && <small className="muted">{c.place.split(",").slice(0, 2).join(",")}</small>}
            {c.restricted && <Icon n="lock" size={14} />}
            {c.no_place && <small className="muted">non localisé</small>}
            {c.place_query && c.place_status && c.place_status !== "ok" && <small className="warn">lieu à confirmer</small>}
          </div>
        </Link>
      ))}
    </div>
  );
}
