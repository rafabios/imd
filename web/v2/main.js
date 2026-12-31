"use strict";
const $ = id => document.getElementById(id);
const titles = {home:"O que vamos ouvir?", download:"Baixar áudio", library:"Biblioteca", queue:"Fila", settings:"Ajustes"};
const providers = {
  list:["Lista","",""],
  youtube:["YouTube","Busque pelo nome ou cole o link de um vídeo do YouTube.","Nome, artista ou link do YouTube"],
  soundcloud:["SoundCloud","Cole o link de uma faixa do SoundCloud. Links curtos também funcionam.","https://soundcloud.com/…"],
  spotify:["Spotify","Cole um link de faixa, álbum, playlist ou artista. Depois escolha a versão no YouTube.","https://open.spotify.com/…"]
};
let provider = "youtube";
const drafts = new Map();
function setProvider(next) {
  drafts.set($("providers").hidden ? "home" : provider, $("q").value);
  $("providers").hidden = !next;
  if (next) provider = next;
  $("lookup").hidden = next==="list";
  $("lists").hidden = next!=="list";
  preferences(false);
  $("q").value = drafts.get(next || "home") || "";
  const [,hint,placeholder] = providers[provider];
  document.querySelector('label[for="q"]').textContent = next ? hint : "Busque uma música no YouTube ou cole um link";
  $("q").placeholder = next ? placeholder : "Nome, artista ou link";
  document.querySelectorAll("[data-provider]").forEach(el=>el.setAttribute("aria-pressed",String(el.dataset.provider===provider)));
  $("recent").hidden = $("recent-head").hidden = !!next;
  clearResults();
  updateAction();
}
document.querySelectorAll("[data-provider]").forEach(el=>el.onclick=()=>{
  setProvider(el.dataset.provider);
  $(provider==="list" ? "paste-text" : "q").focus({preventScroll:true});
});
const statuses = {queued:"Na fila",running:"Baixando", pending:"Aguardando", canceling:"Cancelando", canceled:"Cancelado", succeeded:"Concluído", failed:"Falhou", interrupted:"Interrompido"};
const active = task => ["running","pending","canceling"].includes(task?.status);
const audio = $("audio");
let config, tracks = [], selected, currentTask, request, polling, searchId = 0, analysisId = 0;
const node = (tag, cls, text) => {
  const el = document.createElement(tag);
  el.className = cls;
  if (text != null) el.textContent = text;
  return el;
};
function button(label, fn, cls="chip") {
  const el = node("button", cls, label);
  el.type = "button";
  el.onclick = fn;
  return el;
}
async function api(path, payload, headers={}) {
  const response = await fetch("/api/" + path, payload === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json", ...headers}, body:JSON.stringify(payload)
  });
  const data = await response.json();
  if (!response.ok || !data.ok) throw Error(data.error || "Não foi possível concluir o pedido.");
  return data;
}
const message = text => $("msg").textContent = text;
function navigate() {
  const target = location.hash.slice(1);
  const page = Object.hasOwn(titles,target) ? target : "home";
  $("heading").textContent = titles[page];
  if (page==="download" && $("providers").hidden) setProvider(provider);
  if (page==="home" && !$("providers").hidden) setProvider(null);
  document.querySelectorAll(".view").forEach(el=>el.classList.toggle("on",el.id===(page==="download"?"home":page)));
  document.querySelectorAll("[data-go]").forEach(el=>el.classList.toggle("on",el.dataset.go===page));
  if (page==="queue") { historyList(); syncDownloads(); }
  if (page==="library" || page==="queue") {
    $(page+"-batch").append($("batch"));
    showBatch();
    if (!batchBusy) syncBatch();
  }
  if (page==="home" || page==="download") $("lookup").after($("transfer"));
  else $("heading").closest("header").after($("transfer"));
  if (page==="library") loadTracks();
  window.scrollTo(0,0);
}
document.querySelectorAll("[data-go]").forEach(el=>el.onclick=()=>location.hash=el.dataset.go);
window.onhashchange = navigate;
function parseInput() {
  const input = $("q").value.trim();
  if (!/^(?:[\w+.-]+:\/\/|[\w.-]+\.[a-z]{2,}\/|www\.)/i.test(input)) return {kind:"search",input};
  try {
    const url = new URL(input.includes("://") ? input : "https://"+input);
    if (!/^https?:$/.test(url.protocol) || url.username || url.password || url.port) return {kind:"invalid"};
    url.protocol="https:";
    const host=url.hostname;
    if (host==="open.spotify.com") return {kind:"spotify",input:url.href};
    if (/^(?:www\.|m\.|on\.)?soundcloud\.com$/.test(host)) return {kind:"soundcloud",input:url.href};
    if (/^(?:(?:www\.|music\.|m\.)?youtube\.com|youtu\.be)$/.test(host)) return {kind:"youtube",input:url.href};
  } catch {}
  return {kind:"invalid"};
}
let queuePaused=false;
const downloadLabel=()=>queuePaused || active(currentTask) ? "Adicionar à fila" : "Baixar";
function updateAction() {
  const {kind} = parseInput();
  if (!$("providers").hidden) {
    $("source").textContent=providers[provider][0];
    $("submit").textContent=provider==="spotify" ? "Ver faixas" : provider==="youtube" && kind==="search" ? "Buscar" : downloadLabel();
    return;
  }
  $("submit").textContent = ({search:"Buscar", spotify:"Ver faixas",invalid:"Verificar"})[kind] || downloadLabel();
  $("source").textContent = ({spotify:"Spotify",soundcloud:"SoundCloud",invalid:"Link"})[kind] || "YouTube";
}
$("q").oninput = () => { updateAction(); message(""); };
$("folder").onclick=()=>{
  $("options").hidden=!$("options").hidden;
  $("folder").setAttribute("aria-expanded",String(!$("options").hidden));
};
function preferences(save) {
  const dir = $("dest").value.trim() || $("dest").placeholder;
  const list = !$("lists").hidden;
  $("path").textContent = list ? ($("list-dest").value.trim() || $("list-dest").placeholder) : dir + ($("genre").value.trim() ? "/"+$("genre").value.trim() : "");
  $("output").textContent = list ? $("list-format").value : $("format").value;
  if (save) {
    try { localStorage.setItem("imd-v2",JSON.stringify({format:$("format").value,genre:$("genre").value,dest:$("dest").value})); } catch {}
  }
}
function defaults(saved={}) {
  const musicDir = displayPath(config.paths.music_dir);
  $("dest").placeholder = musicDir;
  $("root").textContent = musicDir;
  $("dest").value = saved.dest || "";
  $("genre").value = saved.genre || "";
  $("format").value = saved.format || String(config.audio?.format || "MP3").toUpperCase();
  if (!$("format").value) $("format").value="MP3";
  $("list-format").value=$("format").value;
  $("list-dest").placeholder=$("dest").placeholder;
  $("list-dest").value=$("dest").value;
  preferences(false);
}
function displayPath(path) {
  const value=String(path||"");
  return /^[a-z]:\//i.test(value) ? value.replaceAll("/","\\") : value;
}
for (const id of ["dest","format","genre"]) $(id).oninput=()=>{
  if(id!=="genre") $("list-"+id).value=$(id).value;
  preferences(true);
};
for(const id of ["list-dest","list-format"]) $(id).oninput=()=>preferences(false);
$("reset").onclick=()=>{defaults(); preferences(true); location.hash="home";};
function duration(seconds) {
  return seconds ? Math.floor(seconds/60)+":"+String(Math.floor(seconds%60)).padStart(2,"0") : "";
}
function info(title, sub) {
  const wrap=node("div","info");
  wrap.append(node("div","t",title),node("div","s",sub));
  wrap.title=title;
  return wrap;
}
const videoURL = item=>"https://www.youtube.com/watch?v="+item.id;
function hidePreview() {
  selected=null;
  $("preview").hidden=true;
  $("embed").replaceChildren();
  document.querySelectorAll(".selected").forEach(el=>el.classList.remove("selected"));
}
function preview(item,row) {
  stopLocal();
  hidePreview();
  selected=item;
  row.classList.add("selected");
  const frame=node("iframe","");
  frame.title=item.title;
  frame.allow="autoplay; encrypted-media; picture-in-picture; fullscreen";
  frame.referrerPolicy="strict-origin-when-cross-origin";
  frame.src="https://www.youtube-nocookie.com/embed/"+item.id+"?autoplay=1&playsinline=1";
  $("embed").replaceChildren(frame);
  $("external").href=videoURL(item);
  $("video-title").textContent=item.title;
  $("preview").hidden=false;
  $("preview").scrollIntoView({block:"nearest"});
}
$("close-preview").onclick=hidePreview;
$("save-video").onclick=()=>download(videoURL(selected),"youtube",selected.title);
function clearResults() {
  searchId++;
  $("results").hidden=true;
  $("matches").replaceChildren();
  message("");
  hidePreview();
}
$("clear").onclick=()=>{clearResults(); $("q").value=""; updateAction(); $("q").focus();};
async function search(query) {
  clearResults();
  const id=searchId;
  message("Buscando…");
  try {
    const data=await api("v2/search",{query});
    if (id!==searchId) return;
    const spotify=data.kind==="spotify";
    $("result-title").textContent=spotify ? data.title || "Faixas do Spotify" : "Resultados do YouTube";
    if (!data.items.length) return message("Nenhum resultado. Confira o nome ou tente outro link.");
    message(spotify ? "Escolha uma faixa para buscar no YouTube."+(data.partial?" A lista pode estar incompleta.":"") : "Ouça uma prévia ou baixe a versão que preferir.");
    for (const item of data.items) {
      const row=node("article","row");
      if (spotify) {
        row.append(info(item.title,item.channel),button("Buscar no YouTube",()=>{
          if (!$("providers").hidden) setProvider("youtube");
          $("q").value=[item.channel,item.title].filter(Boolean).join(" – ");
          updateAction();
          search($("q").value);
          window.scrollTo(0,0);
        }));
      } else {
        const img=node("img","");
        img.src="https://i.ytimg.com/vi/"+item.id+"/mqdefault.jpg";
        img.alt="";
        row.append(img,info(item.title,[item.channel,duration(item.duration)].filter(Boolean).join(" · ")),
          button("▶ Ouvir",()=>preview(item,row)),
          button(downloadLabel(),()=>download(videoURL(item),"youtube",item.title),"go"));
      }
      $("matches").append(row);
    }
    $("results").hidden=false;
  } catch(err) { if (id===searchId) message(err.message); }
}
$("lookup").onsubmit=event=>{
  event.preventDefault();
  const {input,kind}=parseInput();
  if (/^https:\/\/docs\.google\.com\/spreadsheets\/d\//i.test($("q").value.trim())) {
    const url=$("q").value.trim();
    location.hash="download";
    setProvider("list");
    $("sheet-link").value=url;
    $("sheet-form").requestSubmit();
    return;
  }
  if (!$("providers").hidden && kind!==provider && !(provider==="youtube" && kind==="search")) {
    return message("Confira o link de "+providers[provider][0]+" ou escolha outro serviço acima.");
  }
  if (kind==="invalid") return message("Confira o link. Use YouTube, SoundCloud ou Spotify.");
  if (kind==="spotify" || kind==="search") return search(input);
  clearResults();
  download(input,kind,input);
};
let playingFile = "", playOrder = [], visibleTracks = [], scanNumber = 0;
const youtubeCoverCache=new Map(),youtubeCoverQueue=[];
let youtubeCoverActive=0;
function youtubeCoverId(track){
 const query=[track.artist||track.author,track.title].filter(Boolean).join(" ").trim().slice(0,300);
 if(!query)return Promise.resolve("");
 const key=query.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
 if(youtubeCoverCache.has(key))return youtubeCoverCache.get(key);
 const promise=new Promise(resolve=>{youtubeCoverQueue.push({query,resolve});pumpYoutubeCovers()});
 youtubeCoverCache.set(key,promise);
 return promise;
}
function pumpYoutubeCovers(){
 while(youtubeCoverActive<2&&youtubeCoverQueue.length){
  const item=youtubeCoverQueue.shift();youtubeCoverActive++;
  api("v2/search",{query:item.query}).then(data=>item.resolve(data.items?.[0]?.id||"")).catch(()=>item.resolve("")).finally(()=>{youtubeCoverActive--;pumpYoutubeCovers()});
 }
}
function loadYoutubeCover(img,track){
 if(img.dataset.youtubeFallback)return;
 img.dataset.youtubeFallback="true";
 youtubeCoverId(track).then(id=>{if(id&&img.isConnected)img.src="https://i.ytimg.com/vi/"+id+"/mqdefault.jpg"});
}
const coverObserver="IntersectionObserver" in window?new IntersectionObserver(entries=>{
 for(const entry of entries)if(entry.isIntersecting){coverObserver.unobserve(entry.target);loadYoutubeCover(entry.target,entry.target._track)}
},{rootMargin:"180px"}):null;
function trackImage(track) {
  const art=node("span","track-art","♫");
  const img=node("img","");
  img.loading="lazy";
  img.alt="";
  img._track=track;
  img.onerror=()=>{
    if(img.dataset.youtubeFallback)img.remove();
    else loadYoutubeCover(img,track);
  };
  art.append(img);
  if(track.cover) {
    img.src="/api/v2/cover?file="+encodeURIComponent(track.file)+"&v="+track.modified;
  } else if(coverObserver) coverObserver.observe(img);
  else loadYoutubeCover(img,track);
  return art;
}
function updateNowPlaying() {
  const index=playOrder.findIndex(t=>t.file===playingFile);
  $("previous").disabled=index<=0;
  $("next").disabled=index<0 || index>=playOrder.length-1;
  document.querySelectorAll("[data-file]").forEach(el=>{
    const selected=el.dataset.file===playingFile;
    el.classList.toggle("playing",selected);
    const control=el.querySelector(".track-action");
    if(control) control.textContent=selected && !audio.paused ? "Pausar" : "▶ Ouvir";
  });
}
function stepTrack(offset) {
  const index=playOrder.findIndex(t=>t.file===playingFile);
  if(index>=0 && playOrder[index+offset]) play(playOrder[index+offset],playOrder,playlistPlayback);
}
$("previous").onclick=()=>stepTrack(-1);
$("next").onclick=()=>stepTrack(1);
audio.onplay=audio.onpause=updateNowPlaying;
let playlistPlayback=false;
audio.onended=()=>{ if(playlistPlayback) stepTrack(1); };
$("play-list").onclick=()=>{
  if (!visibleTracks.length) return;
  if (playingFile===visibleTracks[0].file) stopLocal();
  play(visibleTracks[0],visibleTracks.slice(),true);
};
function stopLocal() {
  playingFile="";
  playOrder=[];
  updateNowPlaying();
  analysisId++;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("player").classList.remove("on");
  $("wave-panel").hidden=true;
  $("analysis").hidden=true;
}
$("stop").onclick=stopLocal;
function updateQuality() {
  $("quality-body").replaceChildren(...Array.from($("metrics").children,el=>el.cloneNode(true)));
  if (!$("metrics").children.length) $("quality-body").textContent=$("metrics").textContent;
}
$("inspect").onclick=()=>{
  updateQuality();
  $("quality").showModal();
};
$("close-quality").onclick=()=>$("quality").close();
async function play(track,order=tracks,continuous=false) {
  playlistPlayback=continuous;
  resetClip();
  hidePreview();
  playOrder=order;
  if(playingFile===track.file && !audio.error) {
    if(audio.paused) audio.play().catch(()=>{$("playing-info").textContent="Não foi possível reproduzir a faixa.";});
    else audio.pause();
    updateNowPlaying();
    return;
  }
  playingFile=track.file;
  $("playing-art").replaceChildren(trackImage(track));
  updateNowPlaying();
  const id=++analysisId;
  $("player").classList.add("on");
  $("wave-panel").hidden=true;
  $("playing").textContent=track.title;
  $("playing-info").textContent=[track.artist,track.format,track.category].filter(Boolean).join(" · ");
  audio.src="/api/v2/audio?file="+encodeURIComponent(track.file);
  audio.play().catch(()=>{ if(id===analysisId) $("playing-info").textContent="Não foi possível reproduzir neste navegador."; });
  $("analysis").hidden=false;
  $("metrics").textContent="Analisando…";
  $("inspect").removeAttribute("data-rating");
  $("inspect").querySelector("span").textContent="Analisando…";
  try {
    // Skip transient selections while the listener is stepping through tracks.
    if(!track.analyzed) await new Promise(resolve=>setTimeout(resolve,350));
    if(id!==analysisId) return;
    const {analysis:a}=await api("v2/analyze",{file:track.file});
    if(id!==analysisId) return;
    const current=tracks.find(t=>t.file===track.file) || track;
    Object.assign(current,{bpm:a.bpm,key:a.key,rating:a.rating,analyzed:true});
    showBatch();
    choices("filter-key","Todas",tracks.map(t=>t.key));
    showWave(a);
    drawLibrary();
    $("metrics").replaceChildren(node("p","",current.title));
    $("inspect").dataset.rating=a.rating;
    const label=({good:"Boa", medium:"Regular", bad:"Revisar"})[a.rating] || a.rating_label;
    $("inspect").querySelector("span").textContent="Qualidade · "+label;
    refreshKeyLabels();
    const badge=node("strong","grade",label+" · "+a.score+"/100");
    badge.dataset.rating=a.rating;
    $("metrics").append(badge,node("span","stored",a.cached?"Análise recuperada":"Análise salva"));
    const notes=a.reasons?.length ? a.reasons : a.strengths;
    if (notes?.length) {
      const describe = note => {
        if (/^Loudness/i.test(note) && Number.isFinite(a.integrated_lufs)) {
          return a.integrated_lufs < -20
            ? "O volume médio está baixo. Isso pode ser intencional em falas ou trechos com silêncio."
            : "Confira o volume médio antes de misturar com outras faixas.";
        }
        return note;
      };
      $("metrics").append(node("p","none",notes.slice(0,2).map(describe).join(" ")));
    }
    for(const [label,value,unit] of [
      ["BPM estimado",a.bpm ?? "Indefinido",""],["Tonalidade",a.key ?? "Indefinida","",true],
      ["Duração",duration(a.duration_seconds),""],["Codec",a.codec,""],["Amostragem",a.sample_rate_hz," Hz"],
      ["Taxa de bits",a.bit_rate_bps ? Math.round(a.bit_rate_bps/1000) : null," kbps"],
      ["Volume",a.integrated_lufs," LUFS"],["Pico real",a.true_peak_dbtp," dBTP"]
    ]) {
      const stat=node("div","stat",label);
      if(label==="Tonalidade") {
        stat.dataset.key=a.key||"";
        stat.classList.add("key-stat");

        const keyBtn=node("button","key-value",displayKey(value));
        keyBtn.type="button";
        keyBtn.dataset.key=a.key||"";
        keyBtn.onclick=()=>{renderWheel(a.key||"");$("key-wheel").showModal();};
        stat.append(keyBtn);
      } else stat.append(node("b","",value==null?"—":value+unit));
      $("metrics").append(stat);
    }
  } catch(err) {
    if(id!==analysisId) return;
    $("metrics").textContent=err.message;
    $("inspect").querySelector("span").textContent="Sem análise";
  }
  refreshKeyLabels();
  if ($("quality").open) updateQuality();
}
const fold=value=>String(value).normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
const picked=new Set();
let playlists=[], duplicateGroups=null, selecting=false;
const pressed=id=>$(id).getAttribute("aria-pressed")==="true";
const collection=(action,files,options={})=>api("v2/collection",{action,files,...options});
const genreOf=t=>t.genre || t.category || "";
const collectionMessage=text=>$("collection-message").textContent=text;
function choices(id,label,values) {
  const select=$(id), previous=select.value;
  const entries=[...new Set(values.filter(Boolean))].sort((a,b)=>a.localeCompare(b,"pt-BR"));
  select.replaceChildren(new Option(label,""),...entries.map(v=>new Option(v,v)));
  if(entries.includes(previous)) select.value=previous;
}
function updateSelectionBar() {
  $("selection").hidden=!selecting;
  $("selected-count").textContent=picked.size ? picked.size+(picked.size===1?" selecionada":" selecionadas") : "Selecionar todas";
  $("select-all").checked=visibleTracks.length>0 && picked.size===visibleTracks.length;
  $("select-all").indeterminate=picked.size>0 && picked.size<visibleTracks.length;
  $("remove-playlist").hidden=!$("playlist").value;
  $("selection").querySelectorAll("button").forEach(b=>b.disabled=!picked.size);
}
function setSelecting(on) {
  selecting=on;
  picked.clear();
  $("select-mode").setAttribute("aria-pressed",String(on));
  $("select-mode").textContent=on?"Concluir":"Selecionar";
  $("tracks").classList.toggle("selecting",on);
  drawLibrary();
}
$("select-mode").onclick=()=>setSelecting(!selecting);
$("select-all").onchange=()=>{
  picked.clear();
  if($("select-all").checked) visibleTracks.forEach(t=>picked.add(t.file));
  drawLibrary();
};
$("favorites").onclick=()=>{
  $("favorites").setAttribute("aria-pressed",String(!pressed("favorites")));
  drawLibrary();
};
$("duplicates").onclick=async()=>{
  if(duplicateGroups) {
    duplicateGroups=null;
    collectionMessage("");
  } else {
    $("duplicates").disabled=true;
    collectionMessage("Comparando o conteúdo dos arquivos…");
    try {
      const {groups}=await collection("duplicates");
      duplicateGroups=new Map();
      groups.forEach((group,i)=>group.forEach(file=>duplicateGroups.set(file,i+1)));
      collectionMessage(groups.length ? "Grupos com arquivos idênticos: "+groups.length+" · Nenhum arquivo foi apagado." : "Nenhuma cópia idêntica encontrada.");
    } catch(err) { collectionMessage(err.message); }
    finally { $("duplicates").disabled=false; }
  }
  $("duplicates").setAttribute("aria-pressed",String(!!duplicateGroups));
  drawLibrary();
};
$("filters-toggle").onclick=()=>{
  $("filters").hidden=!$("filters").hidden;
  $("filters-toggle").setAttribute("aria-expanded",String(!$("filters").hidden));
};
const filters=["filter-key","filter-rating","filter-genre","bpm-min","bpm-max"];
for(const id of filters) $(id).oninput=drawLibrary;
$("playlist").onchange=drawLibrary;
$("clear-filters").onclick=()=>{
  for(const id of [...filters,"filter-format","filter","playlist"]) $(id).value="";
  $("favorites").setAttribute("aria-pressed","false");
  $("duplicates").setAttribute("aria-pressed","false");
  duplicateGroups=null;
  collectionMessage("");
  drawLibrary();
};
function drawLibrary() {
  const min=$("bpm-min").value,max=$("bpm-max").value,rating=$("filter-rating").value;
  const key=$("filter-key").value, genre=$("filter-genre").value, playlist=$("playlist").value;
  const count=filters.filter(id=>$(id).value).length;
  $("filters-toggle").textContent="Filtros"+(count?" · "+count:"");
  const terms=fold($("filter").value).split(/\s+/).filter(Boolean);
  const fmt=$("filter-format").value;
  const order=$("order").value;
  visibleTracks=tracks.filter(t=>{
    if(fmt && fmt!==t.format) return false;
    if(pressed("favorites") && !t.favorite || playlist && !t.playlists.includes(playlist)) return false;
    if(duplicateGroups && !duplicateGroups.has(t.file)) return false;
    if(genre && genre!==genreOf(t) || key && key!==t.key) return false;
    if(rating && (rating==="pending" ? t.analyzed : t.rating!==rating)) return false;
    if((min || max) && (!t.bpm || min && t.bpm<Number(min) || max && t.bpm>Number(max))) return false;
    const search=fold([t.title,t.artist,t.author,t.album,t.genre,t.kind,t.file,t.format,t.bpm,t.key].join(" "));
    return terms.every(term=>search.includes(term));
  });
  if(order==="bpm") visibleTracks.sort((a,b)=>(a.bpm||Infinity)-(b.bpm||Infinity));
  if(order==="duration") visibleTracks.sort((a,b)=>(b.duration||0)-(a.duration||0));
  if(order==="title" || order==="artist") visibleTracks.sort((a,b)=>
    (a[order]||a.title).localeCompare(b[order]||b.title,"pt-BR",{sensitivity:"base",numeric:true}));
  if(duplicateGroups) visibleTracks.sort((a,b)=>duplicateGroups.get(a.file)-duplicateGroups.get(b.file));
  const shown=new Set(visibleTracks.map(t=>t.file));
  for(const file of picked) if(!shown.has(file)) picked.delete(file);
  $("playlist-actions").hidden=!playlist;
  $("play-list").disabled=!visibleTracks.length;
  $("play-list").textContent="▶ Tocar "+visibleTracks.length+(visibleTracks.length===1?" faixa":" faixas");
  updateSelectionBar();
  $("tracks").replaceChildren();
  let cursor=0;
  function more() {
    const chunk=visibleTracks.slice(cursor,cursor+60);
    cursor+=chunk.length;
    for(const t of chunk) {
      const row=node("article","row local-track");
      row.dataset.file=t.file;
      const summary=info(t.title,[t.artist||t.author,t.album,t.genre||t.category,t.kind].filter(Boolean).join(" · ")||"Biblioteca");
      if(t.analyzed) summary.append(node("div","musical",[t.bpm && "≈ "+t.bpm+" BPM",t.key].filter(Boolean).join(" · ")||"Análise salva"));
      if(duplicateGroups) summary.append(node("div","copy-path","Grupo "+duplicateGroups.get(t.file)+" · "+t.file));
      summary.title=t.file;
      if(selecting) {
        const check=node("input","pick");
        check.type="checkbox";
        check.checked=picked.has(t.file);
        check.setAttribute("aria-label","Selecionar "+t.title);
        check.onchange=()=>{
          if(check.checked) picked.add(t.file); else picked.delete(t.file);
          updateSelectionBar();
        };
        row.append(check);
      }
      const heart=button("♥",async()=>{
        heart.disabled=true;
        try {
          await collection(t.favorite?"unfavorite":"favorite",[t.file]);
          t.favorite=!t.favorite;
          heart.setAttribute("aria-pressed",String(t.favorite));
          if(pressed("favorites")) drawLibrary();
        } catch(err) { collectionMessage(err.message); }
        finally { heart.disabled=false; }
      },"heart");
      heart.setAttribute("aria-pressed",String(t.favorite));
      heart.setAttribute("aria-label","Favoritar "+t.title);
      const identity=button("",()=>play(t,visibleTracks),"identity");
      identity.append(trackImage(t),summary);
      row.append(identity,node("span","file-type",t.format),node("span","length",duration(t.duration)||"—"),
        button("▶ Ouvir",()=>play(t,visibleTracks),"chip track-action"));
      const edit=button("Editar",()=>editTrack(t),"link edit-track");
      edit.setAttribute("aria-label","Editar "+t.title);
      row.append(heart,edit);
      $("tracks").append(row);
    }
    if(cursor<visibleTracks.length) {
      const next=button("Mostrar mais",()=>{next.remove();more();});
      $("tracks").append(next);
    }
    updateNowPlaying();
  }
  more();
  if(!visibleTracks.length) $("tracks").append(node("div","empty",tracks.length?"Nenhuma faixa corresponde à busca.":"Nenhuma faixa na pasta da biblioteca."));
  $("count").textContent=visibleTracks.length+(visibleTracks.length===1?" faixa":" faixas");
}
async function loadTracks() {
  const number=++scanNumber;
  $("library-status").textContent="Atualizando biblioteca…";
  try {
    const data=await api("v2/library");
    if(number!==scanNumber) return;
    tracks=data.items;
    playlists=data.playlists||[];
    choices("playlist","Todas as playlists",playlists);
    choices("filter-key","Todas",tracks.map(t=>t.key));
    choices("filter-genre","Todos",tracks.map(genreOf));
    showBatch();
    const byPath=new Map(tracks.map(t=>[t.file,t]));
    playOrder=playOrder.map(t=>byPath.get(t.file)).filter(Boolean);
    $("library-status").textContent="";
    if(playingFile && !byPath.has(playingFile)) {
      stopLocal();
      $("library-status").textContent="A faixa em reprodução não está mais na biblioteca.";
    }
    const fmt=$("filter-format").value;
    const formats=[...new Set(tracks.map(t=>t.format))].sort();
    $("filter-format").replaceChildren(new Option("Todos os formatos",""),...formats.map(f=>new Option(f,f)));
    if(formats.includes(fmt)) $("filter-format").value=fmt;
    $("total").textContent=tracks.length;
    suggestions("genres","genre",["Psytrance","Techno","House","Hip-hop","Ambient"]);
    suggestions("kinds","kind",["Música","Sample","Voz","Loop","Efeito","Gravação","Referência"]);
    $("formats").textContent=new Set(tracks.map(t=>t.format)).size;
    $("recent").replaceChildren();
    for(const t of tracks.slice(0,4)) {
      const card=button("",()=>play(t),"card");
      card.dataset.file=t.file;
      const cover=node("span","cover");
      cover.append(trackImage(t));
      cover.append(node("span","tag",t.format),node("b","","▶"));
      card.append(cover,node("span","t",t.title),node("span","a",t.artist||t.category||"Biblioteca"));
      card.title=t.title;
      $("recent").append(card);
    }
    if (!tracks.length) $("recent").append(node("div","empty","Suas primeiras faixas vão aparecer aqui."));
    drawLibrary();
    return true;
  } catch(err) { if(number===scanNumber) $("library-status").textContent=$("recent").textContent=err.message; }
}
$("filter").oninput=drawLibrary;
$("filter-format").onchange=$("order").onchange=drawLibrary;
$("refresh").onclick=loadTracks;

function batchSummary(task) {
  const {processed=0,total=0,failed=0,skipped=0}=task.progress || {};
  const parts=["Analisadas: "+(processed-failed),"Já salvas: "+skipped,"Falhas: "+failed];
  if (total>processed) parts.push("Restantes: "+(total-processed));
  return parts.join(" · ");
}

let batchTask=null, batchBusy=false, batchTimer, batchError="";
function showBatch() {
  const task=batchTask, running=active(task), inQueue=location.hash==="#queue";
  const pending=tracks.some(t=>!t.analyzed);
  const action=$("batch-action"), progress=$("batch-progress"), errors=$("batch-errors");
  const {processed=0,total=0,failed=0,current=""}=task?.progress || {};
  const count=processed+" de "+total;
  $("batch").hidden=!batchError && !running && (inQueue ? !task || !pending : !tracks.length);
  action.disabled=batchBusy || task?.status==="canceling";
  action.hidden=!running && !pending;
  action.textContent=running ? "Cancelar" : (task && (task.status!=="succeeded" || failed) ? "Retomar análise" : "Analisar todas");
  progress.hidden=!running || !total;
  progress.max=total || 1;
  progress.value=processed;
  $("mini-batch").hidden=!running;
  $("mini-batch").textContent="Análise · "+(total ? count : "Preparando…");
  let status=pending ? "Análise da biblioteca" : "Tudo analisado";
  let detail=pending ? "Apenas as faixas pendentes da biblioteca inteira serão analisadas." : "Todas as faixas têm análise salva.";
  if (running) {
    status=task.status==="canceling" ? "Cancelando análise…" : total ? "Análise da biblioteca · "+count : "Conferindo análises salvas…";
    detail=(current ? current+" · " : "")+"Pode fechar a aba e manter o IMD aberto.";
  } else if (task && (inQueue || pending && (failed || task.status!=="succeeded"))) {
    status=({succeeded:"Análise concluída",canceled:"Análise cancelada",failed:"Análise falhou",interrupted:"Análise interrompida"})[task.status];
    detail=batchSummary(task);
  }
  $("batch-status").textContent=status+(failed && running ? " · Falhas: "+failed : "");
  $("batch-detail").textContent=batchError || detail;
  errors.hidden=!task?.logs.length || (!running && !pending);
  errors.querySelector("summary").textContent=failed ? "Ver falhas" : "Ver detalhes";
  if (!errors.hidden && errors.dataset.version!==task.id+":"+failed+":"+task.status) {
    errors.dataset.version=task.id+":"+failed+":"+task.status;
    errors.querySelector("ul").replaceChildren(...task.logs.map(line=>node("li","",line)));
  }
}

async function syncBatch(command=false) {
  clearTimeout(batchTimer);
  if (command) batchBusy=true;
  const previous=batchTask;
  const version=++batchVersion;
  showBatch();
  try {
    const path=command && active(previous) ? "tasks/"+previous.id+"/cancel" : "v2/batch";
    const {task}=await api(path,command ? {} : undefined);
    if (version!==batchVersion) return;
    batchError="";
    batchTask=task;
    if (task && !active(task) && (command || active(previous) || previous && previous.id!==task.id)) {
      loadTracks();
      if (location.hash==="#queue") historyList();
    }
  } catch(err) {
    if (version===batchVersion) batchError="Não foi possível atualizar a análise. "+err.message;
  } finally {
    if (version===batchVersion) {
      batchBusy=false;
      showBatch();
      batchTimer=setTimeout(()=>syncBatch(),active(batchTask) ? 1000 : 10000);
    }
  }
}
let batchVersion=0;
$("batch-action").onclick=()=>syncBatch(true);

let historyKind="", historyTasks=[], historyVersion=0;
function drawHistory() {
  const history=$("history");
  const expanded=new Set([...history.querySelectorAll("details[open]")].map(el=>el.dataset.id));
  history.replaceChildren();
  for (const t of historyTasks.filter(t=>!historyKind || t.kind===historyKind).slice(0,30)) {
    const batch=t.kind==="library_v2";
    const logs=t.logs || [];
    const row=node(logs.length ? "details" : "article","row history-entry");
    row.dataset.id=t.id;
    const date=new Date(t.started_at);
    const stamp=t.started_at && !isNaN(date) ? date.toLocaleString("pt-BR",{dateStyle:"short",timeStyle:"short"}) : "";
    const label=batch ? "Análise" : "Download";
    const status=batch
      ? ({succeeded:t.progress?.failed ? "Com falhas" : "Concluída",canceled:"Cancelada",failed:"Falhou",interrupted:"Interrompida"})[t.status] || t.status
      : statuses[t.status] || t.status;
    const header=node(logs.length ? "summary" : "div","history-title",label+" · "+status);
    header.append(node("time","",stamp));
    if (batch) header.append(node("span","history-stats",batchSummary(t)));
    if (!batch && t.progress?.title) header.append(node("span","history-song",t.progress.title));
    row.append(header);
    if (logs.length) {
      row.open=expanded.has(t.id);
      row.append(node("pre","",logs.join("\n")));
    }
    if (!batch && t.progress?.audio && ["failed","interrupted","canceled"].includes(t.status)) {
      const retry=button("Tentar novamente",()=>start(t.progress.audio,t.progress.title));
      if (needsLogin(t)) {
        retry.textContent="Conectar ao YouTube";
        retry.onclick=()=>connectYoutube({options:t.progress.audio,title:t.progress.title,id:t.id},retry,$("queue-message"));
      }
      if (logs.length) {
        const group=node("div","history-group");
        group.append(row,retry);
        history.append(group);
        continue;
      }
      row.append(retry);
    }
    history.append(row);
  }
  if (!history.childElementCount) history.append(node("div","empty","Nenhuma tarefa no histórico."));
}
async function historyList() {
  const version=++historyVersion;
  try {
    const data=await api("tasks");
    if (version!==historyVersion) return;
    historyTasks=data.tasks.filter(t=>["download","library_v2"].includes(t.kind) && !active(t) && t.status!=="queued");
    drawHistory();
  } catch(err) { if (version===historyVersion) $("history").textContent=err.message; }
}
const historyFilters=document.querySelectorAll("#history-filter button");
for (const filter of historyFilters) filter.onclick=()=>{
  historyKind=filter.dataset.kind;
  for (const button of historyFilters) button.setAttribute("aria-pressed",String(button===filter));
  drawHistory();
};
$("reload").onclick=()=>{
  historyList();
  if (!batchBusy) syncBatch();
  syncDownloads();
  loadTracks();
};
function showTransfer(title,status) {
  $("transfer").hidden=false;
  $("task-title").textContent=title;
  $("task-status").textContent=status;
  $("mini-task").textContent=status+" · "+title;
}
function needsLogin(t) {
  const logs=t.logs||[];
  return logs.slice(logs.findLastIndex(line=>line.includes("IMD_YT_RETRY"))+1).some(line=>
    /IMD_YT_LOGIN|sign in to confirm|login required|sign in to (?:watch|view)|cookie[s]? database|decrypt with DPAPI/i.test(line));
}
const requests=new Map();
function renderTask(t) {
  request=requests.get(t.id) || (t.progress?.audio ? {id:t.id,title:t.progress.title,options:t.progress.audio} : null);
  currentTask=t;
  const logs=t.logs||[];
  const lastRetry=logs.findLastIndex(line=>line.includes("IMD_YT_RETRY"));
  const partial=t.status==="succeeded" && t.progress?.failed>0;
  const login=(t.status==="failed" || partial) && request && needsLogin(t);
  const progress=logs.findLast(line=>line.includes("[download]") && line.includes("%"))?.match(/[\d.]+%/)?.[0];
  const title=t.progress?.title || request?.title || "Download";
  let status=statuses[t.status] || t.status;
  if (login) {
    status=logs.some(line=>/cookies are no longer valid/i.test(line))
      ? "Sua sessão do YouTube expirou. Entre de novo para continuar."
      : "Clique em Conectar, entre na janela extra do IMD e feche só essa janela para continuar. Seu Chrome pessoal fica aberto.";
  } else if (t.status==="failed") {
    status=logs.some(line=>/HTTP Error 404|video unavailable/i.test(line))
      ? "A faixa não está disponível neste link. Confira o endereço ou escolha outra versão."
      : "Não foi possível baixar. Confira os detalhes ou tente outro link.";
  }
  if (t.status==="running" && lastRetry>=0 && !progress) status="Tentando com a sessão salva…";
  if (t.status==="running" && progress) status+=" · "+progress;
  if (t.status==="succeeded" && !login) {
    const stats=t.progress || {};
    status=stats.existing && stats.audio ? "Já salvo na pasta de destino" : request?.rows && request.id===t.id
      ? `Lista concluída · Novas ${stats.new||0} · Já salvas ${(stats.existing||0)+(stats.history||0)} · Falhas ${stats.failed||0}`
      : logs.findLast(line=>line.includes("Áudio salvo:")) || "Download concluído";
  }
  showTransfer(title,status);
  $("transfer").classList.toggle("failed",t.status==="failed" || partial);
  $("cancel").hidden=!active(t);
  $("connect").hidden=!login;
  $("logs").textContent=logs.join("\n");
  $("download-progress").hidden=!active(t);
  if (progress) $("download-progress").value=parseFloat(progress);
  else $("download-progress").removeAttribute("value");
  if (active(t)) {
    $("queue-link").hidden=false;
    $("queue-link").textContent="Ver fila · Pode fechar a aba e manter o IMD aberto";
  } else $("queue-link").hidden=true;
}
let queueVersion=0, lastFinished, waitingIds="";
async function changeQueue(change) {
  $("queue-pause").disabled=true;
  $("notify-download").disabled=true;
  try {
    await api("v2/queue",change);
    $("queue-message").textContent="";
    if ("notifications" in change) $("notify-status").textContent=change.notifications ? "Avisos ativados. Confira as permissões de notificação do Windows." : "Avisos desativados.";
  } catch(err) {
    $("notifications" in change ? "notify-status" : "queue-message").textContent=err.message;
  } finally {
    $("notify-download").disabled=false;
    await syncDownloads();
  }
}
$("queue-pause").onclick=()=>changeQueue({paused:!queuePaused});
$("notify-download").onchange=e=>changeQueue({notifications:e.target.checked});
function drawWaiting(waiting,current) {
  $("queue-pause").disabled=false;
  $("queue-pause").textContent=queuePaused ? "Retomar fila" : "Pausar fila";
  $("queue-pause").classList.toggle("resume",queuePaused);
  $("queue-state").textContent=queuePaused ? "Fila pausada" : "Downloads";
  $("queue-hint").textContent=queuePaused ? (current ? "A faixa atual vai terminar. As próximas aguardam." : "Os downloads aguardam sua confirmação.") :
    waiting.length>1 ? "Arraste ou use as setas para mudar a ordem." : "Uma música por vez, mesmo com a aba fechada.";
  if (!queuePaused && !current && !currentTask) $("mini-task").textContent="Sem downloads ativos";
  if (queuePaused && !current) {
    $("mini-task").textContent="Fila pausada";
    $("transfer").hidden=true;
    currentTask=null;
  }
  $("waiting").hidden=!waiting.length;
  if (waiting.length) {
    $("waiting-count").textContent="Aguardando · "+waiting.length;
    $("mini-task").textContent+=" · Na fila: "+waiting.length;
    $("queue-link").textContent=location.hash==="#queue" ? "Pode fechar a aba e manter o IMD aberto" : "Ver fila ("+waiting.length+" aguardando) · Pode fechar a aba";
  }
  const ids=waiting.map(t=>t.id).join();
  if (ids===waitingIds) return;
  waitingIds=ids;
  $("waiting-list").replaceChildren();
  function move(from,to) {
    if (from===to || from<0 || to<0 || to>=waiting.length) return;
    const order=waiting.map(t=>t.id);
    order.splice(to,0,order.splice(from,1)[0]);
    changeQueue({order});
  }
  waiting.forEach((t,i)=>{
    const row=node("article","row");
    const remove=button("Remover",async()=>{
      remove.disabled=true;
      try {
        await api("tasks/"+t.id+"/cancel",{queued_only:true});
      } catch(err) { $("queue-message").textContent=err.message; }
      finally { remove.disabled=false; syncDownloads(); }
    });
    remove.setAttribute("aria-label","Remover "+t.progress.title+" da fila");
    row.append(node("span","wait-number",String(i+1)),info(t.progress.title,t.progress.format));
    if (waiting.length>1) {
      row.draggable=true;
      row.ondragstart=e=>{
        e.dataTransfer.effectAllowed="move";
        e.dataTransfer.setData("application/x-imd-task",t.id);
      };
      row.ondragover=e=>{e.preventDefault();row.classList.add("drop-target");};
      row.ondragleave=()=>row.classList.remove("drop-target");
      row.ondrop=e=>{
        e.preventDefault();
        row.classList.remove("drop-target");
        const id=e.dataTransfer.getData("application/x-imd-task");
        move(waiting.findIndex(item=>item.id===id),i);
      };
      for (const step of [-1,1]) {
        const arrow=button(step<0?"↑":"↓",()=>move(i,i+step),"move-track");
        arrow.disabled=!waiting[i+step];
        arrow.setAttribute("aria-label",(step<0?"Subir ":"Descer ")+t.progress.title);
        row.append(arrow);
      }
    }
    row.append(remove);
    $("waiting-list").append(row);
  });
}
async function syncDownloads() {
  clearTimeout(polling);
  const version=++queueVersion;
  try {
    const {current,waiting,last,paused,windows,notifications}=await api("v2/downloads");
    if (version!==queueVersion) return;
    queuePaused=paused;
    $("notification-box").hidden=!windows;
    $("notify-download").checked=notifications;
    const changed=last!==lastFinished && lastFinished!==undefined;
    if (current) renderTask(current);
    else if (last && (changed || active(currentTask) || requests.has(last))) {
      const {task}=await api("tasks/"+last);
      if (version!==queueVersion) return;
      renderTask(task);
    }
    if (changed || (last && requests.has(last))) {
      loadTracks();
      if (location.hash==="#queue") historyList();
    }
    lastFinished=last;
    for (const id of requests.keys()) {
      if (id!==current?.id && !waiting.some(t=>t.id===id)) requests.delete(id);
    }
    drawWaiting(waiting,current);
    updateAction();
    document.querySelectorAll("#matches .go").forEach(el=>el.textContent=downloadLabel());
    $("save-video").textContent=current || paused ? "Adicionar à fila" : "Baixar este áudio";
    updateSelection();
  } catch {
    $("mini-task").textContent="Reconectando ao IMD…";
  } finally {
    if (version===queueVersion) polling=setTimeout(syncDownloads,active(currentTask) ? 1100 : 6000);
  }
}
let submissions=Promise.resolve();
function start(options,title,rows) {
  const notify=text=>{
    if (location.hash==="#queue") $("queue-message").textContent=text;
    else if (rows) $("list-msg").textContent=text;
    else message(text);
  };
  notify("Adicionando à fila…");
  submissions=submissions.then(async()=>{
    try {
      const {task,duplicate,existing}=await api("v2/downloads",{options,title,rows});
      if (existing) {
        notify("Já está na pasta de destino · "+existing);
        loadTracks();
        return;
      }
      requests.set(task.id,{options,title,rows,id:task.id});
      notify((duplicate ? "Já está na fila" : task.status==="queued" ? (queuePaused ? "Fila pausada · Retome na Fila" : "Na fila") : "Download iniciado")+" · "+task.progress.title);
      if (!duplicate && options.audio_url && $("q").value.trim()===title) {
        $("q").value="";
        $("filename").value="";
      }
      syncDownloads();
    } catch(err) { notify(err.message); }
  });
  return submissions;
}
function download(url,provider,title) {
  start({audio_url:url,audio_provider:provider,audio_format:$("format").value.toLowerCase(),
    audio_destination:$("dest").value.trim(),audio_genre:$("genre").value.trim(),
    audio_name:$("filename").value.trim()},title);
}
$("cancel").onclick=async()=>{
  try { await api("tasks/"+currentTask.id+"/cancel",{}); await syncDownloads(); }
  catch(err){ $("task-status").textContent=err.message; }
};
$("connect").onclick=()=>connectYoutube(request,$("connect"),$("task-status"));
async function connectYoutube(retry,control,output) {
  const action=(path,ticket="")=>api("youtube/"+path,{},{"X-IMD-Action":"connect-youtube","X-IMD-Window":ticket});
  control.disabled=true;
  try {
    const {ticket}=await action("connect-chrome");
    output.textContent="Entre nesta janela extra e feche-a quando terminar. O IMD salva a sessão e tenta o download de novo depois que ela fechar; seu Chrome pessoal continua aberto.";
    for(let attempt=0; attempt<500; attempt++) {
      await new Promise(resolve=>setTimeout(resolve,1200));
      if (!(await action("window",ticket)).closed) continue;
      const {config:next}=await api("config");
      next.ytdlp.cookies_from_browser="imd-chrome";
      await api("config",{config:next});
      if (retry) {
        if (retry.rows && (currentTask.progress?.new || currentTask.progress?.existing || currentTask.progress?.history)) {
          $("connect").hidden=true;
          output.textContent="Sessão salva. Selecione apenas as faixas que faltam e inicie de novo.";
        } else await start(retry.options,retry.title,retry.rows);
      }
      return;
    }
    throw Error("Tempo esgotado. Conecte novamente para continuar.");
  } catch(err){ output.textContent=err.message; }
  finally { control.disabled=false; }
};
async function init() {
  navigate();
  if (!batchVersion) syncBatch();
  if (!queueVersion) syncDownloads();
  try {
    config=(await api("config")).config;
    let saved;
    try {saved=JSON.parse(localStorage.getItem("imd-v2")||"{}");}catch{}
    defaults(saved||{});
    initAlpha7Settings();
    if(location.hash!=="#library") loadTracks();
  } catch {message("Não foi possível carregar o IMD. Confira se o servidor está rodando.");}
}
init();

let listVersion=0;
let listChoices=[];
const listMessage=text=>$("list-msg").textContent=text;
function resetList() {
  listVersion++;
  listChoices=[];
  $("list-review").hidden=true;
  $("list-rows").replaceChildren();
  listMessage("");
}
function updateSelection() {
  const count=listChoices.filter(item=>item.check.checked).length;
  $("check-all").checked=count>0 && count===listChoices.length;
  $("check-all").indeterminate=count>0 && count<listChoices.length;
  $("start-list").disabled=!count;
  $("start-list").textContent=count ? (queuePaused || active(currentTask) ? "Adicionar à fila (" : "Baixar selecionadas (")+count+")" : "Selecione uma faixa";
}
function reviewList(rows,name) {
  const seen=new Set();
  const fragment=document.createDocumentFragment();
  let duplicates=0;
  rows.forEach(({artist,title,genre,spotify_url:url},index)=>{
    const valid=url ? /^https:\/\/open\.spotify\.com\/(?:intl-[a-z]{2}\/)?(?:track|album|playlist|artist)\/[A-Za-z0-9]{22}\/?(?:\?.*)?$/i.test(url)
                    : !!title && !/^https?:\/\//i.test(title);
    const key=url ? url.split("?")[0] : JSON.stringify([artist,title]).toLowerCase();
    const duplicate=valid && seen.has(key);
    if(valid) seen.add(key);
    if(duplicate) duplicates++;
    const label=node("label","row"+(valid?"":" invalid"));
    const check=node("input","");
    check.type="checkbox";
    check.disabled=!valid;
    check.checked=valid && !duplicate;
    const description=info(title||url||"Sem título",[artist,genre,url?"Spotify":""].filter(Boolean).join(" · "));
    if (duplicate || !valid) description.append(node("span","warning",duplicate?"Repetida · desmarcada":url?"Confira o link do Spotify.":"Use um título ou link do Spotify."));
    label.append(check,node("small","none",index+1),description);
    fragment.append(label);
    if(valid) listChoices.push({check,row:{Artista:artist,Musica:title,Genero:genre,Spotify:url}});
  });
  if(!listChoices.length) return listMessage("Nenhuma faixa reconhecida. Confira o cabeçalho Música ou use o modelo CSV.");
  $("list-name").textContent=name;
  $("list-rows").replaceChildren(fragment);
  $("list-review").hidden=false;
  const skipped=rows.length-listChoices.length;
  listMessage([rows.length+" linha(s)",duplicates && duplicates+" repetida(s)",skipped && skipped+" inválida(s)"].filter(Boolean).join(" · "));
  updateSelection();
  document.querySelector(".list-output").scrollIntoView({block:"start"});
}
async function previewList(file,url,pasted=false) {
  resetList();
  const version=listVersion;
  listMessage("Lendo a lista…");
  try {
    let data;
    if(file) {
      $("sheet-link").value="";
      if(!/\.(txt|csv|xlsx)$/i.test(file.name)) throw Error("Escolha um arquivo TXT, CSV ou XLSX.");
      if(file.size>=25*1024*1024) throw Error("Use um arquivo menor que 25 MB.");
      const body=new FormData();
      body.append("file",file);
      const response=await fetch("/api/v2/list",{method:"POST",body});
      data=await response.json();
      if(!response.ok || !data.ok) throw Error(data.error || "Confira o arquivo selecionado.");
    } else data=await api("v2/list",{url});
    if(version===listVersion) reviewList(data.rows,pasted?"Lista colada":file?.name||"Google Sheets");
  } catch(err) { if(version===listVersion) listMessage(err.message); }
}
$("list-rows").onchange=updateSelection;
$("check-all").onchange=()=>{
  for(const {check} of listChoices) check.checked=$("check-all").checked;
  updateSelection();
};
$("start-list").onclick=()=>{
  const rows=listChoices.filter(item=>item.check.checked).map(item=>item.row);
  const options={tagmusic:false,list_format:$("list-format").value.toLowerCase(),list_destination:$("list-dest").value.trim()};
  if(rows.length) start(options,"Lista · "+rows.length+" selecionada(s) · "+$("list-format").value,rows);
};
$("remove-list").onclick=()=>{resetList();$("sheet-link").value="";$("paste-text").value="";};
$("paste-text").oninput=resetList;
$("paste-form").onsubmit=e=>{
  e.preventDefault();
  const text=$("paste-text").value.trim();
  if(!text) return listMessage("Cole pelo menos uma música.");
  previewList(new File([text],"lista.txt",{type:"text/plain"}),null,true);
};
$("sheet-link").oninput=resetList;
$("sheet-form").onsubmit=e=>{e.preventDefault();previewList(null,$("sheet-link").value.trim());};
$("drop-list").onclick=()=>$("list-file").click();
$("list-file").onchange=e=>{
  const file=e.target.files[0];
  if(file) previewList(file);
  e.target.value="";
};
$("drop-list").ondragover=e=>{e.preventDefault();$("drop-list").classList.add("drag");};
$("drop-list").ondragleave=()=>$("drop-list").classList.remove("drag");
$("drop-list").ondrop=e=>{
  e.preventDefault();
  $("drop-list").classList.remove("drag");
  const files=e.dataTransfer.files;
  if(files.length!==1) return listMessage("Arraste um arquivo por vez.");
  previewList(files[0]);
};

const wave=$("wave");

wave.onpointerdown=e=>{wave.setPointerCapture(e.pointerId);seek(e);};
wave.onpointermove=e=>{if(wave.hasPointerCapture(e.pointerId)) seek(e);};
wave.onkeydown=e=>{
  if(!Number.isFinite(audio.duration)) return;
  const to={ArrowLeft:audio.currentTime-5,ArrowRight:audio.currentTime+5,Home:0,End:audio.duration};
  if(Object.hasOwn(to,e.key)){
    e.preventDefault();
    audio.currentTime=Math.max(0,Math.min(audio.duration,to[e.key]));
  }
};

const editForm=$("edit-form");
let collectionEdit;
function openCollection(action,files,plan) {
  collectionEdit={action,files,plan,playlist:$("playlist").value};
  const box=$("collection-content"), submit=$("collection-submit");
  $("collection-error").textContent="";
  box.replaceChildren();
  box.classList.toggle("move-plan",action==="organize");
  submit.disabled=false;
  submit.textContent="Salvar";
  if(action==="rename" || action==="delete") {
    const name=$("playlist").value;
    $("collection-title").textContent=action==="delete"?"Excluir playlist?":"Renomear playlist";
    $("collection-note").textContent=action==="delete"?"Excluir “"+name+"” da biblioteca? Os arquivos de áudio serão mantidos.":name;
    if(action==="delete") submit.textContent="Excluir playlist";
    else {
      const label=node("label","","Novo nome");
      const input=node("input","");
      input.name="replacement";
      input.value=name;
      input.required=true;
      input.maxLength=80;
      label.append(input);
      box.append(label);
    }
  } else if(action==="add") {
    $("collection-title").textContent="Adicionar à playlist";
    $("collection-note").textContent="Escolha uma playlist ou digite um nome para criar uma.";
    const label=node("label","","Playlist");
    const input=node("input","");
    input.name="name";
    input.required=true;
    input.maxLength=80;
    input.setAttribute("list","playlist-names");
    const names=node("datalist","");
    names.id="playlist-names";
    names.append(...playlists.map(n=>new Option(n,n)));
    label.append(input,names);
    box.append(label);
  } else if(action==="edit") {
    $("collection-title").textContent="Editar "+files.length+(files.length===1?" faixa":" faixas");
    $("collection-note").textContent="Campos vazios mantêm os dados atuais. As alterações ficam no IMD.";
    for(const label of editForm.querySelectorAll(".edit-grid label")) {
      if(label.querySelector("input").name!=="title") {
        const clone=label.cloneNode(true);
        clone.querySelector("input").value="";
        box.append(clone);
      }
    }
  } else {
    const moves=plan.filter(p=>p.to);
    $("collection-title").textContent="Organizar por estilo";
    $("collection-note").textContent="Os arquivos serão movidos no disco. Links em projetos do Ableton podem precisar ser atualizados.";
    for(const p of plan) box.append(node("div","",p.file+(p.to?" → "+p.to:" · "+p.reason)));
    submit.textContent="Mover "+moves.length+(moves.length===1?" arquivo":" arquivos");
    submit.disabled=!moves.length;
  }
  $("collection-dialog").showModal();
}
$("collection-close").onclick=$("collection-cancel").onclick=()=>$("collection-dialog").close();
$("rename-list").onclick=()=>openCollection("rename",[]);
$("delete-list").onclick=()=>openCollection("delete",[]);
$("add-playlist").onclick=()=>openCollection("add",[...picked]);
$("bulk-edit").onclick=()=>openCollection("edit",[...picked]);
$("edit-playlist").onclick=()=>{ $("editor").close(); openCollection("add",[editing.file]); };
$("reveal").onclick=async()=>{
  try { await collection("reveal",[editing.file]); }
  catch(err){ $("edit-error").textContent=err.message; }
};
$("remove-playlist").onclick=async()=>{
  try {
    await collection("remove",[...picked],{name:$("playlist").value});
    setSelecting(false);
    await loadTracks();
  } catch(err){ collectionMessage(err.message); }
};
$("organize").onclick=async()=>{
  const files=[...picked];
  try {
    const {plan}=await collection("organize",files);
    openCollection("organize",files,plan);
  } catch(err){ collectionMessage(err.message); }
};
$("collection-form").onsubmit=async event=>{
  event.preventDefault();
  const {action,files,plan,playlist}=collectionEdit;
  const fields=Object.fromEntries([...new FormData(event.target)].filter(([,v])=>v.trim()));
  $("collection-submit").disabled=true;
  try {
    if(plan?.some(p=>p.to && p.file===playingFile)) stopLocal();
    const result=await collection(action,files,{fields,name:fields.name||playlist,replacement:fields.replacement,confirmed:plan});
    $("collection-dialog").close();
    if(plan) {
      duplicateGroups=null;
      $("duplicates").setAttribute("aria-pressed","false");
    }
    setSelecting(false);
    await loadTracks();
    if(action==="rename") {
      $("playlist").value=fields.replacement.trim();
      drawLibrary();
    }
    if(action==="delete" || action==="rename") return collectionMessage(action==="delete"?"Playlist excluída.":"Playlist renomeada.");
    collectionMessage(plan ? ["Arquivos movidos: "+result.moved.length,...result.errors].join(" · ") :
      action==="add" ? "Playlist atualizada · "+fields.name : "Dados atualizados em "+files.length+(files.length===1?" faixa.":" faixas."));
  } catch(err) { $("collection-error").textContent=err.message; }
  finally { $("collection-submit").disabled=false; }
};
let editing;
function suggestions(id,field,defaults) {
  const all=new Set([...tracks.map(t=>t[field]).filter(Boolean),...defaults]);
  $(id).replaceChildren(...Array.from(all,v=>new Option(v,v)));
}
function fillEditor(fields) {
  for(const input of editForm.querySelectorAll("input")) input.value=fields[input.name]||"";
}
function editTrack(track) {
  editing=track;
  $("edit-path").textContent=track.file;
  $("edit-error").textContent="";
  fillEditor(track);
  $("editor").showModal();
}
$("edit-close").onclick=()=>$("editor").close();
$("restore-tags").onclick=()=>fillEditor(editing.original);
editForm.onsubmit=async event=>{
  event.preventDefault();
  const track=editing, fields={};
  for(const [key,value] of new FormData(editForm)){
    if(value.trim()!==track.original[key]) fields[key]=value.trim();
  }
  const submit=editForm.querySelector(".go");
  submit.disabled=true;
  try {
    await api("v2/metadata",{file:track.file,fields});
    $("editor").close();
    await loadTracks();
    const saved=tracks.find(t=>t.file===track.file);
    if(saved && playingFile===saved.file) {
      $("playing").textContent=saved.title;
      $("playing-info").textContent=[saved.artist||saved.author,saved.format,saved.genre||saved.category].filter(Boolean).join(" · ");
      const name=$("metrics").querySelector("p");
      if(name) name.textContent=saved.title;
    }
  } catch(err){ $("edit-error").textContent=err.message; }
  finally { submit.disabled=false; }
};

const brandOptions = document.querySelectorAll('.brands input');
function applyBrand(option) {
  option.checked = true;
  document.querySelectorAll(".brand-icon").forEach(img => {
    img.src = option.nextElementSibling.src;
  });
}
let savedBrand;
try { savedBrand = localStorage.getItem("imd-v2-brand"); } catch {}
for (const option of brandOptions) {
  if (option.value === savedBrand) applyBrand(option);
  option.onchange = () => {
    applyBrand(option);
    try { localStorage.setItem("imd-v2-brand", option.value); } catch {}
  };
}

const CAMELOT={"C maior":"8B","C# maior":"3B","D maior":"10B","D# maior":"5B","E maior":"12B","F maior":"7B","F# maior":"2B","G maior":"9B","G# maior":"4B","A maior":"11B","A# maior":"6B","B maior":"1B","C menor":"5A","C# menor":"12A","D menor":"7A","D# menor":"2A","E menor":"9A","F menor":"4A","F# menor":"11A","G menor":"6A","G# menor":"1A","A menor":"8A","A# menor":"3A","B menor":"10A"};
function displayKey(value){return !value?"Indefinida":$("key-mode").value==="camelot"?CAMELOT[value]||value:value}
function refreshKeyLabels(){
 document.querySelectorAll(".key-value").forEach(el=>el.textContent=displayKey(el.dataset.key));
 const facts=$("music-facts"),key=facts.dataset.key;
 facts.textContent=[facts.dataset.bpm,key?displayKey(key):""].filter(Boolean).join(" · ")||"Forma de onda";
 $("analysis-key-mode").textContent=$("key-mode").value==="camelot"?"Exibir nota musical":"Exibir Camelot";
 $("wheel-open").hidden=!key;$("wheel-open").textContent=key?"Roda · "+displayKey(key)+" ↗":"";
}
function renderWheel(value){
 const svg=$("camelot-wheel"),ns="http://www.w3.org/2000/svg";svg.replaceChildren();
 const names=["C","G","D","A","E","B","F#","C#","G#","D#","A#","F"],major=[8,9,10,11,12,1,2,3,4,5,6,7],minor=[5,6,7,8,9,10,11,12,1,2,3,4];
 function sector(a,b,r1,r2){const pt=(t,r)=>[200+Math.sin(t)*r,200-Math.cos(t)*r],p=pt(a,r2),q=pt(b,r2),r=pt(b,r1),s=pt(a,r1);return "M"+p+" A"+r2+","+r2+" 0 0 1 "+q+" L"+r+" A"+r1+","+r1+" 0 0 0 "+s+" Z"}
 for(let i=0;i<24;i++){
  const outer=i<12,n=outer?names[i]:names[i-12],code=String(outer?minor[i]:major[i-12])+(outer?"A":"B"),note=n+(outer?" menor":" maior"),a=(i%12)*Math.PI/6,b=a+Math.PI/6,path=document.createElementNS(ns,"path");
  path.setAttribute("d",sector(a,b,outer?119:49,outer?188:113));path.setAttribute("fill",note===value?"#ff633c":outer?"#663b36":"#322d3b");path.setAttribute("stroke","#17151c");path.setAttribute("stroke-width","3");path.setAttribute("aria-label",note+" · "+code);
  if(note===value)path.classList.add("selected");
  const text=document.createElementNS(ns,"text"),mid=(a+b)/2,radius=outer?150:83;
  text.setAttribute("x",200+Math.sin(mid)*radius);text.setAttribute("y",204-Math.cos(mid)*radius);text.setAttribute("text-anchor","middle");text.setAttribute("class","wheel-label");text.textContent=code;svg.append(path,text)
 }
 const center=document.createElementNS(ns,"text");center.setAttribute("x","200");center.setAttribute("y","204");center.setAttribute("text-anchor","middle");center.setAttribute("class","wheel-center");center.textContent=value?displayKey(value):"—";svg.append(center);
 $("wheel-current").textContent=value?"Faixa selecionada · "+value+" · "+(CAMELOT[value]||""):"A tonalidade desta faixa está indefinida."
}
$("key-mode").value=localStorage.getItem("imd-key-mode")==="camelot"?"camelot":"normal";
$("key-mode").onchange=()=>{try{localStorage.setItem("imd-key-mode",$("key-mode").value)}catch{}refreshKeyLabels();if($("quality").open)updateQuality()};
$("analysis-key-mode").onclick=()=>{$("key-mode").value=$("key-mode").value==="normal"?"camelot":"normal";$("key-mode").dispatchEvent(new Event("change"))};
function openKeyWheel(){renderWheel($("music-facts").dataset.key||"");$("key-wheel").showModal()}
$("wheel-open").onclick=$("open-wheel").onclick=openKeyWheel;$("wheel-close").onclick=()=>$("key-wheel").close();

let peaks=[],pointA=null,pointB=null,loopEnabled=false,zoom=1,zoomCenter=.5,clipBusy=false;
function resetClip(){pointA=pointB=null;loopEnabled=false;zoom=1;zoomCenter=.5;$("loop-toggle").setAttribute("aria-pressed","false");$("loop-toggle").textContent="Repetir A–B";syncClipTools();paintWave()}
function syncClipTools(){
 const valid=Number.isFinite(pointA)&&Number.isFinite(pointB)&&pointB>pointA;
 $("wave-tools").hidden=$("wave-panel").hidden;
 $("mark-a").textContent=pointA==null?"Marcar A":"A · "+duration(pointA);
 $("mark-b").textContent=pointB==null?"Marcar B":"B · "+duration(pointB);
 $("loop-range").textContent=valid?duration(pointA)+" → "+duration(pointB):pointA!=null?"Marque B depois de A":"Marque início e fim";
 $("loop-toggle").disabled=!valid;$("export-clip").disabled=!valid||clipBusy;
 $("export-clip").textContent=clipBusy?"Exportando WAV…":"Exportar trecho WAV";
 $("zoom-out").disabled=zoom<=1;$("wave").setAttribute("aria-label","Forma de onda com zoom "+zoom+"x")
}
$("mark-a").onclick=()=>{pointA=audio.currentTime;pointB=null;loopEnabled=false;$("loop-toggle").setAttribute("aria-pressed","false");syncClipTools();paintWave()};
$("mark-b").onclick=()=>{if(pointA==null){$("clip-status").textContent="Marque o ponto A primeiro.";return}if(audio.currentTime<=pointA){$("clip-status").textContent="O ponto B precisa estar depois do ponto A.";return}pointB=audio.currentTime;syncClipTools();paintWave()};
$("loop-toggle").onclick=()=>{loopEnabled=!loopEnabled;$("loop-toggle").setAttribute("aria-pressed",String(loopEnabled));$("loop-toggle").textContent=loopEnabled?"Parar repetição":"Repetir A–B";if(loopEnabled&&audio.currentTime>=pointB)audio.currentTime=pointA;if(loopEnabled)audio.play().catch(()=>{})};
$("zoom-in").onclick=()=>{zoom=Math.min(16,zoom*2);zoomCenter=Number.isFinite(audio.duration)?audio.currentTime/audio.duration:zoomCenter;paintWave();syncClipTools()};
$("zoom-out").onclick=()=>{zoom=Math.max(1,zoom/2);paintWave();syncClipTools()};
$("export-clip").onclick=async()=>{
 if(!Number.isFinite(pointA)||!Number.isFinite(pointB)||pointB<=pointA)return;
 clipBusy=true;syncClipTools();$("clip-status").textContent="";$("show-clip").hidden=true;
 try{
  const {name,file}=await api("v2/clip/export",{file:playingFile,start:pointA,end:pointB});
  $("clip-status").textContent="WAV salvo em Exports · "+name;
  $("show-clip").hidden=false;
  $("show-clip").onclick=()=>collection("reveal",[file]).catch(err=>{$("clip-status").textContent=err.message})
 }catch(err){$("clip-status").textContent=err.message}
 finally{clipBusy=false;syncClipTools()}
};
$("playback-speed").onchange=()=>{audio.playbackRate=Number($("playback-speed").value)};
function showWave(report){
 peaks=report.waveform||[];$("wave-panel").hidden=!peaks.length;
 $("music-facts").dataset.bpm=report.bpm?"≈ "+report.bpm+" BPM":"";
 $("music-facts").dataset.key=report.key||"";refreshKeyLabels();$("music-facts").title="BPM e tonalidade estimados";
 syncClipTools();paintWave()
}
function paintWave(){
 if($("wave-panel").hidden||!peaks.length||!wave.clientWidth)return;
 const width=wave.clientWidth,height=wave.clientHeight,scale=window.devicePixelRatio||1;
 if(wave.width!==Math.round(width*scale)||wave.height!==Math.round(height*scale)){wave.width=Math.round(width*scale);wave.height=Math.round(height*scale)}
 const ctx=wave.getContext("2d");ctx.setTransform(scale,0,0,scale,0,0);ctx.clearRect(0,0,width,height);
 const ratio=audio.duration?audio.currentTime/audio.duration:0;
 if(zoom===1)zoomCenter=ratio;
 const span=1/zoom,viewStart=Math.max(0,Math.min(1-span,zoomCenter-span/2)),viewEnd=viewStart+span,bars=Math.max(1,Math.floor(width/3));
 const markX=value=>((value/audio.duration-viewStart)/span)*width;
 if(pointA!=null&&pointB!=null&&pointB>pointA){const ax=markX(pointA),bx=markX(pointB);ctx.fillStyle="rgba(255,99,60,.12)";ctx.fillRect(ax,0,bx-ax,height);ctx.strokeStyle="#ff7957";ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(ax,0);ctx.lineTo(ax,height);ctx.moveTo(bx,0);ctx.lineTo(bx,height);ctx.stroke()}
 for(let i=0;i<bars;i++){const start=Math.max(0,Math.floor((viewStart+i*span/bars)*peaks.length)),end=Math.min(peaks.length,Math.max(start+1,Math.floor((viewStart+(i+1)*span/bars)*peaks.length)));let high=0;for(let j=start;j<end;j++)high=Math.max(high,peaks[j]);const size=Math.max(2,high*(height-4)/255);ctx.fillStyle=i/bars<(ratio-viewStart)/span?"#ff7957":"#8c859f";ctx.fillRect(i*3,(height-size)/2,2,size)}
 const playX=((ratio-viewStart)/span)*(width-2);if(playX>=0&&playX<=width){ctx.fillStyle="#ffeadf";ctx.fillRect(Math.round(playX),0,2,height)}
 const time=duration(audio.currentTime)||"0:00";wave.setAttribute("aria-valuenow",Math.round(ratio*100));wave.setAttribute("aria-valuetext",time);wave.dataset.viewStart=String(viewStart);wave.dataset.viewSpan=String(span);$("wave-time").textContent=time
}
new ResizeObserver(paintWave).observe(wave);
audio.addEventListener("timeupdate",()=>{if(loopEnabled&&Number.isFinite(pointB)&&audio.currentTime>=pointB)audio.currentTime=pointA;paintWave()});
function seek(event){if(!Number.isFinite(audio.duration))return;const rect=wave.getBoundingClientRect(),start=Number(wave.dataset.viewStart)||0,span=Number(wave.dataset.viewSpan)||1;audio.currentTime=audio.duration*Math.max(0,Math.min(1,start+((event.clientX-rect.left)/rect.width)*span));paintWave()}
wave.onpointerdown=e=>{wave.setPointerCapture(e.pointerId);seek(e)};
wave.onpointermove=e=>{if(wave.hasPointerCapture(e.pointerId))seek(e)};
wave.onkeydown=e=>{if(!Number.isFinite(audio.duration))return;const to={ArrowLeft:audio.currentTime-5,ArrowRight:audio.currentTime+5,Home:0,End:audio.duration};if(Object.hasOwn(to,e.key)){e.preventDefault();audio.currentTime=Math.max(0,Math.min(audio.duration,to[e.key]))}};


let conversionTimer;
const presetValues={voice:{format:"WAV",genre:"Voz"},sample:{format:"WAV",genre:"Sample"},music:{format:"MP3",genre:"Música"}};
async function saveApplicationConfig(next,notice){
 $("save-settings").disabled=true;
 try{
  const result=await api("config",{config:next});
  if(result.config)config=result.config;
  $("settings-message").textContent=notice;
  return true
 }catch(err){$("settings-message").textContent=err.message;return false}
 finally{$("save-settings").disabled=false}
}
async function initAlpha7Settings(){
 $("settings-music-dir").value=displayPath(config.paths.music_dir);
 $("settings-format").value=String(config.audio?.format||"mp3").toUpperCase();
 $("conversion-folder").value=displayPath(config.conversion?.music_dir||config.paths.music_dir);
 $("conversion-delete").checked=!!config.conversion?.delete_source;
 const types=["MP3","M4A","WAV","FLAC","OGG","OPUS","AAC"];
 for(const id of ["conversion-source","conversion-target"])
  $(id).replaceChildren(...types.map(f=>new Option(f,f.toLowerCase())));
 $("conversion-source").value=String(config.conversion?.source_format||"m4a").toLowerCase();
 $("conversion-target").value=String(config.conversion?.destination_format||"mp3").toLowerCase();
 await updateYoutubeSession();
 await syncConversion();
 pollConversion();
}
async function chooseFolder(initial, onSelected){
 const result=await api("folder/choose",{initial});
 if(result.path)await onSelected(result.path);
}
$("choose-dest").onclick=async()=>{
 const button=$("choose-dest");button.disabled=true;
 try{await chooseFolder($("dest").value||$("dest").placeholder,async path=>{$("dest").value=path;preferences(true)})}
 catch(err){message(err.message)}finally{button.disabled=false}
};
$("choose-music-dir").onclick=async()=>{
 const button=$("choose-music-dir");button.disabled=true;
 try{await chooseFolder($("settings-music-dir").value,async path=>{$("settings-music-dir").value=path;await saveDefaultSettings()})}
 catch(err){$("settings-message").textContent=err.message}finally{button.disabled=false}
};
$("choose-conversion-folder").onclick=async()=>{
 const button=$("choose-conversion-folder");button.disabled=true;
 try{await chooseFolder($("conversion-folder").value,async path=>{$("conversion-folder").value=path;await saveConversionSettings()})}
 catch(err){$("conversion-status").textContent=err.message}finally{button.disabled=false}
};
async function saveDefaultSettings(){
 const folder=$("settings-music-dir").value.trim();
 if(!folder)return $("settings-message").textContent="Informe a pasta.";
 const next=structuredClone(config);
 next.paths.music_dir=folder;
 next.audio.format=$("settings-format").value.toLowerCase();
 if(await saveApplicationConfig(next,"Preferências salvas no IMD.")){
  const shown=displayPath(folder);
  $("dest").value="";$("dest").placeholder=shown;$("list-dest").value="";$("list-dest").placeholder=shown;
  $("root").textContent=shown;preferences(true);loadTracks()
 }
}
$("save-settings").onclick=async()=>{
 await saveDefaultSettings();
};
document.querySelectorAll("[data-preset]").forEach(el=>el.onclick=()=>{
 const choice=presetValues[el.dataset.preset];
 $("format").value=choice.format;$("genre").value=choice.genre;
 preferences(true);location.hash="download";setProvider(null);
 $("msg").textContent="Preset "+el.querySelector("b").textContent+" aplicado."
});
async function saveConversionSettings(){
 const folder=$("conversion-folder").value.trim(),source=$("conversion-source").value,target=$("conversion-target").value;
 if(!folder||!source||!target||source===target)throw Error("Confira a pasta e escolha formatos diferentes.");
 const next=structuredClone(config);
 next.conversion={...next.conversion,enable:true,conversion_only:false,music_dir:folder,source_format:source,destination_format:target,dry_run:false,delete_source:$("conversion-delete").checked};
 await saveApplicationConfig(next,"Configuração da conversão salva.")
}
async function syncConversion(){
 try{
  const {task}=await api("conversion/latest");
  const busy=active(task);
  $("conversion-progress").hidden=!busy;
  if(task?.progress?.total){$("conversion-progress").max=task.progress.total;$("conversion-progress").value=task.progress.processed||0}
  $("conversion-start").disabled=busy;
  if(task)$("conversion-status").textContent=busy
    ?"Convertendo "+(task.progress.processed||0)+" de "+(task.progress.total||"?")+" · "+(task.progress.current||"")
    :task.status==="succeeded"?"Concluído · Convertidos "+(task.progress.converted||0)+" · Já prontos "+(task.progress.existing||0)+" · Falhas "+(task.progress.failed||0)
    :task.status==="failed"?(task.logs||[]).at(-1)||"Conversão falhou.":""
 }catch(err){$("conversion-status").textContent=err.message}
}
async function pollConversion(){
 clearTimeout(conversionTimer);
 await syncConversion();
 conversionTimer=setTimeout(pollConversion,$("conversion-progress").hidden?10000:1200)
}
for(const id of ["conversion-folder","conversion-source","conversion-target","conversion-delete"])
 $(id).onchange=()=>saveConversionSettings().catch(err=>{$("conversion-status").textContent=err.message});
$("conversion-start").onclick=async()=>{
 try{
  await saveConversionSettings();
  const {task}=await api("conversion/start",{});
  $("conversion-status").textContent="Conversão iniciada.";
  if(active(task)){$("conversion-progress").hidden=false;pollConversion()}
 }catch(err){$("conversion-status").textContent=err.message}
};
async function updateYoutubeSession(){
 try{
  const {config:latest}=await api("config");config=latest;
  const connected=latest.ytdlp?.cookies_from_browser==="imd-chrome";
  $("youtube-session-status").textContent=connected?"Sessão do YouTube conectada neste IMD.":"Sem sessão conectada. O IMD tenta primeiro sem login.";
  $("settings-disconnect-youtube").disabled=!connected
 }catch(err){$("youtube-session-status").textContent=err.message}
}
$("settings-connect-youtube").onclick=async()=>{
 await connectYoutube(null,$("settings-connect-youtube"),$("youtube-session-status"));
 await updateYoutubeSession()
};
$("settings-disconnect-youtube").onclick=async()=>{
 const next=structuredClone(config);next.ytdlp.cookies_from_browser=null;
 try{
  await api("youtube/disconnect",{},{"X-IMD-Action":"connect-youtube"});
  next.ytdlp.cookies_from_browser=null;
  if(await saveApplicationConfig(next,"Sessão do IMD removida."))await updateYoutubeSession()
 }catch(err){$("youtube-session-status").textContent=err.message}
};

