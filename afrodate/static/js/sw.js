const C="afd-v1";const OFFLINE="/offline";
self.addEventListener("install",e=>{e.waitUntil(caches.open(C).then(c=>c.addAll([OFFLINE,"/static/css/app.css","/static/js/app.js"])));self.skipWaiting()});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==C).map(k=>caches.delete(k)))));self.clients.claim()});
self.addEventListener("fetch",e=>{
 const r=e.request;if(r.method!=="GET")return;
 const u=new URL(r.url);if(u.origin!==location.origin)return;
 if(u.pathname.startsWith("/static/")){e.respondWith(caches.match(r).then(m=>m||fetch(r).then(x=>{const cp=x.clone();caches.open(C).then(c=>c.put(r,cp));return x})));return}
 if(r.mode==="navigate"){e.respondWith(fetch(r).catch(()=>caches.match(OFFLINE)))}
});
self.addEventListener("push",e=>{let d={};try{d=e.data.json()}catch(x){}e.waitUntil(self.registration.showNotification(d.title||"AfroDate",{body:d.body||"",icon:"/static/img/icon-192.png",data:{url:d.url||"/"}}))});
self.addEventListener("notificationclick",e=>{e.notification.close();e.waitUntil(clients.openWindow(e.notification.data.url||"/"))});
