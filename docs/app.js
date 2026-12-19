"use strict";
const $ = id => document.getElementById(id);
let library = [], analyses = [], filter = "all", busy = false, installEvent;
const DEFAULT_BACKEND = window.REEL_CONFIG?.backend || "";
const settings = () => ({ backend: localStorage.getItem("rf-backend") || DEFAULT_BACKEND, code: localStorage.getItem("rf-code") || "" });
const SOURCE_NAMES = {metadata:"Audio Instagram",description:"Description",fingerprint:"ShazamIO",sample:"Images / parole",video:"Vidéo complète"};
const SOURCE_LABELS = {description:"description",texte:"texte à l'écran",parole:"paroles du présentateur",audio:"son",commentaire:"ancienne source",metadata:"audio crédité sur Instagram",shazam:"empreinte ShazamIO",pochette:"pochette d’album"};
const create = (tag, cls, value) => {const e=document.createElement(tag);if(cls)e.className=cls;if(value!==undefined)e.textContent=value;return e;};
const keyOf = t => (t.title+"|"+t.artist).normalize("NFKC").toLowerCase().replace(/\s+/g," ").trim();
const spotify = t => "https://open.spotify.com/search/"+encodeURIComponent((t.title+" "+(t.artist||"")).trim());
const sleep = n => new Promise(resolve=>setTimeout(resolve,n));
function message(el, value, error=false){el.hidden=!value;el.textContent=value||"";el.classList.toggle("error",error);}
function normalizeUrl(value){
  if(!value.trim()) return "";
  const url=ReelShare.extract(value);
  if(!url)throw Error("Lien Instagram Reel ou publication non valide.");
  return url;
}
function receiveSharedLink(){
  const launch=ReelShare.readLaunch(window.location.href);
  if(!launch.received)return;
  // Remove incoming data from the address bar; do not send it to the backend.
  history.replaceState(null,"",location.pathname);
  tab("analyse");
  if(!launch.url){message($("form-message"),"Le partage ne contient pas de lien Instagram valide.",true);return;}
  $("reel-url").value=launch.url;
  message($("form-message"),"Reel reçu depuis le menu Partager. Appuie sur Analyser le Reel pour commencer.");
}
function validBackend(value){
  const u=new URL(value);
  if(u.username||u.password||u.search||u.hash||u.pathname!=="/"||!(u.protocol==="https:"||(u.protocol==="http:"&&["localhost","127.0.0.1"].includes(u.hostname))))throw Error("Adresse HTTPS du serveur attendue (sans chemin).");
  return u.origin;
}
function openDb(){return new Promise((resolve,reject)=>{const r=indexedDB.open("ReelFinder",1);r.onupgradeneeded=()=>r.result.createObjectStore("data");r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);});}
let db;
async function load(){
  db=await openDb();
  const item=await new Promise((res,rej)=>{const r=db.transaction("data").objectStore("data").get("state");r.onsuccess=()=>res(r.result);r.onerror=()=>rej(r.error);});
  if(item){library=item.library||[];analyses=item.analyses||[];}
}
async function persist(){
  if(!db)throw Error("Le stockage local est indisponible.");
  await new Promise((res,rej)=>{const tx=db.transaction("data","readwrite");tx.objectStore("data").put({library,analyses},"state");tx.oncomplete=res;tx.onerror=()=>rej(tx.error);tx.onabort=()=>rej(tx.error);});
}
function tab(name){
  $("analyse-view").hidden=name!=="analyse";$("library-view").hidden=name!=="library";
  for(const n of ["analyse","library"]){const el=$("tab-"+n);el.classList.toggle("active",name===n);el.setAttribute("aria-current",name===n?"page":"false");}
  if(name==="library")renderLibrary();window.scrollTo(0,0);
}
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>tab(b.dataset.tab));
document.querySelector(".brand").onclick=e=>{e.preventDefault();tab("analyse");};
function safeTrack(t){
  if(!t||typeof t.title!=="string"||!t.title.trim())return null;
  return {title:t.title.trim().slice(0,180),artist:typeof t.artist==="string"?t.artist.trim().slice(0,180):"",
    sources:Array.isArray(t.sources)?t.sources.filter(s=>Object.hasOwn(SOURCE_LABELS,s)):[],
    confidence:["forte","probable","incertaine"].includes(t.confidence)?t.confidence:"incertaine",
    evidence:typeof t.evidence==="string"?t.evidence.slice(0,300):"",added:Boolean(t.added),
    origins:Array.isArray(t.origins)?t.origins.flatMap(o=>{try{return [normalizeUrl(o)].filter(Boolean);}catch{return [];}}).slice(0,30):[],
    discovered:typeof t.discovered==="string"&&!Number.isNaN(Date.parse(t.discovered))?t.discovered:new Date().toISOString()};
}
function safeAlbum(a){
  if(!a||typeof a.title!=="string"||!a.title.trim()||typeof a.artist!=="string"||!a.artist.trim())return null;
  return {title:a.title.trim().slice(0,180),artist:a.artist.trim().slice(0,180),evidence:typeof a.evidence==="string"?a.evidence.slice(0,300):"",confidence:a.confidence==="forte"?"forte":"probable"};
}
function safeAlbums(a){return Array.isArray(a)?a.map(safeAlbum).filter(Boolean):[];}
function mergeTrack(raw,url){
  const t=safeTrack(raw);if(!t)return;
  if(url&&!t.origins.includes(url))t.origins.push(url);
  let old=library.find(x=>keyOf(x)===keyOf(t));
  const sameTitle=library.filter(x=>keyOf({title:x.title,artist:""})===keyOf({title:t.title,artist:""})&&url&&x.origins.includes(url));
  if(!old&&t.artist&&sameTitle.length===1&&!sameTitle[0].artist){old=sameTitle[0];old.artist=t.artist;old.confidence=t.confidence;old.evidence=t.evidence;}
  if(!old&&!t.artist&&sameTitle.length===1&&sameTitle[0].artist){
    if(t.evidence.startsWith("Artistes proposés contradictoires")){
      if(sameTitle[0].origins.length===1){old=sameTitle[0];old.artist="";old.confidence=t.confidence;old.evidence=t.evidence;}
    }else old=sameTitle[0];
  }
  if(old){old.origins=[...new Set([...old.origins,...t.origins])];old.sources=[...new Set([...old.sources,...t.sources])];old.added=old.added||t.added;}
  else library.unshift(t);
}
function trackEl(t, controls){
  const box=create("article","track"), left=create("div");
  left.append(create("div","song",t.title),create("div","artist",t.artist||"Artiste non confirmé"));
  const heard=t.sources.some(s=>["shazam","metadata","audio"].includes(s)), presented=t.sources.some(s=>["texte","description","parole"].includes(s));
  if(heard||presented)left.append(create("div","track-role",heard&&presented?"Audio et morceau présenté":heard?"Audio du Reel":"Morceau présenté"));
  box.append(left);
  const a=create("a","spotify","Spotify ↗");a.href=spotify(t);a.target="_blank";a.rel="noopener noreferrer";a.setAttribute("aria-label","Rechercher "+t.title+" sur Spotify");box.append(a);
  const meta=create("div","track-meta"), details=create("details"), summary=create("summary",null,(t.confidence==="incertaine"?"À vérifier":"Confiance "+t.confidence)+" · "+(t.sources.map(s=>SOURCE_LABELS[s]).join(", ")||"source inconnue"));
  details.append(summary,create("p",null,t.evidence||"Lien de recherche Spotify, non vérifié dans le catalogue."));meta.append(details);box.append(meta);
  if(controls){
    const actions=create("div","track-actions"), marked=create("button",t.added?"marked":"",t.added?"✓ Déjà ajouté":"Marquer comme ajouté");marked.type="button";marked.onclick=async()=>{t.added=!t.added;await persist();renderLibrary();};actions.append(marked);
    if(t.origins[0]){const link=create("a",null,"Reel d’origine ↗");link.href=t.origins[0];link.target="_blank";link.rel="noopener noreferrer";actions.append(link);}
    const del=create("button",null,"Supprimer");del.type="button";del.onclick=async()=>{if(confirm("Supprimer ce morceau de ta bibliothèque ?")){library=library.filter(x=>keyOf(x)!==keyOf(t));await persist();renderLibrary();}};actions.append(del);box.append(actions);
  }
  return box;
}
function renderSources(container,sources){
  container.replaceChildren();for(const [key,label] of Object.entries(SOURCE_NAMES)){const item=create("div","source");item.append(create("strong",null,label),create("span",null,sources?.[key]||"en attente"));container.append(item);}
}
function imageTime(seconds){
  const n=Math.max(0,Math.floor(Number(seconds)||0));
  return String(Math.floor(n/60)).padStart(2,"0")+":"+String(n%60).padStart(2,"0");
}
function diagnosticPass(label,pass){
  if(!pass)return null;
  const section=create("div","diagnostic-pass");
  section.append(create("strong",null,label));
  if(pass.status!=="response"){
    section.append(create("p","small",pass.status==="failed"?"Requête ou traitement Gemini en échec.":"Requête préparée, réponse non disponible."));
    return section;
  }
  const tracks=Array.isArray(pass.tracks)?pass.tracks:[], albums=Array.isArray(pass.albums)?pass.albums:[];
  if(pass.list_heading)section.append(create("p","small","Liste repérée : "+pass.list_heading));
  section.append(create("p","small",tracks.length+" titre(s) proposé(s) par Gemini, "+pass.accepted_tracks+" retenu(s) ; "+albums.length+" pochette(s) proposée(s), "+pass.accepted_albums+" retenue(s)."));
  for(const [items,type] of [[tracks,"Morceau"],[albums,"Album"]]){
    for(const item of items){
      const p=create("p","diagnostic-candidate");
      p.append(create("strong",null,type+" : "+(item.title||"Sans titre")+(item.artist?" — "+item.artist:"")),create("small",null,[item.confidence,item.evidence].filter(Boolean).join(" · ")));
      for(const [name,value] of [["Texte recopié",item.visible_text],["Noms prononcés",item.spoken_names],["Pochette associée",[item.cover_title,item.cover_artist].filter(Boolean).join(" — ")],["Indices graphiques",item.cover_detail]]){
        if(value)p.append(create("small",null,name+" : "+value));
      }
      section.append(p);
    }
  }
  return section;
}
function showInspection(id,container,btn){
  btn.disabled=true;container.replaceChildren(create("p","small","Chargement des images du serveur…"));
  req("/api/jobs/"+encodeURIComponent(id)+"/inspection").then(data=>{
    container.replaceChildren();
    const f=data.frames||{}, frames=Array.isArray(f.images)?f.images:[];
    container.append(create("p","small",data.sample?.status==="response"?
      "Images JPEG exactes envoyées à Gemini lors de la première analyse. Les horaires sont approximatifs.":
      "Images JPEG préparées pour la requête Gemini ; la réponse n'a pas été confirmée."));
    if(f.origin)container.append(create("p","small",f.origin+(Number.isFinite(f.duration)?" · "+imageTime(f.duration):"")+(f.interval?" · intervalle "+f.interval+" s":"")));
    if(frames.length){
      const gallery=create("div","frame-gallery");
      for(const frame of frames){
        if(typeof frame.jpeg!=="string"||!frame.jpeg.startsWith("/9j/"))continue;
        const figure=create("button","frame-tile");figure.type="button";
        const img=create("img");img.src="data:image/jpeg;base64,"+frame.jpeg;img.alt="Image vers "+imageTime(frame.seconds);img.loading="lazy";
        figure.append(img,create("span",null,imageTime(frame.seconds)+" · Agrandir"));
        figure.setAttribute("aria-expanded","false");
        figure.onclick=()=>{const enlarged=figure.classList.toggle("enlarged");figure.setAttribute("aria-expanded",String(enlarged));figure.lastElementChild.textContent=imageTime(frame.seconds)+(enlarged?" · Réduire":" · Agrandir");};
        gallery.append(figure);
      }
      container.append(gallery);
    }else container.append(create("p","small",f.omitted?"Les images dépassent la limite de mémoire de l'aperçu.":"Aucune image disponible pour cet échantillon."));
    const diagnostic=create("details");diagnostic.append(create("summary",null,"Réponse de Gemini avant filtrage"));
    diagnostic.append(create("p","small","Ces propositions sont des indices de diagnostic, pas des morceaux validés."));
    for(const [label,pass] of [["Images, description et parole",data.sample],["Vidéo complète",data.video]]){
      const section=diagnosticPass(label,pass);if(section)diagnostic.append(section);
    }
    container.append(diagnostic);
    if(data.video)container.append(create("p","small","Pour la vidéo complète, Gemini effectue son propre échantillonnage interne : ses images individuelles ne sont pas retournées."));
  }).catch(err=>container.replaceChildren(create("p","message error",err.message))).finally(()=>{btn.disabled=false;});
}
function renderResult(result, url, demo=false, id=null){
  const panel=$("result-panel");panel.replaceChildren();panel.hidden=false;
  const header=create("div","result-head");header.append(create("h2",null,"Résultats"),create("span","badge"+(demo?" warning":""),demo?"Exemple fictif":result.tracks.length+" morceau(x)"));panel.append(header);
  const sourceBox=create("div","source-grid");renderSources(sourceBox,result.sources);panel.append(sourceBox);
  for(const t of result.tracks)panel.append(trackEl(t,false));
  if(!result.tracks.length)panel.append(create("div","empty","Aucun morceau identifié de manière fiable."));
  const albums=safeAlbums(result.albums);
  if(albums.length){
    panel.append(create("h3",null,"Pochettes repérées"),create("p","muted small","Indices d’albums, pas des morceaux confirmés."));
    for(const a of albums){
      const box=create("article","track"),left=create("div");
      left.append(create("div","song",a.title),create("div","artist",a.artist),create("div","track-role","Album · pochette"));
      const link=create("a","spotify","Spotify ↗");link.href=spotify(a);link.target="_blank";link.rel="noopener noreferrer";link.setAttribute("aria-label","Rechercher l’album "+a.title+" sur Spotify");
      box.append(left,link);panel.append(box);
    }
  }
  for(const warning of result.warnings||[])panel.append(create("p","message",warning));
  if(!demo&&id&&Number(result.inspection_until)*1000>Date.now()){
    const inspection=create("details","inspection"),summary=create("summary",null,"Voir les images analysées par Gemini"),body=create("div","inspection-body");
    const load=create("button","secondary","Afficher les images");load.type="button";const content=create("div");
    load.onclick=()=>showInspection(id,content,load);
    body.append(create("p","small","Aperçu temporaire (30 min maximum), sans nouvelle requête d'IA."),load,content);
    inspection.append(summary,body);panel.append(inspection);
  }
  if(!demo&&id&&result.can_continue===true&&Array.isArray(result.remaining)&&result.remaining.length&&Number(result.continue_until)*1000>Date.now()){
    const btn=create("button","secondary continue-btn","Continuer à analyser");
    btn.type="button";btn.onclick=()=>continueResult(id,url,result,btn);panel.append(btn);
    panel.append(create("p","muted small","Étape restante : "+result.remaining.join(", ")+"."));
  }
  if(url){const a=create("a","text-btn","Voir le Reel original ↗");a.href=url;a.target="_blank";a.rel="noopener noreferrer";panel.append(a);}
  if(demo)panel.append(create("p","message","Exemple de présentation uniquement. Aucun Reel n’a été analysé et ces morceaux ne sont pas sauvegardés."));
  panel.scrollIntoView({behavior:"smooth",block:"nearest"});
}
function renderRecent(){
  const container=$("recent");container.replaceChildren();
  if(!analyses.length){container.append(create("div","empty","Tes prochains Reels analysés apparaîtront ici."));return;}
  for(const item of analyses.slice(0,5)){
    const row=create("button","recent-item");row.type="button";const body=create("div","body");
    body.append(create("strong",null,item.result.tracks[0]?.title||"Analyse sans résultat"),create("small",null,new Date(item.date).toLocaleDateString("fr-BE")+" · "+item.result.tracks.length+" morceau(x)"));
    row.append(create("div","count",String(item.result.tracks.length)),body,create("span","arrow","↗"));
    row.onclick=()=>{tab("analyse");renderResult(item.result,item.url,false,item.id);};container.append(row);
  }
}
function renderLibrary(){
  $("library-count").textContent=library.length+" morceau"+(library.length===1?" enregistré":"x enregistrés");
  const search=$("search").value.toLowerCase().trim(), list=$("library-list");list.replaceChildren();
  const visible=library.filter(t=>(t.title+" "+t.artist).toLowerCase().includes(search)&&(filter==="all"||(filter==="saved"?t.added:!t.added)));
  if(!visible.length){list.append(create("div","empty",library.length?"Aucun morceau correspondant.":"Ta bibliothèque est vide. Analyse un Reel pour commencer."));return;}
  for(const t of visible)list.append(trackEl(t,true));
}
$("search").oninput=renderLibrary;
document.querySelectorAll("[data-filter]").forEach(b=>b.onclick=()=>{filter=b.dataset.filter;document.querySelectorAll("[data-filter]").forEach(x=>x.classList.toggle("active",x===b));renderLibrary();});
function showSettings(){const s=settings();$("backend-url").value=s.backend;$("access-code").value=s.code;message($("config-status"),"");$("settings").showModal();}
$("settings-open").onclick=showSettings;$("settings-close").onclick=()=>$("settings").close();
function saveSettings(){
  const endpoint=validBackend($("backend-url").value.trim());localStorage.setItem("rf-backend",endpoint);localStorage.setItem("rf-code",$("access-code").value.trim());return {backend:endpoint,code:$("access-code").value.trim()};
}
async function req(path,options={},s=settings()){
  const backend=validBackend(s.backend);const response=await fetch(backend+path,{...options,headers:{Authorization:"Bearer "+s.code,...options.headers},cache:"no-store",signal:AbortSignal.timeout(120000)});
  let data;try{data=await response.json();}catch{throw Error("Le serveur Render démarre ou est indisponible. Réessaie dans une minute.");}
  if(!response.ok)throw Object.assign(Error(typeof data.detail==="string"?data.detail:"Requête refusée."),{status:response.status});
  return data;
}
$("settings-form").onsubmit=e=>{e.preventDefault();try{saveSettings();$("settings").close();}catch(err){message($("config-status"),err.message,true);}};
$("check-server").onclick=async()=>{const el=$("config-status"),btn=$("check-server");btn.disabled=true;message(el,"Connexion… Render peut prendre une minute pour se réveiller.");try{const s=saveSettings(),r=await req("/api/config",{},s);message(el,"Serveur connecté.\nGemini : "+(r.gemini?"configuré ("+r.model+")":"clé manquante")+"\nOffre Gemini gratuite : "+(r.gemini_free_confirmed?"confirmée manuellement":"non confirmée, analyse bloquée")+"\nApify : "+(r.apify_free?.reason||"offre non vérifiée")+(typeof r.apify_free?.remaining==="number"?" Crédit restant : "+r.apify_free.remaining+" $":""));}catch(err){message(el,err.message,true);}finally{btn.disabled=false;}};
$("paste").onclick=async()=>{try{$("reel-url").value=(await navigator.clipboard.readText()).trim();}catch{message($("form-message"),"Appuie longuement sur le champ pour coller.");$("reel-url").focus();}};
function setBusy(on){busy=on;$("analyse-button").disabled=on;$("analyse-button").firstElementChild.textContent=on?"Analyse en cours…":"Analyser le Reel";$("progress").hidden=!on;}
async function poll(id,url){
  setBusy(true);
  for(let i=0;i<180;i++){
    let job;try{job=await req("/api/jobs/"+encodeURIComponent(id));}catch(e){if(!e.status||e.status>=500){$("stage").textContent="Reconnexion au serveur…";await sleep(3500);continue;}throw e;}
    $("stage").textContent=job.stage;renderSources($("live-sources"),job.sources);
    if(job.status==="error")throw Error(job.stage);
    if(job.status==="done"){
      const r=job.result; r.tracks=(r.tracks||[]).map(safeTrack).filter(Boolean); r.albums=safeAlbums(r.albums);
      for(const t of r.tracks)mergeTrack(t,url);
      const old=analyses.find(a=>a.id===id);
      analyses=analyses.filter(a=>a.id!==id);
      analyses.unshift({id,date:old?.date||new Date().toISOString(),url,result:r});analyses=analyses.slice(0,100);
      await persist();renderRecent();renderLibrary();renderResult(r,url,false,id);localStorage.removeItem("rf-job");return;
    }
    await sleep(2500);
  }
  throw Error("Analyse toujours en attente ou serveur indisponible. Relance si nécessaire.");
}
async function continueResult(id,url,result,btn){
  if(busy)return;
  btn.disabled=true;message($("form-message"),"");setBusy(true);
  $("stage").textContent="Reprise de l'analyse…";renderSources($("live-sources"),result.sources);
  try{
    const r=await req("/api/jobs/"+encodeURIComponent(id)+"/continue",{method:"POST"});
    result.can_continue=false;result.remaining=[];
    localStorage.setItem("rf-job",JSON.stringify({id:r.id,url:r.url}));
    await poll(r.id,r.url);
  }catch(err){
    if(err.status===404){result.can_continue=false;result.remaining=[];await persist();renderResult(result,url,false,id);}
    message($("form-message"),err.message,true);localStorage.removeItem("rf-job");
  }finally{setBusy(false);btn.disabled=false;}
}
$("analysis-form").onsubmit=async e=>{
  e.preventDefault();if(busy)return;message($("form-message"),"");$("result-panel").hidden=true;
  try{
    const s=settings();if(!s.backend||!s.code){showSettings();throw Error("Renseigne ton serveur et le code d’accès dans les réglages.");}
    const url=normalizeUrl($("reel-url").value), description=$("description").value.trim(), video=$("video").files[0];
    if(!url&&!description&&!video)throw Error("Ajoute un lien Instagram, une vidéo ou une description.");
    if(video&&video.size>20*1024*1024)throw Error("Vidéo trop volumineuse (20 Mo maximum).");
    setBusy(true);$("stage").textContent="Connexion au serveur… (jusqu’à une minute)";renderSources($("live-sources"),{});
    const form=new FormData();form.append("url",url);form.append("description",description);if(video)form.append("video",video);
    const r=await req("/api/jobs",{method:"POST",body:form},s);
    localStorage.setItem("rf-job",JSON.stringify({id:r.id,url:r.url}));await poll(r.id,r.url);
  }catch(err){message($("form-message"),err.message,true);localStorage.removeItem("rf-job");}finally{setBusy(false);}
};
$("demo").onclick=()=>{const t=[{title:"Nude",artist:"Radiohead",confidence:"forte",sources:["texte"],evidence:"Exemple de titre affiché à l’écran."},{title:"Space Song",artist:"Beach House",confidence:"probable",sources:["shazam"],evidence:"Exemple de correspondance audio."},{title:"Japanese Denim",artist:"Daniel Caesar",confidence:"incertaine",sources:["audio"],evidence:"Exemple de piste à vérifier."}];renderResult({tracks:t,sources:{metadata:"exemple",description:"exemple",fingerprint:"exemple",sample:"exemple",video:"exemple"},warnings:[]},"",true);};
$("export").onclick=()=>{const data=JSON.stringify({version:1,library,analyses},null,2),url=URL.createObjectURL(new Blob([data],{type:"application/json"})),a=create("a");a.href=url;a.download="reelfinder-sauvegarde.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);};
$("import").onclick=()=>$("import-file").click();
$("import-file").onchange=async e=>{try{const f=e.target.files[0];if(!f)return;if(f.size>2e6)throw Error("Sauvegarde trop volumineuse.");const data=JSON.parse(await f.text());if(data.version!==1||!Array.isArray(data.library))throw Error("Format de sauvegarde invalide.");let count=0;for(const t of data.library.slice(0,5000)){if(safeTrack(t)){mergeTrack(t,"");count++;}}if(Array.isArray(data.analyses)){for(const a of data.analyses.slice(0,100)){if(!a||typeof a.id!=="string"||Number.isNaN(Date.parse(a.date))||!Array.isArray(a.result?.tracks))continue;let url="";try{url=normalizeUrl(a.url||"");}catch{continue;}if(!analyses.some(x=>x.id===a.id)){analyses.push({id:a.id.slice(0,80),date:a.date,url,result:{tracks:a.result.tracks.map(safeTrack).filter(Boolean),albums:safeAlbums(a.result.albums),sources:{},warnings:["Analyse importée depuis une sauvegarde."]}});}}analyses.sort((a,b)=>Date.parse(b.date)-Date.parse(a.date));analyses=analyses.slice(0,100);}await persist();renderLibrary();renderRecent();message($("backup-message"),count+" morceau(x) importé(s).");}catch(err){message($("backup-message"),err.message,true);}finally{e.target.value="";}};
window.addEventListener("beforeinstallprompt",e=>{e.preventDefault();installEvent=e;$("install").hidden=false;});
$("install").onclick=async()=>{if(installEvent){await installEvent.prompt();installEvent=null;$("install").hidden=true;}};
if("serviceWorker"in navigator)navigator.serviceWorker.register("./sw.js").catch(()=>{});
(async()=>{try{await load();renderRecent();renderLibrary();}catch{message($("form-message"),"Stockage local indisponible. Vérifie les réglages du navigateur.",true);}
 receiveSharedLink();
 const pending=localStorage.getItem("rf-job");if(pending){try{const j=JSON.parse(pending);await poll(j.id,j.url);}catch(e){message($("form-message"),e.message,true);localStorage.removeItem("rf-job");}finally{setBusy(false);}}})();
