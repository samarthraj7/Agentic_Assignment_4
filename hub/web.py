"""Dependency-free web app served by the hub: experiments, computers, approvals, reports and connection setup."""

APP_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#090909"><meta name="apple-mobile-web-app-capable" content="yes">
<link rel="manifest" href="/manifest.webmanifest"><link rel="apple-touch-icon" href="/pwa-icon.svg">
<title>ExperimentMesh</title>
<style>
:root{--bg:#090909;--surface:#111313;--surface-raised:#151818;--sunken:#141414;--line:#2a2a2a;--line-strong:#3a3d3d;
--text:#efeeec;--muted:#9a9e9d;--faint:#6d7271;--accent:#06aed4;--accent-strong:#26c6e8;--accent-deep:#084b5a;
--accent-soft:rgba(6,174,212,.11);--ok:#72c69d;--ok-soft:rgba(52,139,94,.15);--warn:#e0b66a;
--warn-soft:rgba(180,124,32,.14);--bad:#ef8e8e;--bad-soft:rgba(176,58,58,.14);--info:#7cc8dc;
--info-soft:rgba(6,174,212,.11);--s1:#06aed4;--s2:#d98b4b;--s3:#69b7cb;--s4:#a98bb5;--s5:#72c69d;--s6:#d6b760;
--radius:4px;color-scheme:dark}
*{box-sizing:border-box}
[hidden]{display:none!important}
html{background:var(--bg)}
body{margin:0;background:radial-gradient(circle at 45% 8%,rgba(6,174,212,.09),transparent 31rem),var(--bg);color:var(--text);
font:14px/1.55 Satoshi,"Avenir Next",Inter,system-ui,-apple-system,"Segoe UI",sans-serif;min-height:100vh}
h1,h2,h3{margin:0;letter-spacing:-.025em}h1{font-size:clamp(28px,3vw,40px);font-weight:400;line-height:1.12}
h2{font-size:16px;font-weight:600;letter-spacing:-.01em}h3{font-size:14px;font-weight:600;letter-spacing:-.01em}
p{margin:0}code{font:12px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted)}
a{color:var(--accent);text-underline-offset:3px}
button,input,select,textarea{font:inherit;color:inherit}
button{cursor:pointer;border:1px solid var(--line-strong);background:transparent;border-radius:var(--radius);padding:8px 14px;
transition:background .16s,border-color .16s,color .16s,transform .16s}
button:hover{background:var(--surface-raised);border-color:#555}button:active{transform:translateY(1px)}button:disabled{opacity:.5;cursor:default;transform:none}
button.primary{background:var(--text);border-color:var(--text);color:var(--bg);font-weight:600}
button.primary:hover{filter:none;background:var(--accent);border-color:var(--accent);color:#041013}
button.danger{color:var(--bad);border-color:rgba(239,142,142,.35)}button.danger:hover{background:var(--bad-soft);border-color:var(--bad)}
button.link{border:0;background:none;padding:0;color:var(--accent)}button.link:hover{background:none;color:var(--accent-strong)}
input,select,textarea{background:var(--sunken);border:1px solid var(--line);border-radius:var(--radius);padding:9px 11px;width:100%;transition:border-color .16s,box-shadow .16s}
input:hover,select:hover,textarea:hover{border-color:var(--line-strong)}
input:focus,select:focus,textarea:focus{outline:2px solid var(--accent);outline-offset:1px;border-color:var(--accent)}
button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
textarea{min-height:72px;resize:vertical}
label{display:block;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:6px}
.topbar{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:18px;height:64px;padding:0 28px;
background:rgba(9,9,9,.88);border-bottom:1px solid var(--line);backdrop-filter:blur(16px)}
.brand{display:flex;align-items:center;gap:10px;font-size:12px;font-weight:600;letter-spacing:.1em;text-transform:uppercase}
.mark{width:24px;height:24px;border-radius:50%;background:var(--text);display:grid;place-items:center;color:var(--bg);font-size:11px;box-shadow:0 0 0 4px rgba(6,174,212,.08)}
.topbar .spacer{flex:1}.conn{display:flex;align-items:center;gap:6px;color:var(--muted);font-size:13px}
.dot{width:8px;height:8px;border-radius:50%;background:var(--faint)}.dot.on{background:var(--ok)}.dot.bad{background:var(--bad)}
.layout{display:grid;grid-template-columns:248px minmax(0,1fr);min-height:calc(100vh - 64px)}
nav{border-right:1px solid var(--line);background:rgba(9,9,9,.68);padding:22px 14px;display:flex;flex-direction:column;gap:3px}
nav a{display:flex;justify-content:space-between;align-items:center;padding:9px 12px;border-radius:var(--radius);border-left:2px solid transparent;color:var(--muted);text-decoration:none;transition:.16s}
nav a:hover{background:var(--surface);color:var(--text)}nav a.active{background:var(--accent-soft);border-left-color:var(--accent);color:var(--text);font-weight:600}
.count{font-size:11px;background:var(--warn-soft);color:var(--warn);border:1px solid rgba(224,182,106,.24);border-radius:99px;padding:0 7px}
.nav-title{font-size:10px;text-transform:uppercase;letter-spacing:.12em;color:var(--faint);padding:22px 12px 7px}
.sweep-item{display:block;width:100%;text-align:left;border:0;border-left:2px solid transparent;border-radius:var(--radius);padding:9px 12px;background:none;color:var(--muted)}
.sweep-item:hover{color:var(--text)}.sweep-item.active{background:var(--surface);border-left-color:var(--accent);color:var(--text)}.sweep-item strong{display:block;font-weight:500;font-size:13px}
.sweep-item span{font-size:12px;color:var(--muted)}
main{padding:38px 42px 72px;max-width:1440px;width:100%}
.view[hidden]{display:none}.stack{display:grid;gap:18px;grid-template-columns:minmax(0,1fr)}
.page-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:16px}
.page-head h1:before{content:"";display:inline-block;width:7px;height:7px;margin:0 12px 5px 0;border-radius:50%;background:var(--accent);box-shadow:0 0 18px rgba(6,174,212,.85)}
.page-head p{color:var(--muted);margin:8px 0 0 21px;max-width:720px}
.card{background:rgba(17,19,19,.9);border:1px solid var(--line);border-radius:var(--radius)}
#launcher{background:linear-gradient(135deg,rgba(6,174,212,.1),transparent 32%),rgba(17,19,19,.95);border-color:#284047}
.card-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;padding:15px 18px;border-bottom:1px solid var(--line)}
.card-head p{color:var(--muted);font-size:13px}.card-body{padding:16px}
.steps{display:flex;gap:0;border:1px solid var(--line);border-radius:var(--radius);background:rgba(17,19,19,.78);overflow:hidden}
.step{flex:1;display:flex;gap:11px;padding:13px 16px;border-right:1px solid var(--line)}.step:last-child{border-right:0}
.step b{width:23px;height:23px;flex:none;border-radius:50%;border:1px solid var(--line-strong);display:grid;place-items:center;font-size:11px;color:var(--muted)}
.step.done b{background:var(--accent);border-color:var(--accent);color:#041013}
.step strong{display:block;font-size:13px}.step span{font-size:12px;color:var(--muted)}
.notice{display:flex;gap:10px;align-items:center;padding:11px 15px;border-radius:var(--radius);border:1px solid rgba(224,182,106,.25);background:var(--warn-soft)}
.notice.ready{background:var(--ok-soft)}.notice strong{display:block}.notice span{color:var(--muted);font-size:13px}
.form-grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;margin-top:12px}
.chips{display:flex;gap:7px;flex-wrap:wrap;margin:9px 0 0}.chips button{font-size:12px;padding:4px 10px;border-radius:99px;background:var(--sunken)}
.segmented{display:inline-flex;border:1px solid var(--line-strong);border-radius:var(--radius);overflow:hidden}
.segmented button{border:0;border-radius:0;padding:6px 12px}.segmented button.on{background:var(--accent-soft);color:var(--accent);font-weight:600}
.github-fields{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px;padding:14px;border:1px dashed var(--line-strong);border-radius:var(--radius)}
.github-fields[hidden]{display:none}.hint{font-size:12px;color:var(--muted);margin-top:4px}
.form-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:14px}
.status{display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:500;padding:1px 8px;border-radius:10px;
background:var(--sunken);color:var(--muted);white-space:nowrap}
.status:before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.status.ok{background:var(--ok-soft);color:var(--ok)}.status.run{background:var(--info-soft);color:var(--info)}
.status.wait{background:var(--warn-soft);color:var(--warn)}.status.bad{background:var(--bad-soft);color:var(--bad)}
.status.run:before{animation:pulse 1.4s ease-in-out infinite}@keyframes pulse{50%{opacity:.3}}
.plan-meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;color:var(--muted);font-size:13px}
.plan-actions{display:grid;grid-template-columns:auto 1fr auto;gap:8px;margin-top:14px;align-items:center}
.report{white-space:pre-wrap;background:var(--sunken);border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px;font-size:13px;margin-top:8px}
.error{color:var(--bad);font-size:13px;margin-top:8px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}
.kpi{padding:15px 18px}.kpi span{font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:.09em}.kpi b{display:block;font-size:26px;font-weight:400;margin-top:3px}
.two{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:16px}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font-weight:600;color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.07em;padding:10px 12px;border-bottom:1px solid var(--line);background:var(--sunken)}
td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}tbody tr:hover{background:rgba(6,174,212,.035)}tr:last-child td{border-bottom:0}
td .sub{font-size:12px;color:var(--muted)}
.machines{display:grid;gap:0}
.machine{display:grid;grid-template-columns:200px minmax(0,1fr);gap:16px;padding:12px 16px;border-bottom:1px solid var(--line)}
.machine:last-child{border-bottom:0}.machine .hw{font-size:12px;color:var(--muted)}
.task{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 12px;align-items:center}
.task+.task{margin-top:8px;padding-top:8px;border-top:1px dashed var(--line)}
.task .sub{font-size:12px;color:var(--muted)}
.clamp{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.idle{color:var(--faint);font-size:13px}
.meter{height:5px;border-radius:3px;background:#222626;overflow:hidden;margin-top:5px}
.meter i{display:block;height:100%;background:var(--accent);transition:width .4s ease}
.meter.cpu i{background:var(--s3)}
.loads{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:6px;font-size:12px;color:var(--muted)}
.chart{width:100%;height:auto;display:block}.chart text{fill:var(--faint);font-size:11px}
.chart .grid{stroke:var(--line);stroke-width:1}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12px;color:var(--muted);margin-top:8px}
.legend i{display:inline-block;width:10px;height:3px;border-radius:2px;margin-right:5px;vertical-align:middle}
.feed{list-style:none;margin:0;padding:0;max-height:330px;overflow:auto}
.feed li{display:grid;grid-template-columns:62px minmax(0,1fr);gap:8px;padding:7px 16px;border-bottom:1px solid var(--line);font-size:13px}
.feed time{color:var(--faint);font-size:12px;font-variant-numeric:tabular-nums}
.feed .k-correction{color:var(--warn)}.feed .k-verification{color:var(--info)}.feed .k-bad{color:var(--bad)}
.empty{padding:24px;text-align:center;color:var(--muted)}
.grid-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:16px}
.limits{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.row.between{justify-content:space-between}
.cmd{position:relative;background:#0d0f0f;border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px;
font:12px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;word-break:break-all;margin-top:8px}
.cmd button{position:absolute;top:6px;right:6px;font-size:11px;padding:2px 8px}
ol.how{margin:8px 0 0;padding-left:18px;color:var(--muted)}ol.how li{margin:4px 0}
@media(max-width:900px){.topbar{padding:0 18px}.layout{grid-template-columns:minmax(0,1fr)}nav{border-right:0;border-bottom:1px solid var(--line);flex-direction:row;flex-wrap:wrap;padding:10px}
.nav-title,#sweep-list{display:none}.two,.form-grid{grid-template-columns:minmax(0,1fr)}.kpis{grid-template-columns:repeat(2,1fr)}
.machine{grid-template-columns:1fr}main{padding:26px 20px 56px}}
@media(max-width:560px){.steps{flex-direction:column}.step{border-right:0;border-bottom:1px solid var(--line)}
.github-fields,.plan-actions,.limits{grid-template-columns:1fr}.topbar .conn span:last-child{display:none}.topbar{height:58px;padding:0 14px}.layout{min-height:calc(100vh - 58px)}
main{padding:22px 14px 48px}.page-head h1{font-size:28px}.page-head p{margin-left:19px}.kpis{gap:8px}.card-head,.card-body{padding-left:13px;padding-right:13px}}

/* ---------- guided start: welcome → connect laptops → experiment ---------- */
.onboard{position:fixed;inset:0;z-index:30;overflow:auto;background:radial-gradient(circle at 50% 18%,rgba(6,174,212,.16),transparent 34rem),var(--bg)}
.onboard[hidden]{display:none}
.ob-stage{min-height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:48px 20px}
.ob-stage[hidden]{display:none}
.ob-rise{opacity:0;transform:translateY(14px);animation:obRise .8s cubic-bezier(.2,.7,.2,1) forwards}
.ob-rise.d1{animation-delay:.25s}.ob-rise.d2{animation-delay:.55s}.ob-rise.d3{animation-delay:.85s}
@keyframes obRise{to{opacity:1;transform:none}}
.ob-mark{width:64px;height:64px;border-radius:16px;display:grid;place-items:center;font-size:28px;font-weight:600;color:#041013;
background:linear-gradient(145deg,var(--accent-strong),var(--accent));box-shadow:0 0 60px rgba(6,174,212,.35);margin-bottom:28px}
.ob-title{font-size:clamp(34px,6vw,64px);font-weight:400;text-align:center;line-height:1.05}
.ob-title b{font-weight:600;color:var(--accent-strong)}
.ob-sub{color:var(--muted);text-align:center;max-width:560px;margin-top:16px;font-size:16px}
.ob-actions{display:flex;gap:12px;align-items:center;margin-top:34px;flex-wrap:wrap;justify-content:center}
.ob-actions .primary{padding:11px 22px;font-size:15px}
.ob-wrap{width:min(860px,100%)}
.ob-progress{display:flex;gap:8px;margin-bottom:28px;justify-content:center;flex-wrap:wrap}
.ob-progress span{font-size:12px;color:var(--faint);padding:4px 12px;border:1px solid var(--line);border-radius:20px}
.ob-progress span.on{color:var(--accent-strong);border-color:var(--accent)}.ob-progress span.done{color:var(--ok);border-color:rgba(114,198,157,.4)}
.ob-count{display:flex;align-items:center;gap:14px;margin:18px 0 26px;flex-wrap:wrap}
.ob-count button{width:40px;height:40px;padding:0;font-size:20px}
.ob-count output{font-size:34px;min-width:46px;text-align:center;font-variant-numeric:tabular-nums}
.laptop{border:1px solid var(--line);border-radius:var(--radius);background:rgba(17,19,19,.9);margin-bottom:10px;transition:border-color .3s}
.laptop.current{border-color:var(--accent)}.laptop.connected{border-color:rgba(114,198,157,.45)}
.laptop-head{display:flex;align-items:center;gap:12px;padding:14px 16px}
.laptop-num{width:28px;height:28px;border-radius:50%;display:grid;place-items:center;font-size:13px;border:1px solid var(--line-strong);color:var(--muted);flex:none}
.laptop.current .laptop-num{border-color:var(--accent);color:var(--accent-strong)}
.laptop.connected .laptop-num{background:var(--ok);border-color:var(--ok);color:#06130c}
.laptop-head .grow{flex:1;min-width:0}.laptop-head .hint{display:block}
.laptop-body{padding:0 16px 16px 56px}
.laptop-body ol{margin:0;padding-left:18px}.laptop-body li{margin:12px 0 0;color:var(--muted)}
.laptop-body li .cmd{color:var(--text)}
.waiting{display:flex;align-items:center;gap:10px;margin-top:16px;color:var(--warn);font-size:13px}
.spinner{width:14px;height:14px;border-radius:50%;border:2px solid rgba(224,182,106,.25);border-top-color:var(--warn);animation:spin 1s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.already{margin-top:12px;font-size:13px;color:var(--muted)}.already button{font-size:12px;padding:3px 10px;margin:4px 6px 0 0}
.ob-foot{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:22px;flex-wrap:wrap}
/* per-laptop work lanes on the experiment page */
.lanes{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;padding:16px}
.lane{border:1px solid var(--line);border-radius:var(--radius);background:rgba(13,15,15,.7);display:flex;flex-direction:column;min-width:0}
.lane-head{padding:12px 14px;border-bottom:1px solid var(--line)}.lane-head .hw{font-size:12px;color:var(--muted)}
.lane-jobs{padding:10px;display:grid;gap:8px}
.jobcard{border:1px solid var(--line);border-left:3px solid var(--line-strong);border-radius:var(--radius);padding:8px 10px;background:var(--surface);animation:obRise .4s ease forwards}
.jobcard.run{border-left-color:var(--accent)}.jobcard.ok{border-left-color:var(--ok)}.jobcard.bad{border-left-color:var(--bad)}.jobcard.wait{border-left-color:var(--warn)}
.jobcard strong{font-size:13px;font-weight:500}.jobcard .sub{font-size:12px;color:var(--muted)}
.split{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}.split .status{font-size:12px}
.cmd{padding-right:70px}
@media(max-width:560px){.laptop-body{padding-left:16px}.ob-count{gap:10px}}
.key-dialog{border:1px solid var(--line-strong);border-radius:var(--radius);background:var(--surface);color:var(--text);
padding:22px;width:min(440px,calc(100vw - 32px))}.key-dialog::backdrop{background:rgba(0,0,0,.6);backdrop-filter:blur(3px)}
.agent-now{display:flex;align-items:center;gap:10px;padding:10px 12px;border:1px solid var(--line);border-radius:var(--radius);
background:var(--accent-soft);margin-bottom:10px;font-size:13px}.agent-now[hidden]{display:none}
.agent-now .spinner{border-color:rgba(6,174,212,.25);border-top-color:var(--accent)}
#coding-activity li{grid-template-columns:62px 150px minmax(0,1fr)}#coding-activity .who{color:var(--muted);font-size:12px}
@media (prefers-reduced-motion:reduce){.ob-rise,.jobcard{animation:none;opacity:1;transform:none}.spinner{animation:none}}
</style></head>
<body>
<dialog id="key-dialog" class="key-dialog" aria-labelledby="key-title">
  <form method="dialog">
    <h2 id="key-title">This hub needs its access key</h2>
    <p class="hint" style="margin-top:6px">Starting or approving an experiment on the shared hub needs the team's access key
      (MESH_HUB_TOKEN). Ask whoever deployed the hub. It stays in this browser tab only.</p>
    <p class="error" id="key-error" hidden>The key you entered was not accepted. Check it has no extra spaces.</p>
    <label for="key-input" style="margin-top:14px">Access key</label>
    <input id="key-input" type="password" autocomplete="off" aria-label="Hub access key">
    <div class="row" style="justify-content:flex-end;margin-top:16px">
      <button value="cancel" formnovalidate>Cancel</button><button class="primary" value="save">Save and continue</button></div>
  </form>
</dialog>
<div class="onboard" id="onboard" hidden>
  <section class="ob-stage" data-ob="welcome">
    <div class="ob-mark ob-rise">M</div>
    <h1 class="ob-title ob-rise d1">Welcome to <b>ExperimentMesh</b></h1>
    <p class="ob-sub ob-rise d2">Turn your team's laptops into one place to run experiments. Each laptop takes its share of the
      work, checks every job before and after it runs, and you watch it all happen here.</p>
    <div class="ob-actions ob-rise d3">
      <button class="primary" type="button" data-action="ob-start">Get started →</button>
      <button class="link" type="button" data-action="ob-skip">Skip to the dashboard</button>
    </div>
  </section>
  <section class="ob-stage" data-ob="connect" hidden>
    <div class="ob-wrap">
      <div class="ob-progress"><span class="done">1 · Welcome</span><span class="on">2 · Connect laptops</span><span>3 · Run an experiment</span></div>
      <h1>Connect your laptops</h1>
      <p class="hint" style="margin-top:6px">Every laptop runs a small program that connects out to this page. No open ports, no VPN.</p>
      <div class="ob-count"><span>How many laptops will work on this?</span>
        <button type="button" data-action="ob-minus" aria-label="Fewer laptops">−</button>
        <output id="ob-count" aria-live="polite">2</output>
        <button type="button" data-action="ob-plus" aria-label="More laptops">+</button></div>
      <div id="ob-laptops"></div>
      <p class="hint" style="margin-top:18px">Need your owner token, the kill switch, coding agents or phone approvals?
        <a href="#help" data-action="ob-help">See all commands</a>.</p>
      <div class="ob-foot"><span id="ob-status" class="hint" aria-live="polite"></span>
        <div class="row"><button class="link" type="button" data-action="ob-skip">Skip</button>
          <button class="primary" type="button" data-action="ob-done" id="ob-done" disabled>Continue to the experiment →</button></div></div>
    </div>
  </section>
</div>
<header class="topbar">
  <div class="brand"><div class="mark">M</div>ExperimentMesh</div>
  <div class="spacer"></div>
  <span id="top-node-status" class="status">Checking computers…</span>
  <div class="conn"><span class="dot" id="conn-dot"></span><span id="connection">Connecting to hub…</span></div>
</header>
<div class="layout">
<nav aria-label="Main">
  <a href="#experiments" data-nav="experiments">Experiments</a>
  <a href="#computers" data-nav="computers">My computers</a>
  <a href="#approvals" data-nav="approvals">Approvals <span class="count" id="approval-count" hidden>0</span></a>
  <a href="#reports" data-nav="reports">Reports</a>
  <a href="#connect" data-nav="connect">Connect</a>
  <a href="#setup">Setup guide</a>
  <a href="#help" data-nav="help">Commands</a>
  <div class="nav-title">Past experiments</div>
  <div id="sweep-list"></div>
</nav>
<main>

<section class="view stack" data-view="experiments">
  <div class="page-head"><div><h1>Train and compare models using your connected computers</h1>
    <p>Describe a goal, review the suggested settings, then watch each computer run its share with safety checks.</p></div>
    <button type="button" data-action="new-experiment">＋ New experiment</button></div>
  <div class="steps" id="steps">
    <div class="step" data-step="1"><b>1</b><div><strong>Connect computers</strong><span>Start ExperimentMesh on each laptop</span></div></div>
    <div class="step" data-step="2"><b>2</b><div><strong>Review the settings</strong><span>Approve them or ask for changes</span></div></div>
    <div class="step" data-step="3"><b>3</b><div><strong>Watch the results</strong><span>See which computer runs what, live</span></div></div>
  </div>
  <div id="readiness" class="notice"><div><strong id="readiness-title">Checking computers…</strong>
    <span id="readiness-copy">Loading the list of connected computers.</span></div></div>

  <div class="card" id="launcher">
    <div class="card-head"><div><h2>New experiment</h2><p>What would you like to test or improve?</p></div>
      <div class="segmented" role="group" aria-label="Project type">
        <button type="button" class="on" data-project="ml">ML experiment</button>
        <button type="button" data-project="coding">Coding project</button></div></div>
    <div class="card-body">
      <label for="plan-goal">Goal</label>
      <textarea id="plan-goal" maxlength="2000" aria-label="Experiment goal"
        placeholder="Example: Find a stable learning rate that minimizes Fashion-MNIST loss"></textarea>
      <div class="chips">
        <button type="button" data-prompt="Find a stable learning rate that minimizes {w} loss">Tune learning rate</button>
        <button type="button" data-prompt="Compare a few settings for {w} and keep the one with the best result">Maximize accuracy</button>
        <button type="button" data-prompt="Run a quick system test and verify the result on another computer">Safety check demo</button>
      </div>
      <div class="github-fields" id="github-fields" hidden>
        <div><label for="gh-repo">GitHub repository</label><input id="gh-repo" placeholder="owner/name" aria-label="GitHub repository">
          <div class="hint">The approved report is committed here.</div></div>
        <div><label for="gh-users">Collaborators' GitHub IDs</label><input id="gh-users" placeholder="samarthraj7, RheshaVinod" aria-label="Collaborators GitHub IDs">
          <div class="hint">Everyone whose computer works on this project. Comma separated.</div></div>
        <div><label for="gh-base">Base branch</label><input id="gh-base" value="main" aria-label="GitHub base branch">
          <div class="hint">Coding tasks run on a separate ExperimentMesh branch.</div></div>
      </div>
      <div class="form-grid">
        <div><label for="plan-job">Workload</label><select id="plan-job" aria-label="Built-in job"></select></div>
        <div><label for="hub-token">Access key</label><input id="hub-token" type="password" aria-label="Access key" placeholder="Needed on the shared hub"></div>
        <div class="form-actions" style="align-self:end;margin:0"><button class="primary" type="button" data-action="create-plan">Create experiment plan</button></div>
      </div>
    </div>
  </div>

  <div class="card"><div class="card-head"><h2>Plan</h2><span class="hint">Nothing runs until you approve it.</span></div>
    <div class="card-body" id="plan-view"><span class="hint">The suggested settings will appear here. Review them before starting.</span></div></div>

  <div id="empty" class="card empty">No experiments yet. Create a plan above to start the first one.</div>

  <div id="dashboard" class="stack" hidden>
    <div class="page-head"><div><h1 id="sweep-title"></h1><p id="sweep-sub"></p></div><span id="sweep-status" class="status"></span></div>
    <div class="kpis">
      <div class="card kpi"><span>Total jobs</span><b id="k-total">0</b></div>
      <div class="card kpi"><span>Running / waiting</span><b id="k-active">0</b></div>
      <div class="card kpi"><span>Finished</span><b id="k-completed">0</b></div>
      <div class="card kpi"><span>Failed or blocked</span><b id="k-failed">0</b></div>
    </div>
    <div class="card"><div class="card-head"><div><h2>Who is doing what</h2><p>Each laptop and every job it has: running, waiting, finished or blocked.</p></div></div>
      <div class="machines" id="nodes"></div></div>
    <div class="two">
      <div class="card"><div class="card-head"><h2>Live results</h2><span class="hint" id="chart-metric"></span></div>
        <div class="card-body"><svg class="chart" id="chart" viewBox="0 0 760 240" role="img" aria-label="Metric curves"></svg>
        <div class="legend" id="legend"></div></div></div>
      <div class="card"><div class="card-head"><h2>Activity</h2><span class="hint">Newest first</span></div><ul class="feed" id="activity"></ul></div>
    </div>
    <div class="card"><div class="card-head"><h2>Jobs and safety checks</h2></div>
      <div style="overflow:auto"><table><thead><tr><th>Job</th><th>Computer and why it was chosen</th><th>Status</th>
      <th>Progress</th><th>Latest result</th><th>Safety check</th></tr></thead><tbody id="jobs"></tbody></table></div></div>
  </div>
  <div id="coding-dashboard" class="stack" hidden>
    <div class="page-head"><div><h1 id="coding-title">Coding task chain</h1><p id="coding-sub"></p></div>
      <div class="row"><span id="coding-status" class="status"></span>
        <button type="button" class="danger" data-action="stop-run" id="coding-stop" hidden>Stop experiment</button></div></div>
    <div class="card"><div class="card-head"><div><h2>What the agents are doing</h2><p>Live from each laptop: the coding agent's steps, tests, Guardian check and push.</p></div></div>
      <div class="card-body"><div id="coding-now" class="agent-now"></div><ul class="feed" id="coding-activity"></ul></div></div>
    <div class="card"><div class="card-head"><div><h2>Live task chain</h2><p>Each task shows its laptop, coding agent, commit, test, and Guardian verdict.</p></div></div>
      <div style="overflow:auto"><table><thead><tr><th>Task</th><th>Laptop</th><th>Agent</th><th>Status</th><th>Commit</th><th>Test</th><th>Guardian</th></tr></thead><tbody id="coding-tasks"></tbody></table></div></div>
  </div>
</section>

<section class="view stack" data-view="computers" hidden>
  <div class="page-head"><div><h1>My computers</h1><p>Live load, current work, owner limits and the kill switch for every registered computer.</p></div></div>
  <div class="grid-cards" id="my-computers"></div>
</section>

<section class="view stack" data-view="approvals" hidden>
  <div class="page-head"><div><h1>Approvals</h1><p>Jobs paused until the computer's owner approves them. Use your owner token.</p></div></div>
  <div class="grid-cards" id="approvals"></div>
</section>

<section class="view stack" data-view="reports" hidden>
  <div class="page-head"><div><h1>Reports</h1><p>Finished experiments. Coding projects can commit their report to GitHub after you approve it.</p></div></div>
  <div class="stack" id="reports-list"></div>
</section>

<section class="view stack" data-view="help" hidden>
  <div class="page-head"><div><h1>Commands</h1><p>Everything a new teammate needs, in order. Run these in a terminal on your own laptop.</p></div></div>
  <div class="card"><div class="card-head"><h2>1 · Set up a laptop</h2></div><div class="card-body">
    <p class="hint">Get the code, install it, start Docker, check the laptop, then connect it. Keep the last terminal open while you work.</p>
    <div class="cmd" data-cmd>git clone https://github.com/samarthraj7/Agentic_Assignment_4.git &amp;&amp; cd Agentic_Assignment_4</div>
    <div class="cmd" data-cmd>python3 -m venv .venv &amp;&amp; .venv/bin/pip install -e .</div>
    <div class="cmd" data-cmd>colima start</div>
    <div class="cmd" data-cmd>HUB_URL=<span class="hub-url"></span> .venv/bin/python -m cli.mesh doctor</div>
    <div class="cmd" data-cmd>HUB_URL=<span class="hub-url"></span> NODE_NAME=your-name .venv/bin/python -m node.daemon</div>
    <p class="hint">On Windows or Linux use Docker Desktop instead of <code>colima start</code>. Run only one node per laptop.</p>
  </div></div>
  <div class="card"><div class="card-head"><h2>2 · The team access key</h2></div><div class="card-body">
    <p>Starting or approving experiments on this hub needs the team's access key. It is never shown on this page: ask the person who
      deployed the hub to send it to you privately. Paste it into the <strong>Access key</strong> box when the page asks, or save it once on your laptop
      for terminal commands (replace the placeholder, then run the second line in each new terminal):</p>
    <div class="cmd" data-cmd>mkdir -p ~/.experimentmesh &amp;&amp; umask 077 &amp;&amp; printf 'HUB_URL=%s\nMESH_HUB_TOKEN=%s\n' <span class="hub-url"></span> 'PASTE-THE-KEY-HERE' &gt; ~/.experimentmesh/hub.env</div>
    <div class="cmd" data-cmd>set -a; . ~/.experimentmesh/hub.env; set +a</div>
  </div></div>
  <div class="card"><div class="card-head"><h2>3 · Your owner token (stop, approve and limit work on your laptop)</h2></div><div class="card-body">
    <p class="hint">Each laptop has its own owner token in <code>~/.experimentmesh/grant.json</code>. Only you know it. The site asks for it when you
      approve or deny a job, pause or resume your laptop, or change its limits. Create one (if you have none), then restart your node:</p>
    <div class="cmd" data-cmd>python3 -c "import json,os,secrets;p=os.path.expanduser('~/.experimentmesh/grant.json');g=json.load(open(p));g['approval_token']=g.get('approval_token') or secrets.token_urlsafe(24);json.dump(g,open(p,'w'),indent=2);os.chmod(p,0o600);print('owner token ready')"</div>
    <p class="hint">Copy it to the clipboard without showing it on screen (Mac; on Linux pipe to <code>xclip -selection clipboard</code>):</p>
    <div class="cmd" data-cmd>python3 -c "import json,os;print(json.load(open(os.path.expanduser('~/.experimentmesh/grant.json')))['approval_token'],end='')" | pbcopy</div>
  </div></div>
  <div class="card"><div class="card-head"><h2>4 · Stop work on your laptop</h2></div><div class="card-body">
    <p class="hint">The kill switch stops every running job and coding agent on this laptop and refuses new ones. It works even without the hub.</p>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh pause</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh resume</div>
    <p class="hint">To stop a whole experiment for everyone, open it and press <strong>Stop experiment</strong>. To disconnect your laptop, press
      <strong>Ctrl-C</strong> in the node's terminal.</p>
  </div></div>
  <div class="card"><div class="card-head"><h2>5 · Coding agents (Claude Code or Codex)</h2></div><div class="card-body">
    <p class="hint">Sign in to the agent and to GitHub, check them, then allow the agent to work on one repository.</p>
    <div class="cmd" data-cmd>claude auth login</div>
    <div class="cmd" data-cmd>codex login</div>
    <div class="cmd" data-cmd>gh auth login</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh agent check</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh agent connect claude-code --repo owner/name</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh agent test claude-code</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh agent disconnect claude-code</div>
    <div class="cmd" data-cmd>docker build -f jobs/Dockerfile.pytest -t experimentmesh/pytest:0.1 jobs</div>
    <p class="hint">Use <code>codex</code> instead of <code>claude-code</code> on a laptop that runs Codex. The last line builds the image the
      final check uses for Python projects (once per laptop).</p>
  </div></div>
  <div class="card"><div class="card-head"><h2>6 · Phone approvals</h2></div><div class="card-body">
    <p class="hint">Pair your phone so that only it can approve jobs on your laptop. Scan the code the command prints.</p>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh join</div>
  </div></div>
  <div class="card"><div class="card-head"><h2>7 · Everyday commands</h2></div><div class="card-body">
    <p class="hint">Load the access key first (section 2). See connected laptops and recent jobs, or update to the latest version:</p>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh nodes</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh runs</div>
    <div class="cmd" data-cmd>git pull &amp;&amp; .venv/bin/pip install -e .</div>
    <p class="hint">After updating, restart your node (Ctrl-C, then the last command in section 1). To let Claude Code start experiments for you,
      see <a href="#connect">Connect</a>.</p>
  </div></div>
</section>

<section class="view stack" data-view="connect" hidden>
  <div class="page-head"><div><h1>Connect</h1><p>Add a computer to the mesh, or let Claude Code start experiments for you.</p></div></div>
  <div class="card"><div class="card-head"><h2>Add a computer</h2></div><div class="card-body">
    <ol class="how"><li>Install Docker and clone the repository, then <code>pip install -e .</code></li>
      <li>Check the machine is ready:</li></ol>
    <div class="cmd" data-cmd>HUB_URL=<span class="hub-url"></span> .venv/bin/python -m cli.mesh doctor</div>
    <ol class="how" start="3"><li>Start the node (it connects out to the hub, no open ports needed):</li></ol>
    <div class="cmd" data-cmd>HUB_URL=<span class="hub-url"></span> NODE_NAME=your-name .venv/bin/python -m node.daemon</div>
    <p class="hint">Limits for what others may run live in <code>~/.experimentmesh/grant.json</code> on that computer.</p>
  </div></div>
  <div class="card"><div class="card-head"><h2>Connect Claude Code</h2><span class="status">MCP server</span></div><div class="card-body">
    <p>Run once in the repository folder. Claude Code can then list computers, propose experiments and report status.
      It cannot approve a plan: approval stays here, with a person.</p>
    <div class="cmd" data-cmd>claude mcp add experimentmesh -e HUB_URL=<span class="hub-url"></span> -e MESH_HUB_TOKEN=&lt;access key&gt; -- "$PWD/.venv/bin/python" -m cli.mcp_server</div>
    <p class="hint">Tools: list_computers, list_workloads, create_plan, get_plan, list_experiments, experiment_status.</p>
  </div></div>
  <div class="card"><div class="card-head"><h2>GitHub for coding projects</h2></div><div class="card-body">
    <p>Coding projects must name their repository and every collaborator's GitHub ID. With <code>GITHUB_TOKEN</code> set on the hub,
      each ID is checked as a collaborator on the repository, and the finished report is committed there once you approve it.</p>
  </div></div>
  <div class="card"><div class="card-head"><h2>Step 5 · Connect a coding agent</h2></div><div class="card-body">
    <p>On each laptop, check the installed agent, connect it locally, then test the connection before starting Coding mode.</p>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh agent check</div>
    <div class="cmd" data-cmd>claude auth login</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh agent connect claude-code --repo samarthraj7/Agentic_project_test_1</div>
    <div class="cmd" data-cmd>.venv/bin/python -m cli.mesh agent test claude-code</div>
    <p class="hint">Use <code>codex</code> instead of <code>claude-code</code> on a laptop that runs Codex (sign in with <code>codex login</code>). Final checks of Python projects need <code>docker build -f jobs/Dockerfile.pytest -t experimentmesh/pytest:0.1 jobs</code> once per laptop.</p>
  </div></div>
</section>
</main></div>

<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const SERIES=['--s1','--s2','--s3','--s4','--s5','--s6'].map(v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim());
let sweeps=[],nodes=[],plans=[],runs=[],approvals=[],auditEntries=[],auditState={},activePlan=null,current=null,currentCoding=null;
let events=new Map(),stream=null,lastSeq=0,startingNew=false,projectType='ml',projectChosen=false,plannerMode='gemini';

const LABELS={cancelled:'Stopped','needs-human':'Needs a person','awaiting-approval':'Ready to review','input-required':'Needs approval',working:'Running',running:'Running',
completed:'Finished',failed:'Failed',rejected:'Blocked',partial:'Partly finished',online:'Connected',offline:'Offline',
assigned:'Starting',submitted:'Starting',timeout:'Timed out',reproduced:'Verified',mismatch:'Different result',
'rerun-failed':'Check failed',unverified:'Not verified',paused:'Paused',queued:'Waiting',planned:'Planning',
unscheduled:'No computer fits',pending:'Waiting'};
const TONE={cancelled:'wait','needs-human':'wait',completed:'ok',reproduced:'ok',online:'ok',working:'run',running:'run',assigned:'run',submitted:'run',
'awaiting-approval':'wait','input-required':'wait',queued:'wait',paused:'wait',pending:'wait',partial:'wait',planned:'wait',
failed:'bad',rejected:'bad',timeout:'bad',mismatch:'bad','rerun-failed':'bad',unscheduled:'bad'};
const ACTIVE=['assigned','submitted','working','input-required'];
const badge=s=>`<span class="status ${TONE[s]||''}">${esc(LABELS[s]||String(s??'').replaceAll('-',' '))}</span>`;
const fmt=v=>{const n=Number(v);return Number.isFinite(n)?(Math.abs(n)>=1000||Number.isInteger(n)?String(n):n.toPrecision(4).replace(/\.?0+$/,'')):esc(v)};
const clock=t=>t?new Date(t*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}):'';
const since=t=>{const s=Math.max(0,Math.round(Date.now()/1000-t));return s<60?`${s}s`:`${Math.floor(s/60)}m ${s%60}s`};

async function json(url,options){const r=await fetch(url,options);const body=await r.json().catch(()=>({}));
  if(!r.ok){const d=body.detail;
    // The shared hub needs its access key for anything that starts or changes work: ask once, then retry.
    if(r.status===401&&options?.write&&/coordinator token|MESH_HUB_TOKEN/.test(String(d))&&!options.retried){
      const k=await askKey();if(k){$('#hub-token').value=k;return json(url,{...writeOptions(JSON.parse(options.body)),retried:true})}}
    const e=new Error(d?.message||(typeof d==='string'?d:r.statusText));e.code=d?.code;e.status=r.status;throw e}return body}
function token(){const t=$('#hub-token').value.trim();if(t)sessionStorage.setItem('mesh-token',t);return t}
function writeOptions(body){const t=token();return{method:'POST',write:true,headers:{'content-type':'application/json',
  ...(t?{authorization:`Bearer ${t}`}:{})},body:JSON.stringify(body??{})}}
function askKey(){const d=$('#key-dialog'),input=$('#key-input');input.value='';$('#key-error').hidden=!sessionStorage.getItem('mesh-token');
  d.showModal();input.focus();
  return new Promise(done=>{d.onclose=()=>done(d.returnValue==='save'?input.value.trim():'')})}

/* ---------- navigation ---------- */
function show(view){view=view||'experiments';
  document.querySelectorAll('[data-view]').forEach(v=>v.hidden=v.dataset.view!==view);
  document.querySelectorAll('[data-nav]').forEach(a=>a.classList.toggle('active',a.dataset.nav===view))}
function route(){const h=location.hash.slice(1);if(h==='setup'){obShow('connect');return}
  if(h.startsWith('plan=')){openPlan(decodeURIComponent(h.slice(5)));show('experiments')}else show(h)}
window.addEventListener('hashchange',route);

/* ---------- plans ---------- */
function setProject(type,chosen=true){projectType=type;projectChosen=projectChosen||chosen;
  document.querySelectorAll('[data-project]').forEach(b=>b.classList.toggle('on',b.dataset.project===type));
  $('#github-fields').hidden=type!=='coding'}
async function createPlan(){const goal=$('#plan-goal').value.trim(),job_name=$('#plan-job').value;
  if(!goal){$('#plan-goal').focus();return alert('Describe the goal of the experiment first.')}
  const body={goal,job_name,project_type:projectChosen?projectType:'auto'};
  if(projectType==='coding'){body.github={repo:$('#gh-repo').value.trim(),collaborators:$('#gh-users').value};body.base_branch=$('#gh-base').value.trim()||'main'}
  const btn=$('[data-action="create-plan"]');btn.disabled=true;
  $('#plan-view').innerHTML='<span class="hint">Gemini is proposing settings; the code then checks them against the job…</span>';
  try{activePlan=await json('/plans',writeOptions(body));startingNew=false;renderPlan()}
  catch(e){if(e.code==='github-required'){setProject('coding',false);$('#gh-repo').focus()}
    $('#plan-view').innerHTML=`<div class="error">${esc(e.message)}</div>`}
  finally{btn.disabled=false}}
async function openPlan(id){try{activePlan=await json(`/plans/${encodeURIComponent(id)}`);startingNew=false;renderPlan();
  if(activePlan.kind==='coding'){await pollCodingEvents();renderCodingRun();if(activePlan.status==='running')followCodingRun()}
  else $('#coding-dashboard').hidden=true;
  $('#plan-view').scrollIntoView({behavior:'smooth',block:'center'})}catch(e){}}
async function decidePlan(approved){if(!activePlan)return;const field=$('#plan-feedback'),feedback=approved?'':field.value.trim();
  if(!approved&&!feedback){field.focus();return alert('Describe what Gemini should change before requesting a revised plan.')}
  try{activePlan=await json(`/plans/${encodeURIComponent(activePlan.thread_id)}/decision`,writeOptions({approved,feedback}));renderPlan();
    if(approved)(activePlan.kind==='coding'?followCodingRun():followNewRun())}
  catch(e){alert(e.message)}}
async function commitReport(id){if(!confirm('Approve this result and commit the report to the GitHub repository?'))return;
  try{const p=await json(`/plans/${encodeURIComponent(id)}/github-commit`,writeOptions());if(activePlan?.thread_id===id)activePlan=p;
    await refresh();renderPlan()}catch(e){alert(e.message)}}
function githubBlock(p){const g=p.github;if(!g)return'';
  const users=(g.collaborators||[]).map(u=>`<a href="https://github.com/${esc(u)}" target="_blank" rel="noopener">@${esc(u)}</a>`).join(', ');
  const commit=g.commit?`<a href="${esc(g.commit.url)}" target="_blank" rel="noopener">Committed ${esc(g.commit.commit_sha.slice(0,7))}</a>`
    :(p.status==='completed'&&p.report?`<button type="button" data-action="commit" data-id="${esc(p.thread_id)}">Commit report to GitHub</button>`:'');
  return`<div class="plan-meta" style="margin-top:8px">GitHub <a href="https://github.com/${esc(g.repo)}" target="_blank" rel="noopener">${esc(g.repo)}</a>
    · ${users} · ${g.verified?'<span class="status ok">IDs checked</span>':'<span class="status wait">IDs not checked</span>'} ${commit}</div>`}
function renderPlan(){const p=activePlan,el=$('#plan-view');if(!p)return;const plan=p.plan||{},configs=plan.configs||[],coding=p.kind==='coding',tasks=plan.tasks||[];
  const keys=[...new Set(configs.flatMap(c=>Object.keys(c)))];
  el.innerHTML=`<div class="plan-meta">${badge(p.status)} <strong style="color:var(--text)">${esc(p.goal)}</strong></div>
  <div class="plan-meta" style="margin-top:4px">${coding?'Coding project':esc(workloadName(p.job_name))} · ${coding?`base branch: <code>${esc(plan.base_branch||p.base_branch||'main')}</code>`:`how success is measured: <code>${esc(plan.objective||'—')}</code>`}
   · plan created by: ${esc(plan.source||'—')} · <code>${esc(p.thread_id)}</code></div>
  ${plan.rationale?`<p style="margin-top:8px">${esc(plan.rationale)}</p>`:''}
  ${configs.length?`<div class="card" style="margin-top:10px;overflow:auto"><table><thead><tr><th>#</th>${keys.map(k=>`<th>${esc(k)}</th>`).join('')}</tr></thead>
    <tbody>${configs.map((c,i)=>`<tr><td>${i+1}</td>${keys.map(k=>`<td>${k in c?fmt(c[k]):'<span class="sub">default</span>'}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`:''}
  ${tasks.length?`<div class="card" style="margin-top:10px;overflow:auto"><table><thead><tr><th>Task</th><th>Files</th><th>Acceptance test</th><th>Preferred agent</th></tr></thead><tbody>${tasks.map((t,i)=>`<tr><td><strong>${i}. ${esc(t.title)}</strong><div class="sub">${esc(t.instructions)}</div></td><td>${(t.allowed_files||[]).map(esc).join(', ')||'—'}</td><td><code>${esc((t.acceptance_command||[]).join(' '))}</code></td><td>${esc(t.agent||'automatic')}</td></tr>`).join('')}</tbody></table></div>`:''}
  ${(p.plan_problems||[]).length?`<p class="hint" style="margin-top:6px">The checker corrected: ${esc(p.plan_problems.join('; '))}</p>`:''}
  ${githubBlock(p)}
  ${p.status==='awaiting-approval'?`<p class="hint" style="margin-top:12px">${coding?`${tasks.length} ordered coding task${tasks.length===1?'':'s'} will alternate across eligible laptops`:`${configs.length} job${configs.length===1?'':'s'} will be shared by the laptops that are online now`}; the scheduler places each one when you approve:</p>
    <div class="split">${nodes.filter(n=>n.online&&!n.telemetry?.paused).map(n=>`<span class="status ok">${esc(n.name)}</span>`).join('')||'<span class="status wait">no laptop online yet</span>'}</div>`:''}
  ${p.status==='awaiting-approval'?`<div class="plan-actions"><button class="primary" type="button" data-action="approve">Approve and run</button>
    ${plannerMode==='fallback'?`<input id="plan-feedback" disabled aria-label="Feedback (unavailable)" placeholder="Gemini is not configured on this hub, so feedback cannot revise this plan"><button type="button" disabled>Request changes</button>`
      :`<input id="plan-feedback" aria-label="Feedback for the planner" placeholder="Describe what Gemini should change"><button type="button" data-action="revise">Request changes</button>`}</div>`:''}
  ${p.status==='running'?`<div class="row between" style="margin-top:10px"><p class="hint">Running. Live progress is shown below.</p>
    <button type="button" class="danger" data-action="stop-run">Stop experiment</button></div>`:''}
  ${p.report?`<h3 style="margin-top:12px">Report</h3><div class="report">${esc(p.report)}</div>`:''}
  ${p.error?`<div class="error">${esc(p.error)}</div>`:''}`;updateSteps()}
async function followNewRun(){const before=new Set(sweeps.map(s=>s.sweep_id));
  for(let i=0;i<40;i++){await new Promise(r=>setTimeout(r,1500));
    const fresh=(await json('/sweeps').catch(()=>[])).find(s=>!before.has(s.sweep_id));
    if(fresh){await selectSweep(fresh.sweep_id);$('#dashboard').scrollIntoView({behavior:'smooth',block:'start'});return}}}
let codingEvents=[],codingSeq=0,codingFor=null;
async function pollCodingEvents(){if(!activePlan||activePlan.kind!=='coding')return;
  if(codingFor!==activePlan.thread_id){codingFor=activePlan.thread_id;codingEvents=[];codingSeq=0}
  const fresh=await json(`/coding-runs/${encodeURIComponent(activePlan.thread_id)}/events?after=${codingSeq}`).catch(()=>[]);
  for(const e of fresh){codingEvents.push(e);codingSeq=Math.max(codingSeq,Number(e.seq)||0)}}
async function followCodingRun(){currentCoding=activePlan?.outcome||null;$('#coding-dashboard').hidden=false;$('#dashboard').hidden=true;
  $('#coding-dashboard').scrollIntoView({behavior:'smooth',block:'start'});
  for(let i=0;i<2400;i++){await new Promise(r=>setTimeout(r,1500));if(!activePlan||activePlan.kind!=='coding')return;
    const p=await json(`/plans/${encodeURIComponent(activePlan.thread_id)}`).catch(()=>null);await pollCodingEvents();
    if(p){activePlan=p;currentCoding=p.outcome||currentCoding;renderPlan();renderCodingRun();
      if(['completed','failed','partial','needs-human','cancelled','rejected'].includes(p.status))return}}}
function codingTasks(){const byId=new Map();
  for(const e of codingEvents){const id=e.task_id;if(!id)continue;const t=byId.get(id)||{task_id:id};
    if(e.type==='coding-assignment'||e.type==='coding-verification'){t.title=e.title||t.title||(e.type==='coding-verification'?'Independent final check':'');
      t.node_name=e.node_name;t.agent=e.agent;t.status='running';t.since=e.created_at}
    if(e.type==='coding-progress'){t.last=e.text;t.status=t.status==='queued'?'running':t.status}
    if(e.type==='coding-result'){t.status=e.status;t.result=e}
    if(e.type==='coding-reassign'){t.status='running';t.last=`moved to another laptop: ${e.reason}`}
    byId.set(id,t)}
  return [...byId.values()]}
function renderCodingRun(){const p=activePlan;if(!p||p.kind!=='coding'){$('#coding-dashboard').hidden=true;return}
  $('#coding-dashboard').hidden=false;$('#dashboard').hidden=true;const out=p.outcome||currentCoding||{};
  $('#coding-title').textContent=p.goal||'Coding task chain';
  $('#coding-sub').textContent=`${p.github?.repo||''} · ${out.branch||`mesh/${p.thread_id}`}`;
  const status=$('#coding-status');status.className=`status ${TONE[p.status]||''}`;status.textContent=LABELS[p.status]||p.status;
  $('#coding-stop').hidden=p.status!=='running';
  const tasks=codingTasks(),planned=(p.plan?.tasks||[]);
  const rows=tasks.length?tasks:planned.map((t,i)=>({task_id:`${p.thread_id}-${String(i).padStart(2,'0')}`,title:t.title,agent:t.agent,status:'queued'}));
  $('#coding-tasks').innerHTML=rows.length?rows.map((t,i)=>{const r=t.result||{},sha=r.commit_sha||'',url=sha&&p.github?.repo?`https://github.com/${p.github.repo}/commit/${sha}`:'';
    const g=r.guardian_note;const gtxt=g?`${g.verdict}${g.verdict!=='pass'?': '+(g.checks||[]).filter(c=>!c.passed).map(c=>c.detail).join('; '):''}`:'—';
    return`<tr><td><strong>${i+1}. ${esc(t.title||'Coding task')}</strong><div class="sub">${esc(t.last||r.reason||'')}</div></td><td>${esc(t.node_name||'—')}</td>
      <td>${esc(t.agent==='claude-code'?'Claude Code':t.agent==='codex'?'Codex':t.agent||'automatic')}</td><td>${badge(t.status||'queued')}</td>
      <td>${sha?`<a href="${esc(url)}" target="_blank" rel="noopener"><code>${esc(sha.slice(0,7))}</code></a>`:'—'}</td>
      <td>${r.test_passed===true?'passed':r.test_passed===false&&r.status?'failed':'—'}</td><td>${esc(gtxt)}</td></tr>`}).join('')
    :'<tr><td colspan="7" class="empty">Waiting for the first coding task.</td></tr>';
  const live=[...codingEvents].reverse().filter(e=>['coding-progress','coding-assignment','coding-result','coding-reassign','coding-verification','coding-cancelled'].includes(e.type)).slice(0,80);
  const who=e=>`${esc(e.node_name||nodeName(e.node_id||e.from_node)||'')}${e.agent?` · ${e.agent==='claude-code'?'Claude Code':'Codex'}`:''}`;
  const line=e=>e.type==='coding-progress'?esc(e.text):e.type==='coding-assignment'?`Task sent: <strong>${esc(e.title)}</strong>`:
    e.type==='coding-verification'?'Independent final check started':e.type==='coding-reassign'?`Moving the task: ${esc(e.reason)}`:
    e.type==='coding-cancelled'?'Stopped from the website':`Result: ${esc(LABELS[e.status]||e.status)}${e.commit_sha?` · commit <code>${esc(e.commit_sha.slice(0,7))}</code>`:''}${e.reason?` · ${esc(e.reason)}`:''}`;
  $('#coding-activity').innerHTML=live.length?live.map(e=>`<li><time>${clock(e.created_at)}</time><span class="who">${who(e)}</span><span>${line(e)}</span></li>`).join('')
    :`<li><time></time><span></span><span class="hint">${p.status==='running'?'Waiting for the first laptop to start…':'No activity recorded.'}</span></li>`;
  const now=$('#coding-now'),cur=tasks.find(t=>t.status==='running'),latest=live.find(e=>e.type==='coding-progress');
  now.hidden=!(p.status==='running'&&cur);
  if(!now.hidden)now.innerHTML=`<span class="spinner"></span><span><strong>${esc(cur.node_name||'')}</strong> · ${esc(cur.agent==='codex'?'Codex':'Claude Code')}: ${esc(latest&&latest.task_id===cur.task_id?latest.text:'starting…')}
    ${cur.since?`<span class="hint"> · for ${since(cur.since)}</span>`:''}</span>`}
async function stopRun(){if(!activePlan)return;
  if(!confirm('Stop this experiment? Running jobs and coding agents on every laptop are stopped, and its pending approvals are removed.'))return;
  try{activePlan=await json(`/plans/${encodeURIComponent(activePlan.thread_id)}/stop`,writeOptions());renderPlan();renderCodingRun();await refresh()}
  catch(e){alert(e.message)}}
function newExperiment(){startingNew=true;activePlan=null;current=null;events.clear();lastSeq=0;if(stream){stream.close();stream=null}
  $('#plan-goal').value='';$('#plan-view').innerHTML='<span class="hint">The suggested settings will appear here. Review them before starting.</span>';
  $('#dashboard').hidden=true;$('#coding-dashboard').hidden=true;$('#empty').hidden=false;
  $('#empty').textContent='Choose a goal above to create your next experiment. Past experiments remain available on the left.';
  renderSweepList();location.hash='experiments';$('#launcher').scrollIntoView({behavior:'smooth'});$('#plan-goal').focus()}

/* ---------- names ---------- */
function workloadName(n){return n==='fashion_mnist'?'Fashion-MNIST training':n==='smoke'?'Quick system test':(n||'Experiment')}
function friendlyRunName(job){const p=job.params||{};let s;
  if(p.hidden!==undefined)s=`Hidden layer: ${p.hidden}`;else if(p.lr!==undefined)s=`Learning rate: ${p.lr}`;
  else if(p.batch_size!==undefined)s=`Batch size: ${p.batch_size}`;
  else{const n=String(job.job_id||'').match(/-(\d+)(?:-|$)/)?.[1];s=n?`Configuration ${Number(n)}`:'Experiment run'}
  return /-v\d+$/.test(String(job.job_id||''))?`Verification · ${s}`:s}
function planForSweep(s){return plans.find(p=>p.outcome?.sweep_id===s.sweep_id)}
function nodeName(id){return nodes.find(n=>n.node_id===id)?.name||id||'—'}

/* ---------- data ---------- */
async function refresh(){try{
  const [s,n,a,p,r,au,av]=await Promise.all(['/sweeps','/nodes','/approvals','/plans','/runs','/audit','/audit/verify'].map(u=>json(u)));
  sweeps=s;nodes=n;approvals=a;plans=p;runs=r;auditEntries=au;auditState=av;
  $('#connection').textContent=stream?'Live':'Hub connected';$('#conn-dot').className='dot on';
  if(activePlan){const fresh=plans.find(x=>x.thread_id===activePlan.thread_id);
    if(fresh&&JSON.stringify(fresh)!==JSON.stringify(activePlan)&&!typing('#plan-view')){activePlan=fresh;renderPlan();renderCodingRun()}}
  else if(plans.length&&!startingNew){activePlan=plans.find(x=>x.status==='running')||plans[0];renderPlan()}
  const mlSweeps=sweeps.filter(x=>x.kind!=='coding');
  if(!current&&mlSweeps.length&&!startingNew&&activePlan?.kind!=='coding'){const live=mlSweeps.find(x=>x.status==='running')||mlSweeps[0];await selectSweep(live.sweep_id)}
  else if(current){const fresh=sweeps.find(x=>x.sweep_id===current.sweep_id);if(fresh)current={...current,...fresh}}
  renderAll();if(activePlan?.kind==='coding'){await pollCodingEvents();renderCodingRun()}}catch(e){$('#connection').textContent='Hub unavailable';$('#conn-dot').className='dot bad'}}
async function selectSweep(id){if(stream)stream.close();stream=null;startingNew=false;
  current=await json(`/sweeps/${encodeURIComponent(id)}`);events.clear();lastSeq=0;
  for(const e of await json(`/sweeps/${encodeURIComponent(id)}/events`))ingest(e,false);
  const p=planForSweep(current);if(p){activePlan=p;renderPlan()}
  connectStream();renderAll()}  // never switches page: auto-selection runs in the background
function connectStream(){if(!current)return;
  stream=new EventSource(`/sweeps/${encodeURIComponent(current.sweep_id)}/stream?after=${lastSeq}`);
  stream.addEventListener('sweep',e=>ingest(JSON.parse(e.data),true));
  stream.onopen=()=>{$('#connection').textContent='Live';$('#conn-dot').className='dot on'};
  stream.onerror=()=>{$('#connection').textContent='Reconnecting…'}}
function ingest(e,draw){if(e.seq!=null){if(events.has(String(e.seq)))return;events.set(String(e.seq),e);lastSeq=Math.max(lastSeq,Number(e.seq))}
  else events.set(`${e.type}-${events.size}`,e);
  if(e.type==='sweep-complete'&&current)current.status=e.status;if(draw)renderSweep()}
function jobsState(){const jobs={};
  for(const a of current?.assignments||[])jobs[a.job_id]={...a,status:a.node_id?'assigned':'unscheduled',metrics:[]};
  for(const e of events.values()){const id=e.job_id;if(!id)continue;
    const j=jobs[id]||(jobs[id]={job_id:id,node_id:e.node_id,node_name:e.node_name,params:{},reason:'',metrics:[],status:'queued'});
    if(e.type==='assignment'){Object.assign(j,{params:e.params||j.params,reason:e.reason||j.reason,node_id:e.node_id||j.node_id,
      node_name:e.node_name||j.node_name});if(!ACTIVE.includes(j.status))j.status='assigned';j.started=j.started||e.created_at}
    if(e.type==='status'){j.status=e.state;j.statusText=e.text;j.started=j.started||e.created_at}
    if(e.type==='metric'){j.metrics.push(e.metric);j.status='working'}
    if(e.type==='result'){j.run=e.run;j.status=e.run.status;j.ended=e.created_at}}
  for(const run of current?.runs||[]){const j=jobs[run.job_id]||(jobs[run.job_id]={job_id:run.job_id,node_id:run.node_id,params:{},metrics:[]});
    j.run=run;j.status=run.status;if(run.metrics?.length)j.metrics=run.metrics}
  for(const j of Object.values(jobs)){j.node_name=j.node_name||nodeName(j.node_id);
    j.guardian=(j.run?.verification_notes||[]).map(n=>`${n.stage}: ${n.verdict}`).join(' · ')}
  return jobs}
function progress(j){const step=j.metrics?.at(-1)?.step,total=Number(j.params?.epochs);
  if(step==null)return ACTIVE.includes(j.status)?'<span class="sub">starting…</span>':'—';
  const pct=total?Math.min(100,(Number(step)/total)*100):null;
  return`<div>step ${esc(step)}${total?` of ${total}`:''}</div>${pct!=null?`<div class="meter"><i style="width:${pct}%"></i></div>`:''}`}
function latest(j){const m=j.metrics?.at(-1)?.metrics;return m?Object.entries(m).map(([k,v])=>`${esc(k)} ${fmt(v)}`).join(' · '):'—'}

/* ---------- rendering ---------- */
const typing=sel=>!!document.activeElement?.closest(sel)&&document.activeElement.matches('input,textarea,select');
function renderAll(){renderSweepList();renderSweep();if(!typing('#my-computers'))renderComputers();if(!typing('#approvals'))renderApprovals();
  renderReports();updateReadiness();updateSteps();renderOnboard()}
function renderSweepList(){$('#sweep-list').innerHTML=sweeps.length?sweeps.slice(0,30).map(s=>{
  if(s.kind==='coding'){const p=plans.find(x=>x.thread_id===s.plan_id);  // coding runs open their plan, not a sweep view
    return`<button class="sweep-item ${activePlan?.thread_id===s.plan_id?'active':''}" data-action="open-plan" data-id="${esc(s.plan_id)}">
     <strong>${esc(p?.goal||'Coding run')}</strong><span>${badge(s.status)} coding · ${esc((p?.plan?.tasks||[]).length)} tasks</span></button>`}
  const p=planForSweep(s);
  return`<button class="sweep-item ${current?.sweep_id===s.sweep_id?'active':''}" data-sweep="${esc(s.sweep_id)}" title="${esc(s.sweep_id)}">
   <strong>${esc(p?.goal||`Sweep ${s.sweep_id.slice(0,8)}`)}</strong><span>${badge(s.status)} ${s.assignments?.length||0} jobs</span></button>`}).join('')
  :'<div class="hint" style="padding:0 10px">No experiments yet</div>'}
function renderSweep(){if(!current)return;$('#empty').hidden=true;$('#dashboard').hidden=false;
  const p=planForSweep(current);$('#sweep-title').textContent=p?.goal||`Sweep ${current.sweep_id.slice(0,8)}`;
  $('#sweep-sub').textContent=`${p?workloadName(p.job_name)+' · ':'Started from the command line · '}${current.sweep_id}`;
  const st=$('#sweep-status');st.className=`status ${TONE[current.status]||''}`;st.textContent=LABELS[current.status]||current.status;
  const jobs=jobsState(),list=Object.values(jobs);
  $('#k-total').textContent=list.length;$('#k-completed').textContent=list.filter(j=>j.status==='completed').length;
  $('#k-active').textContent=list.filter(j=>ACTIVE.includes(j.status)||j.status==='queued').length;
  $('#k-failed').textContent=list.filter(j=>['failed','rejected','timeout','unscheduled'].includes(j.status)).length;
  renderMachines(list);renderChart(list);renderActivity(jobs);
  $('#jobs').innerHTML=list.map(j=>`<tr><td><strong>${esc(friendlyRunName(j))}</strong><div class="sub"><code>${esc(j.job_id)}</code></div></td>
   <td><strong>${esc(j.node_name)}</strong><div class="sub clamp" title="${esc(j.reason||'')}">${esc(j.reason||'')}</div></td><td>${badge(j.status)}
   ${j.statusText&&!['completed','working'].includes(j.status)?`<div class="sub">${esc(j.statusText)}</div>`:''}</td>
   <td>${progress(j)}</td><td>${latest(j)}</td><td>${esc(j.guardian||'—')}${j.run?.reason&&j.status!=='completed'?`<div class="sub">${esc(j.run.reason)}</div>`:''}</td></tr>`).join('')}
function renderMachines(list){const used=new Set(list.map(j=>j.node_id).filter(Boolean));
  const ids=[...new Set([...used,...nodes.filter(n=>n.online).map(n=>n.node_id)])],hidden=nodes.filter(n=>!n.online&&!used.has(n.node_id)).length;
  const tone=s=>ACTIVE.includes(s)?'run':s==='completed'?'ok':['failed','rejected','timeout','unscheduled'].includes(s)?'bad':'wait';
  const order={run:0,wait:1,ok:2,bad:3};
  $('#nodes').innerHTML=`<div class="lanes">${ids.length?ids.map(id=>{const n=nodes.find(x=>x.node_id===id)||{name:nodeName(id)},t=n.telemetry||{},c=n.capabilities||{};
   const mine=list.filter(j=>j.node_id===id).sort((a,b)=>order[tone(a.status)]-order[tone(b.status)]);
   const running=mine.filter(j=>ACTIVE.includes(j.status)).length,doneN=mine.filter(j=>j.status==='completed').length;
   const state=t.paused?'paused':n.online===false?'offline':running?'working':'online';
   return`<div class="lane"><div class="lane-head"><div class="row between"><strong>${esc(n.name)}</strong>${badge(state)}</div>
     <div class="hw">${esc(c.accelerator||'cpu')} · ${esc(c.cpu_count??'?')} cores · ${fmt(Number(t.cpu_percent||0).toFixed(0))}% CPU busy
       · ${mine.length} job${mine.length===1?'':'s'} here, ${doneN} done</div>
     <div class="meter cpu"><i style="width:${Math.min(100,Number(t.cpu_percent||0))}%"></i></div></div>
     <div class="lane-jobs">${mine.length?mine.map(j=>`<div class="jobcard ${tone(j.status)}"><div class="row between"><strong>${esc(friendlyRunName(j))}</strong>${badge(j.status)}</div>
       <div class="sub">${ACTIVE.includes(j.status)&&j.started?`running for ${since(j.started)} · `:''}${latest(j)}</div>
       ${ACTIVE.includes(j.status)?`<div style="margin-top:4px">${progress(j)}</div>`:''}</div>`).join('')
     :`<div class="idle">${t.paused?'Paused by its owner: gets no work.':n.online===false?'Offline.':'No work in this experiment yet.'}</div>`}</div></div>`}).join('')
   :'<div class="empty">No laptops connected. Open the Setup guide to connect one.</div>'}</div>`
   +(hidden?`<div class="hint" style="padding:0 16px 14px">${hidden} offline computer${hidden>1?'s':''} not shown.</div>`:'')}
function renderChart(list){const svg=$('#chart');let metric='';
  const series=list.map((j,i)=>{const pts=(j.metrics||[]).map(m=>{const ent=Object.entries(m.metrics||{});
    const pair=ent.find(([k])=>k.toLowerCase().includes('loss'))||ent[0];if(pair)metric=metric||pair[0];
    return pair&&Number.isFinite(Number(pair[1]))?[Number(m.step),Number(pair[1])]:null}).filter(Boolean);
    return{label:friendlyRunName(j),node:j.node_name,pts,color:SERIES[i%SERIES.length]}}).filter(s=>s.pts.length);
  $('#chart-metric').textContent=metric?`${metric} by step`:'';
  if(!series.length){svg.innerHTML='<text x="380" y="125" text-anchor="middle">Waiting for the first results…</text>';$('#legend').innerHTML='';return}
  const all=series.flatMap(s=>s.pts),xmax=Math.max(1,...all.map(p=>p[0])),ymin=Math.min(...all.map(p=>p[1])),ymax=Math.max(...all.map(p=>p[1]));
  const range=Math.max(ymax-ymin,1e-6),X=x=>56+(x/xmax)*690,Y=y=>210-((y-ymin)/range)*190;let out='';
  for(let i=0;i<5;i++){const y=20+i*47.5;out+=`<line class="grid" x1="56" y1="${y}" x2="746" y2="${y}"/><text x="50" y="${y+4}" text-anchor="end">${fmt((ymax-i*range/4).toPrecision(3))}</text>`}
  out+=`<text x="746" y="232" text-anchor="end">step ${xmax}</text>`;
  for(const s of series)out+=`<path d="${s.pts.map((p,i)=>`${i?'L':'M'}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(' ')}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`;
  svg.innerHTML=out;$('#legend').innerHTML=series.map(s=>`<span><i style="background:${s.color}"></i>${esc(s.label)} · ${esc(s.node)}</span>`).join('')}
function renderActivity(jobs){const seen={},items=[];
  for(const e of events.values()){const j=jobs[e.job_id]||{},who=esc(friendlyRunName(j.params?j:{params:e.params,job_id:e.job_id})),on=esc(e.node_name||j.node_name||'');let txt='',cls='';
    if(e.type==='sweep-start')txt=`Experiment started with ${(current.assignments||[]).length} jobs`;
    else if(e.type==='assignment')txt=e.node_id?`${who} sent to <strong>${on}</strong>${(e.reason||'').match(/score=([\d.]+)/)?` (fit ${e.reason.match(/score=([\d.]+)/)[1]})`:''}`:`${who}: no computer fits (${esc(e.reason||'')})`;
    else if(e.type==='status'){if(seen[e.job_id]===e.state)continue;seen[e.job_id]=e.state;
      txt=`${who} on ${on||esc(j.node_name)}: ${esc(LABELS[e.state]||e.state)}${e.text&&e.state!=='working'?` · ${esc(e.text)}`:''}`;if(['failed','rejected'].includes(e.state))cls='k-bad'}
    else if(e.type==='result'){const r=e.run||{};txt=`${who} ${esc(LABELS[r.status]||r.status)} on ${esc(nodeName(r.node_id))}${r.reason&&r.status!=='completed'?`: ${esc(r.reason)}`:''}`;
      if(r.status!=='completed')cls='k-bad'}
    else if(e.type==='correction'){txt=`Self-correction (${esc(e.kind||'downsize')}): ${esc(e.reason)}`;cls='k-correction'}
    else if(e.type==='verification'){txt=`Cross-computer check ${esc(LABELS[e.verdict]||e.verdict)}: ${esc(e.reason)}`;cls=e.verdict==='reproduced'?'k-verification':'k-bad'}
    else if(e.type==='sweep-complete')txt=`Experiment ${esc(LABELS[e.status]||e.status)}`;
    if(txt)items.push(`<li><time>${clock(e.created_at)}</time><span class="${cls}">${txt}</span></li>`)}
  $('#activity').innerHTML=items.length?items.reverse().slice(0,60).join(''):'<li><time></time><span class="hint">No activity yet.</span></li>'}
function renderComputers(){$('#my-computers').innerHTML=nodes.length?nodes.map(n=>{const t=n.telemetry||{},g=n.grant||{},c=n.capabilities||{};
  const recent=runs.filter(r=>r.node_id===n.node_id).slice(0,3),ev=auditEntries.filter(e=>e.node_id===n.node_id).slice(-3);
  const cpu=Number(t.cpu_percent||0),ramFree=Number(t.ram_free_gb||0),ramTot=Number(c.ram_gb||0);
  return`<div class="card" data-node-limits="${esc(n.node_id)}"><div class="card-head"><div><h2>${esc(n.name)}</h2>
   <p>${esc(c.accelerator||'cpu')} · ${esc(c.cpu_count??'?')} cores${ramTot?` · ${fmt(ramTot)} GB`:''}</p></div>${badge(t.paused?'paused':n.online?'online':'offline')}</div>
   <div class="card-body"><div class="loads"><div>CPU ${cpu.toFixed(0)}%<div class="meter cpu"><i style="width:${Math.min(cpu,100)}%"></i></div></div>
   <div>${ramFree.toFixed(1)} GB free${ramTot?` of ${fmt(ramTot)}`:''}<div class="meter"><i style="width:${ramTot?Math.min(100,100-ramFree/ramTot*100):0}%"></i></div></div></div>
   <p class="hint" style="margin-top:8px">Coding agents: ${(t.coding_agents||[]).map(a=>`${esc(a.name||a.agent)} (${a.connected?'connected':'not connected'})`).join(', ')||'none connected'}</p>
   <p class="hint" style="margin-top:8px">${t.running_jobs?`Running ${t.running_jobs} job${t.running_jobs>1?'s':''} now`:'No job running'}${t.owner_active?' · owner is using it':''}
    · last jobs: ${recent.map(r=>`${esc(r.job_id)} (${esc(LABELS[r.status]||r.status)})`).join(', ')||'none'}</p>
   <div class="limits"><input name="max_cpus" type="number" min=".1" step=".1" value="${esc(g.max_cpus??'')}" placeholder="Max CPUs" aria-label="Max CPUs for ${esc(n.name)}">
    <input name="max_mem_gb" type="number" min=".1" step=".1" value="${esc(g.max_mem_gb??'')}" placeholder="Max GB" aria-label="Max memory GB for ${esc(n.name)}">
    <input name="max_job_seconds" type="number" min="1" value="${esc(g.max_job_seconds??'')}" placeholder="Max seconds per job" aria-label="Max seconds per job for ${esc(n.name)}">
    <input name="max_jobs_per_day" type="number" min="1" value="${esc(g.max_jobs_per_day??'')}" placeholder="Jobs per day" aria-label="Jobs per day for ${esc(n.name)}"></div>
   <div class="row between" style="margin-top:10px"><button type="button" data-action="save-limits" data-id="${esc(n.node_id)}">Save limits</button>
    <button type="button" class="${t.paused?'':'danger'}" data-action="${t.paused?'resume':'pause'}" data-id="${esc(n.node_id)}">${t.paused?'Resume':'Pause (kill switch)'}</button></div>
   <div class="row between" style="margin-top:10px"><span class="hint">Install this site on your phone and receive approval alerts.</span>
    <button type="button" data-action="subscribe-push" data-id="${esc(n.node_id)}">Enable phone alerts</button></div>
   <p class="hint" style="margin-top:8px">Audit: ${ev.map(e=>`${esc(e.action)} #${esc(e.seq)}`).join(' · ')||'no events yet'} · chain ${auditState.ok?'verified':'needs attention'}</p></div></div>`}).join('')
  :'<div class="card empty">No computers connected. See Connect to add one.</div>'}
function renderApprovals(){const pending=approvals.filter(a=>a.status==='pending'&&!(a.expires_at&&a.expires_at*1000<Date.now())),cnt=$('#approval-count');cnt.hidden=!pending.length;cnt.textContent=pending.length;
  $('#approvals').innerHTML=pending.length?pending.map(a=>`<div class="card" data-id="${esc(a.approval_id)}"><div class="card-head"><div><h2>${esc(a.job_id)}</h2>
   <p>on ${esc(a.node_name)} · ${a.kind==='coding-task'?`${esc(a.agent)} · ${esc(a.repo)}`:esc(a.image)}</p></div>${badge('input-required')}</div><div class="card-body">
   <p>${a.kind==='coding-task'?`Approve coding task: <strong>${esc(a.title)}</strong>. The node will check the diff before it commits or pushes.`:`Asks for ${esc(a.cpus)} CPU · ${esc(a.mem_gb)} GB · ${esc(a.timeout_s)} s. Lower the limits below to approve with less.`}</p>
   <div class="limits" ${a.kind==='coding-task'?'hidden':''}><input name="cpus" type="number" min=".1" step=".1" placeholder="CPUs" aria-label="CPUs"><input name="mem_gb" type="number" min=".1" step=".1" placeholder="GB" aria-label="Memory GB">
   <input name="timeout_s" type="number" min="1" placeholder="Seconds" aria-label="Seconds"></div>
   <div class="row" style="margin-top:10px"><button class="primary" type="button" data-action="approve-job" data-id="${esc(a.approval_id)}">Approve</button>
   <button class="danger" type="button" data-action="deny-job" data-id="${esc(a.approval_id)}">Deny</button></div></div></div>`).join('')
  :'<div class="card empty">No jobs waiting for approval.</div>'}
function renderReports(){const done=plans.filter(p=>p.report||p.status==='failed');
  $('#reports-list').innerHTML=done.length?done.map(p=>`<div class="card"><div class="card-head"><div><h2>${esc(p.goal)}</h2>
   <p>${esc(workloadName(p.job_name))} · <code>${esc(p.thread_id)}</code> · ${esc(clock(p.updated_at))}</p></div>${badge(p.status)}</div>
   <div class="card-body">${p.report?`<div class="report" style="margin-top:0">${esc(p.report)}</div>`:''}${p.error?`<div class="error">${esc(p.error)}</div>`:''}
   ${githubBlock(p)}<div style="margin-top:8px"><button class="link" type="button" data-action="open-plan" data-id="${esc(p.thread_id)}">Open experiment</button></div></div></div>`).join('')
  :'<div class="card empty">Completed experiment reports will appear here.</div>'}
function updateReadiness(){const ready=nodes.filter(n=>n.online&&!n.telemetry?.paused),box=$('#readiness'),top=$('#top-node-status');
  box.classList.toggle('ready',ready.length>0);
  $('#readiness-title').textContent=ready.length?`${ready.length} computer${ready.length===1?'':'s'} ready`:'No computers connected';
  $('#readiness-copy').textContent=ready.length?ready.map(n=>n.name).join(', '):'Start ExperimentMesh on a laptop (see Connect). You can still create and review a plan.';
  top.className=`status ${ready.length?'ok':'wait'}`;top.textContent=`${ready.length} computer${ready.length===1?'':'s'} online`}
function updateSteps(){const st=[nodes.some(n=>n.online),!!activePlan&&activePlan.status!=='awaiting-approval'&&activePlan.status!=='planned',current?.status==='completed'];
  document.querySelectorAll('.step').forEach((el,i)=>el.classList.toggle('done',!!st[i]))}

/* ---------- owner actions ---------- */
async function nodeControl(id,action,extra){const t=prompt(`Owner token to ${action==='update-limits'?'update':action} this computer`);if(!t)return;
  try{const d=await json(`/nodes/${encodeURIComponent(id)}/control`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({action,token:t,...extra})});
    if(action!=='update-limits'&&!d.delivered)alert('The computer is offline, so this was NOT delivered. Run mesh pause on that machine.');await refresh()}
  catch(e){alert(`Refused: ${e.message}`)}}
function saveLimits(id){const card=document.querySelector(`[data-node-limits="${CSS.escape(id)}"]`),limits={};
  for(const k of ['max_cpus','max_mem_gb','max_job_seconds','max_jobs_per_day']){const v=card.querySelector(`[name="${k}"]`).value;if(v)limits[k]=Number(v)}
  nodeControl(id,'update-limits',{limits})}
const b64url=buffer=>btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
async function signedPhoneDecision(approval,decision,limits){
  const raw=localStorage.getItem(`mesh-device-${approval.node_id}`);if(!raw)throw new Error('This approval requires the phone paired to this computer. Scan a new mesh join QR code on this phone.');
  const device=JSON.parse(raw);if(device.device_id!==approval.approver_device_id)throw new Error('This phone is not the device paired to this computer.');
  const signed_decision={approval_id:approval.approval_id,device_id:device.device_id,decision,issued_at:Date.now()/1000,
    limits,nonce:crypto.randomUUID().replaceAll('-',''),reason:decision==='denied'?'Denied by paired owner':'Approved by paired owner'};
  const key=await crypto.subtle.importKey('jwk',device.private_jwk,{name:'ECDSA',namedCurve:'P-256'},false,['sign']);
  const signature=await crypto.subtle.sign({name:'ECDSA',hash:'SHA-256'},key,new TextEncoder().encode(JSON.stringify(signed_decision)));
  return{signed_decision,device_signature:b64url(signature)} }
async function decideJob(id,decision){const approval=approvals.find(a=>a.approval_id===id);
  const card=document.querySelector(`[data-id="${CSS.escape(id)}"]`),limits={};
  for(const k of ['cpus','mem_gb','timeout_s']){const v=card.querySelector(`[name="${k}"]`).value;if(v)limits[k]=Number(v)}
  try{let body;if(approval?.approver_device_id)body=await signedPhoneDecision(approval,decision,limits);else{
      const token=prompt('Owner approval token');if(!token)return;body={decision,token,limits,reason:decision==='denied'?'Denied by owner':'Approved by owner'}}
    await json(`/approvals/${encodeURIComponent(id)}/decision`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});await refresh()
  }catch(e){alert(e.message)}}
function vapidBytes(value){const pad='='.repeat((4-value.length%4)%4),raw=atob((value+pad).replace(/-/g,'+').replace(/_/g,'/'));
  return Uint8Array.from([...raw].map(c=>c.charCodeAt(0)))}
async function subscribePush(id){
  if(!('serviceWorker'in navigator)||!('PushManager'in window)){alert('Push notifications are not supported in this browser. Install the site on a recent phone browser.');return}
  const token=prompt('Owner approval token');if(!token)return;
  try{const config=await json('/push/config');if(!config.available)throw new Error('Phone alerts are not configured on this hub yet.');
    const permission=await Notification.requestPermission();if(permission!=='granted')throw new Error('Notification permission was not granted.');
    const reg=await navigator.serviceWorker.ready;let subscription=await reg.pushManager.getSubscription();
    if(!subscription)subscription=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:vapidBytes(config.public_key)});
    await json('/push/subscriptions',{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({node_id:id,token,subscription:subscription.toJSON()})});alert('Phone approval alerts are enabled for this computer.')
  }catch(e){alert(`Could not enable alerts: ${e.message}`)}}

document.addEventListener('click',e=>{const el=e.target.closest('[data-action],[data-prompt],[data-project],[data-sweep]');if(!el)return;
  if(el.dataset.prompt){$('#plan-goal').value=el.dataset.prompt.replace('{w}',$('#plan-job').value==='fashion_mnist'?'Fashion-MNIST':'the quick system test');$('#plan-goal').focus();return}
  if(el.dataset.project)return setProject(el.dataset.project);
  if(el.dataset.sweep){location.hash='experiments';return selectSweep(el.dataset.sweep)}
  const id=el.dataset.id;({'ob-help':()=>{$('#onboard').hidden=true;store.set(OB_KEY,'1')},'stop-run':stopRun,'ob-start':()=>obShow('connect'),'ob-skip':obClose,'ob-done':obClose,
'ob-minus':()=>obSetCount(ob.count-1),'ob-plus':()=>obSetCount(ob.count+1),
   'ob-open':()=>{ob.open=Number(el.dataset.i);renderOnboard()},
   'ob-use':()=>{ob.laptops[Number(el.dataset.i)].name=el.dataset.name;renderOnboard()},
   'create-plan':createPlan,'new-experiment':newExperiment,approve:()=>decidePlan(true),revise:()=>decidePlan(false),
   commit:()=>commitReport(id),'open-plan':()=>{location.hash=`plan=${id}`},'save-limits':()=>saveLimits(id),pause:()=>nodeControl(id,'pause'),
   resume:()=>nodeControl(id,'resume'),'subscribe-push':()=>subscribePush(id),'approve-job':()=>decideJob(id,'approved'),'deny-job':()=>decideJob(id,'denied'),
   copy:()=>navigator.clipboard?.writeText(el.parentElement.innerText.replace(/\s*Copy$/,''))}[el.dataset.action]||(()=>{}))()});


/* ---------- guided start ---------- */
const OB_KEY='mesh-onboarded',REPO='https://github.com/samarthraj7/Agentic_Assignment_4.git';
const ob={count:2,laptops:[{name:'laptop-1'},{name:'laptop-2'}],open:0,shownConnected:new Set()};
const store={get:k=>{try{return localStorage.getItem(k)}catch{return null}},set:(k,v)=>{try{localStorage.setItem(k,v)}catch{}}};
const cleanName=v=>String(v||'').trim().replace(/[^A-Za-z0-9._-]/g,'-').slice(0,40)||'laptop';
function obShow(stage){$('#onboard').hidden=false;document.querySelectorAll('[data-ob]').forEach(s=>s.hidden=s.dataset.ob!==stage);
  if(stage==='connect')renderOnboard();window.scrollTo(0,0)}
function obClose(){$('#onboard').hidden=true;store.set(OB_KEY,'1');if(location.hash.slice(1)!=='experiments')location.hash='experiments';else show('experiments')}
function obSetCount(n){ob.count=Math.max(1,Math.min(10,n));
  while(ob.laptops.length<ob.count)ob.laptops.push({name:`laptop-${ob.laptops.length+1}`});
  ob.laptops.length=ob.count;renderOnboard()}
function onlineByName(name){return nodes.find(n=>n.online&&n.name.toLowerCase()===String(name).toLowerCase())}
function obCmd(text){return`<div class="cmd">${esc(text)}<button type="button" data-action="copy">Copy</button></div>`}
function renderOnboard(){if($('#onboard').hidden||$('[data-ob="connect"]').hidden||typing('#ob-laptops'))return;
  const hub=location.origin,done=ob.laptops.map(l=>!!onlineByName(l.name));
  const next=done.indexOf(false);
  // a laptop that just came online closes and the next one opens on its own
  ob.laptops.forEach((l,i)=>{if(done[i]&&!ob.shownConnected.has(l.name)){ob.shownConnected.add(l.name);if(ob.open===i&&next>=0)ob.open=next}});
  if(done[ob.open]&&next>=0)ob.open=next;
  const used=new Set(ob.laptops.map(l=>l.name.toLowerCase()));
  const spare=nodes.filter(n=>n.online&&!used.has(n.name.toLowerCase()));
  $('#ob-count').textContent=ob.count;
  $('#ob-laptops').innerHTML=ob.laptops.map((l,i)=>{const n=onlineByName(l.name),c=n?.capabilities||{},open=i===ob.open&&!n;
    return`<div class="laptop ${n?'connected':open?'current':''}"><div class="laptop-head">
      <div class="laptop-num">${n?'✓':i+1}</div><div class="grow"><strong>${esc(l.name)}</strong>
      <span class="hint">${n?`Connected · ${esc(c.platform||'')} · ${esc(c.cpu_count??'?')} cores${c.accelerator==='cuda'?' · GPU':''}`
        :open?'Run these on this laptop, in order':'Waiting for its turn'}</span></div>
      ${!n&&!open?`<button type="button" data-action="ob-open" data-i="${i}">Show steps</button>`:''}</div>
    ${open?`<div class="laptop-body">
      <label for="ob-name-${i}">Name for this laptop</label>
      <input id="ob-name-${i}" data-ob-name="${i}" value="${esc(l.name)}" aria-label="Name for laptop ${i+1}" style="max-width:280px">
      <ol>
        <li>Get the code (skip if it is already there):${obCmd(`git clone ${REPO} && cd Agentic_Assignment_4`)}</li>
        <li>Install it:${obCmd('python3 -m venv .venv && .venv/bin/pip install -e .')}</li>
        <li>Start Docker (on a Mac: <code>colima start</code>, or open Docker Desktop), then check the laptop is ready:
          ${obCmd(`HUB_URL=${hub} .venv/bin/python -m cli.mesh doctor`)}</li>
        <li>Connect it. Leave this terminal open while you work:${obCmd(`HUB_URL=${hub} NODE_NAME=${l.name} .venv/bin/python -m node.daemon`)}</li>
      </ol>
      <div class="waiting"><span class="spinner"></span>Waiting for <strong>${esc(l.name)}</strong> to come online…</div>
      ${spare.length?`<div class="already">Already online and not on this list:
        ${spare.map(n=>`<button type="button" data-action="ob-use" data-i="${i}" data-name="${esc(n.name)}">Use ${esc(n.name)}</button>`).join('')}</div>`:''}
    </div>`:''}</div>`}).join('');
  const k=done.filter(Boolean).length;
  $('#ob-status').textContent=`${k} of ${ob.count} laptop${ob.count>1?'s':''} connected`;
  const btn=$('#ob-done');btn.disabled=k===0;
  btn.textContent=k===ob.count?'Continue to the experiment →':k?`Continue with ${k} laptop${k>1?'s':''} →`:'Continue to the experiment →'}
document.addEventListener('change',e=>{const i=e.target.dataset?.obName;if(i===undefined)return;
  ob.laptops[i].name=cleanName(e.target.value);e.target.blur();renderOnboard()});
async function init(){document.querySelectorAll('.hub-url').forEach(s=>s.textContent=location.origin);
  if('serviceWorker'in navigator)navigator.serviceWorker.register('/service-worker.js').catch(()=>{});
  document.querySelectorAll('[data-cmd]').forEach(c=>c.insertAdjacentHTML('beforeend','<button type="button" data-action="copy">Copy</button>'));
  $('#hub-token').value=sessionStorage.getItem('mesh-token')||'';
  try{plannerMode=(await json('/health')).planner||'gemini'}catch{}
  try{const jobs=await json('/plan-jobs');$('#plan-job').innerHTML=jobs.map(j=>`<option value="${esc(j)}">${esc(workloadName(j))}</option>`).join('')}catch{}
  route();if(!store.get(OB_KEY)&&!location.hash)obShow('welcome');await refresh()}
setInterval(refresh,3000);
setInterval(()=>{if(current&&Object.values(jobsState()).some(j=>ACTIVE.includes(j.status)))renderMachines(Object.values(jobsState()))},1000);
setInterval(async()=>{if(current)try{for(const e of await json(`/sweeps/${encodeURIComponent(current.sweep_id)}/events?after=${lastSeq}`))ingest(e,true)}catch{}},5000);
init();
</script></body></html>"""
