// Search and the page outline for doc.framehall.de and api.framehall.de.
// The search index is a JSON file of this site; nothing leaves the browser.
(() => {
  let entries = null;
  let loading = null;

  function load(box) {
    if (entries) return Promise.resolve(entries);
    if (!loading) {
      loading = fetch(box.dataset.index)
        .then((r) => (r.ok ? r.json() : []))
        .then((data) => {
          entries = data.map((e) => ({
            ...e,
            hay: `${e.p} ${e.s}`.toLowerCase(),
            body: e.x.toLowerCase(),
          }));
          return entries;
        })
        .catch(() => {
          entries = [];
          return entries;
        });
    }
    return loading;
  }

  function score(entry, terms) {
    let total = 0;
    for (const term of terms) {
      const inTitle = entry.hay.indexOf(term);
      const inBody = entry.body.indexOf(term);
      if (inTitle < 0 && inBody < 0) return 0;
      if (inTitle >= 0) total += entry.s ? 8 : 12;
      if (inBody >= 0) total += 1;
      if (entry.s.toLowerCase().startsWith(term) || entry.p.toLowerCase().startsWith(term)) total += 4;
    }
    return total;
  }

  function snippet(text, terms) {
    const lower = text.toLowerCase();
    let at = -1;
    for (const term of terms) {
      at = lower.indexOf(term);
      if (at >= 0) break;
    }
    let start = Math.max(0, at - 40);
    if (start > 0) {
      const space = text.indexOf(" ", start);
      if (space >= 0 && space < at) start = space + 1;
    }
    const piece = (start > 0 ? "… " : "") + text.slice(start, start + 150) + (text.length > start + 150 ? " …" : "");
    return piece;
  }

  function mark(element, text, terms) {
    // Builds text nodes and <mark> elements: entries are never inserted as markup.
    const lower = text.toLowerCase();
    let i = 0;
    while (i < text.length) {
      let next = -1;
      let length = 0;
      for (const term of terms) {
        const at = lower.indexOf(term, i);
        if (at >= 0 && (next < 0 || at < next)) {
          next = at;
          length = term.length;
        }
      }
      if (next < 0) {
        element.append(text.slice(i));
        break;
      }
      element.append(text.slice(i, next));
      const m = document.createElement("mark");
      m.textContent = text.slice(next, next + length);
      element.append(m);
      i = next + length;
    }
  }

  function setup(box) {
    const input = box.querySelector("input");
    const list = box.querySelector(".results");
    const root = box.dataset.root;
    let active = -1;
    let items = [];

    function close() {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      active = -1;
    }

    function select(index) {
      items.forEach((li, i) => li.setAttribute("aria-selected", String(i === index)));
      active = index;
      if (index >= 0 && items[index]) {
        input.setAttribute("aria-activedescendant", items[index].id);
        items[index].scrollIntoView({ block: "nearest" });
      }
    }

    async function update() {
      const query = input.value.trim().toLowerCase();
      if (query.length < 2) {
        close();
        return;
      }
      const all = await load(box);
      const terms = query.split(/\s+/).filter(Boolean);
      const found = all
        .map((e) => ({ e, s: score(e, terms) }))
        .filter((r) => r.s > 0)
        .sort((a, b) => b.s - a.s)
        .slice(0, 12);
      list.replaceChildren();
      items = [];
      if (found.length === 0) {
        const li = document.createElement("li");
        li.className = "empty";
        li.textContent = document.documentElement.lang === "de" ? "Nichts gefunden." : "Nothing found.";
        list.append(li);
      }
      found.forEach(({ e }, i) => {
        const li = document.createElement("li");
        li.id = `${input.id}-r${i}`;
        li.setAttribute("role", "option");
        const a = document.createElement("a");
        a.href = root + e.u;
        a.tabIndex = -1;
        const where = document.createElement("span");
        where.className = "where";
        where.textContent = e.s ? e.p : "";
        const what = document.createElement("span");
        what.className = "what";
        mark(what, e.s || e.p, terms);
        const text = document.createElement("span");
        text.className = "text";
        mark(text, snippet(e.x, terms), terms);
        if (e.s) a.append(where);
        a.append(what, text);
        li.append(a);
        list.append(li);
        items.push(li);
      });
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      select(items.length ? 0 : -1);
    }

    input.addEventListener("focus", () => load(box));
    input.addEventListener("input", update);
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" && items.length) {
        event.preventDefault();
        select((active + 1) % items.length);
      } else if (event.key === "ArrowUp" && items.length) {
        event.preventDefault();
        select((active - 1 + items.length) % items.length);
      } else if (event.key === "Enter" && active >= 0) {
        event.preventDefault();
        items[active].querySelector("a").click();
      } else if (event.key === "Escape") {
        if (!list.hidden) close();
        else input.blur();
      }
    });
    document.addEventListener("click", (event) => {
      if (!box.contains(event.target)) close();
    });
  }

  const boxes = [...document.querySelectorAll(".search[data-index]")];
  boxes.forEach(setup);

  // "/" jumps to the search, unless the reader is typing somewhere.
  document.addEventListener("keydown", (event) => {
    if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || document.activeElement?.isContentEditable) return;
    const visible = boxes.find((b) => b.offsetParent !== null);
    if (!visible) return;
    event.preventDefault();
    visible.querySelector("input").focus();
  });

  // The outline marks the section being read: the last heading above the top fifth.
  const links = [...document.querySelectorAll(".doc-toc a")];
  if (links.length) {
    const pairs = links
      .map((a) => [document.getElementById(decodeURIComponent(a.hash.slice(1))), a])
      .filter(([h]) => h);
    let scheduled = false;
    const update = () => {
      scheduled = false;
      const line = window.innerHeight * 0.2;
      let current = null;
      for (const [heading, link] of pairs) {
        if (heading.getBoundingClientRect().top <= line) current = link;
        else break;
      }
      for (const [, link] of pairs) {
        if (link === current) link.setAttribute("aria-current", "true");
        else link.removeAttribute("aria-current");
      }
    };
    window.addEventListener(
      "scroll",
      () => {
        if (!scheduled) {
          scheduled = true;
          requestAnimationFrame(update);
        }
      },
      { passive: true },
    );
    update();
  }
})();
