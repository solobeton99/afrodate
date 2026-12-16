(function(){
var btn=document.getElementById("helpbtn"),panel=document.getElementById("helppanel");if(!btn||!panel)return;
var box=document.getElementById("helpmsgs"),form=document.getElementById("helpform"),inp=document.getElementById("helpq");
var CSRF=(document.querySelector('meta[name=csrf]')||{}).content||"";
function add(text,cls,link){var d=document.createElement("div");d.className=cls;d.textContent=text;if(link){var a=document.createElement("a");a.href=link;a.textContent=" →";d.appendChild(a)}box.appendChild(d);box.scrollTop=box.scrollHeight;return d}
function post(url,data){return fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":CSRF},credentials:"same-origin",body:JSON.stringify(data)}).then(function(r){return r.json()})}
btn.addEventListener("click",function(){panel.hidden=!panel.hidden;if(!panel.hidden)inp.focus()});
document.getElementById("helpclose").addEventListener("click",function(){panel.hidden=true});
function offerTicket(question){
 var d=add("Je ne connais pas encore la réponse. Voulez-vous envoyer votre question à l'équipe ? Vous recevrez un numéro de ticket par e-mail.","hpb");
 var b=document.createElement("button");b.type="button";b.className="btn sm";b.textContent="Envoyer à l'équipe";
 b.addEventListener("click",function(){b.disabled=true;post("/help/ticket",{q:question}).then(function(r){
  if(r&&r.ok){add("C'est envoyé ! Ticket "+r.ref+". Un e-mail de confirmation vous a été envoyé.","hpb",r.url)}else{add("Envoi impossible pour le moment, essayez le formulaire Contact.","hpb","/contact");b.disabled=false}
 }).catch(function(){b.disabled=false})});
 d.appendChild(document.createElement("br"));d.appendChild(b);box.scrollTop=box.scrollHeight}
form.addEventListener("submit",function(e){e.preventDefault();var v=inp.value.trim();if(v.length<3)return;inp.value="";add(v,"hpu");var w=add("…","hpb");
 post("/help/ask",{q:v}).then(function(r){w.remove();if(r&&r.ok&&r.answer){add(r.answer,"hpb",r.link)}else{offerTicket(v)}}).catch(function(){w.remove();add("Service indisponible, essayez le formulaire Contact.","hpb","/contact")})});
})();
