/**
 * Custom IRCTC-inspired crisp SVG icon set for RailTools Web UI.
 * All icons use viewBox="0 0 24 24" with 1.8px rounded strokes for uniformity.
 */
(function (global) {
  "use strict";

  const SVG_PATHS = {
    train:
      '<rect x="4" y="3" width="16" height="14" rx="4"/><path d="M4 11h16"/><path d="M12 3v8"/><circle cx="8.5" cy="14.5" r="1" fill="currentColor" stroke="none"/><circle cx="15.5" cy="14.5" r="1" fill="currentColor" stroke="none"/><path d="M8 17l-2 4"/><path d="M16 17l2 4"/><path d="M7 19.5h10"/>',
    express:
      '<path d="M5 16h13l3-4.5-3-4.5H7L4 11.5z"/><path d="M9 11h7"/><circle cx="8" cy="19" r="1.5"/><circle cx="16" cy="19" r="1.5"/><path d="M2 16h2"/><path d="M2 12h2"/>',
    fare:
      '<path d="M6 4h11"/><path d="M6 9h11"/><path d="M6 4c4.5 0 6.5 2 6.5 5s-2 5-6.5 5l7.5 6"/><rect x="3" y="2" width="18" height="20" rx="3" opacity="0.28"/>',
    refund:
      '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M9.5 9h5"/><path d="M9.5 12h5"/><path d="M9.5 9c2.5 0 3.5 1.1 3.5 3s-1 3-3.5 3l4.2 3.2"/>',
    live:
      '<circle cx="12" cy="12" r="3" fill="currentColor" stroke="none"/><path d="M7.8 16.2a6 6 0 0 1 0-8.4"/><path d="M16.2 7.8a6 6 0 0 1 0 8.4"/><path d="M4.9 19.1a10 10 0 0 1 0-14.2"/><path d="M19.1 4.9a10 10 0 0 1 0 14.2"/>',
    station:
      '<path d="M3 21h18"/><path d="M5 21V9l7-5 7 5v12"/><path d="M9 21v-5a3 3 0 0 1 6 0v5"/><circle cx="12" cy="9.5" r="1.4"/>',
    availability:
      '<rect x="3" y="5" width="18" height="15" rx="2.5"/><path d="M3 10h18"/><path d="M8 3v4"/><path d="M16 3v4"/><path d="M8.5 14.5l2.3 2.3 4.7-4.6"/>',
    pnr:
      '<path d="M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v3a2 2 0 0 0 0 4v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-3a2 2 0 0 0 0-4z"/><path d="M10 5v14" stroke-dasharray="2.5 2.5"/>',
    catalog:
      '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5z"/><path d="M4 5.5v16"/><path d="M8.5 8h7"/><path d="M8.5 12h7"/><path d="M8.5 16h4"/>',
    swap:
      '<path d="M7 16l-4-4 4-4"/><path d="M3 12h18"/><path d="M17 8l4 4-4 4"/>',
    swapV:
      '<path d="M8 7l4-4 4 4"/><path d="M12 3v18"/><path d="M16 17l-4 4-4-4"/>',
    search:
      '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.8-3.8"/>',
    clock:
      '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>',
    calendar:
      '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M8 2v4"/><path d="M16 2v4"/><path d="M3 10h18"/>',
    seat:
      '<path d="M7 4v9a2 2 0 0 0 2 2h7"/><path d="M7 11h6"/><path d="M16 15l2 5"/><path d="M7 15l-1 5"/><path d="M9 19h8"/>',
    shieldCheck:
      '<path d="M12 3l7 3v6c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6z"/><path d="M9 12l2 2 4-4"/>',
    alert:
      '<path d="M10.3 4.5L2.8 18a2 2 0 0 0 1.7 3h15a2 2 0 0 0 1.7-3L13.7 4.5a2 2 0 0 0-3.4 0z"/><path d="M12 9.5v4.5"/><circle cx="12" cy="17.2" r="0.9" fill="currentColor" stroke="none"/>',
    arrowRight:
      '<path d="M5 12h14"/><path d="M13 6l6 6-6 6"/>',
    route:
      '<circle cx="6" cy="19" r="2.5"/><circle cx="18" cy="5" r="2.5"/><path d="M6 16.5V11a3 3 0 0 1 3-3h6a3 3 0 0 0 3-3"/>',
    sun:
      '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="M4.9 4.9l1.4 1.4"/><path d="M17.7 17.7l1.4 1.4"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="M4.9 19.1l1.4-1.4"/><path d="M17.7 6.3l1.4-1.4"/>',
    moon:
      '<path d="M20.5 14.2A8.5 8.5 0 1 1 9.8 3.5a7 7 0 0 0 10.7 10.7z"/>',
    close:
      '<path d="M6 6l12 12"/><path d="M18 6L6 18"/>',
    refresh:
      '<path d="M20 11a8 8 0 0 0-14-4.5L3 9.5"/><path d="M3 4v5.5h5.5"/><path d="M4 13a8 8 0 0 0 14 4.5l3-3"/><path d="M21 20v-5.5h-5.5"/>',
    info:
      '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><circle cx="12" cy="8" r="0.9" fill="currentColor" stroke="none"/>',
    chevronDown:
      '<path d="M6 9l6 6 6-6"/>',
    users:
      '<circle cx="9" cy="8" r="3"/><path d="M3 19c0-3 2.7-5 6-5s6 2 6 5"/><circle cx="16.5" cy="9" r="2.3"/><path d="M16.5 14c2.5 0 4.5 1.5 4.5 4"/>',
  };

  const IMG_ICONS = {
    fare: { src: "/rupee-42222.png", alt: "Rupee" },
    express: { src: "/train-Sq12AvRh1dv7.png", alt: "RailTools Train" },
    catalog: { src: "/database-myjVPPL8CCuk.png", alt: "Database" },
  };

  function get(name, extraClass) {
    if (IMG_ICONS[name]) {
      const cls = extraClass ? `rail-icon rail-icon-img ${extraClass}` : "rail-icon rail-icon-img";
      return `<img class="${cls}" src="${IMG_ICONS[name].src}" alt="${IMG_ICONS[name].alt}" />`;
    }
    const body = SVG_PATHS[name] || SVG_PATHS.train;
    const cls = extraClass ? `rail-icon ${extraClass}` : "rail-icon";
    return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
  }

  global.RailIcons = { get, names: Object.keys(SVG_PATHS) };
})(window);
