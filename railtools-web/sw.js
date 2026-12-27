/* RailTools Service Worker — offline-first shell + bounded static shard cache.
 * Subpath-safe for GitHub Pages (/RAILCLI/): uses only relative ./ paths.
 * Never caches cross-origin / live API requests (RailRadar, ConfirmTKT, PNR, TQ).
 */
"use strict";

const RAW_VERSION = "__RAILTOOLS_SW_VERSION__";
const CACHE_VERSION = RAW_VERSION.startsWith("__") ? "dev-v1" : RAW_VERSION;
const SHELL_CACHE = `railtools-shell-${CACHE_VERSION}`;
const DATA_CACHE = `railtools-data-${CACHE_VERSION}`;
const MAX_DATA_ENTRIES = 160;

const PRECACHE_URLS = [
  "./",
  "./index.html",
  "./site.webmanifest",
  "./favicon.ico",
  "./favicon-32x32.png",
  "./favicon-192x192.png",
  "./apple-touch-icon.png"
];

function isSameOriginGet(request) {
  if (request.method !== "GET") return false;
  try {
    const url = new URL(request.url);
    return url.origin === self.location.origin;
  } catch {
    return false;
  }
}

function getScopePath() {
  try {
    return new URL(self.registration.scope).pathname;
  } catch {
    return "/";
  }
}

function isLiveOrBypassPath(pathname) {
  const rel = pathname.startsWith(getScopePath())
    ? pathname.slice(getScopePath().length)
    : pathname.replace(/^\/+/, "");
  return rel.startsWith("api/") || rel === "sw.js";
}

function isStaticDataPath(pathname) {
  const rel = pathname.startsWith(getScopePath())
    ? pathname.slice(getScopePath().length)
    : pathname.replace(/^\/+/, "");
  return rel.startsWith("data/") && rel.endsWith(".json");
}

async function trimCache(cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length <= maxEntries) return;
  const excess = keys.length - maxEntries;
  for (let i = 0; i < excess; i += 1) {
    await cache.delete(keys[i]);
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) =>
        Promise.allSettled(
          PRECACHE_URLS.map((url) =>
            cache.add(new Request(url, { cache: "reload" }))
          )
        )
      )
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter(
              (key) =>
                (key.startsWith("railtools-shell-") && key !== SHELL_CACHE) ||
                (key.startsWith("railtools-data-") && key !== DATA_CACHE)
            )
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

async function networkFirstHtml(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const response = await fetch(request);
    if (response && response.ok && response.type === "basic") {
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    const cached = (await cache.match(request)) || (await cache.match("./index.html")) || (await cache.match("./"));
    if (cached) return cached;
    return new Response("Offline — RailTools could not load cached page.", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" }
    });
  }
}

async function staleWhileRevalidate(request, cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  const networkPromise = fetch(request)
    .then(async (response) => {
      if (response && response.ok && response.type === "basic") {
        await cache.put(request, response.clone());
        if (maxEntries) {
          trimCache(cacheName, maxEntries).catch(() => {});
        }
      }
      return response;
    })
    .catch(() => null);

  if (cached) {
    return cached;
  }
  const fresh = await networkPromise;
  if (fresh) return fresh;
  return new Response("Offline", {
    status: 503,
    headers: { "Content-Type": "text/plain; charset=utf-8" }
  });
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (!isSameOriginGet(request)) return;

  const url = new URL(request.url);
  if (isLiveOrBypassPath(url.pathname)) return;

  const accept = request.headers.get("accept") || "";
  const isNav = request.mode === "navigate" || accept.includes("text/html");
  if (isNav) {
    event.respondWith(networkFirstHtml(request));
    return;
  }

  if (isStaticDataPath(url.pathname)) {
    event.respondWith(staleWhileRevalidate(request, DATA_CACHE, MAX_DATA_ENTRIES));
    return;
  }

  event.respondWith(staleWhileRevalidate(request, SHELL_CACHE, 0));
});
