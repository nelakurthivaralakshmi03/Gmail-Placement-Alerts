// Sign-up form: sends name + mobile number to the backend, then shows the "open Telegram" step.
(function () {
  const cfg = window.PA_CONFIG || {};
  const form = document.getElementById("signup-form");
  if (!form) return;
  const err = document.getElementById("err");
  const btn = document.getElementById("submit");
  const ok = document.getElementById("success");
  const formWrap = document.getElementById("form-wrap");
  const stepper = document.querySelector(".stepper");

  function showError(msg, field) {
    err.textContent = msg; err.classList.add("show");
    form.querySelectorAll(".input").forEach((i) => i.classList.remove("bad"));
    if (field) { field.classList.add("bad"); field.focus(); }
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.classList.remove("show");
    const name = form.name.value.trim();
    const number = form.phone.value.replace(/[^\d]/g, "");
    const phone = form.cc.value + number;
    if (name.length < 2) return showError("Please enter your full name.", form.name);
    if (number.length < 6 || number.length > 13) return showError("Please enter a valid mobile number.", form.phone);
    if (!form.consent.checked) return showError("Please tick the consent box to continue.");

    btn.disabled = true; const label = btn.textContent; btn.textContent = "Creating your account…";
    try {
      const r = await fetch(cfg.API_BASE + "/api/signup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, phone, college: form.college.value.trim(), consent: true }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data.ok) { btn.disabled = false; btn.textContent = label; return showError(data.error || "Something went wrong. Please try again."); }
      formWrap.hidden = true;
      stepper.querySelectorAll("span")[1].classList.add("on");
      ok.querySelector("[data-name]").textContent = data.name.split(" ")[0];
      if (data.waitlisted) {
        ok.classList.add("waitlist");
        ok.querySelector(".yes").hidden = true;
        ok.querySelector(".wait").hidden = false;
      } else {
        const open = ok.querySelector("#open-tg");
        open.href = data.bot_link; open.target = "_blank"; open.rel = "noopener";
        // Extra ways in for computers where the https link does nothing.
        const u = new URL(data.bot_link);
        const appLink = "tg://resolve?domain=" + u.pathname.slice(1) + "&start=" + u.searchParams.get("start");
        ok.querySelector("#tg-app").href = appLink;
        ok.querySelector("#tg-web").href = "https://web.telegram.org/k/?tgaddr=" + encodeURIComponent(appLink);
        const copy = ok.querySelector("#tg-copy");
        copy.addEventListener("click", async () => {
          try { await navigator.clipboard.writeText(data.bot_link); copy.textContent = "Copied ✓"; }
          catch (e) { copy.textContent = data.bot_link; }
        });
      }
      ok.classList.add("show");
      ok.scrollIntoView({ behavior: "smooth", block: "center" });
    } catch (x) {
      btn.disabled = false; btn.textContent = label;
      showError("We couldn't reach the server. Check your connection and try again.");
    }
  });
})();
