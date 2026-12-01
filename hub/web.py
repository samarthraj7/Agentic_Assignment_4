"""Small dependency-free control surface for the first approval demo."""

APP_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ExperimentMesh</title><style>
:root{color-scheme:dark;font-family:Inter,system-ui,sans-serif;background:#0b1020;color:#eaf0ff}body{margin:0}
header{padding:24px 5vw;background:#111a33;border-bottom:1px solid #26365e}main{padding:24px 5vw;display:grid;gap:22px}
h1,h2{margin:0 0 12px}.muted{color:#9cafda}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}
.card{background:#141d36;border:1px solid #29385f;border-radius:14px;padding:16px}.pending{border-color:#e5ad45}
.badge{display:inline-block;border-radius:999px;padding:3px 9px;background:#24345c;font-size:12px}button,input{font:inherit}
button{border:0;border-radius:9px;padding:9px 13px;margin:5px 5px 0 0;cursor:pointer;background:#5b8cff;color:white}
button.deny{background:#d85868}input{width:92px;padding:8px;margin:4px;background:#0c1428;color:white;border:1px solid #35466f;border-radius:8px}
code{word-break:break-all;color:#a8c1ff}.empty{color:#8495bd}</style></head>
<body><header><h1>ExperimentMesh</h1><div class="muted">Owner approvals, nodes, and recent runs</div></header><main>
<section><h2>Pending approvals</h2><div id="approvals" class="grid"></div></section>
<section><h2>Nodes</h2><div id="nodes" class="grid"></div></section>
<section><h2>Recent runs</h2><div id="runs" class="grid"></div></section></main><script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function decide(id,decision){
  const token=prompt('Owner approval token'); if(!token)return;
  const card=document.querySelector(`[data-id="${CSS.escape(id)}"]`), limits={};
  for(const key of ['cpus','mem_gb','timeout_s']){const v=card.querySelector(`[name="${key}"]`).value;if(v)limits[key]=Number(v)}
  const body={decision,token,reason:decision==='denied'?'Denied by owner':'Approved by owner',limits};
  const r=await fetch(`/approvals/${encodeURIComponent(id)}/decision`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});
  if(!r.ok)alert((await r.json()).detail||'Decision failed'); else load();
}
async function load(){
  const [approvals,nodes,runs]=await Promise.all(['/approvals','/nodes','/runs'].map(u=>fetch(u).then(r=>r.json())));
  const pending=approvals.filter(a=>a.status==='pending');
  document.querySelector('#approvals').innerHTML=pending.length?pending.map(a=>`<article class="card pending" data-id="${esc(a.approval_id)}"><span class="badge">waiting</span><h3>${esc(a.job_id)}</h3><div>${esc(a.node_name)} · ${esc(a.image)}</div><p class="muted">${a.cpus} CPU · ${a.mem_gb} GB · ${a.timeout_s}s</p><code>${esc(a.code_sha256)}</code><div><input name="cpus" type="number" min=".1" step=".1" placeholder="CPU max"><input name="mem_gb" type="number" min=".1" step=".1" placeholder="RAM GB"><input name="timeout_s" type="number" min="1" placeholder="seconds"></div><button onclick="decide('${esc(a.approval_id)}','approved')">Approve</button><button class="deny" onclick="decide('${esc(a.approval_id)}','denied')">Deny</button></article>`).join(''):'<div class="empty">No jobs are waiting.</div>';
  document.querySelector('#nodes').innerHTML=nodes.length?nodes.map(n=>`<article class="card"><span class="badge">${n.online?'online':'offline'}</span><h3>${esc(n.name)}</h3><code>${esc(n.node_id)}</code></article>`).join(''):'<div class="empty">No nodes registered.</div>';
  document.querySelector('#runs').innerHTML=runs.length?runs.slice(0,12).map(r=>`<article class="card"><span class="badge">${esc(r.status)}</span><h3>${esc(r.job_id)}</h3><div class="muted">${esc(r.node_id)}</div></article>`).join(''):'<div class="empty">No runs yet.</div>';
} load(); setInterval(load,3000);
</script></body></html>"""
