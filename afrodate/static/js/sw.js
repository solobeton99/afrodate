/* AfroDate — la version suit le contenu des fichiers : à chaque mise à jour du site, l'ancien cache est supprimé.
   Règles : aucune page HTML n'est gardée (inscription, connexion, messages, profils) sauf la page de secours, sans donnée personnelle. */
const C="afd-__V__",OFFLINE="/offline",PRE=[OFFLINE,"/static/js/offline.js?v=__V__"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(C).then(c=>Promise.all(PRE.map(u=>fetch(new Request(u,{cache:"reload",credentials:"omit"})).then(r=>{if(!r.ok)throw 0;return c.put(u,r)})))));self.skipWaiting()});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim()))});
self.addEventListener("fetch",e=>{const r=e.request,u=new URL(r.url);if(u.origin!==location.origin)return;
  // fichiers versionnés (?v=…) : cache d'abord, ils ne changent jamais ; les autres passent par le réseau et le cache normal du navigateur
  if(r.method==="GET"&&u.pathname.startsWith("/static/")&&u.searchParams.has("v")){e.respondWith(caches.match(r).then(m=>m||fetch(r).then(x=>{if(x.ok){const y=x.clone();caches.open(C).then(c=>c.put(r,y))}return x})));return}
  // la page de secours ne s'affiche que si le réseau échoue vraiment (une erreur 400/500 du site reste affichée telle quelle)
  if(r.mode==="navigate")e.respondWith(fetch(r).catch(()=>caches.match(OFFLINE).then(m=>m||Response.error())))});
self.addEventListener("push",e=>{let d={};try{d=e.data.json()}catch(x){}e.waitUntil(self.registration.showNotification(d.title||"AfroDate",{body:d.body||"",icon:"/static/img/icon-192.png",data:{url:d.url||"/"}}))});
self.addEventListener("notificationclick",e=>{e.notification.close();e.waitUntil(clients.openWindow(e.notification.data.url||"/"))});
