const assert=require("node:assert/strict");
globalThis.crypto=require("node:crypto").webcrypto;
const V=require("../docs/vault.js");
(async()=>{
  const keys={role:"guest",token:"private-signed-token",gemini:"gemini-secret",apify:"apify-secret",free:true};
  const {session,record}=await V.create("mon mot de passe solide",keys);
  for(const secret of [keys.token,keys.gemini,keys.apify,"mon mot de passe solide"])assert(!JSON.stringify(record).includes(secret));
  assert.deepEqual((await V.open("mon mot de passe solide",record)).data,keys);
  assert(!session.key.extractable);
  await assert.rejects(V.open("mot de passe incorrect",record));
  const bytes=Buffer.from(record.ciphertext,"base64");bytes[0]^=1;
  await assert.rejects(V.open("mon mot de passe solide",{...record,ciphertext:bytes.toString("base64")}));
  const next=await V.seal(session,{...keys,gemini:"new-key"});
  assert.notEqual(record.iv,next.iv);
  assert.equal((await V.open("mon mot de passe solide",next)).data.gemini,"new-key");
  await assert.rejects(V.create("court",keys));
  console.log("11 tests du coffre chiffré réussis.");
})().catch(err=>{console.error(err);process.exit(1)});
