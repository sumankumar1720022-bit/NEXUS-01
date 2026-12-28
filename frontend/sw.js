/* NEXUS-01 Service Worker — Offline app-shell caching with network-first API handling */
"use strict";

const CACHE_NAME = "nexus-01-shell-v6";
const SHELL_ASSETS = [
  "/ui",
  "/static/styles.css",
  "/static/app.js",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Always prefer live network for API endpoints and WebSockets
  const isApi =
    url.pathname.startsWith("/system/") ||
    url.pathname.startsWith("/auth/") ||
    url.pathname.startsWith("/chat") ||
    url.pathname.startsWith("/messages") ||
    url.pathname.startsWith("/knowledge") ||
    url.pathname.startsWith("/discussions") ||
    url.pathname.startsWith("/decisions") ||
    url.pathname.startsWith("/evolution") ||
    url.pathname.startsWith("/goals") ||
    url.pathname.startsWith("/ask") ||
    url.pathname.startsWith("/council/") ||
    url.pathname.startsWith("/tokens") ||
    url.pathname.startsWith("/audit") ||
    url.pathname.startsWith("/autonomy/") ||
    url.pathname.startsWith("/health") ||
    url.pathname.startsWith("/ws/");

  if (isApi) {
    event.respondWith(
      fetch(req).catch(
        () =>
          new Response(JSON.stringify({ detail: "Offline: server unreachable" }), {
            status: 503,
            headers: { "Content-Type": "application/json" },
          })
      )
    );
    return;
  }

  // Network-first with cache fallback for app shell & static assets
  event.respondWith(
    fetch(req)
      .then((resp) => {
        if (resp && resp.status === 200) {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, clone));
        }
        return resp;
      })
      .catch(() => caches.match(req).then((cached) => cached || caches.match("/ui")))
  );
});
