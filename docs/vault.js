/* Local encrypted credentials; no password or plaintext key is persisted. */
(function(root){
  const web=root.crypto;
  const encoder=new TextEncoder(), decoder=new TextDecoder();
  const ITERATIONS=600000, STORE="rf-vault-v1", AAD=encoder.encode("ReelFinder local vault v1");
  const encode=bytes=>btoa(String.fromCharCode(...new Uint8Array(bytes)));
  const decode=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
  const random=n=>web.getRandomValues(new Uint8Array(n));
  async function derive(password,salt){
    const material=await web.subtle.importKey("raw",encoder.encode(password),"PBKDF2",false,["deriveKey"]);
    return web.subtle.deriveKey({name:"PBKDF2",salt,iterations:ITERATIONS,hash:"SHA-256"},material,{name:"AES-GCM",length:256},false,["encrypt","decrypt"]);
  }
  async function seal(session,data){
    const iv=random(12);
    const encrypted=await web.subtle.encrypt({name:"AES-GCM",iv,additionalData:AAD,tagLength:128},session.key,encoder.encode(JSON.stringify(data)));
    return {v:1,salt:encode(session.salt),iv:encode(iv),ciphertext:encode(encrypted)};
  }
  async function create(password,data){
    if(typeof password!=="string"||password.length<10||password.length>128)throw Error("Choisis un mot de passe de 10 à 128 caractères.");
    const salt=random(16), key=await derive(password,salt);
    const session={key,salt,data};
    return {session,record:await seal(session,data)};
  }
  async function open(password,record){
    try{
      if(!record||record.v!==1||typeof password!=="string"||password.length>128||typeof record.ciphertext!=="string"||record.ciphertext.length>32768)throw Error();
      const salt=decode(record.salt),iv=decode(record.iv);
      if(salt.length!==16||iv.length!==12)throw Error();
      const key=await derive(password,salt);
      const content=await web.subtle.decrypt({name:"AES-GCM",iv,additionalData:AAD,tagLength:128},key,decode(record.ciphertext));
      const data=JSON.parse(decoder.decode(content));
      if(!["owner","guest"].includes(data.role)||typeof data.token!=="string"||!data.token)throw Error();
      return {key,salt,data};
    }catch{throw Error("Mot de passe incorrect ou coffre endommagé.");}
  }
  const api={STORE,create,open,seal};
  if(typeof module!=="undefined"&&module.exports)module.exports=api;else root.ReelVault=api;
})(typeof self!=="undefined"?self:globalThis);
