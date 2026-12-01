// Small flourishes: cursor spotlight on cards, count-up numbers, phone tilt. No dependencies.
(function () {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

  document.querySelectorAll(".tile,.step").forEach((el) => {
    el.addEventListener("pointermove", (e) => {
      const r = el.getBoundingClientRect();
      el.style.setProperty("--mx", e.clientX - r.left + "px");
      el.style.setProperty("--my", e.clientY - r.top + "px");
    });
  });

  // Count-up numbers: <b data-count="60" data-suffix="s">
  const nums = document.querySelectorAll("[data-count]");
  function run(el) {
    const end = parseFloat(el.dataset.count), suf = el.dataset.suffix || "", pre = el.dataset.prefix || "";
    if (reduce) { el.textContent = pre + end + suf; return; }
    const t0 = performance.now(), dur = 1400;
    (function tick(t) {
      const p = Math.min((t - t0) / dur, 1), v = Math.round(end * (1 - Math.pow(1 - p, 3)));
      el.textContent = pre + v + suf;
      if (p < 1) requestAnimationFrame(tick);
    })(t0);
  }
  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { run(e.target); io.unobserve(e.target); } }), { threshold: 0.6 });
    nums.forEach((n) => io.observe(n));
  } else nums.forEach(run);

  // Gentle 3D tilt on the phone.
  const stage = document.querySelector(".stage"), phone = document.querySelector(".phone");
  if (stage && phone && !reduce && matchMedia("(pointer:fine)").matches) {
    stage.addEventListener("pointermove", (e) => {
      const r = stage.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      phone.style.animation = "none";
      phone.style.transform = "rotate(-2deg) perspective(900px) rotateY(" + x * 14 + "deg) rotateX(" + -y * 10 + "deg)";
    });
    stage.addEventListener("pointerleave", () => { phone.style.transform = ""; phone.style.animation = ""; });
  }
})();
