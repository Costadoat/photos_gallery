import React, { useCallback, useEffect, useRef, useState } from "react";
import L from "leaflet";
import { api, qs } from "../api.js";
import FilterBar, { useFilters } from "../FilterBar.jsx";
import Mosaic from "../Mosaic.jsx";
import Viewer from "../Viewer.jsx";
import ShareDialog from "../ShareDialog.jsx";
import { ATTR, OSM } from "../PlacePicker.jsx";

/** Carte plein écran : bulles de regroupement (calculées côté serveur), photos de la zone visible dans le panneau. */
export default function MapPage() {
  const [f, set] = useFilters();
  const el = useRef(null), map = useRef(null), layer = useRef(null), fRef = useRef(f), seq = useRef(0), timer = useRef(null);
  const [bbox, setBbox] = useState("");
  const [total, setTotal] = useState(null);
  const [view, setView] = useState(null);
  const [items, setItems] = useState([]);
  const [viewItems, setViewItems] = useState(null);
  const [share, setShare] = useState(null);
  const [sheet, setSheet] = useState(false);
  const moreRef = useRef(null);
  const key = JSON.stringify(f);
  fRef.current = f;

  const refresh = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      const m = map.current; if (!m) return;
      const b = m.getBounds(), box = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map((x) => x.toFixed(6)).join(",");
      const my = ++seq.current;
      const d = await api("/api/map/clusters?" + qs({ ...fRef.current, bbox: box, zoom: m.getZoom() })).catch(() => null);
      if (!d || my !== seq.current) return;
      layer.current.clearLayers();
      d.clusters.forEach((c) => {
        const tilt = ((c.id * 7) % 9) - 4;
        const icon = L.divIcon({ className: "print-wrap", iconSize: [58, 58], iconAnchor: [29, 29],
          html: `<div class="print" style="--tilt:${tilt}deg"><img src="/f/thumb/${c.id}" alt="" />${c.n > 1 ? `<b>${c.n > 999 ? "999+" : c.n}</b>` : ""}</div>` });
        L.marker([c.lat, c.lon], { icon }).on("click", async () => {
          if (c.n === 1 || m.getZoom() >= 18) {
            const e = 0.0004 * (c.n === 1 ? 1 : 3);
            const r = await api("/api/media?" + qs({ ...fRef.current, bbox: [c.lon - e, c.lat - e, c.lon + e, c.lat + e].join(","), limit: 200 }));
            const i = r.items.findIndex((x) => x.id === c.id);
            setViewItems(r.items); setView(Math.max(i, 0));
          } else m.flyTo([c.lat, c.lon], Math.min(m.getZoom() + 3, 19), { duration: 0.6 });
        }).addTo(layer.current);
      });
      setBbox(box);
    }, 180);
  }, []);

  useEffect(() => {
    const m = L.map(el.current, { zoomControl: true, worldCopyJump: false }).setView([46.6, 2.4], 5);
    L.tileLayer(OSM, { attribution: ATTR, maxZoom: 19 }).addTo(m);
    layer.current = L.layerGroup().addTo(m); map.current = m;
    m.on("moveend", refresh);
    return () => { m.remove(); map.current = null; };
  }, [refresh]);

  useEffect(() => {  // filtres modifiés : on recadre sur les résultats puis on recharge
    api("/api/map/clusters?" + qs({ ...f, init: 1 })).then((d) => {
      setTotal(d.total);
      if (d.bounds) map.current.fitBounds(d.bounds, { padding: [60, 60], maxZoom: 14 });
      refresh();  // moveend ne part pas si la vue ne change pas
    }).catch(() => {});
  }, [key]); // eslint-disable-line

  const fetchPage = useCallback((off) => api("/api/media?" + qs({ ...f, bbox, has_gps: 1, offset: off, limit: 80 })), [key, bbox]); // eslint-disable-line
  const list = viewItems || items;

  return (
    <div className="mapPage">
      <div className="mapTop"><FilterBar filters={f} set={set} /></div>
      <div className="mapBody">
        <div ref={el} className="map" />
        <aside className={"mapPanel" + (sheet ? " open" : "")}>
          <button className="handle" onClick={() => setSheet(!sheet)} aria-label="Agrandir ou réduire le panneau"><span /></button>
          <p className="muted pad">{total === 0 ? "Aucune photo localisée pour ces critères." : "Photos de la zone visible"}</p>
          {bbox && <Mosaic fetchPage={fetchPage} resetKey={key + bbox} groupByDay={false} target={110} onItems={setItems}
            onOpen={(i) => { setViewItems(null); setView(i); }} moreRef={moreRef} empty="Aucune photo dans cette zone." />}
        </aside>
      </div>
      {view != null && <Viewer items={list} index={view} onIndex={setView} onClose={() => { setView(null); setViewItems(null); }}
        onNeedMore={() => !viewItems && moreRef.current && moreRef.current()} onShare={(it) => setShare({ media: [it.id] })} />}
      {share && <ShareDialog mediaIds={share.media} onClose={() => setShare(null)} />}
    </div>
  );
}
