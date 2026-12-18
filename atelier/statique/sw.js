// Basalte Lab : service worker minimal. Il rend l'application installable et affiche une page claire
// quand PC-NVIDIA ne répond pas. Il ne met rien en cache des données des agents.
self.addEventListener("install", e => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  if (e.request.mode !== "navigate") return;
  e.respondWith(fetch(e.request).catch(() => new Response(
    `<!doctype html><meta charset="utf-8"><title>Basalte Lab</title><body style="background:#15181a;color:#e6e3da;font:16px 'Segoe UI',sans-serif;display:grid;place-items:center;height:100vh;margin:0">
     <div style="max-width:42ch;text-align:center"><h1 style="font-family:Bahnschrift,sans-serif">PC-NVIDIA ne répond pas</h1>
     <p>L'Atelier tourne sur PC-NVIDIA. Vérifie qu'il est allumé et sur le même réseau, puis recharge.</p>
     <button onclick="location.reload()" style="font:inherit;padding:8px 16px;border-radius:8px;border:0;background:#a3c26e">Recharger</button></div>`,
    {headers: {"Content-Type": "text/html; charset=utf-8"}})));
});
