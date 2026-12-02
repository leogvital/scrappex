// Deliberately no caching: the app is dynamic (session, downloads) and loads
// React from a CDN. This worker exists only so browsers treat the app as an
// installable PWA (and offer it in Android's share sheet).
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
