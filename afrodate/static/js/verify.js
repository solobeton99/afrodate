(function () {
  var open = document.getElementById('opencam'); if (!open) return;
  var video = document.getElementById('cam'), wrap = document.getElementById('camwrap'), shot = document.getElementById('takeshot'),
      canvas = document.getElementById('snap'), file = document.getElementById('selfiefile'), stream = null;
  open.addEventListener('click', function () {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { alert('Caméra indisponible : utilisez l\'alternative manuelle.'); return; }
    navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' }, audio: false }).then(function (s) {
      stream = s; video.srcObject = s; wrap.hidden = false; shot.hidden = false; open.hidden = true;
    }).catch(function () { alert('Accès à la caméra refusé : utilisez l\'alternative manuelle.'); });
  });
  shot.addEventListener('click', function () {
    canvas.width = video.videoWidth; canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0);
    canvas.toBlob(function (b) {
      var f = new File([b], 'selfie.jpg', { type: 'image/jpeg' }), dt = new DataTransfer();
      dt.items.add(f); file.files = dt.files;
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      wrap.hidden = true; shot.hidden = true; open.hidden = false; open.textContent = '✔ Selfie prêt — cliquez sur Envoyer';
    }, 'image/jpeg', 0.9);
  });
})();
