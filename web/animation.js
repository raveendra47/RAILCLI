/**
 * Smooth UI animation helpers for RailTools Web UI (animation.js).
 * Uses Web Animations API + requestAnimationFrame, respecting prefers-reduced-motion.
 */
(function (global) {
  "use strict";

  const prefersReduced = () =>
    Boolean(global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches);

  /**
   * Morph/slide an indicator pill to align with the active navigation item.
   */
  function morphNavIndicator(activeEl, indicatorEl, containerEl) {
    if (!activeEl || !indicatorEl || !containerEl) return;
    const cRect = containerEl.getBoundingClientRect();
    const aRect = activeEl.getBoundingClientRect();
    if (!aRect.width && !aRect.height) return;

    const isHorizontal = containerEl.clientWidth > containerEl.clientHeight * 1.4;
    if (isHorizontal) {
      const left = aRect.left - cRect.left + containerEl.scrollLeft;
      indicatorEl.style.width = `${aRect.width}px`;
      indicatorEl.style.height = `${aRect.height}px`;
      indicatorEl.style.transform = `translate3d(${left}px, ${aRect.top - cRect.top}px, 0)`;
    } else {
      const top = aRect.top - cRect.top + containerEl.scrollTop;
      indicatorEl.style.width = `${aRect.width}px`;
      indicatorEl.style.height = `${aRect.height}px`;
      indicatorEl.style.transform = `translate3d(0, ${top}px, 0)`;
    }
    indicatorEl.style.opacity = "1";
  }

  /**
   * Smooth panel entrance animation when switching tools.
   */
  function animateTabEnter(panelEl) {
    if (!panelEl || prefersReduced() || typeof panelEl.animate !== "function") return;
    panelEl.animate(
      [
        { opacity: 0, transform: "translateY(10px) scale(0.992)" },
        { opacity: 1, transform: "translateY(0) scale(1)" },
      ],
      {
        duration: 280,
        easing: "cubic-bezier(0.22, 1, 0.36, 1)",
        fill: "both",
      }
    );
  }

  /**
   * Smooth staggered entrance for result rows, stop stops, or availability cards.
   */
  function animateListStagger(rootEl, selector, stepDelay = 34, maxItems = 18) {
    if (!rootEl || prefersReduced()) return;
    const items = Array.from(rootEl.querySelectorAll(selector)).slice(0, maxItems);
    items.forEach((el, idx) => {
      if (typeof el.animate !== "function") return;
      el.animate(
        [
          { opacity: 0, transform: "translateY(10px)" },
          { opacity: 1, transform: "translateY(0)" },
        ],
        {
          duration: 300,
          delay: idx * stepDelay,
          easing: "cubic-bezier(0.22, 1, 0.36, 1)",
          fill: "both",
        }
      );
    });
  }

  /**
   * Animated numeric count-up for fares, refunds, distance, and confirmation odds.
   */
  function animateNumber(el, fromVal, toVal, options = {}) {
    if (!el) return;
    const {
      duration = 480,
      prefix = "",
      suffix = "",
      decimals = 0,
      locale = "en-IN",
    } = options;

    const target = Number(toVal) || 0;
    const start = Number(fromVal) || 0;

    const format = (num) => {
      const fixed = decimals > 0 ? Number(num.toFixed(decimals)) : Math.round(num);
      return `${prefix}${fixed.toLocaleString(locale, {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
      })}${suffix}`;
    };

    if (prefersReduced() || Math.abs(target - start) < 0.01) {
      el.textContent = format(target);
      return;
    }

    const startTime = performance.now();
    const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);

    function tick(now) {
      const elapsed = Math.min(1, (now - startTime) / duration);
      const current = start + (target - start) * easeOutCubic(elapsed);
      el.textContent = format(current);
      if (elapsed < 1) {
        requestAnimationFrame(tick);
      } else {
        el.textContent = format(target);
      }
    }

    requestAnimationFrame(tick);
  }

  /**
   * Tactile 180deg spring spin on station swap buttons.
   */
  function animateSwapButton(btnEl) {
    if (!btnEl || prefersReduced() || typeof btnEl.animate !== "function") return;
    btnEl.animate(
      [
        { transform: "rotate(0deg) scale(1)" },
        { transform: "rotate(180deg) scale(1.1)" },
        { transform: "rotate(180deg) scale(1)" },
      ],
      {
        duration: 320,
        easing: "cubic-bezier(0.34, 1.56, 0.64, 1)",
      }
    );
  }

  /**
   * Subtle pulse on live train GPS marker or active station stop.
   */
  function animateRouteTrainPin(pinEl) {
    if (!pinEl || prefersReduced() || typeof pinEl.animate !== "function") return;
    pinEl.animate(
      [
        { transform: "scale(1)", boxShadow: "0 0 0 0 rgba(251, 121, 43, 0.55)" },
        { transform: "scale(1.14)", boxShadow: "0 0 0 10px rgba(251, 121, 43, 0)" },
        { transform: "scale(1)", boxShadow: "0 0 0 0 rgba(251, 121, 43, 0)" },
      ],
      {
        duration: 1800,
        iterations: Infinity,
        easing: "ease-out",
      }
    );
  }

  /**
   * Animate width fill for stacked fare bars or probability progress tracks.
   */
  function animateBarWidth(barEl, percent) {
    if (!barEl) return;
    const clamped = Math.max(0, Math.min(100, Number(percent) || 0));
    if (prefersReduced() || typeof barEl.animate !== "function") {
      barEl.style.width = `${clamped}%`;
      return;
    }
    barEl.style.width = `${clamped}%`;
    barEl.animate([{ width: "0%" }, { width: `${clamped}%` }], {
      duration: 520,
      easing: "cubic-bezier(0.22, 1, 0.36, 1)",
    });
  }

  /**
   * Tactile IRCTC ripple effect on primary/ghost buttons.
   */
  function attachRipples(rootEl) {
    if (!rootEl) return;
    rootEl.addEventListener("pointerdown", (ev) => {
      if (prefersReduced()) return;
      const target = ev.target.closest(".btn, .nav-item, .chip-btn");
      if (!target || target.disabled) return;
      const rect = target.getBoundingClientRect();
      const size = Math.max(rect.width, rect.height) * 1.4;
      const dot = document.createElement("span");
      dot.className = "btn-ripple";
      dot.style.width = `${size}px`;
      dot.style.height = `${size}px`;
      dot.style.left = `${ev.clientX - rect.left - size / 2}px`;
      dot.style.top = `${ev.clientY - rect.top - size / 2}px`;
      target.appendChild(dot);
      dot.animate(
        [
          { transform: "scale(0)", opacity: 0.35 },
          { transform: "scale(1)", opacity: 0 },
        ],
        { duration: 480, easing: "ease-out" }
      ).onfinish = () => dot.remove();
    });
  }

  /**
   * Slide-in/out drawer animation.
   */
  function animateDrawerOpen(panelEl) {
    if (!panelEl || prefersReduced() || typeof panelEl.animate !== "function") return;
    panelEl.animate(
      [
        { opacity: 0, transform: "translateX(28px)" },
        { opacity: 1, transform: "translateX(0)" },
      ],
      { duration: 240, easing: "cubic-bezier(0.22, 1, 0.36, 1)" }
    );
  }

  /**
   * Slide-in toast alert inside #toastStack.
   */
  function showToast(message, kind = "info", durationMs = 3400) {
    const stack = document.getElementById("toastStack");
    if (!stack) return;
    const item = document.createElement("div");
    item.className = `toast toast-${kind}`;
    item.innerHTML = `<span class="toast-dot"></span><span class="toast-msg"></span>`;
    item.querySelector(".toast-msg").textContent = message;
    stack.appendChild(item);

    if (!prefersReduced() && typeof item.animate === "function") {
      item.animate(
        [
          { opacity: 0, transform: "translateY(12px) scale(0.96)" },
          { opacity: 1, transform: "translateY(0) scale(1)" },
        ],
        { duration: 220, easing: "cubic-bezier(0.22, 1, 0.36, 1)" }
      );
    }

    setTimeout(() => {
      if (!prefersReduced() && typeof item.animate === "function") {
        item.animate(
          [
            { opacity: 1, transform: "translateY(0)" },
            { opacity: 0, transform: "translateY(8px)" },
          ],
          { duration: 180, easing: "ease-in" }
        ).onfinish = () => item.remove();
      } else {
        item.remove();
      }
    }, durationMs);
  }

  global.RailAnim = {
    morphNavIndicator,
    animateTabEnter,
    animateListStagger,
    animateNumber,
    animateSwapButton,
    animateRouteTrainPin,
    animateBarWidth,
    attachRipples,
    animateDrawerOpen,
    showToast,
  };
})(window);
