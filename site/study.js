/* "Study with AI" box on the landing pages. The text is fetched when the choice changes, so the copy
   happens inside the click (phones refuse a clipboard write made after a download). */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var pick = $('studyPick'), btn = $('studyCopy'), got = {};
  function get(url) {
    return got[url] || (got[url] = fetch(url).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (t) { return (got[url].text = t); }, function (e) { delete got[url]; throw e; }));
  }
  function show() {
    var o = pick.options[pick.selectedIndex], all = o.getAttribute('data-all');
    $('studyView').href = pick.value;
    $('studyFile').hidden = !all;
    if (all) {
      $('studyAll').href = all;
      $('studyAll').download = o.textContent.replace(/[^\w]+/g, '-') + '.txt';
      $('studySize').textContent = o.getAttribute('data-size');
    }
    btn.textContent = 'Copy prompt';
    get(pick.value).catch(function () {});
  }
  btn.onclick = function () {
    var url = pick.value, ready = got[url] && got[url].text;
    var done = ready ? navigator.clipboard.writeText(ready)
      : get(url).then(function (t) { return navigator.clipboard.writeText(t); });
    done.then(function () { btn.textContent = 'Copied ✓'; }, function () { window.open(url, '_blank'); });
  };
  /* The browser draws a select's open list itself and ignores the site's themes, so show our own list. */
  (function () {
    var box = document.createElement('div'), b = document.createElement('button'), m = document.createElement('div');
    box.className = 'pick';
    b.type = 'button'; b.className = 'pick-btn'; b.setAttribute('aria-haspopup', 'listbox'); b.setAttribute('aria-expanded', 'false');
    m.className = 'pick-menu'; m.hidden = true; m.setAttribute('role', 'listbox'); m.setAttribute('aria-label', 'What to study');
    var items = [];
    [].forEach.call(pick.children, function (c) {
      var group = c.tagName === 'OPTGROUP';
      if (group) {
        var h = document.createElement('div');
        h.className = 'grp'; h.setAttribute('role', 'presentation'); h.textContent = c.label; m.appendChild(h);
      }
      [].forEach.call(group ? c.children : [c], function (o) {
        var x = document.createElement('button');
        x.type = 'button'; x.setAttribute('role', 'option'); x.textContent = o.textContent; x.value = o.value;
        m.appendChild(x); items.push(x);
      });
    });
    function paint() {
      b.textContent = pick.options[pick.selectedIndex].textContent;
      b.setAttribute('aria-label', 'What to study: ' + b.textContent);
      items.forEach(function (x) { x.setAttribute('aria-selected', x.value === pick.value); });
    }
    function open(on) {
      m.hidden = !on; b.setAttribute('aria-expanded', on);
      if (on) m.querySelector('[aria-selected="true"]').focus();
    }
    b.onclick = function () { open(m.hidden); };
    m.onclick = function (e) {
      var x = e.target.closest('button');
      if (!x) return;
      pick.value = x.value; paint(); show(); open(false); b.focus();
    };
    box.onkeydown = function (e) {
      var d = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0;
      if (m.hidden) { if (d) { e.preventDefault(); open(true); } return; }
      if (e.key === 'Escape') { open(false); b.focus(); }
      else if (e.key === 'Tab') open(false);
      else if (d) { e.preventDefault(); items[(items.indexOf(document.activeElement) + d + items.length) % items.length].focus(); }
    };
    document.addEventListener('click', function (e) { if (!box.contains(e.target)) open(false); });
    box.appendChild(b); box.appendChild(m);
    pick.hidden = true; pick.parentNode.insertBefore(box, pick);
    paint();
  })();
  show();
})();
