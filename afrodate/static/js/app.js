(function(){
"use strict";
var CSRF=(document.querySelector('meta[name=csrf]')||{}).content||"";
function $(s,r){return (r||document).querySelector(s)}
function $$(s,r){return Array.prototype.slice.call((r||document).querySelectorAll(s))}
function post(url,data,isForm){
  var opt={method:"POST",headers:{"X-CSRF-Token":CSRF,"X-Requested-With":"fetch"},credentials:"same-origin"};
  if(isForm){opt.body=data}else{var fd=new FormData();for(var k in (data||{}))fd.append(k,data[k]);opt.body=fd}
  return fetch(url,opt).then(function(r){return r.json().catch(function(){return {ok:r.ok}})});
}
window.AFD={post:post};

// thème + mobile
var tb=$("#themebtn");
if(tb)tb.addEventListener("click",function(){var n=document.documentElement.getAttribute("data-theme")==="dark"?"light":"dark";document.documentElement.setAttribute("data-theme",n);try{localStorage.setItem("afd-theme",n)}catch(e){}});
document.querySelectorAll(".langsel").forEach(function(ls){ls.addEventListener("change",function(){location.href="?lang="+ls.value})});

// confirmation par data-confirm
document.addEventListener("submit",function(e){var m=e.target.getAttribute&&e.target.getAttribute("data-confirm");if(m&&!confirm(m))e.preventDefault()});
document.addEventListener("click",function(e){var b=e.target.closest("[data-confirm]");if(b&&b.tagName==="BUTTON"&&b.form&&!b.form.hasAttribute("data-confirm")&&!confirm(b.getAttribute("data-confirm")))e.preventDefault()});

// boutons "ajax" (like, favori, bloquer...) : <form data-ajax data-toggle="...">
document.addEventListener("submit",function(e){
  var f=e.target;if(!f.hasAttribute||!f.hasAttribute("data-ajax"))return;
  e.preventDefault();
  var btn=f.querySelector("button[type=submit],button:not([type])");if(btn)btn.disabled=true;
  post(f.action,new FormData(f),true).then(function(r){
    if(btn)btn.disabled=false;
    if(r&&r.match){alert(f.getAttribute("data-match")||"C'est un match !")}
    if(r&&r.error){alert(r.error);return}
    var t=f.getAttribute("data-done");if(t&&btn)btn.textContent=t;
    if(f.hasAttribute("data-reload"))location.reload();
  }).catch(function(){if(btn)btn.disabled=false;f.submit()});
});

// swipe
var st=$("#swipe");
if(st){
  var cur=null,box=$("#swipe-card"),empty=$("#swipe-empty");
  function show(d){
    if(d.done){box.hidden=true;empty.hidden=false;$("#swipe-actions").hidden=true;return}
    cur=d;box.hidden=false;empty.hidden=true;
    $("#sw-name").textContent=d.name+(d.age?", "+d.age:"");$("#sw-city").textContent=d.city;$("#sw-bio").textContent=d.bio;
    $("#sw-score").textContent=d.score+"%";$("#sw-ver").hidden=!d.verified;
    var ph=$("#sw-photo");if(d.photo){ph.src=d.photo;ph.hidden=false}else{ph.hidden=true}
    $("#sw-link").href="/profile/"+d.id;
  }
  function next(){fetch("/swipe/next",{credentials:"same-origin"}).then(function(r){return r.json()}).then(show)}
  function act(kind){if(!cur)return;var d={};d[kind]="1";var c=cur;box.style.transform="translateX("+(kind==="pass"?"-":"")+"140px) rotate("+(kind==="pass"?"-8":"8")+"deg)";box.style.opacity=".2";
    post("/like/"+c.id,d).then(function(r){if(r&&r.match)alert("C'est un match avec "+c.name+" !");if(r&&r.error)alert(r.error);box.style.transform="";box.style.opacity="1";next()})}
  $$("[data-swipe]").forEach(function(b){b.addEventListener("click",function(){act(b.getAttribute("data-swipe"))})});
  var x0=null;box.addEventListener("touchstart",function(e){x0=e.touches[0].clientX},{passive:true});
  box.addEventListener("touchend",function(e){if(x0===null)return;var dx=e.changedTouches[0].clientX-x0;x0=null;if(dx>80)act("like");else if(dx<-80)act("pass")});
  next();
}

// chat
var ch=$("#chat");
if(ch){
  var uid=ch.getAttribute("data-uid"),box2=$("#msgs"),last=parseInt(ch.getAttribute("data-last")||"0",10),typ=$("#typing"),ta=$("#body"),form=$("#composer");
  function bottom(){box2.scrollTop=box2.scrollHeight}bottom();
  function poll(){
    if(document.hidden)return;
    fetch("/messages/"+uid+"/poll?after="+last,{credentials:"same-origin"}).then(function(r){return r.json()}).then(function(d){
      if(d.html){var t=document.createElement("div");t.innerHTML=d.html;while(t.firstChild)box2.appendChild(t.firstChild);bottom()}
      last=d.last||last;typ.textContent=d.typing?ch.getAttribute("data-typing"):"";
      (d.seen||[]).forEach(function(id){var m=$("[data-mid='"+id+"'] .seen");if(m)m.textContent="✓✓"});
    }).catch(function(){});
  }
  setInterval(poll,3500);
  var tt=0;if(ta)ta.addEventListener("input",function(){var n=Date.now();if(n-tt>3000){tt=n;post("/messages/"+uid+"/typing",{})}});
  function send(fd){return fetch(form.action,{method:"POST",body:fd,headers:{"X-CSRF-Token":CSRF,"X-Requested-With":"fetch"},credentials:"same-origin"}).then(function(r){return r.json()}).then(function(d){if(d.ok){ta.value="";poll()}else if(d.error){alert(d.error)}})}
  form.addEventListener("submit",function(e){e.preventDefault();var fd=new FormData(form);send(fd).then(function(){$$("input[type=file]",form).forEach(function(i){i.value=""})})});
  if(ta)ta.addEventListener("keydown",function(e){if(e.key==="Enter"&&!e.shiftKey&&window.innerWidth>860){e.preventDefault();form.requestSubmit()}});
  $$("[data-sticker]").forEach(function(b){b.addEventListener("click",function(){var fd=new FormData();fd.append("sticker",b.getAttribute("data-sticker"));send(fd)})});
  $$("[data-autosend]").forEach(function(i){i.addEventListener("change",function(){if(i.files.length)form.requestSubmit()})});
  document.addEventListener("click",function(e){
    var r=e.target.closest("[data-react]");if(r){post("/messages/msg/"+r.getAttribute("data-mid")+"/react",{r:r.getAttribute("data-react")}).then(function(){location.reload()})}
    var tr=e.target.closest("[data-translate]");if(tr){post("/messages/msg/"+tr.getAttribute("data-translate")+"/translate",{}).then(function(d){if(d&&d.text){var el=tr.parentNode.querySelector(".tr");if(el)el.textContent=d.text}else if(d&&d.error){alert(d.error)}})}
  });
}

// IA : appel par data-ai
$$("form[data-ai]").forEach(function(f){f.addEventListener("submit",function(e){e.preventDefault();var out=$("#ai-out");out.textContent="…";post("/ai/"+f.getAttribute("data-ai"),{text:f.elements.text.value}).then(function(d){out.textContent=d.text||d.error||"Erreur"})})});

// aperçu de fichier
$$("input[data-preview]").forEach(function(i){i.addEventListener("change",function(){var t=$(i.getAttribute("data-preview"));if(t&&i.files[0]){t.src=URL.createObjectURL(i.files[0]);t.hidden=false}})});

// copier
$$("[data-copy]").forEach(function(b){b.addEventListener("click",function(){var v=b.getAttribute("data-copy");(navigator.clipboard?navigator.clipboard.writeText(v):Promise.reject()).then(function(){b.textContent="✓"}).catch(function(){prompt("",v)})})});

// notifications push (opt-in)
var pb=$("#pushbtn");
if(pb&&"serviceWorker" in navigator&&"PushManager" in window&&pb.getAttribute("data-key")){
  pb.addEventListener("click",function(){navigator.serviceWorker.ready.then(function(reg){
    var k=pb.getAttribute("data-key").replace(/-/g,"+").replace(/_/g,"/");var raw=atob(k+"=".repeat((4-k.length%4)%4));var arr=new Uint8Array(raw.length);for(var i=0;i<raw.length;i++)arr[i]=raw.charCodeAt(i);
    return reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:arr})}).then(function(s){return fetch("/push/subscribe",{method:"POST",headers:{"X-CSRF-Token":CSRF,"Content-Type":"application/json"},credentials:"same-origin",body:JSON.stringify(s)})}).then(function(){pb.textContent="✓"}).catch(function(){})});
}else if(pb){pb.hidden=true}

// PWA
// (inutile dans le navigateur intégré de Facebook/Instagram ; lancé une fois la page calme pour ne pas ralentir la première visite)
if("serviceWorker" in navigator&&!/FBAN|FBAV|FB_IAB|Instagram|; wv\)/.test(navigator.userAgent)){window.addEventListener("load",function(){setTimeout(function(){navigator.serviceWorker.register("/sw.js",{updateViaCache:"none"}).catch(function(){})},2500)})}
})();

(function(){var sh=document.getElementById("shell");if(!sh)return;
var mb=document.getElementById("menubtn"),vl=document.getElementById("sideveil"),cl=document.getElementById("sidecollapse");
function wide(){return window.innerWidth>860}
try{if(localStorage.getItem("sideclosed")==="1")sh.classList.add("closed")}catch(e){}
if(mb)mb.addEventListener("click",function(){if(wide()){sh.classList.toggle("closed");try{localStorage.setItem("sideclosed",sh.classList.contains("closed")?"1":"0")}catch(e){}}else sh.classList.toggle("open")});
if(vl)vl.addEventListener("click",function(){sh.classList.remove("open")});
if(cl)cl.addEventListener("click",function(){if(wide()){sh.classList.add("closed");try{localStorage.setItem("sideclosed","1")}catch(e){}}else sh.classList.remove("open")});
document.addEventListener("click",function(ev){document.querySelectorAll(".umenu[open]").forEach(function(d){if(!d.contains(ev.target))d.removeAttribute("open")})});
})();

// mesure des étapes : un nom d'étape seulement, jamais ce qui est tapé
(function(){
function ev(n,d){try{var f=new FormData();f.append("e",n);if(d)f.append("d",d);if(navigator.sendBeacon&&navigator.sendBeacon("/t/e",f))return;fetch("/t/e",{method:"POST",body:f,credentials:"same-origin",keepalive:true}).catch(function(){})}catch(e){}}
window.afdEv=ev;
document.addEventListener("click",function(e){var l=e.target.closest&&e.target.closest('a[href^="/register"]');if(l&&!document.getElementById("reg1")&&document.body.classList.contains("pub"))ev("signup_button_clicked")});
try{var q=JSON.parse(localStorage.getItem("afd_off")||"[]");if(q.length&&navigator.onLine){localStorage.removeItem("afd_off");q.slice(0,5).forEach(function(d){ev("offline_page_view",d)})}}catch(e){}
})();

// inscription en une étape
(function(){var rg=document.getElementById("reg1");
if(!rg){if(document.body.classList.contains("app"))try{sessionStorage.removeItem("afd_reg")}catch(e){}return}
var f=document.getElementById("reg1form"),keep=["display_name","email","birth_d","birth_m","birth_y"],started=false,sent=false,box=document.getElementById("regerr");
function el(n){return f.elements[n]}
// brouillon gardé dans cet onglet (jamais le mot de passe) : rien à retaper après une coupure ou un retour en arrière
try{var d=JSON.parse(sessionStorage.getItem("afd_reg")||"{}");keep.forEach(function(k){if(d[k]&&!el(k).value)el(k).value=d[k]})}catch(e){}
function save(){try{var o={};keep.forEach(function(k){if(el(k).value)o[k]=el(k).value});sessionStorage.setItem("afd_reg",JSON.stringify(o))}catch(e){}}
f.addEventListener("input",function(e){if(!started){started=true;window.afdEv("registration_started")}var w=e.target.closest(".fld,.rterms");if(w)w.classList.remove("bad");save()});
f.addEventListener("change",save);
function days(){var y=+el("birth_y").value||2000,m=+el("birth_m").value;if(!m)return;var n=new Date(y,m,0).getDate(),s=el("birth_d");[].forEach.call(s.options,function(o){if(+o.value)o.hidden=o.disabled=+o.value>n});if(+s.value>n)s.value=""}
el("birth_m").addEventListener("change",days);el("birth_y").addEventListener("change",days);days();
function show(list){if(!box){box=document.createElement("div");box.id="regerr";box.className="flash error";box.setAttribute("role","alert");f.parentNode.insertBefore(box,f)}box.textContent="";list.forEach(function(t){var p=document.createElement("div");p.textContent=t;box.appendChild(p)});box.hidden=!list.length}
f.addEventListener("submit",function(e){if(sent){e.preventDefault();return}
  var bad=[],first=null;function no(k,node){bad.push(f.getAttribute("data-m-"+k));var w=node.closest(".fld,.rterms");if(w)w.classList.add("bad");first=first||node}
  if(el("display_name").value.trim().length<2)no("name",el("display_name"));
  if(!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(el("email").value.trim()))no("email",el("email"));
  if(!el("birth_d").value||!el("birth_m").value||!el("birth_y").value)no("birth",el("birth_d"));
  if(el("password").value.length<8)no("password",el("password"));
  if(!el("terms").checked)no("terms",el("terms"));
  if(bad.length){e.preventDefault();show(bad);if(first.focus)first.focus({preventScroll:true});first.closest(".fld,.rterms").scrollIntoView({block:"center"});return}
  save();if(!navigator.onLine){e.preventDefault();show([f.getAttribute("data-m-offline")]);box.scrollIntoView({block:"center"});return}
  sent=true;var b=f.querySelector(".regbtn");b.setAttribute("data-t",b.textContent);b.textContent=f.getAttribute("data-m-wait");b.classList.add("busy");
  setTimeout(function(){sent=false;b.textContent=b.getAttribute("data-t");b.classList.remove("busy")},20000)});
window.addEventListener("pageshow",function(e){if(e.persisted){sent=false;var b=f.querySelector(".regbtn");if(b.getAttribute("data-t"))b.textContent=b.getAttribute("data-t");b.classList.remove("busy")}});
})();
[].forEach.call(document.querySelectorAll("[data-pw]"),function(b){b.addEventListener("click",function(e){e.preventDefault();var i=document.getElementById(b.getAttribute("data-pw")),v=i.type==="password";i.type=v?"text":"password";b.setAttribute("aria-pressed",v?"true":"false")})});

// photo réduite dans le téléphone avant l'envoi : une photo de 6 Mo devient environ 200 Ko (indispensable en 3G, et le serveur refuse plus de 8 Mo)
[].forEach.call(document.querySelectorAll("input[data-shrink]"),function(i){i.addEventListener("change",function(){var file=i.files&&i.files[0];if(!file||!window.DataTransfer||!HTMLCanvasElement.prototype.toBlob||file.size<400000)return;
  var im=new Image(),u=URL.createObjectURL(file);im.onload=function(){try{var m=+i.getAttribute("data-shrink"),r=Math.min(1,m/Math.max(im.naturalWidth,im.naturalHeight)),c=document.createElement("canvas");c.width=Math.round(im.naturalWidth*r);c.height=Math.round(im.naturalHeight*r);c.getContext("2d").drawImage(im,0,0,c.width,c.height);
    c.toBlob(function(b){if(!b||b.size>=file.size)return;try{var d=new DataTransfer();d.items.add(new File([b],"photo.jpg",{type:"image/jpeg"}));i.files=d.files}catch(x){}},"image/jpeg",.85)}catch(x){}};im.src=u})});

// Vérification d'identité : aperçu de la photo choisie (téléversée ou prise)
document.addEventListener("change", function (e) {
  var t = e.target, k = t && t.getAttribute && t.getAttribute("data-idprev");
  if (!k || !t.files || !t.files[0]) return;
  var f = t.files[0], img = document.getElementById("idprev-" + k), nm = document.getElementById("idname-" + k);
  if (nm) nm.textContent = "✓ " + f.name;
  if (img) { img.src = URL.createObjectURL(f); img.hidden = false; }
  // une seule source par étape (téléversée OU prise) : on vide l'autre champ
  var base = k.replace(/c$/, ""), other = k.slice(-1) === "c" ? base : base + "c", form = t.form;
  if (form) form.querySelectorAll('[data-idprev="' + other + '"]').forEach(function (o) { o.value = ""; });
  var on = document.getElementById("idname-" + other), oi = document.getElementById("idprev-" + other);
  if (on) on.textContent = ""; if (oi) oi.hidden = true;
});

(function(){var ev=null,b=document.getElementById("installapp");window.addEventListener("beforeinstallprompt",function(e){e.preventDefault();ev=e;if(b)b.hidden=false});if(b)b.addEventListener("click",function(e){e.preventDefault();if(ev){ev.prompt();ev=null;b.hidden=true}});
  function dev(){try{var d=localStorage.getItem("afd_dev");if(!d){d=Math.random().toString(36).slice(2)+Date.now().toString(36);localStorage.setItem("afd_dev",d)}return d}catch(x){return ""}}
  function report(how){try{if(localStorage.getItem("afd_inst"))return;var d=dev();if(!d)return;fetch("/app/installed",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":(document.querySelector("meta[name=csrf]")||{}).content||""},credentials:"same-origin",body:JSON.stringify({dev:d,how:how})}).then(function(r){if(r.ok)localStorage.setItem("afd_inst","1")})}catch(x){}}
  window.addEventListener("appinstalled",function(){report("event")});
  if((window.matchMedia&&matchMedia("(display-mode: standalone)").matches)||navigator.standalone){report("standalone")}
  window.afdInstall=function(){if(ev){ev.prompt();ev=null;return true}return false};
})();

// admin : survol d'une miniature = grande photo
(function(){var big=null;function el(){if(!big){big=document.createElement("img");big.id="uavbig";document.body.appendChild(big)}return big}
function place(e){var b=el(),w=b.offsetWidth||320,h=b.offsetHeight||320,x=e.clientX+18,y=e.clientY-h/2;if(x+w>innerWidth)x=e.clientX-w-18;if(y<8)y=8;if(y+h>innerHeight-8)y=innerHeight-h-8;b.style.left=x+"px";b.style.top=y+"px"}
document.addEventListener("mouseover",function(e){var t=e.target;if(t&&t.getAttribute&&t.getAttribute("data-big")){var b=el();b.src=t.getAttribute("data-big");b.style.display="block";place(e)}});
document.addEventListener("mousemove",function(e){if(big&&big.style.display==="block")place(e)});
document.addEventListener("mouseout",function(e){var t=e.target;if(big&&t&&t.getAttribute&&t.getAttribute("data-big"))big.style.display="none"});
document.addEventListener("click",function(e){var t=e.target;if(t&&t.getAttribute&&t.getAttribute("data-big")&&window.matchMedia&&matchMedia("(hover: none)").matches){window.open(t.getAttribute("data-big"),"_blank")}});
})();

(function(){var f=document.getElementById("adminfind");if(!f)return;var n=document.getElementById("adminfind-n");
function norm(x){return (x||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"")}
function run(){var v=norm(f.value.trim()),c=0,first=null;document.querySelectorAll(".tabs a").forEach(function(a){var m=!v||norm(a.textContent).indexOf(v)>-1;a.classList.toggle("nomatch",!m);a.classList.toggle("hit",!!v&&m);if(v&&m){c++;if(!first)first=a}});
n.textContent=v?(c+" résultat"+(c>1?"s":"")):"";return first}
f.addEventListener("input",run);f.addEventListener("keydown",function(e){if(e.key==="Enter"){e.preventDefault();var a=run();if(a)location.href=a.getAttribute("href")}});
document.addEventListener("keydown",function(e){if(e.key==="/"&&!/input|textarea|select/i.test((e.target.tagName||""))){e.preventDefault();f.focus()}});})();

document.addEventListener("change",function(e){var i=e.target;if(i&&i.matches&&i.matches("input[data-autosubmit]")&&i.files&&i.files.length&&i.form)i.form.submit()});

(function(){var ev=null,els=document.querySelectorAll(".js-install");if(!els.length)return;
var done=(window.matchMedia&&matchMedia("(display-mode: standalone)").matches)||navigator.standalone;
if(done){els.forEach(function(e){e.hidden=true});return}
window.addEventListener("beforeinstallprompt",function(e){e.preventDefault();ev=e});
els.forEach(function(el){el.addEventListener("click",function(e){if(ev){e.preventDefault();ev.prompt();ev.userChoice.then(function(){ev=null})}})});
window.addEventListener("appinstalled",function(){els.forEach(function(e){e.hidden=true})})})();
