(function () {
  var feed = document.getElementById('feed');
  if (feed && feed.dataset.poll) {
    var after = parseInt(feed.dataset.after || '0', 10), url = feed.dataset.poll;
    var add = function (m) {
      var d = document.createElement('div'); d.className = 'small'; d.dataset.id = m.id;
      var b = document.createElement('b'); b.textContent = m.name; d.appendChild(b);
      d.appendChild(document.createTextNode(' ' + m.body)); feed.appendChild(d);
    };
    feed.scrollTop = feed.scrollHeight;
    setInterval(function () {
      fetch(url + '?after=' + after, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (rows) {
        rows.forEach(function (m) { if (m.id > after) { after = m.id; add(m); } });
        if (rows.length) feed.scrollTop = feed.scrollHeight;
      }).catch(function () {});
    }, 3000);
  }
  var f = document.querySelector('form[data-livepost]');
  if (f) f.addEventListener('submit', function (e) {
    e.preventDefault();
    var fd = new FormData(f), t = document.querySelector('meta[name=csrf]').content;
    fetch(f.action, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-CSRF-Token': t, 'X-Requested-With': 'fetch' } })
      .then(function (r) { return r.json(); }).then(function (j) { if (j.ok) f.reset(); else if (j.error) alert(j.error); });
  });
  var ar = document.querySelector('[data-autoreload]');
  if (ar) setTimeout(function () { location.reload(); }, parseInt(ar.dataset.autoreload, 10) * 1000);
})();
