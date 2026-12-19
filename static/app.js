const CSRF=document.querySelector('meta[name="csrf-token"]')?.content||'';
const _fetch=window.fetch;
window.fetch=(u,o={})=>{ if((o.method||'GET').toUpperCase()==='POST'){
  o.headers={...(o.headers||{}),'X-CSRF-Token':CSRF}; } return _fetch(u,o); };
const tema = localStorage.getItem('exc-theme');
if (tema) document.documentElement.dataset.theme = tema;
const themeBtn = document.getElementById('themeBtn');
function ikonTema(){ const terang =
  document.documentElement.dataset.theme === 'light';
  themeBtn.textContent = terang ? '🌙' : '☀'; }
ikonTema();
themeBtn.onclick = () => {
  const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = t; localStorage.setItem('exc-theme', t);
  ikonTema();
};
let toastTimer;
function toast(msg, aksi){
  const el=document.getElementById('toast');
  el.innerHTML=''; const s=document.createElement('span'); s.textContent=msg; el.appendChild(s);
  if(aksi){ const a=document.createElement('a'); a.href=aksi.url; a.textContent=aksi.label;
    a.className='toast-act'; el.appendChild(a); }
  el.classList.add('show'); clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>el.classList.remove('show'), aksi?4500:2200);
}
function setCartBadge(n){
  let el=document.getElementById('cartn');
  if(!el){ el=document.createElement('em'); el.id='cartn';
    document.querySelector('.actions a.iconbtn[href="/keranjang"]').appendChild(el); }
  el.textContent=n; el.style.display=n?'':'none';
  const nav=document.querySelector('.bottomnav a[href="/keranjang"]');
  if(nav){ let b=nav.querySelector('em');
    if(!b){ b=document.createElement('em'); nav.appendChild(b); }
    b.textContent=n; b.style.display=n?'':'none'; }
}
async function tambah(pid, btn, qty){
  const body = new URLSearchParams({pid, qty: qty||1});
  const r = await fetch('/api/keranjang/tambah',{method:'POST',body});
  const d = await r.json();
  if (d.ok){ setCartBadge(d.n);
    toast('Masuk keranjang ✓', {label:'Lihat Keranjang', url:'/keranjang'}); }
  else toast(d.error || 'Gagal');
}
function qtyVal(){ const i=document.getElementById('qty');
  return i ? Math.max(1, parseInt(i.value)||1) : 1; }
function stepQty(d){ const i=document.getElementById('qty'); if(!i) return;
  i.value=Math.max(1, Math.min(parseInt(i.max)||99, (parseInt(i.value)||1)+d)); }
function beliSekarang(pid){ location.href='/beli/'+pid+'?qty='+qtyVal(); }
async function hapus(pid){ await fetch('/api/keranjang/hapus',{method:'POST',
  body:new URLSearchParams({pid})}); location.reload(); }
async function setQty(pid, qty){
  const r=await fetch('/api/keranjang/ubah',{method:'POST',
    body:new URLSearchParams({pid, qty})});
  const d=await r.json();
  if(!d.ok){ toast(d.error||'Gagal'); location.reload(); return; }
  if(d.qty===0){ location.reload(); return; }
  setCartBadge(d.n); location.reload();
}
function ubahQty(pid, d){ const i=document.getElementById('qty-'+pid);
  setQty(pid, Math.max(0,(parseInt(i.value)||0)+d)); }
function salin(btn){ const txt=btn.closest('.owned').querySelector('.payload').innerText;
  navigator.clipboard.writeText(txt).then(()=>toast('Detail tersalin ✓')); }

// Asisten Otong
const panel=document.getElementById('panelAsisten'), box=document.getElementById('chatBox');
let disapa=false;
function gelembung(teks, kelas, aksi){
  const d=document.createElement('div'); d.className='msg '+kelas; d.textContent=teks;
  if(aksi){ const a=document.createElement('a'); a.className='btn gold'; a.href=aksi.url;
    a.textContent=aksi.label; d.appendChild(document.createElement('br')); d.appendChild(a); }
  box.appendChild(d); box.scrollTop=box.scrollHeight;
}
function bukaAsisten(){ panel.classList.add('open'); panel.setAttribute('aria-hidden','false');
  if(!disapa){ disapa=true; gelembung('Halo! Aku Otong 🐱, asisten Excellent Store. Tanya aja soal produk, stok, cara beli, pembayaran, atau garansi — kubantu sampai beres.','bot'); } }
function toggleAsistenFullscreen(){ const fs=panel.classList.toggle('fullscreen');
  const b=document.getElementById('asistenExpandBtn');
  if(b){ b.textContent=fs?'🗗':'⛶';
    b.setAttribute('aria-label',fs?'Kecilkan kembali':'Perbesar layar penuh');
    b.title=fs?'Kecilkan':'Layar penuh'; } }
function tutupAsisten(){ panel.classList.remove('open'); panel.classList.remove('fullscreen');
  const b=document.getElementById('asistenExpandBtn');
  if(b){ b.textContent='⛶'; b.setAttribute('aria-label','Perbesar layar penuh'); b.title='Layar penuh'; }
  panel.setAttribute('aria-hidden','true'); }
document.addEventListener('keydown',e=>{ if(e.key==='Escape') tutupAsisten(); });
async function tanya(teks){
  gelembung(teks,'me');
  const r=await fetch('/api/asisten',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({teks})});
  const d=await r.json(); gelembung(d.jawaban,'bot',d.aksi);
}
document.getElementById('chatForm').onsubmit=e=>{ e.preventDefault();
  const i=document.getElementById('chatInput'); if(i.value.trim()){ tanya(i.value.trim()); i.value=''; } };

// Menu profil header (dropdown desktop / sheet bawah di HP)
const profBtn=document.getElementById('profBtn'), profMenu=document.getElementById('profMenu');
if(profBtn&&profMenu){
  const bottomProfil=document.getElementById('bottomProfil');
  function setDrawer(buka){ profMenu.classList.toggle('open',buka);
    profBtn.setAttribute('aria-expanded',buka?'true':'false');
    if(bottomProfil){ bottomProfil.classList.toggle('on',location.pathname==='/profil' && new URLSearchParams(location.search).get('tab')!=='pesanan'); } }
  profBtn.addEventListener('click',e=>{ e.stopPropagation();
    setDrawer(!profMenu.classList.contains('open')); });
  if(bottomProfil) bottomProfil.addEventListener('click',e=>{ e.preventDefault(); e.stopPropagation(); setDrawer(true); bottomProfil.classList.add('on'); });
  const drawerBack=document.getElementById('drawerBack');
  if(drawerBack) drawerBack.addEventListener('click',e=>{ e.stopPropagation(); setDrawer(false); });
  document.addEventListener('click',e=>{ if(!profMenu.contains(e.target)) setDrawer(false); });
  document.addEventListener('keydown',e=>{ if(e.key==='Escape') setDrawer(false); });
}
// Banner carousel: titik mengikuti geseran, auto-geser berhenti saat disentuh
(function(){var c=document.getElementById('bannerCarousel');if(!c)return;
var dots=document.querySelectorAll('#bannerDots span');var n=c.children.length;var timer=null;var disentuh=false;
function aktif(){var i=Math.round(c.scrollLeft/c.clientWidth);dots.forEach(function(d,j){d.classList.toggle('on',j===i)});return i}
c.addEventListener('scroll',function(){requestAnimationFrame(aktif)},{passive:true});
function auto(){if(disentuh)return;timer=setInterval(function(){var i=(aktif()+1)%n;c.scrollTo({left:i*c.clientWidth,behavior:'smooth'})},4000)}
c.addEventListener('touchstart',function(){disentuh=true;clearInterval(timer)},{passive:true});
c.addEventListener('pointerdown',function(){disentuh=true;clearInterval(timer)});
auto();aktif();})();
(function(){var b=document.getElementById('langBtn'),m=document.getElementById('langMenu');if(!b||!m)return;b.onclick=function(e){e.stopPropagation();var o=m.classList.toggle('open');b.setAttribute('aria-expanded',o)};document.addEventListener('click',function(){m.classList.remove('open')});})();

// Bubble CS: ketuk tombol pesan -> pilihan WhatsApp / Telegram
(function(){var b=document.getElementById('csBtn'),m=document.getElementById('csBubble');if(!b||!m)return;
function tutup(){m.classList.remove('open');m.setAttribute('aria-hidden','true');b.setAttribute('aria-expanded','false')}
b.addEventListener('click',function(e){e.stopPropagation();var o=m.classList.toggle('open');m.setAttribute('aria-hidden',o?'false':'true');b.setAttribute('aria-expanded',o?'true':'false')});
document.addEventListener('click',function(e){if(!m.contains(e.target))tutup()});
document.addEventListener('keydown',function(e){if(e.key==='Escape')tutup()});})();
