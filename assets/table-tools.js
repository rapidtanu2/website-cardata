(() => {
  const filterInput = document.getElementById("grade-filter");
  const table = document.querySelector("table.sortable");
  if (!table) return;

  const rows = Array.from(table.querySelectorAll("tbody tr"));

  if (filterInput) {
    filterInput.addEventListener("input", () => {
      const terms = filterInput.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      for (const tr of rows) {
        const text = tr.textContent.toLowerCase();
        tr.hidden = terms.length > 0 && !terms.every((t) => text.includes(t));
      }
    });
  }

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
})();
