import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Icon, fmtDay, fmtDur } from "./ui.jsx";

const GAP = 4;

/** Rangées justifiées : chaque photo garde son format, la rangée remplit toute la largeur. */
export function layoutRows(items, width, target, groupByDay) {
  const rows = []; let cur = [], sum = 0, prevDay = null;
  const flush = (last) => {
    if (!cur.length) return;
    const gaps = GAP * (cur.length - 1), h = (width - gaps) / sum;
    const height = last && h > target * 1.3 ? target : h;
    rows.push({ type: "row", height, items: cur.map((it) => ({ it, w: (it.w && it.h ? it.w / it.h : 1.5) * height })) });
    cur = []; sum = 0;
  };
  items.forEach((it, i) => {
    if (groupByDay && it.day !== prevDay) { flush(true); rows.push({ type: "head", day: it.day }); prevDay = it.day; }
    const r = it.w && it.h ? Math.min(Math.max(it.w / it.h, 0.4), 3) : 1.5;
    cur.push({ ...it, _i: i }); sum += r;
    if ((sum * target) + GAP * (cur.length - 1) >= width) flush(false);
  });
  flush(true);
  return rows;
}

/**
 * fetchPage(offset) -> {items, has_more, count}. `resetKey` relance le chargement depuis le début.
 * onOpen(index, items) ouvre la visionneuse ; en mode sélection un clic coche la photo.
 */
export default function Mosaic({ fetchPage, resetKey, onOpen, selectable, selected, onToggle, groupByDay = true, target, empty, onItems, onCount, moreRef }) {
  const [items, setItems] = useState([]);
  const [more, setMore] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [width, setWidth] = useState(0);
  const box = useRef(null), sentinel = useRef(null), gen = useRef(0), busy = useRef(false);

  useLayoutEffect(() => {
    const ro = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    ro.observe(box.current);
    return () => ro.disconnect();
  }, []);

  const load = useCallback(async (offset, g) => {
    if (busy.current) return;
    busy.current = true; setLoading(true);
    try {
      const d = await fetchPage(offset);
      if (g !== gen.current) return;
      setItems((old) => (offset === 0 ? d.items : [...old, ...d.items]));
      setMore(d.has_more); setError("");
      if (offset === 0 && onCount) onCount(d.count);
    } catch (e) { if (g === gen.current) { setError(e.message); setMore(false); } }
    finally { if (g === gen.current) { busy.current = false; setLoading(false); } }
  }, [fetchPage, onCount]);

  useEffect(() => {
    gen.current += 1; busy.current = false;
    setItems([]); setMore(true); setError("");
    load(0, gen.current);
  }, [resetKey]); // eslint-disable-line

  useEffect(() => { onItems && onItems(items); }, [items]); // eslint-disable-line

  useEffect(() => {
    if (!more || loading) return;
    const io = new IntersectionObserver(([e]) => e.isIntersecting && load(items.length, gen.current), { rootMargin: "900px" });
    if (sentinel.current) io.observe(sentinel.current);
    return () => io.disconnect();
  }, [more, loading, items.length, load]);

  if (moreRef) moreRef.current = () => { if (more && !busy.current) load(items.length, gen.current); };
  const t = target || (width < 600 ? 120 : 210);
  const rows = width ? layoutRows(items, width, t, groupByDay) : [];

  return (
    <div ref={box} className="mosaic">
      {rows.map((r, k) =>
        r.type === "head" ? (
          <h3 className="day" key={"h" + k}>{fmtDay(r.day)}</h3>
        ) : (
          <div className="row" key={k} style={{ height: r.height }}>
            {r.items.map(({ it, w }) => {
              const sel = selected && selected.has(it.id);
              return (
                <button key={it.id} className={"tile" + (sel ? " sel" : "")} style={{ width: w, height: r.height }}
                  onClick={() => (selectable ? onToggle(it) : onOpen(it._i, items))}
                  aria-label={it.name}>
                  <img src={it._src || `/f/thumb/${it.id}`} loading="lazy" alt="" draggable="false" />
                  {it.k === "V" && <span className="vbadge"><Icon n="play" size={12} />{fmtDur(it.d)}</span>}
                  {selectable && <span className="check">{sel && <Icon n="check" size={14} />}</span>}
                </button>
              );
            })}
          </div>
        )
      )}
      {!items.length && !loading && !error && <p className="empty">{empty || "Aucune photo ici pour le moment."}</p>}
      {error && <p className="error">{error}</p>}
      {loading && <p className="muted center pad">Chargement…</p>}
      <div ref={sentinel} style={{ height: 1 }} />
    </div>
  );
}
