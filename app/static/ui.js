(() => {
  const sidebar = document.getElementById("workspace-sidebar");
  const toggle = document.getElementById("sidebar-toggle");
  const scrim = document.getElementById("sidebar-scrim");
  if (!sidebar || !toggle || !scrim) return;

  const setOpen = open => {
    sidebar.classList.toggle("is-open", open);
    scrim.classList.toggle("is-visible", open);
    toggle.setAttribute("aria-expanded", String(open));
    document.body.classList.toggle("sidebar-open", open);
  };

  toggle.addEventListener("click", () => setOpen(!sidebar.classList.contains("is-open")));
  scrim.addEventListener("click", () => setOpen(false));
  sidebar.querySelectorAll(".side-group-toggle").forEach(button => {
    button.addEventListener("click", () => {
      const expanded = button.getAttribute("aria-expanded") === "true";
      button.setAttribute("aria-expanded", String(!expanded));
      const submenu = document.getElementById(button.getAttribute("aria-controls"));
      if (submenu) submenu.hidden = expanded;
    });
  });
  sidebar.querySelectorAll("a").forEach(link => link.addEventListener("click", () => setOpen(false)));
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") setOpen(false);
  });
})();
