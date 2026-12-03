// Minimal service worker so phones offer "Install app".
// It deliberately caches nothing, so you always get the latest version of Crate.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
