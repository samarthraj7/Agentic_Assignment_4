"""Installable web-app assets kept dependency-free and served by the hub."""
import json

MANIFEST = {
    "name": "ExperimentMesh",
    "short_name": "Mesh",
    "description": "Review experiments and approve work on your computers.",
    "start_url": "/#computers",
    "scope": "/",
    "display": "standalone",
    "background_color": "#090909",
    "theme_color": "#090909",
    "icons": [{"src": "/pwa-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}],
}

SERVICE_WORKER = r"""
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('push', event => {
  let data={title:'ExperimentMesh approval',body:'A computer is waiting for your decision.',url:'/#approvals'};
  try{data={...data,...event.data.json()}}catch(_){ }
  event.waitUntil(self.registration.showNotification(data.title,{body:data.body,icon:'/pwa-icon.svg',
    badge:'/pwa-icon.svg',tag:data.approval_id||'mesh-approval',data:{url:data.url}}));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url=event.notification.data?.url||'/#approvals';
  event.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true}).then(windows => {
    const existing=windows[0]; if(existing){existing.navigate(url);return existing.focus()} return clients.openWindow(url);
  }));
});
""".strip()

ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
<rect width="192" height="192" rx="28" fill="#090909"/><circle cx="96" cy="96" r="58" fill="#efeeec"/>
<path d="M53 130V62h19l24 36 24-36h19v68h-20V94l-23 33-23-33v36z" fill="#090909"/>
<circle cx="151" cy="41" r="13" fill="#06aed4"/></svg>"""

MANIFEST_JSON = json.dumps(MANIFEST, separators=(",", ":"))

PAIR_HTML = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#090909">
<title>Pair phone · ExperimentMesh</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#090909;color:#efeeec;font:16px system-ui}
main{width:min(520px,calc(100% - 36px));border:1px solid #2a2a2a;background:#111313;padding:28px;border-radius:8px}
h1{font-weight:500;margin:0 0 10px}p{color:#aeb1b0;line-height:1.5}button{width:100%;padding:13px;border:0;border-radius:5px;background:#efeeec;color:#090909;font-weight:700}
#status{margin-top:16px;color:#72c69d}</style></head><body><main><h1>Pair this phone</h1>
<p>This phone will become the only device allowed to sign approvals for this computer. Its private key stays on this phone.</p>
<button id="pair">Pair securely</button><p id="status"></p><script>
const q=new URLSearchParams(location.search),node=q.get('node_id'),code=q.get('code'),status=document.querySelector('#status');
const b64=b=>btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
document.querySelector('#pair').onclick=async()=>{try{if(!node||!code)throw Error('This pairing link is incomplete.');
 const keys=await crypto.subtle.generateKey({name:'ECDSA',namedCurve:'P-256'},true,['sign','verify']);
 const public_jwk=await crypto.subtle.exportKey('jwk',keys.publicKey),private_jwk=await crypto.subtle.exportKey('jwk',keys.privateKey);
 const response=await fetch('/pairings/complete',{method:'POST',headers:{'content-type':'application/json'},
  body:JSON.stringify({node_id:node,code,public_jwk})}),body=await response.json();if(!response.ok)throw Error(body.detail||'Pairing failed');
 localStorage.setItem(`mesh-device-${node}`,JSON.stringify({device_id:body.device_id,public_jwk,private_jwk}));
 status.textContent='Paired. Return to the laptop; approvals from this computer will now require this phone.';
 document.querySelector('#pair').disabled=true}catch(e){status.textContent=e.message}};
</script></main></body></html>"""
