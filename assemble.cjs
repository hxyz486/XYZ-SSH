// Bundle the pinned UMD builds and their MIT licenses for offline WebView use.
const fs=require("node:fs"),assert=require("node:assert/strict");
process.chdir(__dirname);
const read=p=>fs.readFileSync(p,"utf8");
const pkg=require("./package.json");
const modules=["@xterm/xterm","@xterm/addon-fit","@xterm/addon-search"];
const vendorCSS=read("node_modules/@xterm/xterm/css/xterm.css")+"\n";
const vendorJS=modules.map(id=>read(require.resolve(id)).replace(/^\/\/# sourceMappingURL=.*$/gm,"")).join("\n;\n");
const licenses=modules.map(id=>{
  const ver=JSON.parse(read("node_modules/"+id+"/package.json")).version;
  assert.equal(ver,pkg.devDependencies[id],"Please run npm ci");
  return id+" "+ver+"\n\n"+read("node_modules/"+id+"/LICENSE");
}).join("\n\n");
const css=vendorCSS+read("src/app.css")+"\n"+read("analysis/ui/audit.css")+"\n"+read("src/workspace.css")+"\n"+read("src/files.css");
const ipc='if(!window.ipc&&window.chrome?.webview){window.ipc={postMessage:s=>window.chrome.webview.postMessage(JSON.parse(s))};window.chrome.webview.addEventListener("message",e=>window.receive(e.data));}\n';
const core=ipc+["src/app.js","src/files.js","src/editor.js","analysis/ui/data-state.js","analysis/ui/schema.js","analysis/ui/db-work.js","analysis/ui/database.js","analysis/ui/report.js","analysis/ui/overview.js","analysis/ui/containers.js","src/shortcuts.js","analysis/ui/archive.js","analysis/ui/sites.js","analysis/ui/search.js","analysis/ui/audit.js"].map(read).join("\n");
new Function(core);
const js=vendorJS+"\n;(()=>{\n"+core+"\n})();";
assert(!/<\/script/i.test(js));
const icon=fs.readFileSync("assets/small.png").toString("base64");
const html=read("src/index.html").replaceAll("{{VERSION}}",pkg.version).replace("{{APP_ICON}}",icon).replace("/*STYLE*/",()=>css).replace("/*SCRIPT*/",()=>js);
fs.mkdirSync("build",{recursive:true});
assert(Buffer.byteLength(html)<2000000);
fs.writeFileSync("build/index.html",html);
fs.writeFileSync("build/xterm-LICENSE.txt",licenses);
console.log("Assembled XYZ-SSH",Buffer.byteLength(html),"bytes");
