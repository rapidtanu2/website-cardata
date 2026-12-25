(() => {
  const input = document.getElementById("cardata-search");
  const out = document.getElementById("search-results");
  if (!input || !out) return;

  const base = input.dataset.base || "/cardata";
  let indexData = null;
  let loading = false;

  async function ensureIndex() {
    if (indexData) return indexData;
    if (loading) return null;
    loading = true;
    try {
      const res = await fetch(`${base}/assets/search-index.json`);
      indexData = await res.json();
      return indexData;
    } catch {
      out.textContent = "検索インデックスの読み込みに失敗しました。";
      return null;
    } finally {
      loading = false;
    }
  }

  function render(items, query) {
    out.textContent = "";
    if (!query) return;
    if (!items.length) {
      const p = document.createElement("p");
      p.className = "meta";
      p.textContent = "該当する車種・型式・グレードが見つかりませんでした。";
      out.appendChild(p);
      return;
    }
    const ul = document.createElement("ul");
    for (const item of items.slice(0, 50)) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = `${base}${item.p}`;
      a.textContent = item.t;
      li.appendChild(a);
      if (item.s) {
        const span = document.createElement("span");
        span.className = "meta";
        span.textContent = ` (${item.s})`;
        li.appendChild(span);
      }
      ul.appendChild(li);
    }
    if (items.length > 50) {
      const p = document.createElement("p");
      p.className = "meta";
      p.textContent = `他 ${items.length - 50} 件ヒットしました（条件を絞ってください）。`;
      out.appendChild(p);
    }
    out.appendChild(ul);
  }

  input.addEventListener("input", async () => {
    const raw = input.value.trim().toLowerCase();
    if (!raw) {
      out.textContent = "";
      return;
    }
    const data = await ensureIndex();
    if (!data) return;
    const terms = raw.split(/\s+/).filter(Boolean);
    const hits = data.filter((item) => {
      const hay = `${item.t} ${item.s || ""}`.toLowerCase();
      return terms.every((term) => hay.includes(term));
    });
    render(hits, raw);
  });
})();
