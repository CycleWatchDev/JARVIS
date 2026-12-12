// JARVIS on your phone: shows notifications from the laptop (jarvis/phone_push.py) while the page is
// closed. It does nothing else: no caching, no requests of its own.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (x) { d = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "JARVIS", {
    body: d.body || "", tag: d.tag || undefined, renotify: !!d.tag,
    icon: "/icon-192.png", badge: "/icon-192.png", data: { tag: d.tag || "" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
    for (const c of list) if ("focus" in c) return c.focus();
    return self.clients.openWindow("/");
  }));
});
