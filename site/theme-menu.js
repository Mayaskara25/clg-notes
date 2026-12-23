/* Turns the theme button of every page into a menu with all the themes. Injected by site/build.py.
   The choice is saved in the browser. ?theme= is added to links only when it cannot be saved, or when the page was opened with one. */
(function(){
  var T=window.clgTheme,old=document.getElementById('themeToggle');if(!T||!old)return;
  var b=old.cloneNode(false),carry=T.fromUrl;           /* a copy, so the page's own light/dark click handler is gone */
  b.removeAttribute('aria-pressed');b.setAttribute('aria-label','Choose a theme');b.setAttribute('aria-haspopup','true');b.setAttribute('aria-expanded','false');b.setAttribute('aria-controls','themeMenu');
  b.innerHTML='<span class="theme-chip" aria-hidden="true">Aa</span><span>Theme</span>';old.replaceWith(b);
  var m=document.createElement('div');m.id='themeMenu';m.className='theme-menu';m.hidden=true;m.setAttribute('role','menu');m.setAttribute('aria-label','Theme');
  m.innerHTML=T.list.map(function(x,i){return (i&&T.list[i-1][2]===x[2]?'':'<div class="grp" role="presentation">'+x[2]+'</div>')+'<button type="button" role="menuitemradio" data-t="'+x[0]+'"><span class="theme-chip" data-chip="'+x[0]+'" aria-hidden="true">Aa</span><span>'+x[1]+'</span></button>'}).join('');
  b.after(m);
  var items=[].slice.call(m.querySelectorAll('button'));
  function paint(){var n=T.now();items.forEach(function(x){x.setAttribute('aria-checked',x.dataset.t===n)});b.firstChild.setAttribute('data-chip',n)}
  function open(on){m.hidden=!on;b.setAttribute('aria-expanded',on);if(on){var c=m.querySelector('[aria-checked="true"]');if(c)c.focus()}}
  b.addEventListener('click',function(){open(m.hidden)});
  m.addEventListener('click',function(e){
    var x=e.target.closest('button');if(!x)return;var t=x.dataset.t;
    T.show(t);carry=T.save(t)?null:t;paint();
    try{var u=new URL(location.href);if(u.searchParams.has('theme')){u.searchParams.delete('theme');history.replaceState(history.state,'',u)}}catch(err){}
  });
  document.addEventListener('click',function(e){if(!m.hidden&&!m.contains(e.target)&&!b.contains(e.target))open(false)});
  document.addEventListener('keydown',function(e){
    if(m.hidden)return;
    if(e.key==='Escape'){open(false);b.focus();return}
    if(e.key==='Tab'){open(false);return}
    var i=items.indexOf(document.activeElement),d=e.key==='ArrowDown'?1:e.key==='ArrowUp'?-1:0;
    if(d){e.preventDefault();items[(i+d+items.length)%items.length].focus()}
  });
  /* another tab changed the theme, or the reader came back with the Back button */
  function sync(){var s=T.read();if(s&&!carry){T.show(s);paint()}}
  addEventListener('storage',sync);addEventListener('pageshow',function(e){if(e.persisted)sync()});
  document.addEventListener('click',function(e){
    if(!carry)return;
    var a=e.target.closest&&e.target.closest('a[href]');if(!a)return;
    var h=a.getAttribute('href'),hash='',i;
    if(a.hasAttribute('download')||a.target==='_blank'||/^(#|[a-z]+:|\/\/)/i.test(h))return;
    i=h.indexOf('#');if(i>=0){hash=h.slice(i);h=h.slice(0,i)}
    h=h.replace(/([?&])theme=\w+(&|$)/,'$1').replace(/[?&]$/,'');
    a.setAttribute('href',h+(h.indexOf('?')>=0?'&':'?')+'theme='+carry+hash);
  },true);
  paint();
})();
