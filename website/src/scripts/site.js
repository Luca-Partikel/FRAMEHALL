// Small enhancements; every page works without them.
//  - "Copy" buttons on code blocks.
//  - Closes the phone menu after a jump to a section of the same page.
(() => {
  const lang = document.documentElement.lang;
  const words =
    lang === "de"
      ? { copy: "Kopieren", done: "Kopiert", label: "Code kopieren" }
      : { copy: "Copy", done: "Copied", label: "Copy code" };

  for (const block of document.querySelectorAll(".code")) {
    const pre = block.querySelector("pre");
    if (!pre || !navigator.clipboard) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "copy";
    button.textContent = words.copy;
    button.setAttribute("aria-label", words.label);
    button.addEventListener("click", async () => {
      const text = pre.innerText.replace(/\n{3,}/g, "\n\n").trimEnd();
      try {
        await navigator.clipboard.writeText(text);
        button.textContent = words.done;
        button.dataset.state = "done";
        setTimeout(() => {
          button.textContent = words.copy;
          delete button.dataset.state;
        }, 1600);
      } catch {
        // Clipboard refused (for example in a sandboxed frame): the text stays selectable.
      }
    });
    block.append(button);
  }

  for (const menu of document.querySelectorAll("details.menu")) {
    menu.addEventListener("click", (event) => {
      const link = event.target.closest("a");
      if (link && link.getAttribute("href")?.startsWith("#")) menu.open = false;
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && menu.open) {
        menu.open = false;
        menu.querySelector("summary")?.focus();
      }
    });
  }
})();
