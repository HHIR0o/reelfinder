(function(root){
  const normalize=s=>String(s||"").normalize("NFKD").replace(/\p{M}/gu,"").toLowerCase().replace(/['’‘]/g,"").replace(/[^\p{L}\p{N}]+/gu," ").trim();
  function directSpotify(value){
    const m=String(value||"").match(/^https:\/\/open\.spotify\.com\/(?:intl-[a-z]{2}\/)?track\/([a-zA-Z0-9]{22})(?:[?#].*)?$/);
    return m?"https://open.spotify.com/track/"+m[1]:"";
  }
  function spotifySearch(t){
    return "https://open.spotify.com/search/"+encodeURIComponent([t.title,t.artist].filter(Boolean).join(" ").trim());
  }
  function appleEmbed(value){
    try {
      const u=new URL(String(value||""));
      if(u.origin!=="https://embed.music.apple.com"||u.username||u.password||!/^\/[a-z]{2}\/album\/(?:[^/?#]+\/)?\d+$/.test(u.pathname)||!/^\d+$/.test(u.searchParams.get("i")||""))return "";
      return u.origin+u.pathname+"?i="+u.searchParams.get("i");
    }catch{return "";}
  }
  function preview(t){
    const direct=directSpotify(t.spotify_url);
    if(direct)return {url:direct.replace("/track/","/embed/track/")+"?theme=0",provider:"Spotify",height:152};
    const apple=appleEmbed(t.apple_embed_url);
    return apple?{url:apple,provider:"Apple Music",height:175}:null;
  }
  const artistsOf=t=>t.catalog_artists?.length?t.catalog_artists:[t.artist].filter(Boolean);
  const keyOf=t=>normalize(t.title)+"|"+normalize(t.artist);
  function sameTrack(a,b){
    const url=directSpotify(a.spotify_url), other=directSpotify(b.spotify_url);
    if(url&&url===other)return true;
    if(a.mbid&&a.mbid===b.mbid)return true;
    if(keyOf(a)!==keyOf(b))return false;
    if(normalize(a.artist)&&normalize(b.artist)){
      // Separate known distinct recordings even if their titles coincide.
      if(url&&other&&url!==other&&a.mbid&&b.mbid&&a.mbid!==b.mbid)return false;
      return true;
    }
    return (a.origins||[]).some(o=>(b.origins||[]).includes(o));
  }
  function mergeEntries(a,b){
    const better=b.catalog_status==="verified"&&a.catalog_status!=="verified"?b:a;
    const other=better===a?b:a;
    const rank={incertaine:0,probable:1,forte:2};
    const proof=(rank[b.confidence]||0)>(rank[a.confidence]||0)?b:a;
    return {...other,...better,title:better.title,artist:better.artist||other.artist||"",
      sources:[...new Set([...(a.sources||[]),...(b.sources||[])])],
      origins:[...new Set([...(a.origins||[]),...(b.origins||[])])],
      genres:[...new Set([...(a.genres||[]),...(b.genres||[])])],
      catalog_artists:better.catalog_artists?.length?better.catalog_artists:(other.catalog_artists||[]),
      album_hint:better.album_hint||other.album_hint||"",
      added:!!(a.added||b.added),favorite:!!(a.favorite||b.favorite),
      confidence:proof.confidence,evidence:proof.evidence,
      discovered:[a.discovered,b.discovered].filter(Boolean).sort()[0],
      spotify_url:directSpotify(better.spotify_url)||directSpotify(other.spotify_url),
      apple_embed_url:appleEmbed(better.apple_embed_url)||appleEmbed(other.apple_embed_url)};
  }
  function duplicateGroups(list){
    const groups=[];
    for(let i=0;i<list.length;i++){
      const match=groups.find(g=>g.some(j=>sameTrack(list[i],list[j])));
      if(match)match.push(i);else groups.push([i]);
    }
    return groups.filter(g=>g.length>1);
  }
  function mergeDuplicates(list){
    const groups=duplicateGroups(list),groupBy=new Map(),skip=new Set();
    groups.forEach(g=>{groupBy.set(g[0],g.slice(1));g.slice(1).forEach(i=>skip.add(i));});
    return list.flatMap((t,i)=>skip.has(i)?[]:[(groupBy.get(i)||[]).reduce((a,j)=>mergeEntries(a,list[j]),t)]);
  }
  function possibleDuplicates(list){
    const groups=new Map();
    list.forEach(t=>{const key=normalize(t.title);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(t);});
    return [...groups.values()].filter(g=>g.length>1&&g.some((t,i)=>g.some((x,j)=>i!==j&&!sameTrack(t,x))));
  }
  function filterTracks(list,{search="",filter="all",artist="",genre=""}={}){
    const q=normalize(search);
    return list.filter(t=>normalize(t.title+" "+t.artist+" "+artistsOf(t).join(" ")+" "+(t.genres||[]).join(" ")).includes(q)&&
      (filter==="all"||(filter==="saved"?t.added:filter==="favorites"?t.favorite:!t.added))&&
      (!artist||normalize(t.artist)===artist||artistsOf(t).some(a=>normalize(a)===artist))&&
      (!genre||(genre==="unknown"?!(t.genres||[]).length:(t.genres||[]).some(g=>normalize(g)===genre))));
  }
  const api={normalize,directSpotify,spotifySearch,appleEmbed,preview,artistsOf,keyOf,sameTrack,mergeEntries,duplicateGroups,mergeDuplicates,possibleDuplicates,filterTracks};
  if(typeof module!=="undefined"&&module.exports)module.exports=api;else root.ReelLibrary=api;
})(typeof self!=="undefined"?self:globalThis);
