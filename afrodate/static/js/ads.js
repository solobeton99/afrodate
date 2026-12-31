(function(){"use strict";
// Pixel Facebook : rien n'est chargé avant « Accepter ». L'inscription part avec le même identifiant que l'envoi du serveur (pas de double comptage).
var m=document.querySelector("meta[name=fbpx]");if(!m)return;
var bar=document.getElementById("adsbar"),ok=m.getAttribute("data-consent"),ev=m.getAttribute("data-event"),on=false;
function start(){if(on)return;on=true;
  if(!window.fbq){var f=window.fbq=function(){f.callMethod?f.callMethod.apply(f,arguments):f.queue.push(arguments)};if(!window._fbq)window._fbq=f;f.push=f;f.loaded=true;f.version="2.0";f.queue=[];
    var s=document.createElement("script");s.async=true;s.src="https://connect.facebook.net/en_US/fbevents.js";document.head.appendChild(s)}
  window.fbq("set","autoConfig",false,m.content); // aucune collecte automatique des boutons ni des formulaires
  window.fbq("init",m.content);window.fbq("track","PageView");
  if(ev)window.fbq("track","CompleteRegistration",{},{eventID:ev})}
function set(v){document.cookie="ads_ok="+v+";path=/;max-age="+(v==="1"?15552000:7776000)+";SameSite=Lax"+(location.protocol==="https:"?";Secure":"");if(bar)bar.hidden=true;document.body.classList.remove("adson");
  if(v==="1")start();else{["_fbp","_fbc"].forEach(function(c){document.cookie=c+"=;path=/;max-age=0";document.cookie=c+"=;path=/;domain=."+location.hostname.replace(/^www\./,"")+";max-age=0"});if(on)location.reload()}}
function open(){if(bar){bar.hidden=false;document.body.classList.add("adson")}}
if(ok==="1")start();else if(ok!=="0"&&bar&&!document.getElementById("reg1"))open(); // jamais par-dessus le formulaire d'inscription
document.addEventListener("click",function(e){var b=e.target.closest&&e.target.closest("[data-ads]");if(b){set(b.getAttribute("data-ads"));return}if(e.target.closest&&e.target.closest("[data-ads-open]")){e.preventDefault();open()}});
})();
