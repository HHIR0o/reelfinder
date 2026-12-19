const CACHE = "reelfinder-v17";
const FILES = ["./","./index.html","./style.css?v=17","./app.js?v=17","./share.js?v=17","./library.js?v=17","./budget.js?v=17","./vault.js?v=17","./config.js","./manifest.webmanifest?v=17","./icon-192.png","./icon-512.png"];
self.addEventListener("install", e=>e.waitUntil(caches.open(CACHE).then(c=>c.addAll(FILES.map(url=>new Request(new URL(url,self.registration.scope),{cache:"reload"})))).then(()=>self.skipWaiting())));
self.addEventListener("activate", e=>e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith("reelfinder-")&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
self.addEventListener("fetch", e=>{
  if(e.request.method!=="GET"||new URL(e.request.url).origin!==self.location.origin)return;
  const url=new URL(e.request.url);
  if(e.request.mode==="navigate"&&["shared_url","shared_text","shared_title"].some(k=>url.searchParams.has(k))){
    // The installed app handles share data locally; never cache the shared query.
    e.respondWith(fetch(new URL("./index.html?v=17",self.registration.scope),{cache:"reload"}).then(async response=>{
      if(!response.ok)throw Error("Page indisponible");
      const cache=await caches.open(CACHE);
      await cache.put("./index.html",response.clone());
      return response;
    }).catch(async()=>await caches.match("./index.html")||Response.error()));
    return;
  }
  e.respondWith(fetch(e.request).then(r=>{if(r.ok){const copy=r.clone();caches.open(CACHE).then(c=>c.put(e.request,copy));}return r;}).catch(async()=>await caches.match(e.request)||(e.request.mode==="navigate"?await caches.match("./index.html"):Response.error())));
});
