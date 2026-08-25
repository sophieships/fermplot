// Renders the shared app sidebar into <aside id="sidebar"> for every mockup.
// Keeps the redesigned navigation IA in one place.
(function () {
  const NAV = [
    { group: null, items: [
      { id: "dashboard", label: "Dashboard", icon: "ic-dashboard", href: "#" },
    ]},
    { group: "Analyze", items: [
      { id: "runs",    label: "Runs",    icon: "ic-route",  href: "01-runs.html" },
      { id: "compare", label: "Compare", icon: "ic-arrows", href: "03-compare.html" },
      { id: "reports", label: "Reports", icon: "ic-report", href: "04-reports.html" },
    ]},
    { group: "Data", items: [
      { id: "upload",  label: "Upload",        icon: "ic-upload",   href: "#" },
      { id: "library", label: "Data Library",  icon: "ic-database", href: "#" },
      { id: "metrics", label: "Metric Library",icon: "ic-hash",     href: "#" },
    ]},
    { group: "Registry", items: [
      { id: "strains", label: "Strains", icon: "ic-dna", href: "#" },
    ]},
  ];

  function icon(id, cls) {
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    if (cls) s.setAttribute("class", cls);
    const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
    u.setAttribute("href", "#" + id);
    s.appendChild(u);
    return s;
  }
  function elem(tag, cls, txt) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (txt != null) e.textContent = txt;
    return e;
  }

  window.renderSidebar = function (active) {
    const side = document.getElementById("sidebar");
    if (!side) return;
    side.className = "sidebar";

    const brand = elem("a", "brand");
    brand.href = "index.html";
    const mark = elem("span", "brand-mark");
    mark.appendChild(icon("ic-flask"));
    brand.appendChild(mark);
    brand.appendChild(elem("span", "brand-name", "fermPlot"));
    side.appendChild(brand);

    const search = elem("div", "nav-item");
    search.appendChild(icon("ic-search"));
    search.appendChild(elem("span", null, "Search"));
    side.appendChild(search);

    NAV.forEach((sec) => {
      const g = elem("div", "nav-group");
      if (sec.group) g.appendChild(elem("div", "nav-label", sec.group));
      sec.items.forEach((it) => {
        const a = elem("a", "nav-item" + (it.id === active ? " active" : ""));
        a.href = it.href;
        a.appendChild(icon(it.icon));
        a.appendChild(elem("span", null, it.label));
        g.appendChild(a);
      });
      side.appendChild(g);
    });

    side.appendChild(elem("div", "nav-spacer"));

    const foot = elem("div", "nav-group");
    [["ic-settings", "Settings"], ["ic-help", "Get Help"]].forEach(([ic, lbl]) => {
      const a = elem("div", "nav-item");
      a.appendChild(icon(ic));
      a.appendChild(elem("span", null, lbl));
      foot.appendChild(a);
    });
    side.appendChild(foot);

    const user = elem("div", "nav-user");
    user.appendChild(elem("span", "avatar", "IN"));
    const who = elem("div");
    who.appendChild(elem("div", "who", "Isabella Nguyen"));
    who.appendChild(elem("div", "role", "Scientist · Bioprocess"));
    user.appendChild(who);
    side.appendChild(user);
  };
})();
