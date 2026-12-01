// Placement Alerts website behaviour. No dependencies.
(function () {
  const cfg = window.PA_CONFIG || {};
  const botUrl = "https://t.me/" + (cfg.BOT || "");

  // Point every "start" button and link at the bot.
  document.querySelectorAll("[data-bot]").forEach((a) => { a.href = botUrl; a.target = "_blank"; a.rel = "noopener"; });
  document.querySelectorAll("[data-bot-text]").forEach((el) => { el.textContent = "t.me/" + cfg.BOT; });

  // Fallbacks when the https://t.me link does nothing on a computer.
  document.querySelectorAll("[data-tg-app]").forEach((a) => { a.href = "tg://resolve?domain=" + cfg.BOT; });
  document.querySelectorAll("[data-tg-web]").forEach((a) => { a.href = "https://web.telegram.org/k/#@" + cfg.BOT; });

  // "Continue with Google" on the sign-in page goes to the backend's sign-in route.
  document.querySelectorAll("[data-signin]").forEach((a) => { a.href = (cfg.API_BASE || "") + "/auth/google"; });

  // Copy-link button.
  const copy = document.getElementById("copy");
  if (copy) copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(botUrl); copy.textContent = "Copied ✓"; }
    catch (e) { copy.textContent = botUrl; }
    setTimeout(() => (copy.textContent = "Copy link"), 2200);
  });

  // Live pilot status from the backend (public numbers only).
  const pill = document.getElementById("status");
  function setStatus(text, ok) {
    if (!pill) return;
    pill.querySelector(".txt").textContent = text;
    pill.querySelector(".dot").classList.toggle("off", !ok);
  }
  if (pill && cfg.API_BASE) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 6000);
    fetch(cfg.API_BASE + "/api/status", { signal: ctl.signal })
      .then((r) => r.json())
      .then((s) => {
        if (s.open) setStatus(s.spots_left != null ? s.spots_left + " of " + s.capacity + " pilot places left" : "Pilot open", true);
        else setStatus("Pilot is full right now", false);
      })
      .catch(() => setStatus("Pilot open", true))
      .finally(() => clearTimeout(t));
  }

  // Scroll-reveal.
  const items = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }), { threshold: 0.12 });
    items.forEach((el) => io.observe(el));
  } else items.forEach((el) => el.classList.add("in"));

  // Phone demo: alerts arrive one after another, then the chat restarts.
  const chat = document.getElementById("chat");
  if (chat) {
    const script = [
      { tag: "exam", label: "Online test", html: "<b>Acme Technologies</b> online assessment<br>📅 12 Dec 2026, 10:00 AM<br>⏳ Deadline: 11 Dec, 6 PM<br>🔗 <a>assess.acme.example/t/8Hq2</a>", from: "HR &lt;hr@acme.example&gt;" },
      { tag: "int", label: "Interview", html: "<b>Northwind Labs</b>: you're shortlisted. Technical interview on 14 Dec, 3:30 PM.<br>📍 Google Meet, link in the mail", from: "Campus Team &lt;talent@northwind.example&gt;" },
      { tag: "offer", label: "Offer", html: "<b>Globex</b> offer letter received. Please reply by 20 Dec to accept.", from: "Offers &lt;offers@globex.example&gt;" },
    ];
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const wait = (ms) => new Promise((r) => setTimeout(r, reduce ? 0 : ms));
    async function play() {
      for (;;) {
        chat.innerHTML = "";
        for (const m of script) {
          const typing = document.createElement("div");
          typing.className = "typing"; typing.innerHTML = "<i></i><i></i><i></i>";
          chat.appendChild(typing);
          await wait(1300);
          typing.remove();
          const el = document.createElement("div");
          el.className = "msg";
          el.innerHTML = '<span class="tag ' + m.tag + '">' + m.label + "</span><br>" + m.html + "<small>From: " + m.from + "</small>";
          chat.appendChild(el);
          await wait(2600);
        }
        await wait(3800);
        if (reduce) break;
      }
    }
    play();
  }

  const y = document.getElementById("year");
  if (y) y.textContent = new Date().getFullYear();
})();
