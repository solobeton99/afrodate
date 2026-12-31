(function(){"use strict";
// vraie coupure : on la note, puis on l'envoie quand le réseau revient (« reseau » = téléphone hors ligne, « serveur » = site injoignable)
var K="afd_off";
function n(){try{return JSON.parse(localStorage.getItem(K)||"[]")}catch(e){return []}}
if(location.pathname!=="/offline"||!navigator.onLine){try{var a=n();if(a.length<5){a.push(navigator.onLine?"serveur":"reseau");localStorage.setItem(K,JSON.stringify(a))}}catch(e){}}
function back(){location.replace(location.pathname==="/offline"?"/":location.pathname+location.search)}
document.getElementById("retry").addEventListener("click",back);
window.addEventListener("online",function(){setTimeout(back,600)});
})();
