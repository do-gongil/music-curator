// Language toggle (English default, remembered per browser) and copy buttons. No tracking.
(() => {
  const root = document.documentElement;
  const set = (lang) => {
    root.dataset.lang = lang;
    root.lang = lang;
    document.title = root.dataset["title" + lang.toUpperCase()] || document.title;
    try { localStorage.setItem("mc-lang", lang); } catch {}
  };
  let saved = null;
  try { saved = localStorage.getItem("mc-lang"); } catch {}
  if (saved === "ko" || saved === "en") set(saved);
  document.querySelectorAll(".lang").forEach((b) =>
    b.addEventListener("click", () => set(root.dataset.lang === "en" ? "ko" : "en")));

  document.querySelectorAll(".copy").forEach((b) => b.addEventListener("click", async () => {
    const text = b.closest(".cmd").querySelector("pre").innerText.trim();
    const done = root.dataset.lang === "ko" ? "복사됨" : "Copied";
    const label = b.textContent;
    try { await navigator.clipboard.writeText(text); b.textContent = done; }
    catch { b.textContent = root.dataset.lang === "ko" ? "직접 복사하세요" : "Select to copy"; }
    setTimeout(() => (b.textContent = label), 1600);
  }));

  const chat = document.querySelector(".chat");
  if (chat && !matchMedia("(prefers-reduced-motion: reduce)").matches) chat.classList.add("play");
})();
