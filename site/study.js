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
  pick.onchange = show;
  show();
})();
