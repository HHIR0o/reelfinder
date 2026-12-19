/* Receives system share data, without executing requests or analysing anything. */
(function(root) {
  function normalize(value) {
    if(typeof value !== "string" || !value.trim()) return "";
    let url;
    try { url = new URL(value.trim()); } catch { return ""; }
    if(url.protocol !== "https:" || !["instagram.com","www.instagram.com"].includes(url.hostname) ||
       url.username || url.password || url.port) return "";
    if(/^\/share\/(?:reel\/|p\/)?[\w-]{3,80}\/?$/.test(url.pathname))
      return "https://www.instagram.com" + url.pathname;
    const match = url.pathname.match(/^\/(reel|reels|p)\/([\w-]{3,30})\/?$/);
    if(!match) return "";
    return "https://www.instagram.com/" + (match[1] === "p" ? "p" : "reel") + "/" + match[2] + "/";
  }
  function extract(...values) {
    for (const value of values) {
      if(typeof value !== "string") continue;
      const direct = normalize(value);
      if(direct) return direct;
      for (const candidate of value.match(/https:\/\/[^\s<>"'\u2026]+/gi) || []) {
        const url = normalize(candidate.replace(/[).,;!?\]}]+$/, ""));
        if(url) return url;
      }
    }
    return "";
  }
  function readLaunch(href) {
    const page = new URL(href);
    const params = page.searchParams, fragment = new URLSearchParams(page.hash.slice(1));
    const received = ["shared_url","shared_text","shared_title"].some(k => params.has(k)) || fragment.has("share");
    if(!received) return {received:false,url:""};
    return {received:true,url:extract(params.get("shared_url"),params.get("shared_text"),params.get("shared_title"),fragment.get("share"))};
  }
  const api = {normalize,extract,readLaunch};
  if(typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ReelShare = api;
})(typeof self !== "undefined" ? self : globalThis);
