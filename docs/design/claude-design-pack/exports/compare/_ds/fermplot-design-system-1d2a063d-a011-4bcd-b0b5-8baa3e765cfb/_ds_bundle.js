/* @ds-bundle: {"format":4,"namespace":"FermPlotDesignSystem_1d2a06","components":[{"name":"Badge","sourcePath":"components/badges/Badge.jsx"},{"name":"Button","sourcePath":"components/buttons/Button.jsx"},{"name":"ChartFrame","sourcePath":"components/charts/ChartFrame.jsx"},{"name":"HoverCard","sourcePath":"components/charts/HoverCard.jsx"},{"name":"MetricPanel","sourcePath":"components/charts/MetricPanel.jsx"},{"name":"ChipBar","sourcePath":"components/controls/ChipBar.jsx"},{"name":"MetricChip","sourcePath":"components/controls/MetricChip.jsx"},{"name":"Segmented","sourcePath":"components/controls/Segmented.jsx"},{"name":"Tooltip","sourcePath":"components/feedback/Tooltip.jsx"},{"name":"Checkbox","sourcePath":"components/forms/Checkbox.jsx"},{"name":"Input","sourcePath":"components/forms/Input.jsx"},{"name":"Select","sourcePath":"components/forms/Select.jsx"},{"name":"PageHeader","sourcePath":"components/header/PageHeader.jsx"},{"name":"Tabs","sourcePath":"components/navigation/Tabs.jsx"},{"name":"Dialog","sourcePath":"components/overlays/Dialog.jsx"},{"name":"Sheet","sourcePath":"components/overlays/Sheet.jsx"},{"name":"EmptyState","sourcePath":"components/states/EmptyState.jsx"},{"name":"Skeleton","sourcePath":"components/states/Skeleton.jsx"},{"name":"SkeletonPanel","sourcePath":"components/states/Skeleton.jsx"},{"name":"Td","sourcePath":"components/table/Td.jsx"},{"name":"Th","sourcePath":"components/table/Th.jsx"}],"sourceHashes":{"components/badges/Badge.jsx":"85b327fdbbd5","components/buttons/Button.jsx":"1a04c52b2024","components/charts/ChartFrame.jsx":"df6e86c1672e","components/charts/HoverCard.jsx":"d6dc57ccc6af","components/charts/MetricPanel.jsx":"039616265d41","components/controls/ChipBar.jsx":"ac2fa765ddfa","components/controls/MetricChip.jsx":"63f924887501","components/controls/Segmented.jsx":"b457e5075b82","components/feedback/Tooltip.jsx":"0c111cd245b0","components/forms/Checkbox.jsx":"e1ee035b0d10","components/forms/Input.jsx":"2784cf79a69e","components/forms/Select.jsx":"373d29222856","components/header/PageHeader.jsx":"5a002a83cb6c","components/navigation/Tabs.jsx":"a5c47d53a3be","components/overlays/Dialog.jsx":"dc59d8e0e502","components/overlays/Sheet.jsx":"90300648d9fc","components/states/EmptyState.jsx":"67ba9b16bab1","components/states/Skeleton.jsx":"eb12162a8f87","components/table/Td.jsx":"ee6a0702e70f","components/table/Th.jsx":"13644282c0fe","tokens/theme-default.js":"79905c732c53"},"inlinedExternals":[],"unexposedExports":[]} */

(() => {

const __ds_ns = (window.FermPlotDesignSystem_1d2a06 = window.FermPlotDesignSystem_1d2a06 || {});

const __ds_scope = {};

(__ds_ns.__errors = __ds_ns.__errors || []);

// components/badges/Badge.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-badge-css")) return;
  const s = document.createElement("style");
  s.id = "fp-badge-css";
  s.textContent = `
.fp-badge{display:inline-flex;align-items:center;gap:4px;height:20px;padding:0 8px;font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);line-height:1;border-radius:var(--radius-sm);border:1px solid;white-space:nowrap}
.fp-badge__glyph{font-weight:700;font-family:var(--font-mono)}
`;
  document.head.appendChild(s);
})();
const V = {
  draft: {
    fg: "--status-neutral",
    bg: "--status-neutral-bg",
    label: "Draft",
    dashed: true
  },
  pending: {
    fg: "--warning",
    bg: "--warning-bg",
    label: "Pending"
  },
  running: {
    fg: "--status-running",
    bg: "--status-running-bg",
    label: "Running"
  },
  completed: {
    fg: "--success",
    bg: "--success-bg",
    label: "Completed"
  },
  failed: {
    fg: "--error",
    bg: "--error-bg",
    label: "Failed"
  },
  aborted: {
    fg: "--status-aborted",
    bg: "--status-aborted-bg",
    label: "Aborted"
  },
  archived: {
    fg: "--status-neutral",
    bg: "--status-neutral-bg",
    label: "Archived"
  },
  good: {
    fg: "--quality-good",
    bg: "--quality-good-bg",
    label: "Good",
    glyph: "\u2713"
  },
  suspect: {
    fg: "--quality-suspect",
    bg: "--quality-suspect-bg",
    label: "Suspect",
    glyph: "!"
  },
  bad: {
    fg: "--quality-bad",
    bg: "--quality-bad-bg",
    label: "Bad",
    glyph: "\u2715"
  },
  info: {
    fg: "--info",
    bg: "--info-bg",
    label: "Info"
  },
  warn: {
    fg: "--warning",
    bg: "--warning-bg",
    label: "Warning"
  },
  error: {
    fg: "--error",
    bg: "--error-bg",
    label: "Error"
  },
  stale: {
    fg: "--status-neutral",
    bg: "--status-neutral-bg",
    label: "Stale",
    dashed: true
  }
};
function Badge({
  variant = "info",
  children,
  style,
  ...rest
}) {
  const v = V[variant] || V.info;
  const st = {
    color: `var(${v.fg})`,
    background: `var(${v.bg})`,
    borderColor: `color-mix(in srgb, var(${v.fg}) 40%, transparent)`,
    borderStyle: v.dashed ? "dashed" : "solid",
    ...style
  };
  return /*#__PURE__*/React.createElement("span", _extends({
    className: "fp-badge",
    style: st
  }, rest), v.glyph ? /*#__PURE__*/React.createElement("span", {
    className: "fp-badge__glyph",
    "aria-hidden": "true"
  }, v.glyph) : null, children ?? v.label);
}
Object.assign(__ds_scope, { Badge });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/badges/Badge.jsx", error: String((e && e.message) || e) }); }

// components/buttons/Button.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-btn-css")) return;
  const s = document.createElement("style");
  s.id = "fp-btn-css";
  s.textContent = `
.fp-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;font-family:var(--font-sans);font-weight:var(--weight-medium,500);border:1px solid transparent;border-radius:var(--radius-md);cursor:pointer;white-space:nowrap;transition:background-color .12s ease,border-color .12s ease,color .12s ease}
.fp-btn:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.fp-btn:disabled{opacity:.5;cursor:not-allowed}
.fp-btn--sm{height:28px;padding:0 10px;font-size:var(--text-caption,12px)}
.fp-btn--md{height:32px;padding:0 12px;font-size:var(--text-body,14px)}
.fp-btn--lg{height:36px;padding:0 14px;font-size:var(--text-body,14px)}
.fp-btn--primary{background:var(--primary);color:var(--primary-foreground)}
.fp-btn--primary:hover:not(:disabled){background:color-mix(in srgb,var(--primary) 86%,var(--foreground))}
.fp-btn--primary:active:not(:disabled){background:color-mix(in srgb,var(--primary) 78%,var(--foreground))}
.fp-btn--secondary{background:var(--secondary);color:var(--secondary-foreground);border-color:var(--border)}
.fp-btn--secondary:hover:not(:disabled){background:color-mix(in srgb,var(--secondary) 90%,var(--foreground))}
.fp-btn--secondary:active:not(:disabled){background:color-mix(in srgb,var(--secondary) 84%,var(--foreground))}
.fp-btn--ghost{background:transparent;color:var(--foreground)}
.fp-btn--ghost:hover:not(:disabled){background:var(--accent);color:var(--accent-foreground)}
.fp-btn--destructive{background:var(--destructive);color:var(--destructive-foreground)}
.fp-btn--destructive:hover:not(:disabled){background:color-mix(in srgb,var(--destructive) 86%,var(--foreground))}
.fp-btn--cta{background:var(--cta);color:var(--cta-foreground)}
.fp-btn--cta:hover:not(:disabled){background:color-mix(in srgb,var(--cta) 88%,var(--foreground))}
`;
  document.head.appendChild(s);
})();
function Button({
  variant = "primary",
  size = "md",
  className = "",
  children,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("button", _extends({
    className: `fp-btn fp-btn--${variant} fp-btn--${size} ${className}`
  }, rest), children);
}
Object.assign(__ds_scope, { Button });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/buttons/Button.jsx", error: String((e && e.message) || e) }); }

// components/charts/ChartFrame.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-chartframe-css")) return;
  const s = document.createElement("style");
  s.id = "fp-chartframe-css";
  s.textContent = `
.fp-cf{display:block}
.fp-cf text{font-family:var(--font-mono);font-size:var(--text-caption,12px);font-variant-numeric:tabular-nums;fill:var(--chart-axis)}
.fp-cf text.fp-cf__dl{font-family:var(--font-sans);font-weight:var(--weight-medium,500)}
.fp-cf text.fp-cf__ev{font-family:var(--font-sans);fill:var(--event)}
.fp-cf text.fp-cf__tc{fill:var(--primary-foreground)}
`;
  document.head.appendChild(s);
})();
const SLOT = s => `var(--chart-${(s - 1) % 8 + 1})`;
function ChartFrame({
  width = 313,
  height = 150,
  gutter = 34,
  axisBand = 18,
  xDomain = [0, 312],
  yDomain = [0, 100],
  xTicks = [],
  yTicks = [],
  series = [],
  markers = [],
  events = [],
  phases = [],
  cursor,
  directLabels = false,
  style,
  ...rest
}) {
  const X = v => gutter + (v - xDomain[0]) / (xDomain[1] - xDomain[0]) * width;
  const Y = v => (1 - (v - yDomain[0]) / (yDomain[1] - yDomain[0])) * height;
  return /*#__PURE__*/React.createElement("svg", _extends({
    className: "fp-cf",
    width: gutter + width,
    height: height + axisBand,
    style: style
  }, rest), phases.map((p, i) => /*#__PURE__*/React.createElement("g", {
    key: "p" + i
  }, /*#__PURE__*/React.createElement("rect", {
    x: X(p.from),
    y: 0,
    width: X(p.to) - X(p.from),
    height: height,
    style: {
      fill: "color-mix(in srgb, var(--event) 4%, transparent)"
    }
  }), p.label ? /*#__PURE__*/React.createElement("text", {
    className: "fp-cf__ev",
    x: X(p.from) + (events.some(e => Math.abs(X(e.x) - X(p.from)) < 20) ? 22 : 5),
    y: 11
  }, p.label) : null)), yTicks.map((t, i) => /*#__PURE__*/React.createElement("g", {
    key: "y" + i
  }, /*#__PURE__*/React.createElement("line", {
    x1: gutter,
    x2: gutter + width,
    y1: Y(t.v),
    y2: Y(t.v),
    stroke: "var(--chart-grid)",
    strokeWidth: "1"
  }), /*#__PURE__*/React.createElement("text", {
    x: gutter - 6,
    y: Y(t.v) + 4,
    textAnchor: "end"
  }, t.label ?? t.v))), /*#__PURE__*/React.createElement("line", {
    x1: gutter,
    x2: gutter + width,
    y1: height,
    y2: height,
    stroke: "var(--border)",
    strokeWidth: "1"
  }), xTicks.map((t, i) => cursor && Math.abs(X(t.v) - X(cursor.x)) < 34 ? null : /*#__PURE__*/React.createElement("text", {
    key: "x" + i,
    x: X(t.v),
    y: height + 13,
    textAnchor: "middle"
  }, t.label ?? t.v)), events.map((e, i) => /*#__PURE__*/React.createElement("g", {
    key: "e" + i
  }, /*#__PURE__*/React.createElement("line", {
    x1: X(e.x),
    x2: X(e.x),
    y1: 0,
    y2: height,
    stroke: "var(--event)",
    strokeWidth: "1"
  }), /*#__PURE__*/React.createElement("text", {
    className: "fp-cf__ev",
    transform: `translate(${X(e.x) + 4},4) rotate(90)`
  }, e.label))), series.map((sr, i) => {
    const c = sr.color || SLOT(sr.slot ?? i + 1);
    const pts = sr.points.map(p => `${X(p[0])},${Y(p[1])}`).join(" ");
    const last = sr.points[sr.points.length - 1];
    return /*#__PURE__*/React.createElement("g", {
      key: "s" + i
    }, /*#__PURE__*/React.createElement("polyline", {
      points: pts,
      fill: "none",
      stroke: c,
      strokeWidth: "1.5"
    }), directLabels && sr.label ? /*#__PURE__*/React.createElement("text", {
      className: "fp-cf__dl",
      x: X(last[0]) - 2,
      y: Y(last[1]) - 5,
      textAnchor: "end",
      fill: c
    }, sr.label) : null);
  }), markers.map((m, i) => {
    const c = m.color || SLOT(m.slot ?? 1);
    return m.quality === "suspect" ? /*#__PURE__*/React.createElement("circle", {
      key: "m" + i,
      cx: X(m.x),
      cy: Y(m.y),
      r: "3.2",
      fill: "var(--card)",
      stroke: c,
      strokeWidth: "1.5"
    }) : /*#__PURE__*/React.createElement("circle", {
      key: "m" + i,
      cx: X(m.x),
      cy: Y(m.y),
      r: "2.6",
      fill: c
    });
  }), cursor ? (() => {
    const cx = X(cursor.x);
    const lbl = cursor.label ?? String(cursor.x);
    const w = Math.max(42, lbl.length * 7.2 + 6);
    return /*#__PURE__*/React.createElement("g", null, /*#__PURE__*/React.createElement("line", {
      x1: cx,
      x2: cx,
      y1: 0,
      y2: height,
      stroke: "var(--primary)",
      strokeWidth: "1"
    }), (cursor.dots || []).map((d, i) => /*#__PURE__*/React.createElement("circle", {
      key: i,
      cx: cx,
      cy: Y(d.y),
      r: "3",
      fill: "var(--primary)",
      stroke: "var(--card)",
      strokeWidth: "1.5"
    })), /*#__PURE__*/React.createElement("rect", {
      x: cx - w / 2,
      y: height + 1.5,
      width: w,
      height: "15",
      rx: "3",
      fill: "var(--primary)"
    }), /*#__PURE__*/React.createElement("text", {
      className: "fp-cf__tc",
      x: cx,
      y: height + 12.5,
      textAnchor: "middle"
    }, lbl));
  })() : null);
}
Object.assign(__ds_scope, { ChartFrame });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/charts/ChartFrame.jsx", error: String((e && e.message) || e) }); }

// components/charts/HoverCard.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-hovercard-css")) return;
  const s = document.createElement("style");
  s.id = "fp-hovercard-css";
  s.textContent = `
.fp-hc{width:304px;background:var(--popover);color:var(--popover-foreground);border:1px solid var(--border);border-radius:var(--radius-md,6px);box-shadow:0 1px 3px color-mix(in srgb, var(--foreground) 12%, transparent);padding:7px 9px 8px;font-family:var(--font-sans)}
.fp-hc__hd{display:flex;align-items:baseline;justify-content:space-between;gap:8px;padding-bottom:5px;border-bottom:1px solid var(--border)}
.fp-hc__ttl{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-weight:var(--weight-medium,500);font-variant-numeric:tabular-nums;white-space:nowrap}
.fp-hc__meta{font-family:var(--font-mono);font-size:var(--text-caption,12px);font-variant-numeric:tabular-nums;color:var(--muted-foreground);white-space:nowrap}
.fp-hc__r{display:grid;grid-template-columns:12px 1fr auto 14px;align-items:center;gap:7px;height:21px;font-size:var(--text-caption,12px)}
.fp-hc__sw{width:12px;height:3px;border-radius:2px}
.fp-hc__v{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}
.fp-hc__u{font-size:var(--text-caption,12px);color:var(--muted-foreground)}
.fp-hc__ft{margin-top:5px;padding-top:5px;border-top:1px solid var(--border);font-size:var(--text-caption,12px);color:var(--muted-foreground)}
.fp-hc__q{font-family:var(--font-mono);font-weight:700;font-size:var(--text-caption,12px);text-align:center}
`;
  document.head.appendChild(s);
})();
const Q = {
  good: {
    g: "\u2713",
    c: "--quality-good"
  },
  suspect: {
    g: "!",
    c: "--quality-suspect"
  },
  bad: {
    g: "\u2715",
    c: "--quality-bad"
  }
};
function HoverCard({
  title,
  meta,
  rows = [],
  footer,
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("div", _extends({
    className: "fp-hc",
    role: "tooltip",
    style: style
  }, rest), /*#__PURE__*/React.createElement("div", {
    className: "fp-hc__hd"
  }, /*#__PURE__*/React.createElement("span", {
    className: "fp-hc__ttl"
  }, title), meta ? /*#__PURE__*/React.createElement("span", {
    className: "fp-hc__meta"
  }, meta) : null), rows.map((r, i) => {
    const q = r.quality ? Q[r.quality] : null;
    return /*#__PURE__*/React.createElement("div", {
      key: i,
      className: "fp-hc__r"
    }, /*#__PURE__*/React.createElement("span", {
      className: "fp-hc__sw",
      style: {
        background: r.swatch || `var(--chart-${((r.slot ?? i + 1) - 1) % 8 + 1})`
      }
    }), /*#__PURE__*/React.createElement("span", {
      style: {
        overflow: "hidden",
        whiteSpace: "nowrap",
        textOverflow: "ellipsis"
      }
    }, r.label), /*#__PURE__*/React.createElement("span", {
      className: "fp-hc__v"
    }, r.value, r.unit ? /*#__PURE__*/React.createElement("span", {
      className: "fp-hc__u"
    }, " ", r.unit) : null), q ? /*#__PURE__*/React.createElement("span", {
      className: "fp-hc__q",
      style: {
        color: `var(${q.c})`
      },
      title: r.quality
    }, q.g) : /*#__PURE__*/React.createElement("span", null));
  }), footer ? /*#__PURE__*/React.createElement("div", {
    className: "fp-hc__ft"
  }, footer) : null);
}
Object.assign(__ds_scope, { HoverCard });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/charts/HoverCard.jsx", error: String((e && e.message) || e) }); }

// components/charts/MetricPanel.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-metricpanel-css")) return;
  const s = document.createElement("style");
  s.id = "fp-metricpanel-css";
  s.textContent = `
.fp-mp{background:var(--card);border:1px solid var(--border);border-radius:var(--radius-lg,8px);padding:10px 12px;position:relative;font-family:var(--font-sans);color:var(--foreground)}
.fp-mp__hd{display:flex;align-items:center;gap:6px;height:24px;margin-bottom:4px}
.fp-mp__sw{width:12px;height:3px;border-radius:2px;flex:none}
.fp-mp__ttl{font-size:var(--text-body,14px);font-weight:var(--weight-medium,500);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fp-mp__u{font-family:var(--font-mono);font-size:var(--text-caption,12px);color:var(--muted-foreground);white-space:nowrap}
.fp-mp__menu{width:24px;height:24px;margin-left:auto;display:inline-flex;align-items:center;justify-content:center;border:none;border-radius:var(--radius-sm,4px);background:transparent;color:var(--muted-foreground);cursor:pointer;transition:background-color .12s ease,color .12s ease}
.fp-mp__menu:hover{background:var(--accent);color:var(--accent-foreground)}
.fp-mp__menu:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.fp-mp__ft{font-size:var(--text-caption,12px);line-height:18px;color:var(--muted-foreground);margin-top:5px;display:flex;gap:6px;align-items:baseline}
.fp-mp__err{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;height:168px}
.fp-mp__errmsg{font-size:var(--text-caption,12px);padding:4px 8px;border-radius:var(--radius-sm,4px);color:var(--error);background:var(--error-bg);border:1px solid color-mix(in srgb, var(--error) 40%, transparent)}
.fp-mp__retry{height:28px;padding:0 10px;border:1px solid var(--border);border-radius:var(--radius-md,6px);background:var(--secondary);color:var(--secondary-foreground);font-family:inherit;font-size:var(--text-body,14px);font-weight:var(--weight-medium,500);cursor:pointer;transition:background-color .12s ease}
.fp-mp__retry:hover{background:color-mix(in srgb, var(--secondary) 88%, var(--foreground))}
.fp-mp__retry:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;
  document.head.appendChild(s);
})();
const DOTS = /*#__PURE__*/React.createElement("svg", {
  width: "16",
  height: "16",
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: "2",
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": "true"
}, /*#__PURE__*/React.createElement("circle", {
  cx: "12",
  cy: "5",
  r: "1"
}), /*#__PURE__*/React.createElement("circle", {
  cx: "12",
  cy: "12",
  r: "1"
}), /*#__PURE__*/React.createElement("circle", {
  cx: "12",
  cy: "19",
  r: "1"
}));
function MetricPanel({
  title,
  unit,
  swatch,
  onMenu,
  menuLabel = "Panel options",
  footnote,
  error,
  onRetry,
  retryLabel = "Retry panel",
  children,
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("div", _extends({
    className: "fp-mp",
    style: style
  }, rest), /*#__PURE__*/React.createElement("div", {
    className: "fp-mp__hd"
  }, swatch ? /*#__PURE__*/React.createElement("span", {
    className: "fp-mp__sw",
    style: {
      background: swatch
    }
  }) : null, /*#__PURE__*/React.createElement("span", {
    className: "fp-mp__ttl"
  }, title), unit ? /*#__PURE__*/React.createElement("span", {
    className: "fp-mp__u"
  }, unit) : null, onMenu ? /*#__PURE__*/React.createElement("button", {
    type: "button",
    className: "fp-mp__menu",
    "aria-label": menuLabel,
    onClick: onMenu
  }, DOTS) : null), error ? /*#__PURE__*/React.createElement("div", {
    className: "fp-mp__err"
  }, /*#__PURE__*/React.createElement("span", {
    className: "fp-mp__errmsg"
  }, error), onRetry ? /*#__PURE__*/React.createElement("button", {
    type: "button",
    className: "fp-mp__retry",
    onClick: onRetry
  }, retryLabel) : null) : children, footnote ? /*#__PURE__*/React.createElement("div", {
    className: "fp-mp__ft"
  }, footnote) : null);
}
Object.assign(__ds_scope, { MetricPanel });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/charts/MetricPanel.jsx", error: String((e && e.message) || e) }); }

// components/controls/ChipBar.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-chipbar-css")) return;
  const s = document.createElement("style");
  s.id = "fp-chipbar-css";
  s.textContent = `
.fp-cb{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.fp-cb__add{display:inline-flex;align-items:center;gap:5px;height:26px;padding:0 8px;border:1px dashed var(--border);border-radius:var(--radius-sm,4px);background:transparent;color:var(--primary);font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);cursor:pointer;transition:background-color .12s ease,border-color .12s ease}
.fp-cb__add:hover{background:var(--accent);border-color:var(--primary)}
.fp-cb__add:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;
  document.head.appendChild(s);
})();
const PLUS = /*#__PURE__*/React.createElement("svg", {
  width: "12",
  height: "12",
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: "2",
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": "true"
}, /*#__PURE__*/React.createElement("path", {
  d: "M12 5v14"
}), /*#__PURE__*/React.createElement("path", {
  d: "M5 12h14"
}));
function ChipBar({
  children,
  onAdd,
  addLabel = "Add metric",
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("div", _extends({
    className: "fp-cb",
    style: style
  }, rest), children, onAdd ? /*#__PURE__*/React.createElement("button", {
    type: "button",
    className: "fp-cb__add",
    onClick: onAdd
  }, PLUS, addLabel) : null);
}
Object.assign(__ds_scope, { ChipBar });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/controls/ChipBar.jsx", error: String((e && e.message) || e) }); }

// components/controls/MetricChip.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-metricchip-css")) return;
  const s = document.createElement("style");
  s.id = "fp-metricchip-css";
  s.textContent = `
.fp-mc{display:inline-flex;align-items:center;gap:6px;height:26px;padding:0 4px 0 8px;border:1px solid var(--border);border-radius:var(--radius-sm,4px);background:var(--card);font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);color:var(--foreground);white-space:nowrap}
.fp-mc--fixed{padding-right:8px}
.fp-mc__sw{width:12px;height:3px;border-radius:2px;flex:none}
.fp-mc__u{font-family:var(--font-mono);font-weight:var(--weight-regular,400);color:var(--muted-foreground)}
.fp-mc__x{width:18px;height:18px;display:inline-flex;align-items:center;justify-content:center;border:none;border-radius:3px;background:transparent;color:var(--muted-foreground);cursor:pointer;padding:0;transition:background-color .12s ease,color .12s ease}
.fp-mc__x:hover{background:var(--accent);color:var(--accent-foreground)}
.fp-mc__x:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;
  document.head.appendChild(s);
})();
const XI = /*#__PURE__*/React.createElement("svg", {
  width: "12",
  height: "12",
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: "2",
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": "true"
}, /*#__PURE__*/React.createElement("path", {
  d: "M18 6l-12 12"
}), /*#__PURE__*/React.createElement("path", {
  d: "M6 6l12 12"
}));
function MetricChip({
  label,
  unit,
  slot,
  swatch,
  onRemove,
  removeLabel,
  style,
  ...rest
}) {
  const sw = swatch || (slot ? `var(--chart-${(slot - 1) % 8 + 1})` : null);
  return /*#__PURE__*/React.createElement("span", _extends({
    className: `fp-mc${onRemove ? "" : " fp-mc--fixed"}`,
    style: style
  }, rest), sw ? /*#__PURE__*/React.createElement("span", {
    className: "fp-mc__sw",
    style: {
      background: sw
    }
  }) : null, /*#__PURE__*/React.createElement("span", null, label), unit ? /*#__PURE__*/React.createElement("span", {
    className: "fp-mc__u"
  }, unit) : null, onRemove ? /*#__PURE__*/React.createElement("button", {
    type: "button",
    className: "fp-mc__x",
    "aria-label": removeLabel || `Remove ${typeof label === "string" ? label : "metric"}`,
    onClick: onRemove
  }, XI) : null);
}
Object.assign(__ds_scope, { MetricChip });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/controls/MetricChip.jsx", error: String((e && e.message) || e) }); }

// components/controls/Segmented.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
const {
  useState
} = React;
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-segmented-css")) return;
  const s = document.createElement("style");
  s.id = "fp-segmented-css";
  s.textContent = `
.fp-seg{display:inline-flex;border:1px solid var(--border);border-radius:var(--radius-md,6px);background:var(--card);padding:2px;gap:2px}
.fp-seg__b{height:24px;padding:0 8px;border:none;border-radius:var(--radius-sm,4px);background:transparent;font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);color:var(--muted-foreground);cursor:pointer;display:inline-flex;align-items:center;gap:5px;transition:background-color .12s ease,color .12s ease}
.fp-seg__b:hover{color:var(--foreground)}
.fp-seg__b[aria-pressed="true"]{background:var(--accent);color:var(--accent-foreground)}
.fp-seg__b:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
`;
  document.head.appendChild(s);
})();
function Segmented({
  items = [],
  value,
  defaultValue,
  onValueChange,
  label,
  style,
  ...rest
}) {
  const [internal, setInternal] = useState(defaultValue ?? (items[0] && items[0].value));
  const active = value !== undefined ? value : internal;
  const pick = v => {
    if (value === undefined) setInternal(v);
    if (onValueChange) onValueChange(v);
  };
  return /*#__PURE__*/React.createElement("div", _extends({
    className: "fp-seg",
    role: "group",
    "aria-label": label,
    style: style
  }, rest), items.map(it => /*#__PURE__*/React.createElement("button", {
    key: it.value,
    type: "button",
    className: "fp-seg__b",
    "aria-pressed": active === it.value,
    onClick: () => pick(it.value)
  }, it.icon || null, it.label)));
}
Object.assign(__ds_scope, { Segmented });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/controls/Segmented.jsx", error: String((e && e.message) || e) }); }

// components/feedback/Tooltip.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-tip-css")) return;
  const s = document.createElement("style");
  s.id = "fp-tip-css";
  s.textContent = `
.fp-tip{position:relative;display:inline-flex}
.fp-tip__bubble{position:absolute;z-index:50;background:var(--popover);color:var(--popover-foreground);border:1px solid var(--border);border-radius:var(--radius-sm);font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:400;line-height:1.4;padding:4px 8px;white-space:nowrap;box-shadow:0 1px 3px color-mix(in srgb,var(--foreground) 12%,transparent);opacity:0;pointer-events:none;transition:opacity .12s ease}
.fp-tip:hover .fp-tip__bubble,.fp-tip:focus-within .fp-tip__bubble,.fp-tip--open .fp-tip__bubble{opacity:1}
.fp-tip--top .fp-tip__bubble{bottom:calc(100% + 6px);left:50%;transform:translateX(-50%)}
.fp-tip--bottom .fp-tip__bubble{top:calc(100% + 6px);left:50%;transform:translateX(-50%)}
.fp-tip--left .fp-tip__bubble{right:calc(100% + 6px);top:50%;transform:translateY(-50%)}
.fp-tip--right .fp-tip__bubble{left:calc(100% + 6px);top:50%;transform:translateY(-50%)}
.fp-tip__mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
`;
  document.head.appendChild(s);
})();
function Tooltip({
  label,
  side = "top",
  open = false,
  children,
  className = "",
  ...rest
}) {
  return /*#__PURE__*/React.createElement("span", _extends({
    className: `fp-tip fp-tip--${side}${open ? " fp-tip--open" : ""} ${className}`
  }, rest), children, /*#__PURE__*/React.createElement("span", {
    role: "tooltip",
    className: "fp-tip__bubble"
  }, label));
}
Object.assign(__ds_scope, { Tooltip });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/feedback/Tooltip.jsx", error: String((e && e.message) || e) }); }

// components/forms/Checkbox.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-check-css")) return;
  const s = document.createElement("style");
  s.id = "fp-check-css";
  s.textContent = `
.fp-check{display:inline-flex;align-items:center;gap:8px;font-family:var(--font-sans);font-size:var(--text-body,14px);color:var(--foreground);cursor:pointer;user-select:none}
.fp-check input{position:absolute;opacity:0;width:1px;height:1px}
.fp-check__box{display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;border:1px solid var(--input);border-radius:var(--radius-sm);background:var(--card);transition:background-color .12s ease,border-color .12s ease;flex:none}
.fp-check__box svg{color:var(--primary-foreground);opacity:0}
.fp-check input:checked + .fp-check__box{background:var(--primary);border-color:var(--primary)}
.fp-check input:checked + .fp-check__box svg{opacity:1}
.fp-check input:focus-visible + .fp-check__box{outline:2px solid var(--ring);outline-offset:2px}
.fp-check input:disabled + .fp-check__box{opacity:.5}
.fp-check--disabled{cursor:not-allowed;color:var(--muted-foreground)}
`;
  document.head.appendChild(s);
})();
function Checkbox({
  label,
  disabled,
  className = "",
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("label", {
    className: `fp-check${disabled ? " fp-check--disabled" : ""} ${className}`,
    style: style
  }, /*#__PURE__*/React.createElement("input", _extends({
    type: "checkbox",
    disabled: disabled
  }, rest)), /*#__PURE__*/React.createElement("span", {
    className: "fp-check__box"
  }, /*#__PURE__*/React.createElement("svg", {
    width: "12",
    height: "12",
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: "2",
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": "true"
  }, /*#__PURE__*/React.createElement("path", {
    d: "M5 12l5 5l10 -10"
  }))), label ? /*#__PURE__*/React.createElement("span", null, label) : null);
}
Object.assign(__ds_scope, { Checkbox });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/forms/Checkbox.jsx", error: String((e && e.message) || e) }); }

// components/forms/Input.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-input-css")) return;
  const s = document.createElement("style");
  s.id = "fp-input-css";
  s.textContent = `
.fp-input{font-family:var(--font-sans);font-size:var(--text-body,14px);font-weight:400;color:var(--foreground);background:var(--card);border:1px solid var(--input);border-radius:var(--radius-md);height:32px;padding:0 10px;box-sizing:border-box;transition:border-color .12s ease,box-shadow .12s ease}
.fp-input::placeholder{color:var(--muted-foreground)}
.fp-input:focus{outline:none;border-color:var(--ring);box-shadow:0 0 0 2px color-mix(in srgb,var(--ring) 25%,transparent)}
.fp-input:disabled{opacity:.55;background:var(--muted);cursor:not-allowed}
.fp-input--mono{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-input--invalid{border-color:var(--error)}
.fp-input--invalid:focus{border-color:var(--error);box-shadow:0 0 0 2px color-mix(in srgb,var(--error) 25%,transparent)}
`;
  document.head.appendChild(s);
})();
function Input({
  mono = false,
  invalid = false,
  className = "",
  ...rest
}) {
  return /*#__PURE__*/React.createElement("input", _extends({
    className: `fp-input${mono ? " fp-input--mono" : ""}${invalid ? " fp-input--invalid" : ""} ${className}`,
    "aria-invalid": invalid || undefined
  }, rest));
}
Object.assign(__ds_scope, { Input });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/forms/Input.jsx", error: String((e && e.message) || e) }); }

// components/forms/Select.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-select-css")) return;
  const s = document.createElement("style");
  s.id = "fp-select-css";
  s.textContent = `
.fp-select-wrap{position:relative;display:inline-block}
.fp-select{appearance:none;-webkit-appearance:none;font-family:var(--font-sans);font-size:var(--text-body,14px);color:var(--foreground);background:var(--card);border:1px solid var(--input);border-radius:var(--radius-md);height:32px;padding:0 28px 0 10px;box-sizing:border-box;cursor:pointer;transition:border-color .12s ease,box-shadow .12s ease}
.fp-select:focus{outline:none;border-color:var(--ring);box-shadow:0 0 0 2px color-mix(in srgb,var(--ring) 25%,transparent)}
.fp-select:disabled{opacity:.55;background:var(--muted);cursor:not-allowed}
.fp-select-wrap>svg{position:absolute;right:8px;top:50%;transform:translateY(-50%);pointer-events:none;color:var(--muted-foreground)}
`;
  document.head.appendChild(s);
})();
function Select({
  className = "",
  style,
  children,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("span", {
    className: "fp-select-wrap",
    style: style
  }, /*#__PURE__*/React.createElement("select", _extends({
    className: `fp-select ${className}`
  }, rest), children), /*#__PURE__*/React.createElement("svg", {
    width: "14",
    height: "14",
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: "2",
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": "true"
  }, /*#__PURE__*/React.createElement("path", {
    d: "M6 9l6 6l6 -6"
  })));
}
Object.assign(__ds_scope, { Select });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/forms/Select.jsx", error: String((e && e.message) || e) }); }

// components/header/PageHeader.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-pageheader-css")) return;
  const s = document.createElement("style");
  s.id = "fp-pageheader-css";
  s.textContent = `
.fp-ph{font-family:var(--font-sans);color:var(--foreground)}
.fp-ph__top{display:flex;align-items:flex-start;gap:16px}
.fp-ph__t{display:flex;align-items:center;gap:10px;flex-wrap:wrap;min-width:0}
.fp-ph__h1{font-size:var(--text-hero,30px);font-weight:var(--weight-display,600);letter-spacing:-.015em;line-height:1.1;margin:0;overflow-wrap:anywhere}
.fp-ph__facts{margin-top:7px;font-size:var(--text-caption,12px);color:var(--muted-foreground);display:flex;flex-wrap:wrap;gap:0 8px;align-items:baseline}
.fp-ph__m{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-ph__sep{color:color-mix(in srgb, var(--muted-foreground) 55%, transparent)}
.fp-ph__meta{margin-top:13px;display:flex;gap:26px}
.fp-ph__meta dt{font-size:var(--text-caption,12px);color:var(--muted-foreground);margin:0 0 1px}
.fp-ph__meta dd{margin:0;font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-ph__actions{margin-left:auto;display:flex;gap:8px;flex:none;align-items:center}
`;
  document.head.appendChild(s);
})();
function PageHeader({
  title,
  status,
  facts = [],
  meta = [],
  actions,
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("header", _extends({
    className: "fp-ph",
    style: style
  }, rest), /*#__PURE__*/React.createElement("div", {
    className: "fp-ph__top"
  }, /*#__PURE__*/React.createElement("div", {
    style: {
      minWidth: 0
    }
  }, /*#__PURE__*/React.createElement("div", {
    className: "fp-ph__t"
  }, /*#__PURE__*/React.createElement("h1", {
    className: "fp-ph__h1"
  }, title), status || null), facts.length ? /*#__PURE__*/React.createElement("div", {
    className: "fp-ph__facts"
  }, facts.map((f, i) => /*#__PURE__*/React.createElement(React.Fragment, {
    key: i
  }, i > 0 ? /*#__PURE__*/React.createElement("span", {
    className: "fp-ph__sep"
  }, "\xB7") : null, f && f.mono ? /*#__PURE__*/React.createElement("span", {
    className: "fp-ph__m"
  }, f.label) : /*#__PURE__*/React.createElement("span", null, f && f.label !== undefined ? f.label : f)))) : null), actions ? /*#__PURE__*/React.createElement("div", {
    className: "fp-ph__actions"
  }, actions) : null), meta.length ? /*#__PURE__*/React.createElement("dl", {
    className: "fp-ph__meta"
  }, meta.map((m, i) => /*#__PURE__*/React.createElement("div", {
    key: i
  }, /*#__PURE__*/React.createElement("dt", null, m.label), /*#__PURE__*/React.createElement("dd", null, m.value)))) : null);
}
Object.assign(__ds_scope, { PageHeader });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/header/PageHeader.jsx", error: String((e && e.message) || e) }); }

// components/navigation/Tabs.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
const {
  useState
} = React;
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-tabs-css")) return;
  const s = document.createElement("style");
  s.id = "fp-tabs-css";
  s.textContent = `
.fp-tabs{display:flex;gap:20px;border-bottom:1px solid var(--border);font-family:var(--font-sans)}
.fp-tab{appearance:none;background:none;border:none;border-bottom:2px solid transparent;margin-bottom:-1px;padding:8px 2px;font-family:inherit;font-size:var(--text-body,14px);font-weight:400;color:var(--muted-foreground);cursor:pointer;transition:color .12s ease}
.fp-tab:hover{color:var(--foreground)}
.fp-tab:focus-visible{outline:2px solid var(--ring);outline-offset:-2px}
.fp-tab--active{color:var(--foreground);font-weight:var(--weight-medium,500);border-bottom-color:var(--primary)}
.fp-tab__count{font-family:var(--font-mono);font-size:var(--text-mono,13px);color:var(--muted-foreground);margin-left:5px;font-variant-numeric:tabular-nums}
`;
  document.head.appendChild(s);
})();
function Tabs({
  items = [],
  value,
  defaultValue,
  onValueChange,
  className = "",
  ...rest
}) {
  const [internal, setInternal] = useState(defaultValue ?? (items[0] && items[0].value));
  const active = value !== undefined ? value : internal;
  const pick = v => {
    if (value === undefined) setInternal(v);
    if (onValueChange) onValueChange(v);
  };
  return /*#__PURE__*/React.createElement("div", _extends({
    role: "tablist",
    className: `fp-tabs ${className}`
  }, rest), items.map(it => /*#__PURE__*/React.createElement("button", {
    key: it.value,
    role: "tab",
    "aria-selected": active === it.value,
    className: `fp-tab${active === it.value ? " fp-tab--active" : ""}`,
    onClick: () => pick(it.value)
  }, it.label, it.count !== undefined ? /*#__PURE__*/React.createElement("span", {
    className: "fp-tab__count"
  }, it.count) : null)));
}
Object.assign(__ds_scope, { Tabs });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/navigation/Tabs.jsx", error: String((e && e.message) || e) }); }

// components/overlays/Dialog.jsx
try { (() => {
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-dlg-css")) return;
  const s = document.createElement("style");
  s.id = "fp-dlg-css";
  s.textContent = `
.fp-overlay{position:fixed;inset:0;background:rgba(15,23,32,.5);z-index:100;display:flex;align-items:center;justify-content:center}
.fp-overlay--inline{position:relative;inset:auto;padding:24px;border-radius:var(--radius-lg)}
.fp-dialog{background:var(--card);color:var(--card-foreground);border:1px solid var(--border);border-radius:var(--radius-lg);box-shadow:0 8px 24px rgba(15,23,32,.18);display:flex;flex-direction:column;max-height:85vh;font-family:var(--font-sans)}
.fp-dialog__head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 20px;border-bottom:1px solid var(--border)}
.fp-dialog__title{font-size:var(--text-body,14px);font-weight:var(--weight-display,600);margin:0}
.fp-dialog__close{appearance:none;background:none;border:none;color:var(--muted-foreground);cursor:pointer;font-size:var(--text-body,14px);padding:2px;border-radius:var(--radius-sm)}
.fp-dialog__close:hover{color:var(--foreground);background:var(--accent)}
.fp-dialog__body{padding:16px 20px;font-size:var(--text-body,14px);overflow:auto}
.fp-dialog__foot{display:flex;justify-content:flex-end;gap:8px;padding:12px 20px;border-top:1px solid var(--border)}
`;
  document.head.appendChild(s);
})();
function Dialog({
  open = true,
  onClose,
  title,
  children,
  footer,
  width = 440,
  inline = false
}) {
  if (!open) return null;
  return /*#__PURE__*/React.createElement("div", {
    className: `fp-overlay${inline ? " fp-overlay--inline" : ""}`,
    onClick: e => {
      if (e.target === e.currentTarget && onClose) onClose();
    }
  }, /*#__PURE__*/React.createElement("div", {
    className: "fp-dialog",
    role: "dialog",
    "aria-modal": !inline,
    style: {
      width,
      maxWidth: "calc(100vw - 48px)"
    }
  }, /*#__PURE__*/React.createElement("div", {
    className: "fp-dialog__head"
  }, /*#__PURE__*/React.createElement("h2", {
    className: "fp-dialog__title"
  }, title), onClose ? /*#__PURE__*/React.createElement("button", {
    className: "fp-dialog__close",
    "aria-label": "Close",
    onClick: onClose
  }, /*#__PURE__*/React.createElement("svg", {
    width: "14",
    height: "14",
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: "2",
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": "true"
  }, /*#__PURE__*/React.createElement("path", {
    d: "M18 6l-12 12"
  }), /*#__PURE__*/React.createElement("path", {
    d: "M6 6l12 12"
  }))) : null), /*#__PURE__*/React.createElement("div", {
    className: "fp-dialog__body"
  }, children), footer ? /*#__PURE__*/React.createElement("div", {
    className: "fp-dialog__foot"
  }, footer) : null));
}
Object.assign(__ds_scope, { Dialog });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/overlays/Dialog.jsx", error: String((e && e.message) || e) }); }

// components/overlays/Sheet.jsx
try { (() => {
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-sheet-css")) return;
  const s = document.createElement("style");
  s.id = "fp-sheet-css";
  s.textContent = `
.fp-sheet-overlay{position:fixed;inset:0;background:rgba(15,23,32,.35);z-index:100;display:flex;justify-content:flex-end}
.fp-sheet-overlay--inline{position:relative;inset:auto;border-radius:var(--radius-lg)}
.fp-sheet{background:var(--card);color:var(--card-foreground);border-left:1px solid var(--border);display:flex;flex-direction:column;height:100%;font-family:var(--font-sans);box-shadow:-4px 0 16px rgba(15,23,32,.12)}
.fp-sheet__head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 20px;border-bottom:1px solid var(--border)}
.fp-sheet__title{font-size:var(--text-body,14px);font-weight:var(--weight-display,600);margin:0}
.fp-sheet__close{appearance:none;background:none;border:none;color:var(--muted-foreground);cursor:pointer;font-size:var(--text-body,14px);padding:2px;border-radius:var(--radius-sm)}
.fp-sheet__close:hover{color:var(--foreground);background:var(--accent)}
.fp-sheet__body{padding:16px 20px;font-size:var(--text-body,14px);overflow:auto;flex:1}
.fp-sheet__foot{display:flex;justify-content:flex-end;gap:8px;padding:12px 20px;border-top:1px solid var(--border)}
`;
  document.head.appendChild(s);
})();
function Sheet({
  open = true,
  onClose,
  title,
  children,
  footer,
  width = 400,
  inline = false
}) {
  if (!open) return null;
  return /*#__PURE__*/React.createElement("div", {
    className: `fp-sheet-overlay${inline ? " fp-sheet-overlay--inline" : ""}`,
    onClick: e => {
      if (e.target === e.currentTarget && onClose) onClose();
    }
  }, /*#__PURE__*/React.createElement("div", {
    className: "fp-sheet",
    role: "dialog",
    "aria-modal": !inline,
    style: {
      width,
      maxWidth: "calc(100vw - 48px)",
      height: inline ? "auto" : "100%"
    }
  }, /*#__PURE__*/React.createElement("div", {
    className: "fp-sheet__head"
  }, /*#__PURE__*/React.createElement("h2", {
    className: "fp-sheet__title"
  }, title), onClose ? /*#__PURE__*/React.createElement("button", {
    className: "fp-sheet__close",
    "aria-label": "Close",
    onClick: onClose
  }, /*#__PURE__*/React.createElement("svg", {
    width: "14",
    height: "14",
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: "2",
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": "true"
  }, /*#__PURE__*/React.createElement("path", {
    d: "M18 6l-12 12"
  }), /*#__PURE__*/React.createElement("path", {
    d: "M6 6l12 12"
  }))) : null), /*#__PURE__*/React.createElement("div", {
    className: "fp-sheet__body"
  }, children), footer ? /*#__PURE__*/React.createElement("div", {
    className: "fp-sheet__foot"
  }, footer) : null));
}
Object.assign(__ds_scope, { Sheet });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/overlays/Sheet.jsx", error: String((e && e.message) || e) }); }

// components/states/EmptyState.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-emptystate-css")) return;
  const s = document.createElement("style");
  s.id = "fp-emptystate-css";
  s.textContent = `
.fp-es{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;text-align:center;border:1px dashed var(--border);border-radius:var(--radius-lg,8px);background:var(--card);padding:48px 24px;font-family:var(--font-sans)}
.fp-es__ic{color:var(--muted-foreground)}
.fp-es__ttl{font-size:var(--text-body,14px);font-weight:var(--weight-medium,500);color:var(--foreground)}
.fp-es__s{font-size:var(--text-body,14px);color:var(--muted-foreground);max-width:420px;text-wrap:pretty}
.fp-es__a{margin-top:6px}
`;
  document.head.appendChild(s);
})();
const CHART = /*#__PURE__*/React.createElement("svg", {
  width: "24",
  height: "24",
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: "2",
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": "true"
}, /*#__PURE__*/React.createElement("path", {
  d: "M4 19h16"
}), /*#__PURE__*/React.createElement("path", {
  d: "M4 15l4 -6l4 2l4 -5l4 4"
}));
function EmptyState({
  icon,
  title,
  action,
  children,
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("div", _extends({
    className: "fp-es",
    style: style
  }, rest), /*#__PURE__*/React.createElement("span", {
    className: "fp-es__ic"
  }, icon ?? CHART), title ? /*#__PURE__*/React.createElement("div", {
    className: "fp-es__ttl"
  }, title) : null, children ? /*#__PURE__*/React.createElement("p", {
    className: "fp-es__s",
    style: {
      margin: 0
    }
  }, children) : null, action ? /*#__PURE__*/React.createElement("div", {
    className: "fp-es__a"
  }, action) : null);
}
Object.assign(__ds_scope, { EmptyState });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/states/EmptyState.jsx", error: String((e && e.message) || e) }); }

// components/states/Skeleton.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-skeleton-css")) return;
  const s = document.createElement("style");
  s.id = "fp-skeleton-css";
  s.textContent = `
.fp-sk{background:var(--muted);border-radius:4px;display:block}
.fp-sk--plot{background:color-mix(in srgb, var(--muted) 62%, transparent)}
.fp-skp{background:var(--card);border:1px solid var(--border);border-radius:var(--radius-lg,8px);padding:10px 12px}
.fp-skp__hd{display:flex;align-items:center;gap:6px;height:24px;margin-bottom:4px}
.fp-skp__ft{margin-top:5px;height:18px;display:flex;align-items:center}
`;
  document.head.appendChild(s);
})();
function Skeleton({
  width = "100%",
  height = 12,
  plot,
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("span", _extends({
    className: `fp-sk${plot ? " fp-sk--plot" : ""}`,
    style: {
      width,
      height,
      ...style
    },
    "aria-hidden": "true"
  }, rest));
}
function SkeletonPanel({
  plotHeight = 168,
  style,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("div", _extends({
    className: "fp-skp",
    "aria-hidden": "true",
    style: style
  }, rest), /*#__PURE__*/React.createElement("div", {
    className: "fp-skp__hd"
  }, /*#__PURE__*/React.createElement(Skeleton, {
    width: 12,
    height: 3
  }), /*#__PURE__*/React.createElement(Skeleton, {
    width: 128,
    height: 12
  }), /*#__PURE__*/React.createElement(Skeleton, {
    width: 52,
    height: 10
  })), /*#__PURE__*/React.createElement(Skeleton, {
    plot: true,
    width: "100%",
    height: plotHeight
  }), /*#__PURE__*/React.createElement("div", {
    className: "fp-skp__ft"
  }, /*#__PURE__*/React.createElement(Skeleton, {
    width: 196,
    height: 10
  })));
}
Object.assign(__ds_scope, { Skeleton, SkeletonPanel });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/states/Skeleton.jsx", error: String((e && e.message) || e) }); }

// components/table/Th.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
(function () {
  if (typeof document === "undefined" || document.getElementById("fp-table-css")) return;
  const s = document.createElement("style");
  s.id = "fp-table-css";
  s.textContent = `
.fp-th{font-family:var(--font-sans);font-size:var(--text-caption,12px);font-weight:var(--weight-medium,500);color:var(--muted-foreground);text-align:left;padding:6px 10px;border-bottom:1px solid var(--border);white-space:nowrap}
.fp-th--numeric{text-align:right}
.fp-th__unit{font-family:var(--font-mono);font-weight:400;font-size:var(--text-caption,12px);color:var(--muted-foreground);margin-left:4px}
.fp-td{font-family:var(--font-sans);font-size:var(--text-body,14px);color:var(--foreground);padding:6px 10px;border-bottom:1px solid var(--border);vertical-align:middle}
.fp-td--numeric{text-align:right;font-variant-numeric:tabular-nums}
.fp-td--mono{font-family:var(--font-mono);font-size:var(--text-mono,13px);font-variant-numeric:tabular-nums}
.fp-td--strong{font-weight:var(--weight-medium,500)}
.fp-td--muted{color:var(--muted-foreground)}
`;
  document.head.appendChild(s);
})();
function Th({
  unit,
  numeric = false,
  className = "",
  children,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("th", _extends({
    className: `fp-th${numeric ? " fp-th--numeric" : ""} ${className}`
  }, rest), children, unit ? /*#__PURE__*/React.createElement("span", {
    className: "fp-th__unit"
  }, unit) : null);
}
Object.assign(__ds_scope, { Th });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/table/Th.jsx", error: String((e && e.message) || e) }); }

// components/table/Td.jsx
try { (() => {
function _extends() { return _extends = Object.assign ? Object.assign.bind() : function (n) { for (var e = 1; e < arguments.length; e++) { var t = arguments[e]; for (var r in t) ({}).hasOwnProperty.call(t, r) && (n[r] = t[r]); } return n; }, _extends.apply(null, arguments); }
function Td({
  numeric = false,
  mono = false,
  strong = false,
  muted = false,
  className = "",
  children,
  ...rest
}) {
  return /*#__PURE__*/React.createElement("td", _extends({
    className: `fp-td${numeric ? " fp-td--numeric" : ""}${mono ? " fp-td--mono" : ""}${strong ? " fp-td--strong" : ""}${muted ? " fp-td--muted" : ""} ${className}`
  }, rest), children);
}
Object.assign(__ds_scope, { Td });
})(); } catch (e) { __ds_ns.__errors.push({ path: "components/table/Td.jsx", error: String((e && e.message) || e) }); }

// tokens/theme-default.js
try { (() => {
/* fermPlot theme default = system. Include once (defer ok):
   <script src="tokens/theme-default.js"></script>
   Adds/removes .dark on <html> from prefers-color-scheme unless .light/.dark was set explicitly. */
(function () {
  var r = document.documentElement;
  if (r.classList.contains('light') || r.classList.contains('dark')) return;
  var m = matchMedia('(prefers-color-scheme: dark)');
  function a() {
    r.classList.toggle('dark', m.matches);
  }
  a();
  m.addEventListener('change', a);
})();
})(); } catch (e) { __ds_ns.__errors.push({ path: "tokens/theme-default.js", error: String((e && e.message) || e) }); }

__ds_ns.Badge = __ds_scope.Badge;

__ds_ns.Button = __ds_scope.Button;

__ds_ns.ChartFrame = __ds_scope.ChartFrame;

__ds_ns.HoverCard = __ds_scope.HoverCard;

__ds_ns.MetricPanel = __ds_scope.MetricPanel;

__ds_ns.ChipBar = __ds_scope.ChipBar;

__ds_ns.MetricChip = __ds_scope.MetricChip;

__ds_ns.Segmented = __ds_scope.Segmented;

__ds_ns.Tooltip = __ds_scope.Tooltip;

__ds_ns.Checkbox = __ds_scope.Checkbox;

__ds_ns.Input = __ds_scope.Input;

__ds_ns.Select = __ds_scope.Select;

__ds_ns.PageHeader = __ds_scope.PageHeader;

__ds_ns.Tabs = __ds_scope.Tabs;

__ds_ns.Dialog = __ds_scope.Dialog;

__ds_ns.Sheet = __ds_scope.Sheet;

__ds_ns.EmptyState = __ds_scope.EmptyState;

__ds_ns.Skeleton = __ds_scope.Skeleton;

__ds_ns.SkeletonPanel = __ds_scope.SkeletonPanel;

__ds_ns.Td = __ds_scope.Td;

__ds_ns.Th = __ds_scope.Th;

})();
