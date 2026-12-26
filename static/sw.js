/* OmaAgent service worker, v5: network-first for everything, cache only
   as an offline fallback. v1/v2 were cache-first, which stranded the
   homescreen app on a stale shell after an update (the server also held
   sw.js in HTTP cache). The server now sends no-cache for sw.js and the
   app shell, and index.html cache-busts style.css/app.js with ?v=, so a
   new worker + shell arrive on the next launch over Tailscale. Bump the
   cache name (and the ?v= in index.html) on shell changes. */
const CACHE = "omaagent-v5";
const SHELL = [
  "/",
  "/index.html",
  "/style.css?v=5",
  "/app.js?v=5",
  "/manifest.webmanifest",
  "/icons/icon-180.png",
  "/icons/icon-192.png",
  "/icons/robot-light.png",
  "/icons/robot-dark.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(SHELL))
      .catch(() => {}), // never let a slow asset block activation
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
    ),
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET") return;
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(fetch(event.request)); // usage is never cached
    return;
  }
  event.respondWith(
    fetch(event.request)
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(event.request, copy));
        }
        return res;
      })
      .catch(async () => {
        const cached = await caches.match(event.request, { ignoreSearch: true });
        if (cached) return cached;
        if (event.request.mode === "navigate") {
          const shell = await caches.match("/index.html");
          if (shell) return shell;
        }
        throw new Error("offline and not cached");
      }),
  );
});
