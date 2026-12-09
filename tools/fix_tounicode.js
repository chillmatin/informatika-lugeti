// The source PDF's ToUnicode CMaps are truncated, but every Type0 font uses CID == Unicode
// (verified by check_tounicode.js: all existing entries are identity). Replace each with a full identity map.
var doc = Document.openDocument(scriptArgs[0]);
var lines=[], ranges=[];
for (var hi=0; hi<256; hi++){ if (hi>=0xD8 && hi<=0xDF) continue;
  var h=("0"+hi.toString(16)).slice(-2).toUpperCase(); ranges.push("<"+h+"00> <"+h+"FF> <"+h+"00>"); }
var cmap = "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n";
for (var i=0;i<ranges.length;i+=100){ var c=ranges.slice(i,i+100); cmap+=c.length+" beginbfrange\n"+c.join("\n")+"\nendbfrange\n"; }
cmap += "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n";
var n=doc.countObjects(), k=0;
var stm = doc.addStream(cmap, {});
for (var i=1;i<n;i++){ var o=doc.newIndirect(i,0);
  try { if (!o.isDictionary()) continue; } catch(e){continue;}
  if (o.get("Type")=="Font" && o.get("Subtype")=="Type0"){ o.put("ToUnicode", stm); k++; } }
doc.save(scriptArgs[1], "compress");
print("patched", k, "fonts");
