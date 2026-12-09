// Verify that every existing ToUnicode entry of Type0 fonts maps code -> same codepoint (CID == Unicode).
var doc = Document.openDocument(scriptArgs[0]);
var n = doc.countObjects(), fonts=0, ident=0, nonident=0, samples=[], encs={};
function sect(s, kw){ var out=[], re=new RegExp("begin"+kw+"([\\s\\S]*?)end"+kw,"g"), m; while((m=re.exec(s))) out.push(m[1]); return out; }
for (var i=1;i<n;i++){
  var o = doc.newIndirect(i,0);
  try { if (!o.isDictionary()) continue; } catch(e){continue;}
  if (o.get("Type")!="Font" || o.get("Subtype")!="Type0") continue;
  fonts++; encs[o.get("Encoding")]=1;
  var tu = o.get("ToUnicode"); if (!tu || tu.isNull()) continue;
  var s = tu.readStream().asString(), m;
  sect(s,"bfchar").forEach(function(b){ var re=/<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>/g;
    while((m=re.exec(b))){ if(parseInt(m[1],16)==parseInt(m[2],16)) ident++; else {nonident++; if(samples.length<30) samples.push(o.get("BaseFont")+" "+m[0]);} } });
  sect(s,"bfrange").forEach(function(b){ var re=/<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>/g;
    while((m=re.exec(b))){ if(parseInt(m[1],16)==parseInt(m[3],16)) ident++; else {nonident++; if(samples.length<30) samples.push(o.get("BaseFont")+" range "+m[0]);} } });
}
print("type0 fonts",fonts,"encodings",Object.keys(encs),"identity entries",ident,"non-identity",nonident);
print(samples.join("\n"));
