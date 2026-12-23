/* Runs in <head> of every page, before first paint. The list of themes lives here and in site/themes.css.
   Order: ?theme= in the address, then the reader's saved choice, then the device setting. */
(function(){
  var r=document.documentElement,KEY='clgTheme',saved=null,url=null;
  var list=[['light','Classic','Light'],['sepia','Sepia','Light'],['mist','Soft grey','Light'],['white','Clean white','Light'],['green','Pale green','Light'],
    ['warm','Warm charcoal','Dark'],['grey','Neutral grey','Dark'],['dim','Soft dim','Dark'],['black','Black','Dark'],['dark','Midnight blue','Dark']];
  function ok(t){return list.some(function(x){return x[0]===t})}
  function show(t){
    var dark=list.some(function(x){return x[0]===t&&x[2]==='Dark'});
    r.setAttribute('data-theme',dark?'dark':'light');r.removeAttribute('data-dark');r.removeAttribute('data-light');
    if(dark)r.setAttribute('data-dark',t);else if(t!=='light')r.setAttribute('data-light',t);
  }
  function read(){try{var t=localStorage.getItem(KEY);return ok(t)?t:null}catch(e){return null}}
  function device(){try{return matchMedia('(prefers-color-scheme: dark)').matches?'warm':'light'}catch(e){return 'light'}}
  try{url=new URLSearchParams(location.search).get('theme')}catch(e){}
  if(!ok(url))url=null;
  saved=read();show(url||saved||device());
  window.clgTheme={list:list,ok:ok,show:show,read:read,device:device,fromUrl:url,
    now:function(){return r.getAttribute('data-theme')==='dark'?(r.getAttribute('data-dark')||'dark'):(r.getAttribute('data-light')||'light')},
    save:function(t){try{localStorage.setItem(KEY,t);return localStorage.getItem(KEY)===t}catch(e){return false}}};
})();
