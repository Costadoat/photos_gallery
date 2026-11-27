import React, { useEffect, useRef } from "react";
import L from "leaflet";

// Fournisseur cartographique
export const OSM =
  "https://tile.openstreetmap.org/{z}/{x}/{y}.png";

export const ATTR =
  '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';

// Création des marqueurs
const pin = (c) =>
  L.divIcon({
    className: "pin-wrap",
    html: `<span class="pin ${c || ""}"></span>`,
    iconSize: [22, 22],
    iconAnchor: [11, 22],
  });

/**
 * Mini-carte :
 * - Affiche les lieux candidats
 * - Permet de sélectionner un candidat
 * - Permet de placer un point manuellement
 * - Centre automatiquement la carte
 */
export default function PlacePicker({
  candidates = [],
  value,
  onPick,
  selected,
}) {
  const el = useRef(null);
  const map = useRef(null);
  const layer = useRef(null);
  const onPickRef = useRef(onPick);

  // Toujours utiliser la dernière fonction onPick
  useEffect(() => {
    onPickRef.current = onPick;
  }, [onPick]);

  // Initialisation de la carte
  useEffect(() => {
    if (!el.current || map.current) return;

    const instance = L.map(el.current, {
      scrollWheelZoom: false,
      zoomControl: true,
    }).setView([46.6, 2.4], 4);

    map.current = instance;

    // Fond cartographique
    L.tileLayer(OSM, {
      attribution: ATTR,
      maxZoom: 19,
      crossOrigin: true,
    }).addTo(instance);

    // Couche des marqueurs
    layer.current = L.layerGroup().addTo(instance);

    // Sélection manuelle
    instance.on("click", (e) => {
      onPickRef.current({
        lat: e.latlng.lat,
        lon: e.latlng.lng,
        display_name: "",
        manual: true,
      });
    });

    // Ajustement de l'affichage
    const timer = setTimeout(() => {
      instance.invalidateSize();
    }, 150);

    return () => {
      clearTimeout(timer);
      instance.remove();
      map.current = null;
      layer.current = null;
    };
  }, []);

  // Affichage des candidats
  useEffect(() => {
    if (!map.current || !layer.current) return;

    layer.current.clearLayers();

    const pts = [];

    candidates.forEach((c, i) => {
      const lat = Number(c.lat);
      const lon = Number(c.lon);

      if (!Number.isFinite(lat) || !Number.isFinite(lon)) {
        return;
      }

      const marker = L.marker([lat, lon], {
        icon: pin(i === selected ? "sel" : ""),
        title: c.display_name || "",
      });

      marker.on("click", (e) => {
        L.DomEvent.stopPropagation(e);

        onPickRef.current({
          ...c,
          index: i,
        });
      });

      marker.addTo(layer.current);

      pts.push([lat, lon]);
    });

    // Position manuelle
    if (value) {
      const lat = Number(value.lat);
      const lon = Number(value.lon);

      if (Number.isFinite(lat) && Number.isFinite(lon)) {
        L.marker([lat, lon], {
          icon: pin("sel"),
        }).addTo(layer.current);

        pts.push([lat, lon]);
      }
    }

    // Recentrage automatique
    if (pts.length === 1) {
      map.current.setView(pts[0], 11);
    } else if (pts.length > 1) {
      map.current.fitBounds(pts, {
        padding: [30, 30],
        maxZoom: 12,
      });
    }
  }, [candidates, value, selected]);

  return (
    <div
      ref={el}
      className="miniMap"
      style={{
        width: "100%",
        height: "350px",
        borderRadius: "10px",
        overflow: "hidden",
      }}
    />
  );
}
