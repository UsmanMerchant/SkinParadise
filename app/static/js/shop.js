// Order list kept in the visitor's browser, sent as a WhatsApp message.
(() => {
  const KEY = "skinparadise-order";
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const rupees = (paise) => "₹" + (paise / 100).toLocaleString("en-IN",
    { minimumFractionDigits: paise % 100 ? 2 : 0, maximumFractionDigits: 2 });

  let memory = {}; // used when the browser blocks storage
  function load() {
    try {
      const raw = JSON.parse(localStorage.getItem(KEY) || "{}");
      memory = {};
      for (const [id, qty] of Object.entries(raw || {}))
        if (/^\d+$/.test(id) && Number.isInteger(qty) && qty > 0) memory[id] = Math.min(qty, 99);
    } catch { /* keep what we have */ }
    return memory;
  }
  function save(list) {
    memory = list;
    try { localStorage.setItem(KEY, JSON.stringify(list)); } catch { /* ignore */ }
    showCount();
  }
  function showCount() {
    const n = Object.values(memory).reduce((a, b) => a + b, 0);
    $$("[data-count]").forEach((el) => (el.textContent = n));
  }

  let toastTimer;
  function toast(text) {
    const el = $("[data-toast]");
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (el.hidden = true), 2500);
  }

  load();
  showCount();
  $$("[data-add]").forEach((button) => {
    button.hidden = false;
    button.addEventListener("click", () => {
      const list = load(), id = button.dataset.add;
      if (!list[id] && Object.keys(list).length >= 50) return toast("Your order list is full.");
      list[id] = Math.min((list[id] || 0) + 1, 99);
      save(list);
      toast(`Added ${button.dataset.name} to your order list`);
    });
  });
  addEventListener("storage", () => { load(); showCount(); });

  $$("[data-photo]").forEach((button) => button.addEventListener("click", () => {
    $("[data-main]").src = button.dataset.photo;
    $$("[data-photo]").forEach((b) => b.setAttribute("aria-pressed", b === button));
  }));

  const form = $("[data-order-form]");
  if (!form) return;
  let items = [];

  function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  }

  function change(id, delta) {
    const list = load();
    list[id] = Math.min((list[id] || 0) + delta, 99);
    if (list[id] <= 0 || delta === 0) delete list[id];
    save(list);
    render();
    const again = $(`[data-key="${id}:${delta}"]`);
    if (again) again.focus();
  }

  const available = () => items.filter((p) => p.inStock && memory[p.id]);

  function render() {
    const shown = items.filter((p) => memory[p.id]);
    $("[data-loading]").hidden = true;
    $("[data-empty]").hidden = shown.length > 0;
    $("[data-filled]").hidden = shown.length === 0;
    $("[data-items]").replaceChildren(...shown.map((p) => {
      const qty = memory[p.id];
      const step = (text, delta, label) => {
        const b = el("button", { type: "button", textContent: text, className: "step" });
        b.setAttribute("aria-label", `${label} ${p.name}`);
        b.dataset.key = `${p.id}:${delta}`;
        b.addEventListener("click", () => change(p.id, delta));
        return b;
      };
      const remove = el("button", { type: "button", textContent: "Remove", className: "link" });
      remove.addEventListener("click", () => change(p.id, 0));
      const info = el("div", { className: "line-info" },
        el("a", { href: p.url, textContent: p.name }),
        el("span", { textContent: [p.size, p.price === null ? "Price on WhatsApp" : rupees(p.price)].filter(Boolean).join(", ") }),
        p.inStock
          ? el("div", { className: "qty" }, step("−", -1, "One less"), el("span", { textContent: qty }), step("+", 1, "One more"), remove)
          : el("div", { className: "qty" }, el("span", { className: "sold-out", textContent: "Out of stock, not included" }), remove));
      const li = el("li", {});
      if (p.image) li.append(el("img", { src: p.image, alt: "" }));
      li.append(info);
      return li;
    }));
    const ok = available();
    const total = ok.reduce((sum, p) => sum + (p.price || 0) * memory[p.id], 0);
    const unpriced = ok.some((p) => p.price === null);
    $("[data-total-label]").textContent = unpriced ? "Total before unpriced items" : "Total";
    $("[data-total]").textContent = rupees(total);
  }

  async function refresh() {
    const ids = Object.keys(load());
    if (!ids.length) { items = []; return render(); }
    const response = await fetch(`${document.body.dataset.api}?ids=${ids.join(",")}`, { cache: "no-store" });
    if (!response.ok) throw new Error("request failed");
    items = await response.json();
    const found = new Set(items.map((p) => String(p.id)));
    const gone = ids.filter((id) => !found.has(id));
    if (gone.length) {
      gone.forEach((id) => delete memory[id]);
      save(memory);
      const n = $("[data-notice]");
      n.textContent = "Some products are no longer available and were removed.";
      n.hidden = false;
    }
    render();
  }

  function message(data) {
    const ok = available();
    const lines = ["Hello Skinparadise, I would like to order:", ""];
    let total = 0, unpriced = false;
    ok.forEach((p, i) => {
      const qty = memory[p.id];
      const name = p.size ? `${p.name} (${p.size})` : p.name;
      if (p.price === null) unpriced = true; else total += p.price * qty;
      lines.push(`${i + 1}. ${name} x ${qty}: ${p.price === null ? "price to be confirmed" : rupees(p.price * qty)}`);
    });
    lines.push("", `${unpriced ? "Total before unpriced items" : "Total"}: ${rupees(total)}`,
      "", `Name: ${data.get("name").trim()}`, `Area and PIN: ${data.get("area").trim()}`);
    if (data.get("note").trim()) lines.push(`Note: ${data.get("note").trim()}`);
    return lines.join("\n");
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const number = document.body.dataset.whatsapp;
    if (!number) return;
    if (!available().length) return toast("Nothing in your list is in stock.");
    const url = `https://wa.me/${number}?text=${encodeURIComponent(message(new FormData(form)))}`;
    $("[data-sent]").hidden = false;
    location.href = url; // same tab: in-app browsers often block new windows
  });
  $("[data-clear]").addEventListener("click", () => { save({}); render(); });

  const fail = () => { $("[data-loading]").hidden = false; $("[data-loading]").textContent = "Your list couldn't load. Check your connection and reload the page."; };
  refresh().catch(fail);
  addEventListener("pageshow", (e) => { if (e.persisted) refresh().catch(fail); });
})();
