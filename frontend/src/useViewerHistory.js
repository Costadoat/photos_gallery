import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

/**
 * Visionneuse liée à l'historique, pour que le bouton « retour » du téléphone la ferme au lieu de
 * quitter la page. Ouvrir une photo ajoute une entrée (même adresse, état « viewer ») ; revenir en
 * arrière retire cet état, ce qui ferme la visionneuse et laisse sur la page (mosaïque, album…).
 *
 * Renvoie { view, setView, open, close, leave } :
 *  - open(i)  : ouvre la photo i (ajoute l'entrée d'historique si besoin)
 *  - close()  : croix / Échap, repasse par l'historique pour ne pas laisser d'entrée en trop
 *  - leave()  : ferme sans toucher à l'historique (on suit un lien vers une autre page)
 */
export default function useViewerHistory() {
  const location = useLocation();
  const navigate = useNavigate();
  const [view, setView] = useState(null);
  const inViewer = !!(location.state && location.state.viewer);
  const here = { pathname: location.pathname, search: location.search, hash: location.hash };

  const open = (i) => {
    setView(i);
    if (!inViewer) navigate(here, { state: { ...(location.state || {}), viewer: true }, preventScrollReset: true });
  };

  // Retour arrière (ou toute navigation qui retire l'état) : on ferme la visionneuse
  useEffect(() => { if (!inViewer) setView(null); }, [inViewer]);

  // Arrivée sur une entrée qui porte encore l'état « viewer » sans visionneuse ouverte (rechargement,
  // retour depuis un album ouvert par le lien des infos) : on le retire, sinon il faudrait appuyer
  // deux fois sur retour.
  useEffect(() => {
    if (inViewer && view == null) navigate(here, { replace: true, state: null, preventScrollReset: true });
  }, [location.key]); // eslint-disable-line

  const close = () => { if (inViewer) navigate(-1); else setView(null); };
  const leave = () => setView(null);

  return { view, setView, open, close, leave };
}
