import React, { useState } from "react";
import { api, qs } from "./api.js";
import PlacePicker from "./PlacePicker.jsx";

/**
 * Cherche un lieu sur la carte et en retient un.
 *
 * La recherche part sur commande — bouton ou touche Entrée — et jamais à la frappe : la politique d'usage
 * de Nominatim interdit l'autocomplétion (https://operations.osmfoundation.org/policies/nominatim/).
 * Le serveur fait passer ces requêtes devant le travail de fond du worker, donc la réponse arrive vite
 * même pendant une analyse.
 *
 * query   : le texte à chercher (celui du champ « Lieu cherché sur la carte »)
 * chosen  : le lieu retenu, ou null — { label, lat, lon, display_name }
 * onChosen: appelé avec ce même objet, ou null pour annuler
 */
export default function PlaceSearch({ query, chosen, onChosen }) {
  const [results, setResults] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState(null);

  const texte = (query || "").trim();

  const run = async () => {
    if (!texte || busy) return;
    setBusy(true); setErr(""); setSel(null); onChosen(null);
    try {
      const d = await api("/api/geocode?" + qs({ q: texte }));
      setResults(d.results || []);
      if (!d.results || !d.results.length) setErr("Aucun lieu de ce nom. Essayez une autre formulation.");
    } catch (e) {
      setResults(null);
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const retenir = (i, c) => {
    setSel(i);
    onChosen({ label: texte, lat: c.lat, lon: c.lon, display_name: c.display_name || texte });
  };

  const onPick = (c) => {
    if (c.index != null) retenir(c.index, results[c.index]);
    else { setSel(-1); onChosen({ label: texte, lat: c.lat, lon: c.lon, display_name: texte }); }
  };

  return (
    <div className="placeSearch">
      <div className="inline">
        <button type="button" className="btn small ghost" disabled={!texte || busy} onClick={run}>
          {busy ? "Recherche…" : "Chercher ce lieu sur la carte"}
        </button>
        {chosen && <button type="button" className="btn small ghost" onClick={() => { onChosen(null); setSel(null); }}>
          Annuler le choix
        </button>}
      </div>

      {err && <p className="error">{err}</p>}

      {results && results.length > 0 && <>
        <ul className="plain pick">{results.map((c, i) => (
          <li key={i}>
            <label className="check-row">
              <input type="radio" checked={sel === i} onChange={() => retenir(i, c)} /> {c.display_name}
            </label>
          </li>))}
        </ul>
        <PlacePicker candidates={results} value={sel === -1 && chosen ? chosen : null}
          selected={sel >= 0 ? sel : null} onPick={onPick} />
        <small className="muted">Choisissez un candidat, ou cliquez sur la carte pour placer le point vous-même.</small>
      </>}

      {chosen && <p className="ok">Retenu : {chosen.display_name}
        <br /><small className="muted">Enregistré sous le nom « {chosen.label} », partagé par tous les dossiers
        qui cherchent ce même texte.</small></p>}
    </div>
  );
}
