(() => {
  const filterInput = document.getElementById("grade-filter");
  const tables = Array.from(document.querySelectorAll("table.sortable"));
  if (tables.length === 0) return;

  if (filterInput) {
    filterInput.addEventListener("input", () => {
      const terms = filterInput.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      for (const table of tables) {
        const rows = Array.from(table.querySelectorAll("tbody tr"));
        let visibleCount = 0;
        for (const tr of rows) {
          const text = tr.textContent.toLowerCase();
          const hide = terms.length > 0 && !terms.every((t) => text.includes(t));
          tr.hidden = hide;
          if (!hide) visibleCount += 1;
        }
        const section = table.closest(".generation-group");
        if (section) {
          section.hidden = visibleCount === 0;
        }
      }
    });
  }

  for (const table of tables) {
    const rows = Array.from(table.querySelectorAll("tbody tr"));
    const headers = table.querySelectorAll("thead th[data-sort]");
    let sortCol = -1;
    let sortAsc = true;

    headers.forEach((th, idx) => {
      th.addEventListener("click", () => {
        sortAsc = sortCol === idx ? !sortAsc : true;
        sortCol = idx;
        const mode = th.dataset.sort;
        const tbody = table.querySelector("tbody");
        rows.sort((a, b) => {
          const va = a.children[idx]?.textContent.trim() || "";
          const vb = b.children[idx]?.textContent.trim() || "";
          if (mode === "num") {
            const na = parseFloat(va.replace(/[^\d.]/g, "")) || 0;
            const nb = parseFloat(vb.replace(/[^\d.]/g, "")) || 0;
            return sortAsc ? na - nb : nb - na;
          }
          return sortAsc ? va.localeCompare(vb, "ja") : vb.localeCompare(va, "ja");
        });
        for (const tr of rows) tbody.appendChild(tr);
      });
    });
  }
})();
