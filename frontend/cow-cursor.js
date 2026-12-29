(() => {
  const root = document.documentElement;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const pointer = document.createElement("div");
  pointer.id = "cow-pointer";
  pointer.setAttribute("aria-hidden", "true");
  pointer.innerHTML = `
    <svg viewBox="0 0 64 54" fill="#fffdf5" stroke="#19292c" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
      <svg class="cow-body" width="64" height="54" viewBox="0 0 160 136" overflow="hidden">
        <image width="1280" height="1632" href="/static/cow-dance.png"/>
      </svg>
      <g transform="translate(61 0) scale(-1 1)">
      <g class="cow-milk" opacity="0">
        <g class="cow-pail" stroke="#233d49" stroke-width="1.8">
          <path fill="#83c2cf" d="M28 59 H52 L49 73 Q40 76 31 73Z"/>
          <path stroke="#d9faf9" d="M33 64 L34 70"/>
          <ellipse cx="40" cy="59" rx="12" ry="3.6" fill="#477589"/>
          <ellipse class="cow-fill" cx="40" cy="59" rx="10.5" ry="2.7" fill="white" stroke="none"/>
          <path fill="none" d="M29 62 Q40 78 51 62"/>
        </g>
        <g stroke-linecap="round" fill="none">
          <path class="cow-jet" d="M38 35 Q36 49 40 59" stroke="#688fa2" stroke-width="4.8"/>
          <path class="cow-jet" d="M38 35 Q36 49 40 59" stroke="white" stroke-width="3"/>
        </g>
        <g stroke="#7299ad" stroke-width="1" fill="white">
          <path class="cow-foam" d="M31 59 Q28 48 36 55 Q40 44 43 55 Q53 49 49 59 Q40 63 31 59Z"/>
          <circle class="cow-drop" cx="36" cy="56" r="2.5"/>
          <circle class="cow-drop" cx="44" cy="56" r="2"/>
          <circle class="cow-drop" cx="40" cy="55" r="1.7"/>
        </g>
      </g>
      </g>
    </svg>`;
  const cow = pointer.querySelector("svg");
  const sheet = cow.querySelector("image");
  sheet.addEventListener("load", () => pointer.classList.add("ready"));
  sheet.addEventListener("error", hide);
  document.body.append(pointer);
  let timer, danceStart;

  function pose(index) {
    sheet.setAttribute("x", -160 * (index % 8));
    sheet.setAttribute("y", -136 * Math.floor(index / 8));
  }

  function stopDance() {
    clearTimeout(timer);
    if (danceStart !== undefined) {
      danceStart = undefined;
      pose(0);
    }
  }

  function dance() {
    if (reduced.matches) return stopDance();
    const now = performance.now();
    danceStart ??= now;
    const elapsed = now - danceStart;
    const frame = Math.floor(elapsed * 24 / 1000);
    pose(frame % 96);
    timer = setTimeout(dance, Math.ceil((frame + 1) * 1000 / 24 - elapsed));
  }

  reduced.addEventListener("change", stopDance);
  let left, top;

  function hide() {
    stopDance();
    root.classList.remove("cow-active");
  }

  function move(event) {
    const { clientX: x, clientY: y, target } = event;
    if (!pointer.classList.contains("ready") || event.pointerType !== "mouse" || target.closest("input, textarea, [contenteditable=true], button:disabled")) {
      hide();
      return;
    }
    left = x + 78 > root.clientWidth ? -76 : 5;
    top = y + 94 > root.clientHeight ? -91 : 5;
    cow.style.left = left + "px";
    cow.style.top = top + "px";
    pointer.style.transform = `translate3d(${x}px,${y}px,0)`;
    pointer.classList.toggle("action", !!target.closest("button, a, select, summary, th, [role=button]"));
    root.classList.add("cow-active");
    stopDance();
    if (!event.buttons && !reduced.matches) {
      timer = setTimeout(dance, 1100);
    }
  }

  function milk(event) {
    move(event);
    if (event.pointerType !== "mouse" || reduced.matches) return;
    if (!root.classList.contains("cow-active")) return;
    // 所有動作共用乳牛座標，移動時奶流仍對準桶口。
    cow.getAnimations({subtree: true}).forEach(animation => animation.cancel());
    function play(selector, frames, duration, delay = 0) {
      cow.querySelectorAll(selector).forEach(node => node.animate(frames,
        {duration, delay, easing: "ease-in-out", fill: "backwards"}));
    }
    play(".cow-body", ["scale(1)", "scale(1.06,.86)", "scale(.98,1.05)", "scale(1)"]
      .map(transform => ({transform})), 390);
    play(".cow-milk", [{opacity:0}, {opacity:1, offset:.12}, {opacity:1,offset:.82},
      {opacity:0,transform:"translateY(4px)"}], 740);
    play(".cow-pail", [{transform:"scale(.2)"}, {transform:"scale(1.1)"}, {transform:"scale(1)"}], 180);
    play(".cow-jet", [{strokeDashoffset:26}, {strokeDashoffset:0,offset:.24},
      {strokeDashoffset:0,offset:.74}, {strokeDashoffset:-26}], 370, 95);
    play(".cow-fill", [{opacity:0,transform:"scale(.3)"}, {opacity:1,transform:"scale(1)"}], 180, 195);
    play(".cow-foam", [{opacity:0,transform:"scaleY(0)"}, {opacity:1,transform:"scaleY(1.1)"},
      {opacity:0,transform:"scaleY(.1)"}], 315, 220);
    cow.querySelectorAll(".cow-drop").forEach((drop, i) => {
      const dx = [-11, 12, 2][i];
      drop.animate([{opacity:0}, {opacity:1,offset:.1},
        {transform:`translate(${dx*.56}px,-${i===2 ? 13 : 9}px)`,offset:.45},
        {opacity:0,transform:`translate(${dx}px,5px) scale(.6)`}],
        {duration:320, delay:270+i*25, fill:"backwards"});
    });
  }

  document.addEventListener("pointermove", move, true);
  document.addEventListener("pointerdown", milk, true);
  document.addEventListener("pointerup", move, true);
  document.documentElement.addEventListener("pointerleave", hide);
  document.addEventListener("pointercancel", hide);
  document.addEventListener("visibilitychange", hide);
  window.addEventListener("blur", hide);
})();
