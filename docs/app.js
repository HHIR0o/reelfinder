"use strict";
const $ = id => document.getElementById(id);
let library = [], analyses = [], filter = "all", busy = false, installEvent;
let queue=[], analysisCache=[], queuePaused=false, showAllHistory=false, undoTimer, currentResultId=null, lastCredits=null, catalogBusy=false;
let activePreview=null;
let analysisStarts=[],queuePauseReason="";
const dailyLimit=()=>ReelBudget.limit(localStorage.getItem("rf-daily-limit"));
const MODES={quick:"Rapide",smart:"Intelligent",deep:"Approfondi"};
const DEFAULT_BACKEND = window.REEL_CONFIG?.backend || "";
let vaultSession=null, pendingAccess=null, unlockedOnce=false;
const settings=()=>({backend:DEFAULT_BACKEND,code:vaultSession?.data.token||"",gemini:vaultSession?.data.gemini||"",apify:vaultSession?.data.apify||"",free:!!vaultSession?.data.free,role:vaultSession?.data.role||""});
const MEDIA_LABELS = {pending:"en attente",downloaded:"vidéo reçue",downloaded_large:"vidéo volumineuse reçue",imported:"vidéo importée",imported_large:"vidéo volumineuse importée",not_provided:"aucun lien vidéo fourni par Apify",no_item:"publication non récupérée par Apify",collection_failed:"collecte Instagram indisponible",collection_disabled:"collecte Instagram désactivée",access_denied:"accès au fichier refusé ou limité",expired:"lien expiré ou introuvable",too_large:"vidéo supérieure à 100 Mo",bad_url:"adresse non prise en charge",bad_format:"fichier incomplet ou incompatible",unavailable:"téléchargement indisponible",timeout:"délai de téléchargement dépassé",network:"connexion au serveur vidéo interrompue",interrupted:"transfert vidéo incomplet",server_error:"serveur vidéo temporairement indisponible",tls_failed:"connexion HTTPS non valide",redirect_invalid:"redirection vidéo non autorisée",http_error:"réponse HTTP vidéo non exploitable",storage_error:"stockage temporaire indisponible",not_requested:"non demandée"};
const SOURCE_NAMES = {metadata:"Audio Instagram",description:"Description",download:"Récupération vidéo",fingerprint:"ShazamIO",sample:"Images / parole",video:"Vidéo complète",catalog:"Catalogue musical"};
const SOURCE_LABELS = {description:"description",texte:"texte à l'écran",parole:"paroles du présentateur",audio:"son",commentaire:"ancienne source",metadata:"audio crédité sur Instagram",shazam:"empreinte ShazamIO",pochette:"pochette d’album"};
const create = (tag, cls, value) => {const e=document.createElement(tag);if(cls)e.className=cls;if(value!==undefined)e.textContent=value;return e;};
const keyOf = ReelLibrary.keyOf;
const spotify = t => ReelLibrary.directSpotify(t.spotify_url);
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
  if(item){library=(item.library||[]).map(safeTrack).filter(Boolean);analyses=item.analyses||[];queue=Array.isArray(item.queue)?item.queue:[];analysisCache=Array.isArray(item.analysisCache)?item.analysisCache:[];queuePaused=!!item.queuePaused;lastCredits=item.lastCredits||null;analysisStarts=ReelBudget.recent(item.analysisStarts);queuePauseReason=typeof item.queuePauseReason==="string"?item.queuePauseReason:"";}
}
async function persist(){
  if(!db)throw Error("Le stockage local est indisponible.");
  analysisStarts=ReelBudget.recent(analysisStarts);
  await new Promise((res,rej)=>{const tx=db.transaction("data","readwrite");tx.objectStore("data").put({library,analyses,queue,analysisCache,queuePaused,lastCredits,analysisStarts,queuePauseReason},"state");tx.oncomplete=res;tx.onerror=()=>rej(tx.error);tx.onabort=()=>rej(tx.error);});
}
function tab(name){
  closePreview();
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
    evidence:typeof t.evidence==="string"?t.evidence.slice(0,300):"",added:Boolean(t.added),favorite:Boolean(t.favorite),
    spotify_url:ReelLibrary.directSpotify(t.spotify_url),mbid:typeof t.mbid==="string"&&/^[0-9a-f-]{36}$/i.test(t.mbid)?t.mbid:"",
    apple_embed_url:ReelLibrary.appleEmbed(t.apple_embed_url),
    catalog_status:["verified","unmatched","unavailable","unknown_artist","pending"].includes(t.catalog_status)?t.catalog_status:"pending",
    catalog_source:typeof t.catalog_source==="string"?t.catalog_source.slice(0,40):"",spotify_source:typeof t.spotify_source==="string"?t.spotify_source.slice(0,40):"",
    catalog_artists:Array.isArray(t.catalog_artists)?[...new Set(t.catalog_artists.filter(x=>typeof x==="string"&&x.trim()).map(x=>x.trim().slice(0,180)))].slice(0,12):[],
    album_hint:typeof t.album_hint==="string"?t.album_hint.trim().slice(0,180):"",
    catalog_checked:Math.max(0,Number(t.catalog_checked)||0),
    genres:Array.isArray(t.genres)?[...new Set(t.genres.filter(g=>typeof g==="string"&&g.trim()).map(g=>g.trim().slice(0,60)))].slice(0,10):[],
    agreement:Math.max(0,Math.min(5,Number(t.agreement)||0)),source_conflict:!!t.source_conflict,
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
  let old=library.find(x=>ReelLibrary.sameTrack(x,t));
  const sameTitle=library.filter(x=>keyOf({title:x.title,artist:""})===keyOf({title:t.title,artist:""})&&url&&x.origins.includes(url));
  if(!old&&t.artist&&sameTitle.length===1&&!sameTitle[0].artist){old=sameTitle[0];old.artist=t.artist;old.confidence=t.confidence;old.evidence=t.evidence;}
  if(!old&&!t.artist&&sameTitle.length===1&&sameTitle[0].artist){
    if(t.evidence.startsWith("Artistes proposés contradictoires")){
      if(sameTitle[0].origins.length===1){old=sameTitle[0];old.artist="";old.confidence=t.confidence;old.evidence=t.evidence;}
    }else old=sameTitle[0];
  }
  if(old){Object.assign(old,ReelLibrary.mergeEntries(old,t));}
  else library.unshift(t);
}
function closePreview(){
  if(activePreview){activePreview.panel.remove();activePreview.button.textContent="▶ Écouter";activePreview.button.setAttribute("aria-expanded","false");activePreview=null;}
}
function previewButton(box, t, player){
  const btn=create("button","preview-button","▶ Écouter");btn.type="button";btn.setAttribute("aria-expanded","false");btn.setAttribute("aria-label","Écouter un extrait de "+t.title);
  btn.onclick=()=>{
    if(activePreview?.button===btn){closePreview();return;}
    closePreview();
    const panel=create("div","preview-panel");
    const frame=create("iframe","preview-player");frame.title="Lecteur "+player.provider+" — "+t.title;frame.src=player.url;frame.height=String(player.height);frame.loading="lazy";frame.referrerPolicy="strict-origin-when-cross-origin";frame.allow="autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture";frame.allowFullscreen=true;
    panel.append(frame,create("p","small muted","Extrait via "+player.provider+" si disponible. Lecture selon le catalogue et le navigateur."));
    box.append(panel);btn.textContent="■ Fermer l’extrait";btn.setAttribute("aria-expanded","true");activePreview={panel,button:btn};
  };
  return btn;
}
function trackEl(t, controls){
  const box=create("article","track"), left=create("div");
  const saved=controls?t:library.find(x=>ReelLibrary.sameTrack(x,t));
  const resolved={...t,spotify_url:spotify(saved||{})||spotify(t),apple_embed_url:ReelLibrary.appleEmbed(saved?.apple_embed_url)||ReelLibrary.appleEmbed(t.apple_embed_url)};
  left.append(create("div","song",t.title),create("div","artist",(saved?.catalog_artists?.length?saved.catalog_artists.join(", "):t.catalog_artists?.length?t.catalog_artists.join(", "):t.artist)||"Artiste non confirmé"));
  const heard=t.sources.some(s=>["shazam","metadata","audio"].includes(s)), presented=t.sources.some(s=>["texte","description","parole"].includes(s));
  if(heard||presented)left.append(create("div","track-role",heard&&presented?"Audio et morceau présenté":heard?"Audio du Reel":"Morceau présenté"));
  box.append(left);
  const direct=spotify(resolved);
  const a=create("a","spotify "+(direct?"direct":"search-link"),direct?"Spotify · direct ↗":"Spotify · recherche ↗");
  a.href=direct||ReelLibrary.spotifySearch(t);a.target="_blank";a.rel="noopener noreferrer";
  a.setAttribute("aria-label",(direct?"Ouvrir le morceau ":"Rechercher ")+t.title+" sur Spotify");box.append(a);
  const flags=create("div","track-flags");
  if((saved?.catalog_status||t.catalog_status)==="verified")flags.append(create("span","mini-tag verified","Catalogue vérifié"));
  else if(t.catalog_status==="unmatched")flags.append(create("span","mini-tag","Non trouvé au catalogue"));
  else if(t.catalog_status==="unknown_artist")flags.append(create("span","mini-tag","Artiste à vérifier"));
  else if(t.catalog_status==="unavailable")flags.append(create("span","mini-tag","Catalogue indisponible"));
  if(t.agreement>1)flags.append(create("span","mini-tag",t.agreement+" sources concordantes"));
  if(t.source_conflict)flags.append(create("span","mini-tag warning","Sources contradictoires"));
  if(t.genres?.length)flags.append(create("span","mini-tag",t.genres.join(" · ")));
  if(flags.childElementCount)left.append(flags);
  const meta=create("div","track-meta"), details=create("details"), summary=create("summary",null,(t.confidence==="incertaine"?"À vérifier":"Confiance "+t.confidence)+" · "+(t.sources.map(s=>SOURCE_LABELS[s]).join(", ")||"source inconnue"));
  details.append(summary,create("p",null,t.evidence||"Lien de recherche Spotify, non vérifié dans le catalogue."));
  const credited=saved?.catalog_artists?.length?saved.catalog_artists:t.catalog_artists;
  if(credited?.length&&ReelLibrary.normalize(credited.join(", "))!==ReelLibrary.normalize(t.artist))details.append(create("p","small","Crédit détecté : "+(t.artist||"artiste inconnu")));meta.append(details);box.append(meta);
  const actions=create("div","track-actions");
  const player=ReelLibrary.preview(resolved);
  if(player)actions.append(previewButton(box,t,player));
  if(saved){
    const fav=create("button",saved.favorite?"marked":"",saved.favorite?"★ Favori":"☆ Favori");fav.type="button";fav.setAttribute("aria-pressed",String(saved.favorite));fav.onclick=async()=>{saved.favorite=!saved.favorite;fav.textContent=saved.favorite?"★ Favori":"☆ Favori";fav.classList.toggle("marked",saved.favorite);fav.setAttribute("aria-pressed",String(saved.favorite));await persist();if(controls)renderLibrary();};actions.append(fav);
  }
  if(controls){
    if(t.artist&&!direct){const verify=create("button",null,"Vérifier Spotify");verify.type="button";verify.onclick=()=>verifyTracks([t]);actions.append(verify);}
    const marked=create("button",t.added?"marked":"",t.added?"✓ Déjà ajouté":"Marquer comme ajouté");marked.type="button";marked.onclick=async()=>{t.added=!t.added;await persist();renderLibrary();};actions.append(marked);
    if(t.origins[0]){const link=create("a",null,"Reel d’origine ↗");link.href=t.origins[0];link.target="_blank";link.rel="noopener noreferrer";actions.append(link);}
    const del=create("button",null,"Supprimer");del.type="button";del.onclick=async()=>{if(confirm("Supprimer ce morceau de ta bibliothèque ?")){library=library.filter(x=>x!==t);await persist();renderLibrary();}};actions.append(del);
  }
  if(actions.childElementCount)box.append(actions);
  return box;
}
function renderSources(container,sources){
  container.replaceChildren();for(const [key,label] of Object.entries(SOURCE_NAMES)){if(key==="download"&&!sources?.download)continue;const item=create("div","source");item.append(create("strong",null,label),create("span",null,key==="download"?(MEDIA_LABELS[sources.download]||"indisponible"):sources?.[key]||"en attente"));container.append(item);}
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
function renderResult(result, url, id=null){
  closePreview();
  const panel=$("result-panel");panel.replaceChildren();panel.hidden=false;
  currentResultId=id;
  const inaccessible=result.sources?.video==="non accessible";
  const incomplete=result.outcome==="incomplete"||inaccessible;
  const header=create("div","result-head");header.append(create("h2",null,incomplete?"Analyse incomplète":"Résultats"),create("span","badge",result.tracks.length+" morceau(x)"));panel.append(header);
  const sourceBox=create("div","source-grid");renderSources(sourceBox,result.sources);panel.append(sourceBox);
  for(const t of result.tracks)panel.append(trackEl(t,false));
  if(!result.tracks.length)panel.append(create("div","empty",incomplete?"Identification incomplète : certaines sources n'ont pas pu être analysées.":"Aucun morceau identifié de manière fiable."));
  const albums=safeAlbums(result.albums);
  if(albums.length){
    panel.append(create("h3",null,"Pochettes repérées"),create("p","muted small","Indices d’albums, pas des morceaux confirmés."));
    for(const a of albums){
      const box=create("article","track"),left=create("div");
      left.append(create("div","song",a.title),create("div","artist",a.artist),create("div","track-role","Album · pochette"));
      box.append(left);panel.append(box);
    }
  }
  for(const warning of result.warnings||[])panel.append(create("p","message",warning));
  if(result.from_cache)panel.append(create("p","small muted","Résultat restauré depuis le cache · aucune nouvelle requête."));
  if(id&&Number(result.inspection_until)*1000>Date.now()){
    const inspection=create("details","inspection"),summary=create("summary",null,"Voir les images analysées par Gemini"),body=create("div","inspection-body");
    const load=create("button","secondary","Afficher les images");load.type="button";const content=create("div");
    load.onclick=()=>showInspection(id,content,load);
    body.append(create("p","small","Aperçu temporaire (30 min maximum), sans nouvelle requête d'IA."),load,content);
    inspection.append(summary,body);panel.append(inspection);
  }
  if(id&&result.can_continue===true&&Array.isArray(result.remaining)&&result.remaining.length&&Number(result.continue_until)*1000>Date.now()){
    const btn=create("button","secondary continue-btn",result.retry_download?"Réessayer le téléchargement":"Continuer à analyser");
    btn.type="button";btn.onclick=()=>continueResult(id,url,result,btn);panel.append(btn);
    panel.append(create("p","muted small",result.retry_download?"Réutilise le lien vidéo déjà récupéré, sans nouvelle collecte Apify.":"Étape restante : "+result.remaining.join(", ")+"."));
  }
  if(inaccessible||(result.media_status&&["not_provided","no_item","collection_failed","access_denied","expired","too_large","bad_url","bad_format","unavailable","timeout","network","interrupted","server_error","tls_failed","redirect_invalid","http_error","storage_error"].includes(result.media_status))){
    const upload=create("button","secondary continue-btn","Importer la vidéo pour l’analyser");upload.type="button";
    upload.onclick=()=>{tab("analyse");$("manual").open=true;if($("analysis-mode").value==="quick")$("analysis-mode").value="smart";message($("form-message"),"Sélectionne la vidéo MP4/MOV (100 Mo maximum). Laisse le champ du lien vide pour éviter une nouvelle collecte Apify.");$("manual").scrollIntoView({behavior:"smooth",block:"center"});$("video").focus();};
    panel.append(upload);
  }
  if(url){const a=create("a","text-btn","Voir le Reel original ↗");a.href=url;a.target="_blank";a.rel="noopener noreferrer";panel.append(a);}
  panel.scrollIntoView({behavior:"smooth",block:"nearest"});
}
function renderRecent(){
  const container=$("recent");container.replaceChildren();
  if(!analyses.length){container.append(create("div","empty","Tes prochains Reels analysés apparaîtront ici."));return;}
  $("history-toggle").textContent=showAllHistory?"Voir moins":"Tout voir →";
  for(const item of analyses.slice(0,showAllHistory?100:5)){
    const wrap=create("div","recent-swipe"), row=create("button","recent-item");row.type="button";row.title="Glisser à gauche pour supprimer";const body=create("div","body");
    body.append(create("strong",null,item.result.tracks[0]?.title||((item.result.outcome==="incomplete"||item.result.sources?.video==="non accessible")?"Analyse incomplète":"Analyse sans résultat")),create("small",null,new Date(item.date).toLocaleDateString("fr-BE")+" · "+item.result.tracks.length+" morceau(x)"));
    row.append(create("div","count",String(item.result.tracks.length)),body,create("span","arrow","↗"));
    let start=null,dx=0,didSwipe=false;
    row.onpointerdown=e=>{if(e.pointerType==="mouse"&&e.button!==0)return;start={x:e.clientX,y:e.clientY};dx=0;didSwipe=false;try{row.setPointerCapture(e.pointerId);}catch{}};
    row.onpointermove=e=>{if(!start)return;const x=e.clientX-start.x,y=e.clientY-start.y;if(Math.abs(y)>Math.abs(x)&&Math.abs(y)>10){start=null;row.style.transform="";return;}dx=Math.min(x,0);if(Math.abs(dx)>8)didSwipe=true;row.style.transform=didSwipe?"translateX("+Math.max(-110,dx)+"px)":"";};
    row.onpointerup=()=>{if(start&&dx<-75){didSwipe=true;deleteAnalysis(item);}start=null;row.style.transform="";};
    row.onpointercancel=()=>{start=null;row.style.transform="";};
    row.onclick=()=>{if(didSwipe){didSwipe=false;return;}tab("analyse");renderResult(item.result,item.url,item.id);};
    row.onkeydown=e=>{if(e.key==="Delete"){e.preventDefault();deleteAnalysis(item);}};
    const cue=create("span","history-delete-cue","Supprimer");cue.setAttribute("aria-hidden","true");wrap.append(cue,row);container.append(wrap);
  }
}
async function deleteAnalysis(item){
  if(!analyses.some(a=>a.id===item.id))return;
  const index=analyses.findIndex(a=>a.id===item.id);
  analyses=analyses.filter(a=>a.id!==item.id);
  if(currentResultId===item.id){closePreview();$("result-panel").hidden=true;currentResultId=null;}
  await persist();renderRecent();
  const status=$("history-undo");clearTimeout(undoTimer);status.hidden=false;status.replaceChildren(document.createTextNode("Analyse supprimée. "));
  const undo=create("button","text-btn","Annuler");undo.type="button";undo.onclick=async()=>{if(!analyses.some(a=>a.id===item.id))analyses.splice(Math.min(index,analyses.length),0,item);await persist();status.hidden=true;renderRecent();};status.append(undo);
  undoTimer=setTimeout(()=>{status.hidden=true;},10000);
}
$("history-toggle").onclick=()=>{showAllHistory=!showAllHistory;renderRecent();};
function refreshSelect(select,values,placeholder,unknown=false){
  const value=select.value;select.replaceChildren(new Option(placeholder,""));
  const unique=new Map();for(const v of values){if(v&&v.trim()&&!unique.has(ReelLibrary.normalize(v)))unique.set(ReelLibrary.normalize(v),v);}
  for(const [key,name] of [...unique].sort((a,b)=>a[1].localeCompare(b[1],"fr")))select.append(new Option(name,key));
  if(unknown)select.append(new Option("Style non renseigné","unknown"));
  if([...select.options].some(o=>o.value===value))select.value=value;
}
function renderLibrary(){
  if(activePreview?.button.closest("#library-list"))closePreview();
  $("library-count").textContent=library.length+" morceau"+(library.length===1?" enregistré":"x enregistrés");
  refreshSelect($("artist-filter"),library.flatMap(t=>ReelLibrary.artistsOf(t)),"Tous les artistes");
  refreshSelect($("genre-filter"),library.flatMap(t=>t.genres||[]),"Tous les styles",library.some(t=>!t.genres?.length));
  const search=$("search").value, list=$("library-list");list.replaceChildren();
  const visible=ReelLibrary.filterTracks(library,{search,filter,artist:$("artist-filter").value,genre:$("genre-filter").value});
  if(!visible.length){list.append(create("div","empty",library.length?"Aucun morceau correspondant.":"Ta bibliothèque est vide. Analyse un Reel pour commencer."));return;}
  for(const t of visible)list.append(trackEl(t,true));
}
$("search").oninput=renderLibrary;
$("artist-filter").onchange=renderLibrary;$("genre-filter").onchange=renderLibrary;
$("duplicates").onclick=()=>{
  const panel=$("duplicate-result"),groups=ReelLibrary.duplicateGroups(library),ambiguous=ReelLibrary.possibleDuplicates(library);
  panel.hidden=false;panel.replaceChildren(create("h3",null,"Doublons de la bibliothèque"));
  const count=groups.reduce((n,g)=>n+g.length-1,0);
  panel.append(create("p","small",count+" doublon(s) fusionnable(s) · "+ambiguous.length+" titre(s) à vérifier"));
  for(const g of groups.slice(0,20))panel.append(create("p","small",library[g[0]].title+" — "+(library[g[0]].artist||"Artiste inconnu")+" · "+g.length+" occurrences"));
  if(count){const btn=create("button","secondary","Fusionner "+count+" doublon(s)");btn.type="button";btn.onclick=async()=>{library=ReelLibrary.mergeDuplicates(library);await persist();renderLibrary();$("duplicates").click();};panel.append(btn);}
  for(const g of ambiguous.slice(0,20))panel.append(create("p","small",g[0].title+" — "+g.map(t=>t.artist||"Artiste inconnu").join(" / ")+" (non fusionnés automatiquement)"));
  if(!count&&!ambiguous.length)panel.append(create("p","small","Aucun doublon détecté."));
};
async function verifyTracks(pending){
  if(catalogBusy||busy){message($("library-status"),"Attends la fin de l’analyse en cours.",true);return;}
  if(!pending.length){message($("library-status"),"Tous les morceaux avec artiste sont déjà vérifiés.");return;}
  catalogBusy=true;$("verify-library").disabled=true;
  try{
    // Bounded batches leave enough time for several catalogue lookups per title.
    const batch=pending.slice(0,3);message($("library-status"),"Vérification de "+batch.length+" morceau(x)…");
    const data=await req("/api/catalog",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({tracks:batch.map(t=>({title:t.title,artist:t.artist,album_hint:t.album_hint||""}))})});
    data.tracks.forEach((value,i)=>{if(batch[i]&&keyOf(batch[i])===keyOf(value)){const clean=safeTrack({...batch[i],...value,spotify_url:spotify(value)||spotify(batch[i]),apple_embed_url:ReelLibrary.appleEmbed(value.apple_embed_url)||batch[i].apple_embed_url,genres:value.genres?.length?value.genres:batch[i].genres,catalog_artists:value.catalog_artists?.length?value.catalog_artists:batch[i].catalog_artists});Object.assign(batch[i],clean);}});
    await persist();renderLibrary();message($("library-status"),"Vérification terminée · "+data.tracks.filter(t=>spotify(t)).length+" lien(s) direct(s). "+Math.max(0,pending.length-batch.length)+" autre(s) morceau(x) en attente.");
  }catch(e){message($("library-status"),e.message,true);}finally{catalogBusy=false;$("verify-library").disabled=false;runQueue();}
}
$("verify-library").onclick=()=>verifyTracks(library.filter(t=>t.artist&&(!spotify(t)||t.catalog_status!=="verified"||!t.genres?.length)).sort((a,b)=>(a.catalog_checked||0)-(b.catalog_checked||0)));
document.querySelectorAll("[data-filter]").forEach(b=>b.onclick=()=>{filter=b.dataset.filter;document.querySelectorAll("[data-filter]").forEach(x=>x.classList.toggle("active",x===b));renderLibrary();});
function renderCredits(){
  const c=lastCredits||{};
  $("apify-credit").textContent=typeof c.apify_free?.remaining==="number"?c.apify_free.remaining.toFixed(2)+" $":c.apify_free?.reason||"À actualiser";
  $("gemini-requests").textContent=Number.isFinite(c.gemini_usage?.requests)?String(c.gemini_usage.requests):"—";
  $("gemini-tokens").textContent=Number.isFinite(c.gemini_usage?.tokens)?c.gemini_usage.tokens.toLocaleString("fr-BE"):"—";
  $("credit-note").textContent=(c.gemini_usage?.limited?"Quota Gemini atteint lors d'une requête récente. ":"")+"Compteurs locaux sur 24 h, réinitialisés au redémarrage du serveur. Le quota officiel est dans AI Studio."+(c.checked?" Apify actualisé à "+new Date(c.checked).toLocaleTimeString("fr-BE",{hour:"2-digit",minute:"2-digit"})+".":"");
  $("cache-count").textContent=analysisCache.length+" analyse(s) en cache";
  const budget=ReelBudget.check(analysisStarts,dailyLimit());
  $("daily-count").textContent=budget.count+" / "+(budget.limit||"illimité");
}
const EYE_OPEN='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/></svg>';
const EYE_CLOSED='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 3l18 18M10 6.2C17.3 5.2 22 12 22 12a18 18 0 0 1-3.2 3.5M6.2 7.3C3.5 9.2 2 12 2 12s3.5 6 10 6c1.3 0 2.5-.3 3.6-.7"/></svg>';
function hideSecrets(){
  document.querySelectorAll("[data-eye]").forEach(b=>{const el=$(b.dataset.eye);el.type="password";b.innerHTML=EYE_OPEN;b.setAttribute("aria-pressed","false");if(b.dataset.originalLabel)b.setAttribute("aria-label",b.dataset.originalLabel);});
}
document.querySelectorAll("[data-eye]").forEach(b=>{b.innerHTML=EYE_OPEN;b.dataset.originalLabel=b.getAttribute("aria-label");b.onclick=()=>{const el=$(b.dataset.eye),show=el.type==="password";el.type=show?"text":"password";b.innerHTML=show?EYE_CLOSED:EYE_OPEN;b.setAttribute("aria-pressed",String(show));b.setAttribute("aria-label",show?b.dataset.originalLabel.replace("Afficher","Masquer"):b.dataset.originalLabel);};});
function gateStep(step){
  for(const name of ["invite","create","unlock"])$("access-"+name+"-step").hidden=name!==step;
  message($("access-status"),"");hideSecrets();
}
function showGate(){
  const shell=document.querySelector(".shell");
  shell.inert=true;
  const stored=localStorage.getItem(ReelVault.STORE);
  gateStep(stored?"unlock":"invite");
  if(!stored){
    // Migration from the owner's previous installation. Only reuse the legacy
    // code for the known server; remove it from plaintext storage on activation.
    const previous=localStorage.getItem("rf-backend");
    $("welcome-code").value=(!previous||previous===DEFAULT_BACKEND)?localStorage.getItem("rf-code")||"":"";
  }
  $("unlock-password").value="";$("new-password").value="";$("confirm-password").value="";
  if(!$("access-dialog").open)$("access-dialog").showModal();
}
$("access-dialog").addEventListener("cancel",e=>e.preventDefault());
async function requestRaw(path,options={},s=settings()){
  const backend=validBackend(DEFAULT_BACKEND);
  if(s.backend!==backend)throw Error("Adresse du serveur non autorisée.");
  const headers={...options.headers};
  if(s.code)headers.Authorization="Bearer "+s.code;
  // Do not send API secrets on unrelated reads, invitation creation or jobs polling.
  if(path==="/api/config"||path==="/api/jobs"||/^\/api\/jobs\/[^/]+\/continue$/.test(path)){
    if(s.gemini){headers["X-RF-Gemini-Key"]=s.gemini;headers["X-RF-Gemini-Free"]=s.free?"true":"false";}
    if(s.apify)headers["X-RF-Apify-Token"]=s.apify;
  }
  const response=await fetch(backend+path,{...options,headers,cache:"no-store",redirect:"error",signal:AbortSignal.timeout(120000)});
  let data;try{data=await response.json();}catch{throw Error("Le serveur Render démarre ou est indisponible. Réessaie dans une minute.");}
  if(!response.ok)throw Object.assign(Error(typeof data.detail==="string"?data.detail:"Requête refusée."),{status:response.status});
  return data;
}
async function req(path,options={},s=settings()){
  if(!s.code)throw Object.assign(Error("Déverrouille ton espace personnel."),{status:401});
  return requestRaw(path,options,s);
}
async function unlockApp(){
  $("access-dialog").close();document.querySelector(".shell").inert=false;hideSecrets();
  for(const id of ["welcome-code","unlock-password","new-password","confirm-password"])$(id).value="";
  if(!unlockedOnce){unlockedOnce=true;await resumeAfterUnlock();}
  else runQueue();
}
$("access-invite-form").onsubmit=async e=>{
  e.preventDefault();const btn=$("activate-access");if(btn.disabled)return;btn.disabled=true;message($("access-status"),"Vérification du code…");
  try{
    const code=$("welcome-code").value.trim();
    const r=await requestRaw("/api/access",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({code})},{backend:DEFAULT_BACKEND,code:""});
    if(!["owner","guest"].includes(r.role)||typeof r.token!=="string")throw Error("Accès non reconnu. Attends la mise à jour du serveur.");
    pendingAccess={role:r.role,token:r.token,gemini:"",apify:"",free:false};
    $("welcome-code").value="";gateStep("create");$("new-password").focus();
  }catch(err){message($("access-status"),err.message,true);}finally{btn.disabled=false;}
};
$("access-back").onclick=()=>{pendingAccess=null;$("new-password").value="";$("confirm-password").value="";gateStep("invite");};
$("access-create-form").onsubmit=async e=>{
  e.preventDefault();const btn=$("create-password");if(btn.disabled)return;btn.disabled=true;
  try{
    if(!pendingAccess)throw Error("Valide d’abord ton code.");
    const password=$("new-password").value;
    if(password!==$("confirm-password").value)throw Error("Les mots de passe ne correspondent pas.");
    message($("access-status"),"Chiffrement de ton espace…");
    const {session,record}=await ReelVault.create(password,pendingAccess);
    localStorage.setItem(ReelVault.STORE,JSON.stringify(record));localStorage.removeItem("rf-code");localStorage.removeItem("rf-backend");
    vaultSession=session;pendingAccess=null;
    const guest=session.data.role==="guest";await unlockApp();
    if(guest&&!busy)showSettings();
  }catch(err){message($("access-status"),err.message,true);}finally{btn.disabled=false;}
};
$("access-unlock-form").onsubmit=async e=>{
  e.preventDefault();const btn=$("unlock-access");if(btn.disabled)return;btn.disabled=true;message($("access-status"),"Déverrouillage…");
  try{
    const session=await ReelVault.open($("unlock-password").value,JSON.parse(localStorage.getItem(ReelVault.STORE)));
    vaultSession=session;localStorage.removeItem("rf-code");localStorage.removeItem("rf-backend");await unlockApp();
  }catch(err){message($("access-status"),err.message,true);}finally{btn.disabled=false;}
};
function clearSettingsSecrets(){
  $("gemini-key").value="";$("apify-key").value="";$("invite-code").value="";$("invite-result").hidden=true;hideSecrets();
}
function lockApp(){
  if(busy||catalogBusy){message($("config-status"),"Attends la fin de l’analyse ou de la vérification.",true);return;}
  vaultSession=null;pendingAccess=null;
  if($("settings").open)$("settings").close();clearSettingsSecrets();showGate();
}
$("lock-vault").onclick=lockApp;
async function resetVault(){
  if(busy||catalogBusy||$("unlock-access").disabled||$("create-password").disabled)return;
  if(!confirm("Réinitialiser l’accès sur cet appareil ? Le mot de passe, les clés API et le code d’accès seront oubliés. Ta bibliothèque et ton historique resteront. Il faudra une nouvelle invitation ou le code propriétaire."))return;
  localStorage.removeItem(ReelVault.STORE);localStorage.removeItem("rf-code");localStorage.removeItem("rf-backend");localStorage.removeItem("rf-job");
  vaultSession=null;pendingAccess=null;lastCredits=null;
  queue.forEach(q=>{if(["starting","active"].includes(q.status)){q.status="uncertain";q.error="Accès réinitialisé ; vérifie avant de relancer.";}});
  if(queue.length)pauseQueue("Accès réinitialisé. Vérifie la file avant de la reprendre.");
  if(db)await persist();clearSettingsSecrets();if($("settings").open)$("settings").close();showGate();
}
$("reset-vault-locked").onclick=resetVault;$("reset-vault-settings").onclick=resetVault;
function showSettings(){
  if(!vaultSession){showGate();return;}
  const s=settings();
  $("account-role").textContent=s.role==="owner"?"Propriétaire":"Invité";
  $("invite-panel").hidden=s.role!=="owner";
  $("keys-note").textContent=s.role==="owner"?"Laisse les champs vides pour utiliser tes clés déjà configurées sur Render, ou ajoute tes propres clés pour les remplacer.":"Ajoute tes propres clés gratuites Gemini et Apify. Les clés du propriétaire ne sont jamais utilisées par un invité.";
  $("gemini-key").value=s.gemini;$("apify-key").value=s.apify;$("gemini-free").checked=s.free;$("daily-limit").value=String(dailyLimit());
  hideSecrets();message($("config-status"),"");renderCredits();$("settings").showModal();
}
$("settings-open").onclick=showSettings;$("settings-close").onclick=()=>$("settings").close();
$("settings").addEventListener("close",clearSettingsSecrets);
$("gemini-key").addEventListener("input",()=>$("gemini-free").checked=false);
async function saveSettings(){
  if(!vaultSession)throw Error("Déverrouille ton espace.");
  if(busy||catalogBusy)throw Error("Attends la fin de l’analyse ou de la vérification.");
  const max=Number($("daily-limit").value);
  if(!Number.isSafeInteger(max)||max<0)throw Error("La limite doit être un nombre entier positif ou 0 pour illimité.");
  const gemini=$("gemini-key").value.trim(),apify=$("apify-key").value.trim(),free=$("gemini-free").checked;
  if(gemini&&!free)throw Error("Confirme que ton projet Gemini est gratuit et sans facturation.");
  for(const value of [gemini,apify])if(value&&!/^[!-~]{1,512}$/.test(value))throw Error("Format de clé API invalide.");
  const session=vaultSession,data={...session.data,gemini,apify,free};
  const changed=gemini!==session.data.gemini||apify!==session.data.apify;
  const encrypted=await ReelVault.seal(session,data);if(vaultSession!==session)throw Error("Espace verrouillé.");localStorage.setItem(ReelVault.STORE,JSON.stringify(encrypted));
  session.data=data;localStorage.setItem("rf-daily-limit",String(max));if(changed){lastCredits=null;await persist();}
  renderCredits();return settings();
}
$("settings-form").onsubmit=async e=>{e.preventDefault();try{await saveSettings();$("settings").close();}catch(err){message($("config-status"),err.message,true);}};
$("check-server").onclick=async()=>{const el=$("config-status"),btn=$("check-server");btn.disabled=true;message(el,"Connexion… Render peut prendre une minute pour se réveiller.");try{const s=await saveSettings(),session=vaultSession,r=await req("/api/config",{},s);if(vaultSession!==session)return;lastCredits={apify_free:r.apify_free,gemini_usage:r.gemini_usage,checked:Date.now()};renderCredits();await persist();message(el,"Serveur connecté.\nGemini : "+(r.gemini?"configuré ("+r.model+")":"clé manquante")+"\nOffre Gemini gratuite : "+(r.gemini_free_confirmed?"confirmée manuellement":"non confirmée, analyse bloquée")+"\nApify : "+(r.apify_free?.reason||"offre non vérifiée")+(typeof r.apify_free?.remaining==="number"?" Crédit restant : "+r.apify_free.remaining+" $":""));}catch(err){message(el,err.message,true);}finally{btn.disabled=false;}};
$("create-invite").onclick=async()=>{const btn=$("create-invite");if(settings().role!=="owner"||btn.disabled)return;btn.disabled=true;const session=vaultSession;message($("config-status"),"Création du code…");try{const r=await req("/api/invitations",{method:"POST"});if(vaultSession!==session||!$("settings").open)return;$("invite-code").value=r.code;$("invite-expiry").textContent="Valable jusqu’au "+new Date(r.expires*1000).toLocaleString("fr-BE")+". Le code peut être utilisé jusqu’à cette date.";$("invite-result").hidden=false;message($("config-status"),"Invitation créée. Partage ce code, jamais ton code propriétaire.");}catch(err){message($("config-status"),err.message,true);}finally{btn.disabled=false;}};
$("copy-invite").onclick=async()=>{try{await navigator.clipboard.writeText($("invite-code").value);message($("config-status"),"Code copié.");}catch{$("invite-code").select();message($("config-status"),"Sélectionne le code et copie-le manuellement.");}};
$("clear-cache").onclick=async()=>{analysisCache=[];await persist();renderCredits();message($("config-status"),"Cache des analyses vidé. Bibliothèque et historique conservés.");};
$("paste").onclick=async()=>{try{$("reel-url").value=(await navigator.clipboard.readText()).trim();}catch{message($("form-message"),"Appuie longuement sur le champ pour coller.");$("reel-url").focus();}};
function setBusy(on){busy=on;$("analyse-button").firstElementChild.textContent=on?"Ajouter à la file d'attente":"Analyser le Reel";$("progress").hidden=!on;renderQueue();}
function cacheResult(r,url,original,mode,id){
  if(!url||!r.tracks?.length||r.quota_pause||r.outcome==="incomplete"||r.sources?.video==="non accessible")return;
  const copy={...r,can_continue:false,remaining:[],continue_until:null,inspection_until:null};
  const urls=[...new Set([url,original].filter(Boolean))];
  analysisCache=analysisCache.filter(c=>!(c.mode===mode&&c.urls?.some(u=>urls.includes(u))));
  analysisCache.unshift({id,date:new Date().toISOString(),mode,urls,result:copy});analysisCache=analysisCache.slice(0,100);
}
function cachedFor(item){
  if(item.force||item.video||item.description||!item.url)return null;
  return analysisCache.find(c=>c.mode===item.mode&&c.result?.outcome!=="incomplete"&&c.result?.sources?.video!=="non accessible"&&c.urls?.includes(item.url)&&Date.now()-Date.parse(c.date)<30*86400000);
}
async function restoreCache(item,cached){
  const r={...cached.result,tracks:cached.result.tracks.map(safeTrack).filter(Boolean),from_cache:true};
  const url=cached.urls[0],id=cached.id;
  for(const t of r.tracks)mergeTrack(t,url);
  analyses=analyses.filter(a=>a.id!==id);analyses.unshift({id,date:new Date().toISOString(),url,original:item.url,mode:item.mode,result:r});analyses=analyses.slice(0,100);
  await persist();renderRecent();renderLibrary();renderResult(r,url,id);
}
function renderQueue(){
  const panel=$("queue-panel"),list=$("queue-list");panel.hidden=!queue.length;list.replaceChildren();
  $("queue-play").textContent=queuePaused?"Reprendre":"Pause";
  message($("queue-pause-reason"),queuePaused?queuePauseReason:"");
  for(const item of queue){
    const row=create("div","queue-row"),body=create("div");
    const label=item.url?item.url.replace("https://www.instagram.com/","Instagram · "):"Vidéo / description importée";
    body.append(create("strong",null,label),create("small",null,(item.status==="active"?"Analyse en cours":item.status==="starting"?"Connexion":item.status==="failed"?"À relancer":item.status==="uncertain"?"À vérifier":"En attente")+" · "+(MODES[item.mode]||"Intelligent")+(item.error?" · "+item.error:"")));
    row.append(body);
    if(!["active","starting"].includes(item.status)){
      if(["failed","uncertain"].includes(item.status)){const retry=create("button","text-btn","Relancer");retry.type="button";retry.onclick=async()=>{item.status="pending";item.error="";delete item.jobId;queuePaused=false;queuePauseReason="";await persist();renderQueue();runQueue();};row.append(retry);}
      const remove=create("button","text-btn","Retirer");remove.type="button";remove.onclick=async()=>{queue=queue.filter(q=>q.id!==item.id);await persist();renderQueue();};row.append(remove);
    }
    list.append(row);
  }
}
function pauseQueue(reason){
  queuePaused=true;queuePauseReason=reason;
}
function applyQuotaPause(pause,usage){
  lastCredits={...(lastCredits||{})};
  if(pause?.credit)lastCredits.apify_free=pause.credit;
  if(usage)lastCredits.gemini_usage=usage;
  pauseQueue(pause?.reason||"Quota atteint. Réessaie après renouvellement.");
  renderCredits();renderQueue();message($("form-message"),queuePauseReason,true);
}
$("queue-play").onclick=async()=>{queuePaused=!queuePaused;queuePauseReason=queuePaused?"File mise en pause manuellement.":"";await persist();renderQueue();if(!queuePaused)runQueue();};
async function runQueue(){
  if(!vaultSession||busy||catalogBusy||queuePaused)return;
  const item=queue.find(q=>q.status==="pending");
  if(!item)return;
  setBusy(true);let completed=false,reservation=null,accepted=false;
  try{
    const cached=cachedFor(item);
    if(cached){await restoreCache(item,cached);completed=true;return;}
    const budget=ReelBudget.check(analysisStarts,dailyLimit());
    if(!budget.allowed){
      pauseQueue("Limite personnelle atteinte ("+budget.count+"/"+budget.limit+"). Disponible après "+new Date(budget.nextAt).toLocaleString("fr-BE")+". Tu peux modifier la limite dans les réglages.");
      message($("form-message"),queuePauseReason,true);return;
    }
    // Reserve before sending the request: an interrupted connection may still have started a job.
    reservation={id:crypto.randomUUID(),time:Date.now()};analysisStarts.push(reservation);
    item.status="starting";item.error="";delete item.jobId;await persist();renderQueue();renderCredits();
    $("stage").textContent="Connexion au serveur… (jusqu'à une minute)";renderSources($("live-sources"),{});message($("form-message"),"");
    const form=new FormData();form.append("url",item.url);form.append("description",item.description||"");form.append("mode",item.mode);if(item.video)form.append("video",item.video,item.video.name||"video.mp4");
    const r=await req("/api/jobs",{method:"POST",body:form});
    accepted=true;
    item.status="active";item.jobId=r.id;item.canonical=r.url;localStorage.setItem("rf-job",JSON.stringify({id:r.id,url:r.url,queueId:item.id}));await persist();renderQueue();
    await poll(r.id,r.url,item);completed=true;
  }catch(err){
    if(reservation&&!accepted&&[400,401,403,404,409,413,422,429,503].includes(err.status))analysisStarts=analysisStarts.filter(e=>e.id!==reservation.id);
    if(err.quotaPause||err.status===429){
      item.status="pending";item.error=err.message;delete item.jobId;applyQuotaPause(err.quotaPause||{reason:err.message},err.geminiUsage);
    }else if(err.status===409&&!accepted){
      item.status="pending";item.error="Le serveur est occupé. Reprends la file quand il est disponible.";pauseQueue(item.error);
    }else{
      item.status="failed";item.error=err.message;pauseQueue(err.message);
      if(!err.status&&reservation){item.status="uncertain";item.error="Connexion interrompue ; vérifie avant de relancer.";}
    }
    renderCredits();
    message($("form-message"),err.message,true);
  }finally{
    if(completed)queue=queue.filter(q=>q.id!==item.id);
    localStorage.removeItem("rf-job");setBusy(false);await persist();renderQueue();if(!queuePaused)runQueue();
  }
}
async function poll(id,url,item=null){
  setBusy(true);
  for(let i=0;i<300;i++){
    let job;try{job=await req("/api/jobs/"+encodeURIComponent(id));}catch(e){if(!e.status||e.status>=500){$("stage").textContent="Reconnexion au serveur…";await sleep(3500);continue;}throw e;}
    $("stage").textContent=job.stage;renderSources($("live-sources"),job.sources);
    if(job.status==="blocked")throw Object.assign(Error(job.stage),{status:429,quotaPause:job.quota_pause,geminiUsage:job.gemini_usage});
    if(job.status==="error")throw Error(job.stage);
    if(job.status==="done"){
      const r=job.result; r.tracks=(r.tracks||[]).map(safeTrack).filter(Boolean); r.albums=safeAlbums(r.albums);
      for(const t of r.tracks)mergeTrack(t,url);
      const old=analyses.find(a=>a.id===id),mode=item?.mode||old?.mode||job.mode||"smart",original=item?.url||old?.original||url;
      analyses=analyses.filter(a=>a.id!==id);
      analyses.unshift({id,date:old?.date||new Date().toISOString(),url,original,mode,result:r});analyses=analyses.slice(0,100);
      if(!(item?.video||item?.description)&&!(old?.manual))cacheResult(r,url,original,mode,id);
      analyses[0].manual=!!(item?.video||item?.description||old?.manual);
      if(r.gemini_usage){lastCredits={...(lastCredits||{}),gemini_usage:r.gemini_usage};renderCredits();}
      if(r.quota_pause)applyQuotaPause(r.quota_pause,r.gemini_usage);
      await persist();renderRecent();renderLibrary();renderResult(r,url,id);localStorage.removeItem("rf-job");
      if(r.quota_pause&&item&&!r.tracks.length&&!r.albums.length&&!r.can_continue)
        throw Object.assign(Error(r.quota_pause.reason),{status:429,quotaPause:r.quota_pause,geminiUsage:r.gemini_usage});
      return;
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
    if(err.status===404){result.can_continue=false;result.remaining=[];await persist();renderResult(result,url,id);}
    if(err.quotaPause||err.status===429){applyQuotaPause(err.quotaPause||{reason:err.message},err.geminiUsage);await persist();}
    message($("form-message"),err.message,true);localStorage.removeItem("rf-job");
  }finally{setBusy(false);btn.disabled=false;runQueue();}
}
$("analysis-form").onsubmit=async e=>{
  e.preventDefault();message($("form-message"),"");
  try{
    const url=normalizeUrl($("reel-url").value), description=$("description").value.trim(), video=$("video").files[0],mode=$("analysis-mode").value,force=$("force-analysis").checked;
    if(!url&&!description&&!video)throw Error("Ajoute un lien Instagram, une vidéo ou une description.");
    if(video&&video.size>100*1024*1024)throw Error("Vidéo trop volumineuse (100 Mo maximum).");
    const item={id:crypto.randomUUID(),url,description,video:video||null,mode,force,status:"pending"};
    const cached=cachedFor(item);
    if(cached){
      await restoreCache(item,cached);
      $("reel-url").value="";$("force-analysis").checked=false;
      message($("form-message"),"Analyse restaurée du cache, sans quota consommé.");return;
    }
    const s=settings();if(!s.code){showGate();throw Error("Déverrouille ton espace.");}
    if(s.role==="guest"&&(!s.gemini||!s.free||url&&!s.apify&&!video&&!description)){showSettings();throw Error("Ajoute tes clés API personnelles et confirme l’offre gratuite Gemini.");}
    if(queue.length>=8)throw Error("La file d'attente est pleine (8 Reels maximum).");
    if(url&&queue.some(q=>q.url===url&&q.mode===mode&&!["failed","uncertain"].includes(q.status)))throw Error("Ce Reel est déjà dans la file d'attente.");
    if(video&&queue.some(q=>q.video))throw Error("Une vidéo importée est déjà en attente.");
    queue.push(item);
    localStorage.setItem("rf-mode",mode);$("reel-url").value="";$("description").value="";$("video").value="";$("force-analysis").checked=false;
    await persist();renderQueue();if(busy||queuePaused)message($("form-message"),"Reel ajouté à la file d'attente.");
    runQueue();
  }catch(err){message($("form-message"),err.message,true);}
};
$("export").onclick=()=>{const data=JSON.stringify({version:1,library,analyses},null,2),url=URL.createObjectURL(new Blob([data],{type:"application/json"})),a=create("a");a.href=url;a.download="reelfinder-sauvegarde.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);};
$("import").onclick=()=>$("import-file").click();
$("import-file").onchange=async e=>{try{const f=e.target.files[0];if(!f)return;if(f.size>2e6)throw Error("Sauvegarde trop volumineuse.");const data=JSON.parse(await f.text());if(data.version!==1||!Array.isArray(data.library))throw Error("Format de sauvegarde invalide.");let count=0;for(const t of data.library.slice(0,5000)){if(safeTrack(t)){mergeTrack(t,"");count++;}}if(Array.isArray(data.analyses)){for(const a of data.analyses.slice(0,100)){if(!a||typeof a.id!=="string"||Number.isNaN(Date.parse(a.date))||!Array.isArray(a.result?.tracks))continue;let url="";try{url=normalizeUrl(a.url||"");}catch{continue;}if(!analyses.some(x=>x.id===a.id)){analyses.push({id:a.id.slice(0,80),date:a.date,url,result:{tracks:a.result.tracks.map(safeTrack).filter(Boolean),albums:safeAlbums(a.result.albums),sources:{},warnings:["Analyse importée depuis une sauvegarde."]}});}}analyses.sort((a,b)=>Date.parse(b.date)-Date.parse(a.date));analyses=analyses.slice(0,100);}await persist();renderLibrary();renderRecent();message($("backup-message"),count+" morceau(x) importé(s).");}catch(err){message($("backup-message"),err.message,true);}finally{e.target.value="";}};
window.addEventListener("beforeinstallprompt",e=>{e.preventDefault();installEvent=e;$("install").hidden=false;});
$("install").onclick=async()=>{if(installEvent){await installEvent.prompt();installEvent=null;$("install").hidden=true;}};
if("serviceWorker"in navigator)navigator.serviceWorker.register("./sw.js").catch(()=>{});
async function boot(){
  try{await load();renderRecent();renderLibrary();renderCredits();renderQueue();const mode=localStorage.getItem("rf-mode");if(MODES[mode])$("analysis-mode").value=mode;}catch{message($("form-message"),"Stockage local indisponible. Vérifie les réglages du navigateur.",true);}
  receiveSharedLink();showGate();
}
async function resumeAfterUnlock(){
 const pending=localStorage.getItem("rf-job");
 if(pending){let item;try{const j=JSON.parse(pending);item=queue.find(q=>q.id===j.queueId);await poll(j.id,j.url,item);if(item)queue=queue.filter(q=>q!==item);}catch(e){
   if(e.quotaPause||e.status===429){if(item){item.status="pending";item.error=e.message;delete item.jobId;}applyQuotaPause(e.quotaPause||{reason:e.message},e.geminiUsage);}
   else if(item){item.status="failed";item.error=e.message;pauseQueue(e.message);}
   message($("form-message"),e.message,true);
 }finally{localStorage.removeItem("rf-job");setBusy(false);}}
 queue.forEach(q=>{if(["starting","active"].includes(q.status)){q.status="uncertain";q.error="Analyse interrompue. Relance seulement si nécessaire.";pauseQueue(q.error);}});
 if(db)await persist();renderQueue();runQueue();}
boot();
