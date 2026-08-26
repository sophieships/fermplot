/* @ds-bundle: {"format":4,"namespace":"FermPlotDesignSystem_1d2a06","components":[{"name":"Badge","sourcePath":"components/badges/Badge.jsx"},{"name":"Button","sourcePath":"components/buttons/Button.jsx"},{"name":"Tooltip","sourcePath":"components/feedback/Tooltip.jsx"},{"name":"Checkbox","sourcePath":"components/forms/Checkbox.jsx"},{"name":"Input","sourcePath":"components/forms/Input.jsx"},{"name":"Select","sourcePath":"components/forms/Select.jsx"},{"name":"Tabs","sourcePath":"components/navigation/Tabs.jsx"},{"name":"Dialog","sourcePath":"components/overlays/Dialog.jsx"},{"name":"Sheet","sourcePath":"components/overlays/Sheet.jsx"},{"name":"Td","sourcePath":"components/table/Td.jsx"},{"name":"Th","sourcePath":"components/table/Th.jsx"}],"sourceHashes":{"components/badges/Badge.jsx":"85b327fdbbd5","components/buttons/Button.jsx":"1a04c52b2024","components/feedback/Tooltip.jsx":"0c111cd245b0","components/forms/Checkbox.jsx":"e1ee035b0d10","components/forms/Input.jsx":"2784cf79a69e","components/forms/Select.jsx":"373d29222856","components/navigation/Tabs.jsx":"a5c47d53a3be","components/overlays/Dialog.jsx":"dc59d8e0e502","components/overlays/Sheet.jsx":"90300648d9fc","components/table/Td.jsx":"ee6a0702e70f","components/table/Th.jsx":"13644282c0fe","tokens/theme-default.js":"79905c732c53"},"inlinedExternals":[],"unexposedExports":[]} */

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

__ds_ns.Tooltip = __ds_scope.Tooltip;

__ds_ns.Checkbox = __ds_scope.Checkbox;

__ds_ns.Input = __ds_scope.Input;

__ds_ns.Select = __ds_scope.Select;

__ds_ns.Tabs = __ds_scope.Tabs;

__ds_ns.Dialog = __ds_scope.Dialog;

__ds_ns.Sheet = __ds_scope.Sheet;

__ds_ns.Td = __ds_scope.Td;

__ds_ns.Th = __ds_scope.Th;

})();
