// Minimal service worker for PWA installability (never caches authenticated API or private figure bytes)
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  // Pass all requests straight to network so private auth cookies & figure gates are always enforced
  return;
});
