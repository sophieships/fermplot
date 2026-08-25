// Lightweight dependency-free SVG chart renderer for fermPlot redesign mockups.
// Small-multiples philosophy: one metric per panel, a single Y-axis, runs overlaid as series.

const SVGNS = "http://www.w3.org/2000/svg";

// Validated categorical series palette (dataviz skill reference instance).
const SERIES = ["#2a78d6", "#008300", "#e87ba4", "#eda100", "#1baf7a", "#eb6834", "#4a3aa7", "#e34948"];

// Fixed per-metric identity color for single-run detail panels.
const METRIC = {
  ph:      { label: "pH",                    unit: "pH",       color: "#4a3aa7", dom: [6.0, 7.1], ticks: 4 },
  do:      { label: "Dissolved Oxygen",      unit: "%",        color: "#2a78d6", dom: [0, 100],   ticks: 5 },
  temp:    { label: "Temperature",           unit: "°C",       color: "#eb6834", dom: [30, 40],   ticks: 5 },
  titer:   { label: "Offline Product Titer", unit: "g/L",      color: "#e87ba4", dom: [0, 3.5],   ticks: 5, dots: true },
  our:     { label: "Oxygen Uptake Rate",    unit: "mmol/L/h", color: "#1baf7a", dom: [0, 40],    ticks: 5 },
  glucose: { label: "Glucose",               unit: "g/L",      color: "#eda100", dom: [0, 12],    ticks: 4 },
};

const el = (tag, attrs = {}) => {
  const e = document.createElementNS(SVGNS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  return e;
};

// Draw one panel. opts: { metric, series:[{points,color,dots}], height, domain }
function drawPanel(host, opts) {
  const m = METRIC[opts.metric] || {};
  const W = 360, H = opts.height || 176;
  const ml = 34, mr = 10, mt = 10, mb = 22;
  const pw = W - ml - mr, ph = H - mt - mb;
  const xMax = 228;
  const [y0, y1] = opts.domain || m.dom || [0, 1];
  const ticks = m.ticks || 4;

  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart-svg", preserveAspectRatio: "none" });
  svg.setAttribute("role", "img");

  const X = (t) => ml + (t / xMax) * pw;
  const Y = (v) => mt + ph - ((v - y0) / (y1 - y0)) * ph;

  for (let i = 0; i <= ticks; i++) {
    const v = y0 + (i / ticks) * (y1 - y0);
    const y = Y(v);
    svg.appendChild(el("line", { x1: ml, y1: y, x2: W - mr, y2: y, class: "grid" }));
    const lab = el("text", { x: ml - 5, y: y + 3, class: "axis-tick", "text-anchor": "end" });
    lab.textContent = (y1 - y0 <= 4 ? v.toFixed(1) : Math.round(v));
    svg.appendChild(lab);
  }
  for (let d = 0; d <= 9; d += 3) {
    const x = X(d * 24);
    svg.appendChild(el("line", { x1: x, y1: mt, x2: x, y2: mt + ph, class: "grid grid-v" }));
    const lab = el("text", { x, y: H - 6, class: "axis-tick", "text-anchor": "middle" });
    lab.textContent = d + "d";
    svg.appendChild(lab);
  }

  opts.series.forEach((s) => {
    const pts = s.points.map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ");
    svg.appendChild(el("polyline", { points: pts, fill: "none", stroke: s.color, "stroke-width": 1.9,
      "stroke-linejoin": "round", "stroke-linecap": "round", opacity: 0.95 }));
    if (s.dots || m.dots) {
      s.points.forEach((p) => svg.appendChild(el("circle",
        { cx: X(p[0]), cy: Y(p[1]), r: 3, fill: s.color, stroke: "#fff", "stroke-width": 1.2 })));
    }
  });

  host.replaceChildren(svg);
}

// Dot / strip plot for reports (grouped category on x, value on y, mean line).
function drawDotPlot(host, opts) {
  const W = 460, H = 250, ml = 46, mr = 16, mt = 14, mb = 30;
  const pw = W - ml - mr, ph = H - mt - mb;
  const cats = opts.cats;
  const [y0, y1] = opts.domain;
  const ticks = opts.ticks || 5;
  const fmt = opts.fmt || ((v) => v);
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart-svg", preserveAspectRatio: "none" });

  const Y = (v) => mt + ph - ((v - y0) / (y1 - y0)) * ph;
  for (let i = 0; i <= ticks; i++) {
    const v = y0 + (i / ticks) * (y1 - y0), y = Y(v);
    svg.appendChild(el("line", { x1: ml, y1: y, x2: W - mr, y2: y, class: "grid" }));
    const lab = el("text", { x: ml - 6, y: y + 3, class: "axis-tick", "text-anchor": "end" });
    lab.textContent = fmt(v);
    svg.appendChild(lab);
  }
  cats.forEach((c, ci) => {
    const cx = ml + ((ci + 0.5) / cats.length) * pw;
    const mean = c.values.reduce((a, b) => a + b, 0) / c.values.length;
    svg.appendChild(el("line", { x1: cx - 42, y1: Y(mean), x2: cx + 42, y2: Y(mean),
      stroke: "#4a3aa7", "stroke-width": 2 }));
    c.values.forEach((v, vi) => {
      const jx = cx + (vi - (c.values.length - 1) / 2) * 9;
      svg.appendChild(el("circle", { cx: jx, cy: Y(v), r: 4.5, fill: "#2a78d6", opacity: 0.85,
        stroke: "#fff", "stroke-width": 1 }));
    });
    const lab = el("text", { x: cx, y: H - 8, class: "axis-tick", "text-anchor": "middle" });
    lab.textContent = c.label;
    svg.appendChild(lab);
  });
  host.replaceChildren(svg);
}

window.FermChart = { drawPanel, drawDotPlot, METRIC, SERIES };
