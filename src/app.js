
"use strict";
const $=id=>document.getElementById(id);
const escape=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=(c,d=2)=>(c/100).toLocaleString("zh-CN",{minimumFractionDigits:d,maximumFractionDigits:d});
const big=n=>n>=1e8?(n/1e8).toFixed(2)+" 亿":n>=1e4?(n/1e4).toFixed(2)+" 万":String(n);
const pct=(p,base)=>base?((p/base-1)*100).toFixed(2)+"%":"—";
const time=t=>[Math.floor(t/3600),Math.floor(t%3600/60),Math.floor(t%60)].map(x=>String(x).padStart(2,"0")).join(":");
const preciseTime=t=>{const ms=Math.round(t*1000);return time(Math.floor(ms/1000))+(ms%1000?"."+String(ms%1000).padStart(3,"0"):"")};
const sideLabel=x=>x==="B"?"买入":"卖出";
const sign=n=>n>0?"red":n<0?"green":"";
let mode="lab",s,bars=[],period="line",followFirstTrade=false,who=0,speed=30,playing=false,busy=false,playbackRequest=null,draggingSeek=false;
let auto=false,autoDelay=1200,autoTimer=null;
const savedPercent=Number(localStorage.getItem("chartPercent")),savedHeight=Number(localStorage.getItem("chartHeight"));
let showMA=localStorage.getItem("chartMA")!=="off";
let showAverage=localStorage.getItem("showAverage")!=="off";
let chartScale=localStorage.getItem("chartScale")==="fixed"?"fixed":"auto";
let chartPercent=savedPercent>=1&&savedPercent<=100?savedPercent:10;
let chartHeight=savedHeight>=140&&savedHeight<=360?savedHeight:230;
const applyChartHeight=()=>document.documentElement.style.setProperty("--chart-height",chartHeight+"px");
applyChartHeight();
let startReal=0,startMarket=0,viewBars=[],chartPositions=[],chartIndex=null;
const room=()=>auto?"auto":mode;
const workspace=new URL(location.href).searchParams.get("workspace")||"main";
$("homeLink").href="/?workspace="+encodeURIComponent(workspace);
const isTest=workspace==="test",storagePrefix=isTest?"test/":"";
const bookName=isTest?"测试账本":"正式账本";
const modeNames={lab:"双账户手动",auto:"随机演示",history:"历史交易",sim:"未来行情"};
const api=(name,extra="",scope=room())=>`/api/${name}?mode=${scope}&workspace=${encodeURIComponent(workspace)}${extra}`;
async function get(url){const r=await fetch(url);if(!r.ok) throw Error("读取失败");return r.json()}
function notice(msg,err=false){$("notice").textContent=msg;$("notice").className=err?"error":""}
function stop(){playing=false;$("newsTicker").getAnimations().forEach(a=>a.cancel());clearTimeout(autoTimer);autoTimer=null;if($("autoPlay"))$("autoPlay").textContent="▶ 连续播放";if($("play"))$("play").textContent="▶ 播放";updateOrderGuide()}
function resetTimer(){startReal=performance.now();startMarket=s.t}
function selectAccount(index){
 who=index??0;
 const a=s.accounts[who];
 if(a?.registered&&!a.closed)sessionStorage.setItem(storagePrefix+"tradingAccount/"+s.room,a.name)
}
function restoreAccount(){
 const name=sessionStorage.getItem(storagePrefix+"tradingAccount/"+s.room),active=registered();
 selectAccount(active.find(i=>s.accounts[i].name===name)??active[0])
}
async function applyState(data,rebuild=false){
 const sceneChanged=s.day!==data.day||s.room!==data.room;
 const newRound=(s.dayRound||1)!==(data.dayRound||1);
 const accountsChanged=rebuild||sceneChanged||newRound||s.accounts.length!==data.accounts.length;
 s=data;
 if(sceneChanged){bars=[];chartIndex=null;followFirstTrade=false}
 if(newRound){stop();chartIndex=null;period="line";followFirstTrade=false}
 if(followFirstTrade&&s.printCount){period="line";followFirstTrade=false}
 if(accountsChanged){restoreAccount();setup()}
 render();
 if(sceneChanged){bars=await get(api("history"));drawSpark();draw()}
}
async function action(body){
 if(playbackRequest && !await playbackRequest)return false;
 if(busy){notice("正在处理上一项操作，请稍候。",true);return false}
 busy=true;
 try{
  const r=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...body,workspace,mode:room(),rev:s.rev})});
  const data=await r.json();
  if(!r.ok){
   if(r.status===409){stop();await applyState(await get(api("state")),true)}
   if(r.status>=500||body.action==="advance"||body.action==="auto_step")stop();
   notice(data.error||"操作失败",true);return false
  }
  await applyState(data,["account","close_account","auto_seed"].includes(body.action));
  return true
 }catch(e){stop();notice(e.message,true);return false}finally{busy=false}
}
async function load(next,demo=false,freshDemo=false){
 stop();if(playbackRequest)await playbackRequest;
 if(busy){notice("正在处理上一项操作，请稍候。",true);return}
 const scope=demo?"auto":next;
 busy=true;
 try{
  let [state,h]=await Promise.all([get(api("state","",scope)),get(api("history","",scope))]);
  if(demo&&(freshDemo||!state.accounts.every(a=>a.systemOwned))){
   const response=await fetch("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({workspace,mode:"auto",rev:state.rev,action:"auto_seed",seed:state.demo.seed})});
   const newState=await response.json();if(!response.ok)throw Error(newState.error||"演示开户失败");state=newState
  }
  mode=next;auto=demo;s=state;bars=h;restoreAccount();sessionStorage.setItem(storagePrefix+"tradingMode",scope);
  const address=new URL(location.href);address.searchParams.set("mode",scope);history.replaceState(null,"",address);
  followFirstTrade=!auto&&!s.printCount;period=followFirstTrade?"day":"line";chartIndex=null;setup();render();notice("")
 }catch(e){notice(e.message,true)}finally{busy=false}
}
function table(headers,rows,empty="暂无记录"){return `<table><thead><tr>${headers.map(h=>`<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.length?rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join("")}</tr>`).join(""):`<tr><td class="empty" colspan="${headers.length}">${empty}</td></tr>`}</tbody></table>`}
function modal(title,html){$("dTitle").textContent=title;$("details").innerHTML=html;if(!$("drawer").open)$("drawer").showModal()}
function registered(){return s.accounts.map((a,i)=>a.registered&&!a.closed?i:-1).filter(i=>i>=0)}
function initialDealer(side){const active=registered(),key=side==="B"?"free":"sellable";return active.reduce((best,i)=>s.accounts[i][key]>s.accounts[best][key]?i:best,active[side==="S"&&active.length>1?1:0])}
function accountOptions(selected){return registered().map(i=>`<option value="${i}" ${i===selected?"selected":""}>${escape(s.accounts[i].name)}</option>`).join("")}
function accountForm(){
 stop();const lab=mode==="lab";
 const flexible=lab;
 const walletFields=(id,title,cash,shares)=>`<fieldset class="opening-wallet"><legend>${title}</legend><label>账户名称<input id="${id}" maxlength="24" required></label><div class="dual"><label>初始现金（元）<input id="${id}Cash" type="number" min="0" max="1000000000000" step=".01" value="${cash}" required></label><label>初始持股（股）<input id="${id}Shares" type="number" min="0" max="1000000000" step="1" value="${shares}" required></label></div></fieldset>`;
 const fields=lab?'<label>起始角色<select id="capitalRoles"><option value="standard">A 持资金 · B 持股</option><option value="reverse">A 持股 · B 持资金</option></select></label>'+walletFields("nameCash","账户 A",100000,0)+walletFields("nameStock","账户 B",0,10000):'<label>账户名称<input id="nameCash" maxlength="24" required></label>';
 modal(lab?"开立双账户":"开立交易账户",`<form id="opening" class="dialog-form">${fields}<p>${flexible?"现金和持股可自由组合。初始股票按开户时的市价建成本，当日可卖。":"初始现金 100,000 元，持股 0 股。开户后可在委托区播放行情或逐步推进。"} 旧版未命名账户沿用已有余额。</p><button class="primary">确认开户</button><p id="openMessage" role="status"></p></form>`);
 if(lab)$("capitalRoles").onchange=e=>{const reverse=e.target.value==="reverse";$("nameCashCash").value=reverse?0:100000;$("nameCashShares").value=reverse?10000:0;$("nameStockCash").value=reverse?100000:0;$("nameStockShares").value=reverse?0:10000};
 $("opening").onsubmit=async e=>{e.preventDefault();const name=$("nameCash").value;const body=lab?{names:[name,$("nameStock").value]}:{name};
  if(flexible){
   const ids=lab?["nameCash","nameStock"]:["nameCash"];
   const config=ids.map(id=>({cash:$(id+"Cash").value,shares:$(id+"Shares").value}));
   if(config.some((c,i)=>Number(c.cash)!==(i===0?100000:0)||Number(c.shares)!==(i===1?10000:0)))body.endowments=config
  }
  if(await action({action:"account",...body})){selectAccount(registered().find(i=>s.accounts[i].name===name.trim().normalize("NFKC"))??registered()[0]);setup();render();$("drawer").close();notice(lab?"开户成功，可以提交报价。":"开户成功，已选中当前账户。")}
  else $("openMessage").textContent=$("notice").textContent
 }
}
async function manageAccounts(){
 stop();
 const active=registered();
 const rows=active.map(i=>{const a=s.accounts[i];return [escape(a.name),a.opened||"—",fmt(a.free),fmt(a.locked),a.shares,a.sellable,fmt(a.profit),mode==="lab"?"—":`<button data-switch="${i}">${who===i?"当前账户":"切换"}</button>`,!auto&&mode!=="lab"?`<button data-close-wallet="${i}">销户</button>`:"—"]});
 const archive=auto?[]:await get(api("closed"));
 modal("账户管理",table(["账户","开户交易日","可用资金","冻结资金","持仓","可卖","总盈亏","",""],rows,"当前模式尚未开户")+
  (auto?'<p>本轮系统账户在开始下一轮时自动删除。</p>':mode!=="lab"||!rows.length?'<button id="newFromManage" class="primary">开立账户</button>':'<button id="closePair">结束双账户并销户</button>')+
  (mode==="history"?'<button id="sceneFromManage">历史场次</button>':'')+
  (archive.length?'<h3>已销户</h3>'+table(["账户","销户交易日","封存总资产",""],archive.map(([id,name,date,equity])=>[escape(name),date,fmt(equity),`<button data-archive="${id}">交割记录</button>`])):""));
 document.querySelectorAll("[data-switch]").forEach(el=>el.onclick=()=>{selectAccount(+el.dataset.switch);setup();render();$("drawer").close()});
 document.querySelectorAll("[data-close-wallet]").forEach(el=>el.onclick=()=>confirmClosure(+el.dataset.closeWallet));
 document.querySelectorAll("[data-archive]").forEach(el=>el.onclick=()=>closedDetails(+el.dataset.archive));
 if($("closePair"))$("closePair").onclick=()=>confirmClosure(active[0]);
 if($("newFromManage"))$("newFromManage").onclick=accountForm;
 if($("sceneFromManage"))$("sceneFromManage").onclick=pickHistory
}
function confirmClosure(i){
 const pair=mode==="lab",owners=pair?registered():[i],name=s.accounts[i].name;
 const rows=owners.map(j=>{const a=s.accounts[j];return [escape(a.name),fmt(a.cash),a.shares,fmt(a.locked),a.stockLocked,fmt(a.equity),fmt(a.profit)]});
 modal(pair?"确认结束双账户并销户":"确认销户",table(["账户","现金余额","持股","冻结资金","冻结股数","总资产","总盈亏"],rows)+
 '<p>确认后撤销全部未成余单，按当前估值封存现金、持股和盈亏。交割记录可随时查询，账户名称保留。</p><button id="backManage">返回</button> <button id="confirmClosure" class="primary">确认销户</button><p id="closeResult"></p>');
 $("backManage").onclick=manageAccounts;
 $("confirmClosure").onclick=async()=>{if(await action({action:"close_account",who:i,confirmName:name,pair})){setup();render();await manageAccounts();notice("销户完成，流水已封存")}else $("closeResult").textContent=$("notice").textContent}
}
async function closedDetails(id){
 const saved=await get(api("closed","&id="+id)),a=saved.account;
 function show(kind,offset){
  const headers={orders:["单号","日期","方向","限价","委托股数","最终状态"],trades:["单号","日期","方向","成交价","股数","费用"],ledger:["单号","日期","事项","现金变动","可用余额","可卖股份"]};
  const rows=saved[kind].slice().reverse().slice(offset,offset+40).map(o=>kind==="orders"?
   [o.id,o.day,sideLabel(o.side),fmt(o.p),o.n,o.status]:kind==="trades"?
   [o.id,o.day,sideLabel(o.side),fmt(o.p),o.n,fmt(o.fees.reduce((sum,x)=>sum+x,0))]:
   [o.id,o.day,o.kind,fmt(o.amount),fmt(o.free),o.sellable]);
  modal(a.name+" · 交割记录",`<p>${saved.day} · 封存净值 ${fmt(a.equity)} 元 · 总盈亏 ${fmt(a.profit)} 元 · 持股 ${a.shares} 股</p><div class="recordtabs">${Object.entries({orders:"委托",trades:"成交",ledger:"资金流水"}).map(([k,v])=>`<button data-frozen-view="${k}" class="${kind===k?"on":""}">${v}</button>`).join("")}</div>`+
   table(headers[kind],rows)+`<div class="pagination"><button id="backManage">账户管理</button><button id="previousClosed" ${offset?"":"disabled"}>上一页</button><button id="nextClosed" ${offset+40<saved[kind].length?"":"disabled"}>下一页</button></div>`);
  document.querySelectorAll("[data-frozen-view]").forEach(b=>b.onclick=()=>show(b.dataset.frozenView,0));
  $("backManage").onclick=manageAccounts;$("previousClosed").onclick=()=>show(kind,offset-40);$("nextClosed").onclick=()=>show(kind,offset+40)
 }
 show("orders",0)
}
async function pickHistory(){
 stop();
 try{
  const [days,scenes]=await Promise.all([get(api("calendar")),get(api("scenes"))]);
  const months=[...new Set(days.map(d=>d.slice(0,7)))];
  const opts=values=>values.map(v=>`<option>${v}</option>`).join("");
  modal("选择历史交易日",`<div class="dialog-form"><label>月份<select id="pickMonth">${opts(months)}</select></label><label>可交易日<select id="pickDate"></select></label><p>可选 ${days[0]} 至 ${days.at(-1)} 的实际交易日。新场次从开盘前开始，独立开户。已有场次可从下方继续。</p><button id="goDate" class="primary">从此日新开场次</button><p id="pickmsg"></p></div>`+
  (scenes.length?'<h3>继续已有场次</h3>'+table(["起始日","当前进度","账户",""],scenes.map(([id,start,day,names])=>[start,day,escape(names||"未开户"),`<button data-scene="${escape(id)}">继续</button>`])):""));
  const update=()=>{$("pickDate").innerHTML=opts(days.filter(d=>d.startsWith($("pickMonth").value)))};
  $("pickMonth").value=s.day.slice(0,7);update();$("pickDate").value=s.day;$("pickMonth").onchange=update;
  async function enter(body){if(await action(body)){$("drawer").close();notice("已进入 "+s.day)}else $("pickmsg").textContent=$("notice").textContent}
  $("goDate").onclick=()=>enter({action:"choose",date:$("pickDate").value});
  document.querySelectorAll("[data-scene]").forEach(el=>el.onclick=()=>enter({action:"resume",scene:el.dataset.scene}))
 }catch(e){notice(e.message,true)}
}
function setup(){
 draggingSeek=false;
 document.querySelectorAll("[data-mode]").forEach(b=>b.classList.toggle("on",b.dataset.mode===mode));
 $("dayTicks").hidden=mode!=="history";$("matchReplay").hidden=mode!=="lab";
 const lab=mode==="lab";$("clockPanel").hidden=lab;$("tradeTitle").textContent=lab?"双账户报价":"委托下单";$("feeLabel").textContent=lab?"零费率":"T+1";
 const last=((s.last||s.prev)/100).toFixed(2);
 function leg(side){return `<div class="leg"><h3 class="${side==="B"?"red":"green"}">${sideLabel(side)}委托</h3><select id="who${side}" aria-label="${sideLabel(side)}账户">${accountOptions(initialDealer(side))}</select><label>限价（元）<input id="p${side}" type="number" min="0.01" step=".01" value="${last}"></label><label>数量（股）<input id="n${side}" type="number" min="1" step="100" value="100"></label></div>`}
 $("form").innerHTML=lab?`<div class="dual">${leg("B")}${leg("S")}</div><div class="tradebottom"><button id="pair" class="primary">提交双边报价</button><button type="button" id="preview">试算</button></div><details class="order-options"><summary>委托选项</summary><div class="inline"><button id="ladderOrder">阶梯报价</button><button data-single="B">仅报买单</button><button data-single="S">仅报卖单</button><select id="first" aria-label="报单顺序"><option value="S">卖单先入簿</option><option value="B">买单先入簿</option></select></div></details>`:
 `<div class="inline"><label class="field grow">当前账户<select id="user">${accountOptions(who)}</select></label><button id="newAcct">开户</button></div><div class="dual"><label class="field">方向<select id="side"><option value="B">买入</option><option value="S">卖出</option></select></label><label class="field">类型<select id="kind"><option>限价</option>${mode==="sim"?"<option>收盘定价</option>":""}</select></label><label class="field">限价（元）<input id="pOne" type="number" step=".01" value="${last}"></label><label class="field">数量（股）<input id="nOne" type="number" step="100" value="100"></label></div><div class="tradebottom"><button id="submitOne" class="primary">提交委托</button><button type="button" id="preview">试算</button></div>`;
 function order(side){return {side,who:Number($("who"+side).value),price:$("p"+side).value,qty:$("n"+side).value}}
 async function submit(orders){
  if(!await action({action:"submit",orders}))return;
  const reports=s.orders.slice(0,orders.length).reverse().map(o=>
   `委托 #${o.id} ${sideLabel(o.side)} · ${o.status} · 已成 ${o.n-o.left-o.canceled} 股 · 待成 ${o.left} 股`);
  notice(reports.join("\n"))
 }
 function ticket(){
  if(!lab)return [{side:$("side").value,who,price:$("pOne").value,qty:$("nOne").value,kind:$("kind").value}];
  const first=$("first").value;return [order(first),order(first==="B"?"S":"B")]
 }
 $("preview").onclick=()=>previewOrders(ticket());
 if(lab){$("ladderOrder").onclick=ladderTicket;$("pair").onclick=()=>submit(ticket());document.querySelectorAll("[data-single]").forEach(b=>b.onclick=()=>submit([order(b.dataset.single)]))}
 else{$("user").onchange=e=>{selectAccount(Number(e.target.value));render()};$("submitOne").onclick=()=>submit(ticket());
 $("newAcct").onclick=accountForm;$("kind").onchange=$("side").onchange=updateOrderGuide;}
 $("sessionAction").innerHTML=lab?'<button id="labNext">下一交易日 →</button>':"";
 if(lab){
 $("sessionAction").innerHTML='<div class="inline"><div class="segments"><button id="manual" class="'+(!auto?"on":"")+'">手动报价</button><button id="random" class="'+(auto?"on":"")+'">随机演示</button></div>'+(!auto?'<button id="labNext">下一交易日 →</button>':'')+'</div>';
 $("manual").onclick=()=>load("lab",false);$("random").onclick=()=>load("lab",true,true);
 if(!auto)$("labNext").onclick=nextDay;
 else{
 $("tradeTitle").textContent="随机交易";
 $("form").innerHTML='<div class="dual"><label class="field">新一轮种子<input type="number" min="0" max="2147483647" id="seed" value="'+s.demo.seed+'"></label><label class="field">播放间隔<select id="delay"><option value="600">0.6 秒</option><option value="1200">1.2 秒</option><option value="2400">2.4 秒</option></select></label></div><div class="tradebottom"><button class="primary" id="autoPlay">▶ 连续播放</button><button id="autoStep">下一步</button></div><div class="autolog"><strong id="stepNumber"></strong><p id="stepReason"></p></div><button class="link" id="restart">按此种子新开一轮</button> <button class="link" id="demoCapital">配置演示资产</button> <button class="link" id="process">过程记录 ↗</button>';
 $("demoCapital").onclick=demoCapital;
 $("delay").value=autoDelay;$("delay").onchange=()=>{autoDelay=+$("delay").value};
 async function nextAuto(){
  if(busy)return false;
  if(!s.demo.index && $("seed").valueAsNumber!==s.demo.seed){
   if(!await action({action:"auto_seed",seed:$("seed").valueAsNumber,endowments:currentDemoFunds()}))return false;
  }
  return action({action:"auto_step"})
 }
 async function tick(){if(!playing||!auto)return;if(!await nextAuto())return; if(playing&&auto){$("autoPlay").textContent="❚❚ 暂停";autoTimer=setTimeout(tick,autoDelay)}}
 $("autoPlay").onclick=()=>{if(playing){stop();return}if(busy)return;playing=true;tick()};$("autoStep").onclick=()=>{stop();if(!busy)nextAuto()};
 $("restart").onclick=async()=>{stop();const endowments=currentDemoFunds();if(await action({action:"auto_seed",seed:$("seed").valueAsNumber,endowments}))notice("新一轮已就绪，当前步数已归零。")};
 $("process").onclick=()=>{stop();modal("最近 80 步",table(["步数","交易日","发生了什么"],s.demo.log.slice().reverse().map(r=>[r[0],r[1],escape(r[2])]))) };
 }
 }
 if(!lab){
 $("clockPanel").innerHTML=`<strong id="clock"></strong><button id="play">▶ 播放</button><button id="step">下一事件</button><label>倍速 <select id="speed">${Array.from({length:60},(_,i)=>`<option value="${i+1}" ${speed===i+1?"selected":""}>1:${i+1}</option>`).join("")}</select></label><input id="seek" type="range" step="any" min="33300" max="${s.marketEnd}" aria-label="仅向前快进"><span id="seekTime"></span>${mode==="sim"?'<select id="style" aria-label="下一个交易日风格"><option>随机</option><option>上涨</option><option>下跌</option><option>震荡</option></select><button id="restartDay">重开当日</button>':'<button id="pick">选择交易日</button>'}<button id="next">下一交易日 →</button>`;
 $("play").onclick=()=>{if(playing){stop();return}playing=true;resetTimer();$("play").textContent="❚❚ 暂停";updateOrderGuide()};$("speed").onchange=e=>{speed=Number(e.target.value);resetTimer()};
 $("step").onclick=()=>{stop();action({action:"step"})};$("next").onclick=nextDay;
 $("seek").oninput=e=>{draggingSeek=true;$("seekTime").textContent=time(+e.target.value)};
 $("seek").onchange=async e=>{const value=+e.target.value,target=value>=s.marketEnd?s.marketEnd:Math.floor(value);draggingSeek=false;stop();if(target<s.t){notice("时钟只能向前。",true);render();return}await action({action:"advance",target});render()};
 $("seek").onblur=()=>{if(draggingSeek){draggingSeek=false;render()}};
 if($("pick"))$("pick").onclick=pickHistory;
 if($("restartDay"))$("restartDay").onclick=confirmRestart;
 }
 if(!registered().length){
  $("form").innerHTML='<div class="open-gate"><div class="capital-icon" aria-hidden="true">¥</div><p>默认开户资金</p><strong>100,000<small> 元</small></strong><p>'+(lab?"两户现金与初始持股均可自选":"资金、持仓与盈亏独立核算")+'</p><button class="primary" id="openGate">立即开户</button></div>';
  $("openGate").onclick=accountForm;
 }
}
function updateOrderGuide(){
 const guide=$("orderGuide");
 guide.hidden=!s||mode==="lab"||!$("submitOne");
 if(guide.hidden)return;
 const phase=s.phase,kind=$("kind").value,closed=phase==="已收盘";
 const accepting=s.acceptedKinds.includes(kind);
 $("submitOne").disabled=$("preview").disabled=!accepting;
 $("guideStatus").textContent=phase+" · "+(closed?"已结束":playing?"播放中":"已暂停");
 $("guidePlay").hidden=closed;
 $("guidePlay").textContent=playing?"暂停行情":"播放行情";
 const jump=$("guideJump");
 const target=s.t<34200?34200:phase==="午间休市"?46800:null;
 const lastDate=mode==="history"&&s.day>=s.lastDay;
 jump.hidden=(target===null&&!closed)||(closed&&lastDate);
 jump.textContent=closed?"进入下一交易日 →":target===34200?"快进至 09:30 连续竞价 →":"快进至 13:00 下午开市 →";
 jump.onclick=async()=>{
  if(closed){nextDay();return}
  stop();if(playbackRequest)await playbackRequest;
  if(target>s.t)await action({action:"advance",target})
 };
 const hints={
  "开盘集合":"可以先报限价单。播放行情，或快进到连续竞价，系统会依次处理途中所有成交。",
  "开盘间隔":"开盘集合竞价已结束，09:30 恢复限价申报。",
  "午间休市":"午休期间暂停受理新单，已有余单保留，13:00 继续撮合。",
  "收盘集合":"限价单等待收盘集合撮合，可撤回未成余量。",
  "竞价收盘":mode==="sim"?"日间限价申报已结束。可选收盘定价，15:05 起按收盘价撮合。":"日间申报已结束，推进至最后一笔即可查看完整逐笔。",
  "盘后定价":"请选择收盘定价，符合收盘价的委托按申报先后撮合。",
  "已收盘":lastDate?"已到历史数据末日，可在“选择交易日”中新开或继续已有场次。":"当日交易已结束。进入下一交易日后，当天买入的股份转为可卖。"
 };
 let hint=hints[phase]||"点五档报价可填入限价。有可成交对手量时即使暂停也能成交，余单随行情继续撮合。";
 if(kind==="收盘定价"&&accepting&&s.t<54300)hint="收盘定价单按当日收盘价撮合。15:05 前可先申报，推进到盘后观察成交。";
 if(accepting&&$("side").value==="S"&&!s.accounts[who]?.sellable)
  hint=s.accounts[who]?.shares?"当前可卖 0 股。当天买入次日可卖，已挂卖部分可撤单解冻。":"当前持股 0 股。买入成交后，下一个交易日可卖。";
 $("guideText").textContent=hint;
}
$("guidePlay").onclick=()=>$("play")?.click();

function ladderTicket(){
 stop();
 modal("阶梯报价",`<form id="ladderForm" class="dialog-form"><div class="dual"><label>报价账户<select id="ladderWho">${accountOptions(initialDealer("S"))}</select></label><label>方向<select id="ladderSide"><option value="S">卖出 · 逐档提高</option><option value="B">买入 · 逐档降低</option></select></label></div><div class="dual"><label>第一档价格（元）<input type="number" id="ladderPrice" min=".01" step=".01" value="${fmt(s.last||s.prev).replaceAll(",","")}" required></label><label>每档数量（股）<input type="number" id="ladderQty" min="100" max="1000000" step="100" value="100" required></label><label>档数<input type="number" id="ladderCount" min="2" max="10" value="3" required></label><label>档距（分）<input type="number" id="ladderStep" min="1" max="100" value="1" required></label></div><p id="ladderReadout"></p><p>每一档都是本账户的真实模拟委托，按价格和提交顺序撮合。任一档申报失败时整组撤回。</p><button class="primary">提交阶梯报价</button><p id="ladderMessage" role="status"></p></form>`);
 const form=$("ladderForm");
 function ticket(){return {action:"ladder",who:+$("ladderWho").value,side:$("ladderSide").value,price:$("ladderPrice").value,qty:$("ladderQty").value,levels:+$("ladderCount").value,stepTicks:+$("ladderStep").value}}
 function update(){const v=ticket(),first=Math.round(Number(v.price)*100),last=first+(v.side==="B"?-1:1)*(v.levels-1)*v.stepTicks;
  $("ladderReadout").textContent=Number.isFinite(last)&&v.levels>=2?`报价 ${fmt(first)} 至 ${fmt(last)} 元 · 共 ${(v.qty*v.levels).toLocaleString()} 股`:"请填写档位"
 }
 $("ladderSide").onchange=()=>{$("ladderWho").value=initialDealer($("ladderSide").value);update()};
 form.oninput=update;update();
 form.onsubmit=async e=>{e.preventDefault();const b=form.querySelector(".primary");b.disabled=true;
  if(await action(ticket())){$("drawer").close();notice("阶梯委托已提交，可在全部价位与委托流水查看各档。")}
  else{$("ladderMessage").textContent=$("notice").textContent;b.disabled=false}
 }
}
function currentDemoFunds(){return s.accounts.every(a=>"initialCash" in a)?s.accounts.map(a=>({cash:a.initialCash/100,shares:a.initialShares})):undefined}
function demoCapital(){
 stop();
 const field=(i,cash,shares)=>`<fieldset class="opening-wallet"><legend>系统账户 ${i?"B":"A"}</legend><div class="dual"><label>现金（元）<input id="demoCash${i}" type="number" min="0" max="1000000000000" step=".01" value="${cash}" required></label><label>持股（股）<input id="demoShares${i}" type="number" min="0" max="1000000000" value="${shares}" required></label></div></fieldset>`;
 const seed=$("seed").valueAsNumber;
 modal("配置新一轮演示",`<form id="demoFunds" class="dialog-form">${s.accounts.map((a,i)=>field(i,(a.initialCash??(i?0:10000000))/100,a.initialShares??(i?10000:0))).join("")}<p>按种子 ${seed} 新开一轮，替换上一轮系统账户及记录。自定义资产的自动报单规模随期初净值调整。</p><button class="primary">按此配置开始新一轮</button><p id="demoMessage"></p></form>`);
 $("demoFunds").onsubmit=async e=>{e.preventDefault();const endowments=[0,1].map(i=>({cash:$("demoCash"+i).value,shares:$("demoShares"+i).value}));
  if(await action({action:"auto_seed",seed,endowments}))$("drawer").close();else $("demoMessage").textContent=$("notice").textContent
 }
}
function updateSweep(){
 const o=s.latestSweep,button=$("lastSweep");button.hidden=mode!=="lab"||!o;if(button.hidden)return;
 const rows=o.sweep.levels,last=rows.at(-1)[0],first=rows[0][0],qty=rows.reduce((n,row)=>n+row[1],0);
 const average=rows.reduce((n,row)=>n+row[0]*row[1],0)/qty,diff=last-o.sweep.before;
 button.innerHTML=`<span>最近主动${sideLabel(o.side)} · ${rows.length} 档</span><b>均价 ${fmt(average,3)}　末价 ${fmt(last)}</b><span>查看冲击 ↗</span>`;
 button.onclick=()=>{stop();modal("成交价格冲击",`<div class="match-head"><div><small>委托 #${o.id} · ${time(o.t)}</small><h3>${escape(s.accounts[o.who].name)} · 主动${sideLabel(o.side)}</h3></div><strong>${qty.toLocaleString()} 股</strong></div>`+
 table(["对手报价（元）","实际成交（股）","累计成交（股）"],rows.map(([p,n],i)=>[fmt(p),n.toLocaleString(),rows.slice(0,i+1).reduce((sum,r)=>sum+r[1],0).toLocaleString()]))+
 `<p>成交前最新价（首笔取参考价）${fmt(o.sweep.before)} 元，成交后 ${fmt(last)} 元，变动 ${colored((diff>0?"+":"")+fmt(diff),diff)} 元。实际成交均价 ${fmt(average,3)} 元，相对最优对手价的每股滑点为 ${fmt(Math.abs(average-first),3)} 元。</p>`)}
}
async function previewOrders(orders){
 stop();const scope=room(),scene=s.room,day=s.day;
 if(playbackRequest && !await playbackRequest)return;
 if(busy||room()!==scope||s.room!==scene||s.day!==day){notice("请在当前场次重新试算。",true);return}
 const button=$("preview"),revision=s.rev,asOf=s.t;button.disabled=true;
 try{
  const response=await fetch("/api/preview",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"submit",orders,workspace,mode:scope,rev:revision})}),data=await response.json();
  if(scope!==room()||s.room!==scene||s.day!==day||s.rev!==revision)return;
  if(!response.ok)throw Error(data.error||"试算失败");
  const rows=data.orders.map(o=>{const filled=o.n-o.left;return [escape(s.accounts[o.who].name),sideLabel(o.side),fmt(o.p),filled,o.left,filled?fmt(o.gross/filled,3):"—",fmt(o.fees.reduce((a,b)=>a+b,0)),o.side==="B"?fmt(o.reserve[0])+" 元":o.reserve[1]+" 股"]});
  modal("委托试算",`<p>${day} · ${time(asOf)} 的盘口。正式提交时按届时盘口重新撮合。</p>`+table(["账户","方向","限价","预计成交（股）","待成（股）","成交均价","本次费用（元）","余单冻结"],rows)+"<h3>试算后账户</h3>"+table(["账户","可用资金","冻结资金","持股","可卖","冻结股数"],data.accounts.map(a=>[escape(a.name),fmt(a.free),fmt(a.locked),a.shares,a.sellable,a.stockLocked])))
 }catch(e){modal("委托试算","<p>"+escape(e.message)+"</p>")}finally{button.disabled=false}
}
async function confirmRestart(){
 stop();if(playbackRequest)await playbackRequest;
 if(busy||mode!=="sim")return;
 const day=s.day,round=s.dayRound||1;
 modal("重开当日",`<div class="dialog-form"><p><strong>${day} · 第 ${round} 轮 → 第 ${round+1} 轮</strong></p><p>回到当日 09:15 开盘集合竞价起点，重新生成分时走势。所有未来账户恢复到日初的资金、持仓和可卖数量。</p><p>本轮当天的委托、成交、费用和盈亏一并撤回；当天新开的账户撤回，当天销户的原有账户恢复。此前交易日的结算保留。</p><label>新一轮行情风格<select id="restartStyle"><option>随机</option><option>上涨</option><option>下跌</option><option>震荡</option></select></label><div class="inline"><button id="keepDay">保留当前进度</button><button class="primary" id="confirmRestart">确认重开当日</button></div><p id="restartResult" role="status"></p></div>`);
 $("restartStyle").value=s.style;
 $("keepDay").onclick=()=>$("drawer").close();
 $("confirmRestart").onclick=async e=>{
  const button=e.currentTarget;button.disabled=true;
  if(await action({action:"restart_day",day,round,style:$("restartStyle").value})){
   $("drawer").close();notice(`${s.day} 第 ${s.dayRound} 轮已回到 09:15，日初账户已恢复。`)
  }else{$("restartResult").textContent=$("notice").textContent;button.disabled=s.day!==day||(s.dayRound||1)!==round}
 }
}
function nextDay(){stop();modal("进入下一交易日",`<p>完成本日剩余撮合，未成余单到期。账户持仓和盈亏结转，当日买入股份转为可卖。</p><button id="goNext" class="primary">结算并进入下一日</button><p id="nextmsg"></p>`);$("goNext").onclick=async()=>{if(await action({action:"next",style:$("style")?.value||"随机"})){$("drawer").close();notice("上日已归档，持仓已结转。")}else $("nextmsg").textContent=$("notice").textContent}}
setInterval(async()=>{if(!playing||auto||busy||!s)return;const t=Math.min(s.marketEnd,Math.floor(startMarket+(performance.now()-startReal)*speed/1000));if(t>s.t){playbackRequest=action({action:"advance",target:t});try{await playbackRequest}finally{playbackRequest=null}}if(s.t>=s.marketEnd)stop()},650);
function levels(side){
 const grouped=new Map();
 for(const r of s.levels||[]){if(r.side!==side)continue;const q=r.left??r.n;const prev=grouped.get(r.p)||{p:r.p,q:0,orders:[],avail:0};prev.q+=q;prev.avail+=r.avail??q;prev.orders.push(r);grouped.set(r.p,prev)}
 return [...grouped.values()].sort((a,b)=>side==="B"?b.p-a.p:a.p-b.p);
}
function makeDepthRows(){
 const rows=[];
 for(const side of ["S","B"]){
  if(side==="B")$("book").insertAdjacentHTML("beforeend",'<div class="spread"><span id="spreadLabel"></span><b id="spreadValue"></b></div>');
  for(const index of (side==="S"?[4,3,2,1,0]:[0,1,2,3,4])){
   const tier=sideLabel(side)[0]+"一二三四五"[index];
   const button=document.createElement("button");
   button.className="level "+(side==="B"?"bid":"ask")+(index===0?" best":"");
   button.dataset.dir=side;
   button.innerHTML=`<span class="tier">${tier}</span><b class="level-price"></b><span class="depth-meter" aria-hidden="true"><i></i></span><span class="hands"></span>`;
   $("book").append(button);
   rows.push({side,index,tier,button})
  }
 }
 return rows
}
let depthRows;
function book(){
 const sides={B:levels("B").slice(0,5),S:levels("S").slice(0,5)};
 const maximum=Math.max(1,...sides.B.map(r=>r.q),...sides.S.map(r=>r.q));
 depthRows??=makeDepthRows();
 for(const {button,tier,side,index} of depthRows){
  const r=sides[side][index];
  const price=button.querySelector(".level-price");
  price.textContent=r?fmt(r.p):"—";
  price.className="level-price "+(r&&r.p>s.prev?"price-up":r&&r.p<s.prev?"price-down":"price-flat");
  button.lastElementChild.textContent=r?big(r.q/100):"—";
  button.style.setProperty("--size",r?r.q/maximum:0);
  button.disabled=!r;
  if(r)button.dataset.price=r.p;else delete button.dataset.price;
  button.title=r?`${tier} · ${fmt(r.p)} 元 · ${r.q.toLocaleString()} 股`:`${tier} 暂无报价`;
  button.setAttribute("aria-label",button.title)
 }
 const sum=rows=>rows.reduce((n,r)=>n+r.q,0);
 const buy=sum(sides.B),sell=sum(sides.S),total=buy+sell,percent=total?100*buy/total:0;
 $("bidShare").textContent="五档买量 "+(total?Math.round(percent)+"%":"—");
 $("askShare").textContent="卖量 "+(total?(100-Math.round(percent))+"%":"—");
 $("balanceFill").style.width=percent+"%";$("balanceFill").parentElement.classList.toggle("empty",!total);
 const spread=sides.B.length&&sides.S.length?sides.S[0].p-sides.B[0].p:null;
 $("spreadLabel").textContent=spread!==null&&spread<0?"交叉价差":"买卖价差";
 $("spreadValue").textContent=spread===null?(buy?"等待卖盘":sell?"等待买盘":"等待双边报价"):fmt(Math.abs(spread))+" 元"
}
$("book").onclick=e=>{
 const level=e.target.closest("[data-price]");if(!level)return;
 const side=mode==="lab"?(level.dataset.dir==="S"?"B":"S"):$("side")?.value;
 const field=mode==="lab"?$("p"+side):$("pOne");
 if(!field){$("depthAll").click();return}
 field.value=(Number(level.dataset.price)/100).toFixed(2);field.focus();
 notice(`${level.firstElementChild.textContent} ${field.value} 元已填入${sideLabel(side)}限价，等待提交。`)
};
const colored=(value,diff)=>`<span class="price-${diff>0?"up":diff<0?"down":"flat"}">${value}</span>`;
const dl=(label,val)=>`<div><dt>${label}</dt><dd>${val}</dd></div>`;
function quoteMetrics(){
 const b=s.summary, v=s.valuation||{}, mark=s.last||s.prev;
 const price=p=>s.printCount?colored(fmt(p),Math.round(p)-s.prev):"—";
 const cap=v.totalShares?mark/100*v.totalShares:0;
 const bounds=mode==="lab"
  ?["成交笔数",s.printCount.toLocaleString("zh-CN")+" 笔"]
  :["涨停 / 跌停",colored(fmt(Math.floor((s.prev*11+5)/10)),1)+" / "+colored(fmt(Math.max(1,Math.floor((s.prev*9+5)/10))),-1)];
 return [
  [mode==="lab"?"参考价":"昨收",fmt(s.prev)],["今开",price(b.open)],["最高",price(b.high)],
  ["最低",price(b.low)],["成交均价",b.vol?price(b.amount/b.vol):"—"],bounds,
  ["成交量",big(b.vol/100)+" 手"],["成交额",big(b.amount/100)+" 元"],
  ["振幅",s.printCount?((b.high-b.low)/s.prev*100).toFixed(2)+"%":"—"],
  ["换手率",v.shares?(b.vol/v.shares*100).toFixed(4)+"%":"—"],
  ["总市值",cap?(cap>=1e12?(cap/1e12).toFixed(2)+" 万亿元":(cap/1e8).toFixed(2)+" 亿元"):"—"],
  ["市盈率（静）",v.eps?(mark/100/v.eps).toFixed(2)+" 倍":"—"]
 ];
}
function render(){
 const mark=s.last||s.prev,colour=sign(mark-s.prev);
 if(auto&&$("stepNumber")){$("stepNumber").textContent="种子 "+s.demo.seed+" · 第 "+s.demo.index+" 步";$("stepReason").textContent=s.demo.log.at(-1)?.[2]||"点击下一步或连续播放，观察两户的第一张委托。";}
 $("last").textContent=fmt(mark);$("last").className=colour;
 $("change").textContent=s.last?`${mark>=s.prev?"+":""}${fmt(mark-s.prev)} · ${mark>=s.prev?"+":""}${pct(mark,s.prev)}`:"参考价 · 待首笔成交";$("change").className=colour;
 $("metrics").innerHTML=quoteMetrics().map(([name,value])=>dl(name,value)).join("");
 $("date").textContent=s.day;$("phase").textContent=mode==="lab"?`${s.phase} · ${time(s.t)}`:s.phase+(mode==="sim"&&s.dayRound>1?` · 第 ${s.dayRound} 轮`:"");
 if(mode!=="lab"){$("clock").textContent=time(Math.min(s.t,s.marketEnd));$("play").disabled=$("step").disabled=$("seek").disabled=s.phase==="已收盘";if(!draggingSeek){$("seek").value=s.t;$("seekTime").textContent=time(Math.min(s.t,s.marketEnd))}$("next").disabled=mode==="history"&&s.day>=s.lastDay}
 $("assets").innerHTML=registered().map(i=>{const a=s.accounts[i];return `<article class="account"><header><strong>${escape(a.name)}</strong><span>总盈亏 <em class="${sign(a.profit)}">${a.profit>=0?"+":""}${fmt(a.profit)}</em></span></header><dl>${dl("总资产",fmt(a.equity))}${dl("可用资金",fmt(a.free))}${dl("持仓 / 可卖（股）",`${a.shares} / ${a.sellable}`)}</dl><div class="accountfoot"><span class="${a.locked||a.stockLocked?"held":"muted"}">冻结 ${fmt(a.locked)} 元 · ${a.stockLocked} 股</span><button class="link acctDetail" data-i="${i}">持仓明细 ↗</button></div></article>`}).join("")||'<p class="empty-account">当前模式尚未开户</p>';
 document.querySelectorAll(".acctDetail").forEach(el=>el.onclick=()=>{const a=s.accounts[+el.dataset.i];modal(a.name,table(["项目","金额 / 数量"],[["初始净值",fmt(a.initial)],["现金余额",fmt(a.cash)],["可用现金",fmt(a.free)],["冻结现金",fmt(a.locked)],["累计已实现盈亏",fmt(a.realized)],["浮动盈亏",fmt(a.floating)],["持仓均价（含买入费用）",a.shares?fmt(a.cost/a.shares,4):"—"],["今日买入（股）",a.today],["冻结股份（股）",a.stockLocked],["累计收益率",((a.profit/a.initial)*100).toFixed(3)+"%"]]))});
 updateSweep();refreshNews();
 updateOrderGuide();book();renderTape();drawSpark();renderRecords();draw()
}
function recordTable(kind,records){
 const name=x=>escape(s.accounts[x]?.name||"");
 if(kind==="market")return table(["时间","成交价","股数","成交标识"],records.map(r=>[time(r[0]),colored(fmt(r[1]),r[1]-s.prev),r[2],escape(r[3])]),"还没有市场成交");
 const rs=mode==="lab"?records:records.filter(r=>r.who===who);
 if(kind==="orders")return table(["委托号","日期","账户","方向","限价","委托 / 已成 / 待成（股）","状态","操作"],rs.map(o=>[`<button class="link" data-order="${o.id}">#${o.id}</button>`,o.day,name(o.who),sideLabel(o.side),fmt(o.p),`${o.n} / ${o.n-o.left-o.canceled} / ${o.left}`,o.status,o.left&&!auto?`<button data-cancel="${o.id}" data-who="${o.who}">撤余单</button>`:"—"]),"提交报价后，委托状态会显示在这里");
 if(kind==="trades")return table(["委托号","日期 / 时间","账户","方向","成交价","股数","对手标识","佣金 / 过户 / 税（元）"],rs.map(o=>["#"+o.id,o.day+" "+time(o.t),name(o.who),sideLabel(o.side),fmt(o.p),o.n,escape(o.peer),o.fees.map(f=>fmt(f)).join(" / ")]));
 return table(["委托号","日期 / 时间","账户","事项","现金变动","可用资金","冻结资金","持仓"],rs.map(o=>["#"+o.id,o.day+" "+time(o.t),name(o.who),o.kind,fmt(o.amount),fmt(o.free),fmt(o.locked),o.shares]))
}
function renderRecords(){
 const open=(s.working||[]).filter(o=>s.accounts[o.who].registered&&(mode==="lab"||o.who===who));
 $("workingOrders").textContent=(auto?"在簿委托":"可撤委托")+" · "+open.length;
 $("workingOrders").classList.toggle("has-working",!!open.length);
 const recent=mode==="lab"?s.orders.slice(0,3):s.recentByAccount[who]||[];
 $("records").innerHTML=table(["账户 / 方向","限价","已成 / 委托（股）","状态",""],recent.map(o=>[
  escape(s.accounts[o.who].name)+" · "+sideLabel(o.side),fmt(o.p),`<span class="fill-qty">${o.n-o.left-o.canceled} / ${o.n}<progress max="${o.n}" value="${o.n-o.left-o.canceled}" aria-label="已成交比例"></progress></span>`,`<button class="order-state ${o.left?"working":o.gross?"executed":"ended"}" data-ticket="${o.id}" title="查看委托 #${o.id} 明细">${o.status} ↗</button>`,
  o.left&&!auto?`<button data-cancel="${o.id}" data-who="${o.who}">撤单</button>`:""
 ]),"暂无委托")
}
$("records").addEventListener("click",e=>{
 const button=e.target.closest("[data-ticket]");if(!button)return;stop();
 const recent=mode==="lab"?s.orders:s.recentByAccount[who]||[];
 const order=recent.find(o=>o.id===Number(button.dataset.ticket));
 if(order)orderDetails(order,()=>$("drawer").close(),"返回交易台")
});
function showWorking(feedback=""){
 stop();
 const open=(s.working||[]).filter(o=>s.accounts[o.who].registered&&(mode==="lab"||o.who===who));
 const rows=open.map(o=>["#"+o.id,escape(s.accounts[o.who].name),sideLabel(o.side),fmt(o.p),o.left,
  o.side==="B"?fmt(o.reserve[0])+" 元":o.reserve[1]+" 股",o.status,
  auto?"自动演示":`<button data-cancel="${o.id}" data-who="${o.who}">撤余单</button>`]);
 modal(auto?"在簿委托":"可撤委托",table(["单号","账户","方向","限价","待成股数","当前冻结","状态",""],rows,"当前没有在簿委托")+
  `<p id="cancelResult" role="status">${escape(feedback)}</p>`)
}
document.addEventListener("click",async e=>{
 const button=e.target.closest("[data-cancel]");if(!button)return;
 stop();button.disabled=true;
 const id=Number(button.dataset.cancel),owner=Number(button.dataset.who);
 const scene=s.room,day=s.day,ownerName=s.accounts[owner]?.name;
 while(busy)await new Promise(resolve=>setTimeout(resolve,30));
 if(s.room!==scene||s.day!==day||s.accounts[owner]?.name!==ownerName){
  notice("场次或账户已切换，请在当前委托中选择撤单。",true);return
 }
 const order=(s.working||[]).find(o=>o.id===id&&o.who===owner);
 if(!order){if($("drawer").open)showWorking("该委托已结束");else notice("该委托已结束");return}
 const released=order.side==="B"?fmt(order.reserve[0])+" 元":order.reserve[1]+" 股";
 if(await action({action:"cancel",id,who:owner})){
  const message=`委托 #${id} 已撤 ${order.left} 股，已释放 ${released}。`;
  notice(message);if($("drawer").open)showWorking(message)
 }else{button.disabled=false;if($("drawer").open)showWorking($("notice").textContent)}
});
function aggregate(data,kind){
 const map=new Map();
 for(const b of data){let key=b.date;
 if(kind==="month")key=key.slice(0,7);
 if(kind==="week"){const d=new Date(key+"T00:00:00Z");d.setUTCDate(d.getUTCDate()-(d.getUTCDay()+6)%7);key=d.toISOString().slice(0,10)}
 const a=map.get(key);if(!a)map.set(key,{...b,date:key});else{a.high=Math.max(a.high,b.high);a.low=Math.min(a.low,b.low);a.close=b.close;a.vol+=b.vol;a.amount+=b.amount}}
 return [...map.values()]
}
let candleCache;
function candles(){
 const range=$("range").value;
 if(candleCache?.state===s&&candleCache.bars===bars&&candleCache.period===period&&candleCache.range===range)return candleCache.points;
 const byDay=new Map(bars.map(b=>[b.date,b]));
 for(const b of s.archives)byDay.set(b.date,b);
 if(s.printCount)byDay.set(s.day,s.summary);
 const rows=aggregate([...byDay.values()].sort((a,b)=>a.date.localeCompare(b.date)),period);
 const sums=[0,0];
 rows.forEach((row,i)=>{
  row.ma=[5,20].map((n,k)=>{sums[k]+=row.close-(i>=n?rows[i-n].close:0);return i+1>=n?sums[k]/n:null})
 });
 const points=range==="all"?rows:rows.slice(-Number(range));
 candleCache={state:s,bars,period,range,points};return points
}
function draw(){
 if(!s)return;document.querySelectorAll("[data-period]").forEach(b=>b.classList.toggle("on",b.dataset.period===period));const line=period==="line";
 $("range").hidden=line;const cv=$("plot"),rect=cv.getBoundingClientRect(),dpr=window.devicePixelRatio||1,w=rect.width,h=rect.height;if(!w)return;
 const width=Math.round(w*dpr),height=Math.round(h*dpr);
 if(cv.width!==width||cv.height!==height){cv.width=width;cv.height=height}
 const g=cv.getContext("2d");g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,w,h);
 let points=line?s.points:candles();viewBars=points;
 const left=43,right=w-9,top=13,bottom=h-44,base=h-18;g.font="10px system-ui";g.fillStyle="#667d90";
 const values=line?points.map(r=>r[1]):points.flatMap(b=>[b.low,b.high,...(showMA?b.ma.filter(v=>v!==null):[])]);
 let lo,hi;
 if(line){
  let half=Math.max(1,Math.round(s.prev*chartPercent/100));
  if(chartScale==="auto"){
   if(!s.printCount)half=Math.max(2,Math.round(s.prev*.10));
   else{
    const excursion=Math.max(Math.abs(s.summary.high-s.prev),Math.abs(s.summary.low-s.prev));
    const target=Math.max(4,s.prev*.003,excursion*1.25)/2;
    const magnitude=10**Math.floor(Math.log10(target));
    const step=[1,2,2.5,3,4,5,6,8,10].map(n=>Math.ceil(n*magnitude)).find(n=>n>=target);
    half=2*step;
   }
  }
  lo=Math.max(1,s.prev-half);hi=s.prev+half;
 }else{
  lo=values.length?Math.min(...values):s.prev-2;hi=values.length?Math.max(...values):s.prev+2;
  if(lo===hi){lo=Math.max(1,lo-1);hi++}
 }
 $("maTools").hidden=line;
 cv.setAttribute("aria-label",`${line?"分时":"K 线"}价格区间 ${fmt(lo)} 至 ${fmt(hi)} 元`);
 const y=p=>bottom-(p-lo)/(hi-lo)*(bottom-top);const marketTime=t=>Math.max(0,t-33900-Math.min(5400,Math.max(0,t-41400)));
 const timed=line&&mode!=="lab";
 const daySpan=marketTime(mode==="sim"?55800:54000);
 const timeX=t=>left+(right-left)*Math.min(1,marketTime(t)/daySpan);
 const x=i=>timed?timeX(points[i][0]):left+(right-left)*(i+.5)/Math.max(1,points.length);
 chartPositions=points.map((_,i)=>x(i));
 for(let j=0;j<5;j++){let yy=top+(bottom-top)*j/4;g.strokeStyle="#e2eaf1";g.beginPath();g.moveTo(left,yy);g.lineTo(right,yy);g.stroke();g.fillText(((hi-(hi-lo)*j/4)/100).toFixed(2),2,yy+3)}
 if(!points.length){g.textAlign="center";g.fillStyle="#5c768c";g.font="13px Microsoft YaHei";g.fillText(mode==="lab"?"买卖报价相交后，第一笔成交将在此出现":"等待模拟时钟推进至首笔成交",(left+right)/2,(top+bottom)/2);g.textAlign="left"}
 else{
 const maxVol=Math.max(1,...points.map(r=>line?r[2]:r.vol));
 const step=timed?(right-left)/(daySpan/60):(right-left)/points.length;
 if(line){
  g.save();g.beginPath();g.rect(left,top-1,right-left,bottom-top+2);g.clip();
  g.strokeStyle="#8095a5";g.setLineDash([4,4]);g.beginPath();g.moveTo(left,y(s.prev));g.lineTo(right,y(s.prev));g.stroke();g.setLineDash([]);
  function trace(column,color,width){
   g.strokeStyle=color;g.lineWidth=width;g.beginPath();
   points.forEach((point,i)=>{if(i)g.lineTo(x(i),y(point[column]));else g.moveTo(x(i),y(point[column]))});g.stroke()
  }
  const fill=g.createLinearGradient(0,top,0,bottom);fill.addColorStop(0,"#4395cc40");fill.addColorStop(1,"#4395cc04");
  g.beginPath();g.moveTo(x(0),bottom);points.forEach((p,i)=>g.lineTo(x(i),y(p[1])));g.lineTo(x(points.length-1),bottom);g.closePath();g.fillStyle=fill;g.fill();
  trace(1,"#1468a4",2);
  if(showAverage){g.setLineDash([5,3]);trace(3,"#a56a16",1.5);g.setLineDash([])}
  g.fillStyle="#176aa5";g.beginPath();g.arc(x(points.length-1),y(points.at(-1)[1]),3,0,Math.PI*2);g.fill();g.restore()
 }
 points.forEach((p,i)=>{const c=line?"#98bfda":p.close>=p.open?"#c95154":"#278f79";g.fillStyle=c;g.strokeStyle=c;g.lineWidth=1;
 if(!line){g.beginPath();g.moveTo(x(i),y(p.high));g.lineTo(x(i),y(p.low));g.stroke();g.fillRect(x(i)-Math.max(.6,step*.62)/2,Math.min(y(p.open),y(p.close)),Math.max(.6,step*.62),Math.max(1,Math.abs(y(p.open)-y(p.close))))}
 const v=(line?p[2]:p.vol)/maxVol*18;g.fillRect(x(i)-Math.max(.6,step*.6)/2,base-v,Math.max(.6,step*.6),v)});
 }
 if(!line&&points.length){
  if(showMA)for(const [index,color] of [[0,"#ab731e"],[1,"#536fc0"]]){
   g.beginPath();g.strokeStyle=color;g.lineWidth=1.35;let started=false;
   points.forEach((b,i)=>{if(b.ma[index]!==null){if(started)g.lineTo(x(i),y(b.ma[index]));else g.moveTo(x(i),y(b.ma[index]));started=true}});g.stroke()
  }
  g.fillStyle="#627b90";g.font="10px system-ui";
  for(const [i,align] of [[0,"left"],[Math.floor(points.length/2),"center"],[points.length-1,"right"]]){
   if(points.length<4&&align!=="left")continue;g.textAlign=align;g.fillText(points[i].date,x(i),h-3)
  }
  g.textAlign="left"
 }
 if(timed){
  g.font="10px system-ui";g.fillStyle="#627b90";
  for(const [t,label,align] of [[33900,"09:25","left"],[41400,"11:30 / 13:00","center"],[mode==="sim"?55800:54000,mode==="sim"?"15:30":"15:00","right"]]){
   g.textAlign=align;g.fillText(label,timeX(t),h-3)
  }
  g.textAlign="left"
 }
 const i=chartIndex===null?points.length-1:Math.min(points.length-1,chartIndex),p=points[i];
 const tip=$("chartTip");
 $("chartLegend").hidden=!line;$("avgToggle").setAttribute("aria-pressed",String(showAverage));$("refKey").textContent=mode==="lab"?"参考价":"昨收";
 tip.hidden=!p||chartIndex===null;
 if(!tip.hidden){
  const close=line?p[1]:p.close,yy=y(close);
  g.strokeStyle="#63849a";g.lineWidth=1;g.setLineDash([3,3]);g.beginPath();
  g.moveTo(x(i),top);g.lineTo(x(i),base);
  if(yy>=top&&yy<=bottom){g.moveTo(left,yy);g.lineTo(right,yy)}g.stroke();g.setLineDash([]);
  const title=line?time(p[0]):p.date;
  const rows=line?[["成交价",fmt(close)],["当日均价",fmt(p[3],3)],["较参考价",pct(close,s.prev)],["本笔成交量",big(p[2])+" 股"]]:
   [["开 / 收",fmt(p.open)+" / "+fmt(p.close)],["高 / 低",fmt(p.high)+" / "+fmt(p.low)],["成交量",big(p.vol)+" 股"],["成交额",big(p.amount/100)+" 元"]];
  if(line&&timed)rows[3][0]="本分钟成交量";
  tip.innerHTML="<strong>"+title+"</strong>"+rows.map(([k,v])=>`<div><span>${k}</span><b>${v}</b></div>`).join("");
  const tw=tip.offsetWidth;tip.style.left=Math.max(0,Math.min(w-tw,x(i)+tw+18<w?x(i)+12:x(i)-tw-12))+"px"
 }
 $("chartmeta").textContent=p?(line?`${mode==="lab"?"第 "+(s.printCount-points.length+i+1)+" 笔":time(p[0])}　成交 ${fmt(p[1])} 元　${big(p[2])} 股`:`${p.date}　开 ${fmt(p.open)}　高 ${fmt(p.high)}　低 ${fmt(p.low)}　收 ${fmt(p.close)}`):`开局参考 ${fmt(s.prev)} 元`;
 $("rangeLabel").textContent=line?((chartScale==="auto"?"自适应":"固定")+" ±"+((hi-s.prev)/s.prev*100).toFixed(2)+"% · "+(mode==="lab"?"逐笔成交":"分钟末笔成交")+(s.printCount&&(s.summary.high>hi||s.summary.low<lo)?" · 有成交超出区间":"")):(points.length?`${points[0].date} — ${points.at(-1).date} · ${points.length} 根`:"暂无 K 线")
}
$("avgToggle").onclick=()=>{showAverage=!showAverage;localStorage.setItem("showAverage",showAverage?"on":"off");draw()};
$("plot").onkeydown=e=>{
 if(!viewBars.length||!["ArrowLeft","ArrowRight","Home","End","Escape"].includes(e.key))return;
 e.preventDefault();const last=viewBars.length-1,current=chartIndex??last;
 chartIndex=e.key==="Escape"?null:e.key==="Home"?0:e.key==="End"?last:Math.max(0,Math.min(last,current+(e.key==="ArrowLeft"?-1:1)));draw()
};
$("plot").onblur=()=>{chartIndex=null;draw()};
$("plot").onpointermove=e=>{
 const x=e.clientX-e.currentTarget.getBoundingClientRect().left;
 if(!chartPositions.length||x>chartPositions.at(-1)+12){chartIndex=null;draw();return}
 let lo=0,hi=chartPositions.length-1;
 while(lo<hi){const mid=(lo+hi)>>1;if(chartPositions[mid]<x)lo=mid+1;else hi=mid}
 chartIndex=lo&&x-chartPositions[lo-1]<chartPositions[lo]-x?lo-1:lo;draw()
};
$("plot").onpointerleave=()=>{chartIndex=null;draw()};new ResizeObserver(draw).observe($("plot"));
$("chartSettings").onclick=()=>{
 modal("图表设置",`<div class="chart-settings"><label>分时纵轴<select id="scaleMode"><option value="auto">自适应</option><option value="fixed">手动固定</option></select></label><label>固定范围 <strong id="percentValue">±${chartPercent}%</strong><input id="percentSlider" type="range" min="1" max="100" value="${chartPercent}"></label><label>图表高度 <strong id="heightValue">${chartHeight} px</strong><input id="heightSlider" type="range" min="140" max="360" value="${chartHeight}"></label><button id="chartDefault">恢复默认</button></div>`);
 $("scaleMode").value=chartScale;
 function apply(){
  chartScale=$("scaleMode").value;chartPercent=+$("percentSlider").value;chartHeight=+$("heightSlider").value;
  $("percentValue").textContent="±"+chartPercent+"%";$("heightValue").textContent=chartHeight+" px";
  localStorage.setItem("chartScale",chartScale);localStorage.setItem("chartPercent",chartPercent);localStorage.setItem("chartHeight",chartHeight);
  applyChartHeight();draw()
 }
 $("scaleMode").onchange=apply;$("percentSlider").oninput=()=>{$("scaleMode").value="fixed";apply()};$("heightSlider").oninput=apply;
 $("chartDefault").onclick=()=>{$("scaleMode").value="auto";$("percentSlider").value=10;$("heightSlider").value=230;apply()}
};
$("range").onchange=()=>{chartIndex=null;draw()};document.querySelectorAll("[data-period]").forEach(b=>b.onclick=()=>{period=b.dataset.period;followFirstTrade=false;chartIndex=null;draw()});
document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>load(b.dataset.mode));
$("dismiss").onclick=()=>$("drawer").close();
$("depthAll").onclick=()=>{
 stop();
 const sides={B:levels("B"),S:levels("S")},own=(s.working||[]).filter(o=>o.who===who);
 const lab=mode==="lab";
 function show(){
  const total=side=>sides[side].slice(0,5).reduce((sum,r)=>sum+r.q,0);
  const buy=total("B"),sell=total("S"),share=buy+sell?buy/(buy+sell)*100:0;
  const ladder=side=>{
   let cumulative=0;
   const rows=sides[side].map((r,i)=>{
    cumulative+=r.q;
    return [`<button class="link" data-queue="${side}-${i}">${fmt(r.p)} ↗</button>`,r.q.toLocaleString(),cumulative.toLocaleString(),r.orders.length]
   });
   return `<section><h3>${side==="B"?"买盘":"卖盘"}</h3>${table(["价格（元）","挂单（股）","累计（股）","笔数"],rows,"暂无挂单")}</section>`
  };
  const wallets=!lab&&own.length?"<h3>本账户在簿委托</h3>"+table(["委托","方向","限价","待成（股）"],own.map(o=>["#"+o.id,sideLabel(o.side),fmt(o.p),o.left])):"";
  modal("全量订单簿",`<div class="depth-totals"><span>五档买量 <b>${big(buy/100)} 手</b></span><span>五档卖量 <b>${big(sell/100)} 手</b></span></div><div class="depth-ratio ${buy+sell?"":"empty"}" aria-hidden="true"><i style="width:${share}%"></i></div><div class="depth-ladders">${ladder("B")}${ladder("S")}</div>${wallets}`);
  document.querySelectorAll("[data-queue]").forEach(b=>b.onclick=()=>{
   const [side,i]=b.dataset.queue.split("-"),level=sides[side][Number(i)];
   const rows=level.orders.slice().sort((a,b)=>a.seq-b.seq).map((r,j)=>[j+1,escape(r.id),r.who===undefined?"背景委托":escape(s.accounts[r.who].name),r.left??r.n,r.avail??r.left]);
   modal((side==="B"?"买盘":"卖盘")+" · "+fmt(level.p)+" 元",'<button id="backDepth" class="link">← 全部价位</button>'+table(["入簿顺序","委托号","来源","剩余（股）","可分配（股）"],rows));
   $("backDepth").onclick=show
  })
 }
 show()
};
$("matchReplay").onclick=async()=>{
 stop();
 while(busy)await new Promise(resolve=>setTimeout(resolve,25));
 if(mode!=="lab")return;
 const rev=s.rev,bookSide=room();
 if(!s.printCount){
  const bid=levels("B")[0],ask=levels("S")[0];
  const why=bid&&ask?`买一 ${fmt(bid.p)} 元，卖一 ${fmt(ask.p)} 元，还相差 ${fmt(ask.p-bid.p)} 元。`:bid?"买单已入簿，正在等待卖方报价。":ask?"卖单已入簿，正在等待买方报价。":"当前订单簿为空。";
  modal("撮合回放",`<p class="match-empty">${why}</p><p>买入限价达到卖出限价时，这里会记录双方委托和实际成交价。</p>`);return
 }
 let serial=0;
 async function show(index){
  const request=++serial;
  try{
   const response=await fetch(api("match",`&rev=${rev}&index=${index}`,bookSide)),m=await response.json();
   if(request!==serial)return;if(!response.ok)throw Error(m.error);
   const card=(leg,title)=>`<article class="match-leg"><small>${title} · ${time(leg.entered)}</small><h3>${sideLabel(leg.side)} #${leg.id} <span>${escape(leg.name)}</span></h3><p>限价 <b>${fmt(leg.limit)}</b> 元</p><p>本笔成交前 ${leg.before.toLocaleString()} 股，成交后余 <b>${leg.after.toLocaleString()}</b> 股</p></article>`;
   const reason=m.taker.side==="B"?"买入限价达到在簿卖价":"卖出限价低于或等于在簿买价";
   modal("撮合回放",`<div class="match-head"><div><small>${m.date} · ${time(m.t)}</small><h3>第 ${m.index+1} 笔成交</h3></div><div><strong>${fmt(m.price)}</strong> 元 <span>× ${m.qty.toLocaleString()} 股</span></div></div><div class="match-legs">${card(m.maker,"先入簿")}${card(m.taker,"后到达")}</div><p class="match-reason">${reason}，按先入簿的 #${m.maker.id} 报价 <b>${fmt(m.price)} 元</b> 成交。成交量取双方待成股数的较小值。</p><div class="pagination"><small>${m.index+1} / ${m.total} 笔</small><button id="prevMatch" ${index?"":"disabled"}>上一笔</button><button id="nextMatch" ${index+1<m.total?"":"disabled"}>下一笔</button></div>`);
   $("prevMatch").onclick=()=>show(index-1);$("nextMatch").onclick=()=>show(index+1)
  }catch(e){modal("撮合回放","<p>"+escape(e.message)+"</p>")}
 }
 await show(s.printCount-1)
};
let recordRequest=0;
async function openRecords(kind="orders"){
 stop();
 const token=++recordRequest;
 try{
  const records=await get(kind==="market"?api("markettrades"):api("records","&type="+kind));
  if(token!==recordRequest)return;
  const rows=mode==="lab"||kind==="market"?records:records.filter(r=>r.who===who);
  let start=0;
  function show(){
   const titles={orders:"委托",trades:"账户成交",ledger:"资金流水",market:"市场逐笔"};
   const tabs=Object.entries(titles).map(([id,title])=>`<button data-record="${id}" class="${id===kind?"on":""}">${title}</button>`).join("");
   modal("交易流水",`<div class="recordtabs">${tabs}<button id="checkRecords">成交核对</button></div><div class="scroll">${recordTable(kind,rows.slice(start,start+50))}</div>
    <div class="pagination"><small>共 ${rows.length} 条</small><button id="prevRows" ${start?"":"disabled"}>上一页</button><button id="nextRows" ${start+50<rows.length?"":"disabled"}>下一页</button></div>`);
   document.querySelectorAll("[data-record]").forEach(b=>b.onclick=()=>openRecords(b.dataset.record));
   document.querySelectorAll("[data-order]").forEach(b=>b.onclick=()=>orderDetails(rows.find(o=>o.id===Number(b.dataset.order)),show));
   $("checkRecords").onclick=()=>showChecks(show);
   $("prevRows").onclick=()=>{start-=50;show()};$("nextRows").onclick=()=>{start+=50;show()}
  }
  show()
 }catch(e){notice(e.message,true)}
}
async function showChecks(back){
 const token=++recordRequest,scope=room();
 const response=await fetch(api("checks","&rev="+s.rev)).catch(()=>null);
 if(token!==recordRequest||scope!==room()||!$("drawer").open)return;
 if(!response?.ok){
  modal("成交核对","<p>当前行情已变动或连接中断，可以读取最新时点后重新核对。</p><button id='retryChecks'>核对最新行情</button> <button id='checkBack'>返回流水</button>");
  $("checkBack").onclick=back;
  $("retryChecks").onclick=async e=>{
   e.currentTarget.disabled=true;
   try{await applyState(await get(api("state")),true);await showChecks(()=>openRecords())}
   catch{await showChecks(back)}
  };return
 }
 const data=await response.json();
 if(token!==recordRequest||scope!==room()||!$("drawer").open)return;
 const cards=data.checks.map(c=>`<article class="check-card"><header><h3>${escape(c.label)}</h3><strong class="check-status ${c.errors?"issue":c.count?"pass":"pending"}">${escape(c.status)}</strong></header><p>${escape(c.method)}</p><small>${c.count.toLocaleString()} ${c.unit} · ${c.errors} 处差异${c.first?" · 首处 "+escape(c.first):""}</small></article>`).join("");
 modal("成交核对",`<div class="check-head"><button class="link" id="checkBack">← 返回流水</button><span>${data.day} · ${preciseTime(data.t)}</span></div>${cards}<button id="saveChecks">导出核对结果 CSV</button>`);
 $("checkBack").onclick=back;
 $("saveChecks").onclick=()=>{
  const modeName={lab:"基础双账户",auto:"随机演示",history:"历史回放",sim:"未来行情"}[scope];
  const rows=[["模式","交易日","核对时刻","核对项目","结果","数量","单位","差异数","首处差异","核对方法"],...data.checks.map(c=>[modeName,data.day,preciseTime(data.t),c.label,c.status,c.count,c.unit,c.errors,c.first,c.method])];
  const csv=rows.map(row=>row.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(",")).join("\r\n");
  const link=document.createElement("a");link.href=URL.createObjectURL(new Blob(["\uFEFF",csv],{type:"text/csv;charset=utf-8"}));link.download=`601398-${modeName}-${data.day}-成交核对.csv`;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)
 }
}
async function orderDetails(order,back,backLabel="返回委托列表"){
 const owner=s.accounts[order.who].name,params=new URLSearchParams({id:order.id,owner,scene:s.room,date:order.day});
 try{
  const {order:o,reserve,trades,ledger,queue}=await get(api("order","&"+params));
  const filled=o.n-o.left-o.canceled;
  const summary=table(["日期 / 时间","账户","方向 / 类型","委托价","成交均价","成交金额","状态"],[
   [o.day+" "+preciseTime(o.t),escape(owner),sideLabel(o.side)+" · "+o.kind,fmt(o.p),filled?fmt(o.gross/filled,3):"—",fmt(o.gross),o.status]]);
  const position=queue?`<section class="queue-note"><h3>当前排队位置</h3><p>同价前方 <b>${queue.sameCount} 笔 · ${queue.sameShares.toLocaleString()} 股</b>，同侧更优报价共 ${queue.betterShares.toLocaleString()} 股。</p><p>${queue.opposite===null?"对手一侧暂无报价。":`对手最优价 ${fmt(queue.opposite)} 元，本单限价 ${fmt(o.p)} 元。`}</p></section>`:"";
  const quantities=table(["委托股数","已成股数","待成股数","已撤或到期股数","当前冻结","累计费用（元）"],[
   [o.n,filled,o.left,o.canceled,o.side==="B"?fmt(reserve[0])+" 元":reserve[1]+" 股",fmt(o.fees.reduce((a,b)=>a+b,0))]]);
  const fills=table(["时间","成交价","股数","对手标识","佣金 / 过户费 / 印花税（元）"],trades.map(t=>[preciseTime(t.t),fmt(t.p),t.n,escape(t.peer),t.fees.map(f=>fmt(f)).join(" / ")]),"尚无成交");
  const journal=table(["时间","事项","现金变动","可用余额","账户冻结资金","持股 / 可卖（股）"],ledger.map(r=>[preciseTime(r.t),r.kind,fmt(r.amount),fmt(r.free),fmt(r.locked),r.shares+" / "+r.sellable]));
  modal("委托 #"+o.id+" 明细",'<button id="backToOrders" class="link">← '+backLabel+'</button><div class="scroll">'+summary+quantities+position+"<h3>逐笔成交</h3>"+fills+"<h3>资金与股份流水</h3>"+journal+"</div>");
  $("backToOrders").onclick=back
 }catch(e){notice(e.message,true)}
}
async function marketTape(){
 stop();
 if(playbackRequest)await playbackRequest;
 if(mode!=="history")return;
 const day=s.day,scene=s.room,prev=s.prev;
 const filters={from:"",to:"",side:"",number:""};
 let cut=null,clock=null,serial=0;
 const direction=v=>({B:"主动买入",S:"主动卖出",N:"未分类"}[v]||"未分类");
 const count=v=>v.toLocaleString("zh-CN");
 function openList(offset){
  modal(day+" · 当日逐笔",'<form id="tickFilters" class="tick-filters"><label>起始时间<input id="tickFrom" type="time" step="1"></label><label>结束时间<input id="tickTo" type="time" step="1"></label><label>方向<select id="tickSide"><option value="">全部</option><option value="B">主动买入</option><option value="S">主动卖出</option><option value="N">未分类</option></select></label><label>成交序号 / 委托号<input id="tickNumber"></label><button class="primary">查询</button><button type="button" id="tickReset">重置</button></form><p id="tickError" role="alert" hidden></p><div id="tickEvidence" role="status"></div><div id="tickResults"></div>');
  const form=$("tickFilters"),fields={from:$("tickFrom"),to:$("tickTo"),side:$("tickSide"),number:$("tickNumber")};
  for(const [name,field] of Object.entries(fields))field.value=filters[name];
  form.onsubmit=e=>{e.preventDefault();for(const [name,field] of Object.entries(fields))filters[name]=field.value.trim();show(0)};
  form.oninput=()=>{if($("tickAdvance"))$("tickAdvance").disabled=true};
  $("tickReset").onclick=()=>{for(const key of Object.keys(fields))fields[key].value=filters[key]="";show(0)};
  show(offset)
 }
 async function show(offset){
  const request=++serial,results=$("tickResults"),evidence=$("tickEvidence"),error=$("tickError");
  const params=new URLSearchParams({workspace,mode:"history",date:day,scene,offset,...filters});
  if(cut!==null)params.set("cut",cut);
  error.hidden=true;
  const current=()=>request===serial&&results.isConnected&&$("drawer").open;
  try{
   const response=await fetch("/api/ticks?"+params),data=await response.json();
   if(!current())return;
   if(!response.ok)throw Error(data.error||"逐笔读取失败");
   if(cut===null){cut=data.cut;clock=data.clock}
   params.set("cut",cut);
   const target=data.requestedEnd===null?null:Math.min(data.requestedEnd,s.marketEnd);
   const ahead=target!==null&&target>clock;
   const stats='<div class="tick-stats"><span>区间成交 <b>'+count(data.matched)+'</b> 笔</span><span><b>'+count(data.volume)+'</b> 股</span><span><b>'+fmt(data.amount)+'</b> 元</span></div>';
   let hint="";
   if(ahead)hint='<div class="tick-hint"><span>结束时间晚于回放时钟。快进期间的挂单会参与撮合，时钟只能向前。</span><button id="tickAdvance" type="button">推进至 '+preciseTime(target)+' 并查询</button></div>';
   else if(!cut)hint='<div class="tick-hint"><span>尚未回放到首笔成交。可填结束时间查询，或回到交易台播放。</span><button id="tickPlay" type="button">回到交易台播放</button></div>';
   evidence.innerHTML='<p class="tape-summary">'+escape(data.source)+' · 回放截至 <strong>'+preciseTime(clock)+'</strong> · 当日已公布 '+count(cut)+' 笔</p>'+stats+hint;
   const rows=data.rows.map(r=>[r.time,colored(fmt(r.p),r.p-prev),count(r.qty),fmt(r.value),direction(r.side),escape(r.trade),'<button class="link" data-print="'+r.index+'">明细</button>']);
   const empty=!cut?"当前回放时刻尚无已公布成交":ahead?"已回放部分未找到符合条件的成交":"所选条件下没有符合的成交";
   results.innerHTML='<div class="scroll">'+table(["成交时间","成交价","股数","成交额（元）","方向","成交序号",""],rows,empty)+'</div>';
   if(data.matched){
    results.insertAdjacentHTML("beforeend",'<div class="pagination"><a download="601398-'+day+'-逐笔.csv" href="/api/ticks?'+escape(params.toString())+'&amp;format=csv">导出筛选结果</a><small>'+count(Math.floor(offset/data.size)+1)+' / '+count(Math.ceil(data.matched/data.size))+' 页</small><button id="tickPrev">上一页</button><button id="tickNext">下一页</button></div>');
    $("tickPrev").disabled=!offset;$("tickNext").disabled=offset+data.size>=data.matched;
    $("tickPrev").onclick=()=>show(offset-data.size);$("tickNext").onclick=()=>show(offset+data.size)
   }
   if(ahead)$("tickAdvance").onclick=async e=>{
    if(day!==s.day||scene!==s.room){error.textContent="场次已切换，请重新打开当日逐笔。";error.hidden=false;return}
    e.currentTarget.disabled=true;
    const ok=await action({action:"advance",target});
    if(!current())return;
    cut=null;clock=null;
    await show(0);
    if(!ok&&results.isConnected&&$("drawer").open){error.textContent="推进未完成，请检查最新回放时钟后重试。";error.hidden=false}
   };
   if($("tickPlay"))$("tickPlay").onclick=()=>{$("drawer").close();$("play").click()};
   results.querySelectorAll("[data-print]").forEach(button=>button.onclick=()=>{
    const r=data.rows.find(row=>row.index===+button.dataset.print);
    modal("逐笔成交 · "+r.trade,table(["字段","记录"],[
     ["交易日 / 时间",day+" "+r.time],["来源",data.source],["场内次序",r.index],["成交价",colored(fmt(r.p)+" 元",r.p-prev)],
     ["较上笔变动",colored((r.delta>0?"+":"")+fmt(r.delta)+" 元",r.delta)],["成交量",r.qty+" 股 / "+r.qty/100+" 手"],["成交额",fmt(r.value)+" 元"],
     ["方向 / 原标志",direction(r.side)+" / "+escape(r.side)],["成交序号",escape(r.trade)],["交易通道",r.channel??"—"],["买方委托号",r.buy??"—"],["卖方委托号",r.sell??"—"],
     ["原报送时间",r.send??"—"],["原成交时间",r.exchange??"—"],["至该笔累计成交量",r.cumQty.toLocaleString("zh-CN")+" 股"],["至该笔累计成交额",fmt(r.cumValue)+" 元"]
    ])+'<button id="tickBack">返回逐笔列表</button>');$("tickBack").onclick=()=>openList(offset)
   })
  }catch(e){
   if(!current())return;
   evidence.replaceChildren();results.replaceChildren();error.textContent=e.message;error.hidden=false
  }
 }
 openList(0)
}
$("dayTicks").onclick=marketTape;
$("workingOrders").onclick=()=>showWorking();
$("allRecords").onclick=()=>openRecords();
$("manageAccounts").onclick=manageAccounts;
$("facts").onclick=()=>{
 const basis=s.valuation||{},mark=s.last||s.prev;
 const rows=[...quoteMetrics(),["当前估值价",fmt(mark)+" 元"]];
 if(mode!=="lab")rows.push(["成交笔数",s.printCount+" 笔"]);
 if(basis.eps)rows.push(["年度基本每股收益",basis.year+" 年 · "+basis.eps.toFixed(2)+" 元"]);
 if(basis.ttm)rows.push(["市盈率（滚动估算）",(mark/100/basis.ttm).toFixed(2)+" 倍"]);
 if(basis.shares)rows.push(["流通 A 股市值",(mark/100*basis.shares/1e8).toFixed(2)+" 亿元"],["流通 A 股",basis.shares.toLocaleString("zh-CN")+" 股"],["普通股总股本",basis.totalShares.toLocaleString("zh-CN")+" 股"]);
 modal("工商银行 · 行情指标",table(["指标","数值"],rows)+
  '<p class="note">均价为累计成交额除以股数。振幅以昨日参考收盘价为基准。换手率按流通 A 股计算。总市值按 A 股价格乘全部普通股股本估算。市值和市盈率盘前按参考价估算，盘中随最新成交价更新。</p>');
};
$("rules").onclick=()=>modal("本场交易规则",mode==="lab"?`<p>默认 A 持 100,000 元、B 持 10,000 股，也可以互换买卖角色，自选两户的初始现金与持股。初始净值为现金加初始持股市值。实际交叉成交才会生成价格，扫过多档可在价格冲击明细中核对。</p><p>双边报价按你选的顺序入簿。买价达到卖价时，排在簿中的对手报价定价；同价先来先成，余量可撤。费用为零，买入当日计入持仓，下一交易日转为可卖。</p><p>进入随机演示会创建两只系统账户。开始新一轮会删除上一轮的演示账本。随机演示每步自动提交或撤销一张单。每 40 步结算一个演示日，第 41 步起结转可卖股份。相同种子从头开始可重现整个交易过程。</p>`:`<p>历史交易回放既定的公开成交，未来行情按开盘前生成的市场订单流定价。你的委托参与账户撮合，影响个人成交、可用对手量和盈亏。两种模式的公开逐笔、成交量和 K 线均独立于用户订单。</p><p>开户后可在委托区播放行情，也可单步或向前快进。暂停时仍可在有效时段申报、撤单；已有可执行盘口可即刻成交，余单等待后续行情。</p><p>限价买入按 100 股整手申报，成交依对手价格和可成交量执行。买单冻结限价金额与预计费用；卖单冻结可卖股份。T+1 按交易日结转。</p><p>教学账户固定万分之 2.5 全佣，每张成交委托最低 5 元；过户费双向十万分之一，印花税卖出万分之五。各项累计到分，撤单免费。教学模式允许在任意时段即时撤回尚未成交的余量，含实盘集合竞价的禁撤时段。历史模式沿用本实验统一费率。</p>${mode==="sim"?"<p>盘后在 15:05 至 15:30 撮合收盘定价委托。买入限价须达到收盘价，卖出限价须低于或等于收盘价。符合条件的委托按申报先后排队，统一按当日收盘价成交。</p>":""}<p>单轮时钟只能向前。模拟快讯按市场时钟发布，暂停后停留在当前消息。</p>${mode==="sim"?"<p>重开当日会恢复本日开盘前的账户，撤回本轮全部当日操作，从 09:15 按新走势开始。</p>":"<p>完整底表可回放样本日真实逐笔。仅有日线时按开高低收和量额模拟，当场口径见行情栏。盘口及账户成交均为模拟。</p>"}`);
$("audit").onclick=async()=>{const a=await get(api("sample"));modal("关于与数据",mode==="history"?`<p>本场口径：${escape(s.source)}。完整底表提供 2020-08-13 的工行真实逐笔；仅有日线的场次固定开高低收、量额，模拟盘中成交与盘口。账户成交均为模拟。资料和校验差异可在本地 Excel 查阅。</p>`:"<p>完整底表可回放样本日真实逐笔，只有日线时按日线推演。未来行情独立生成。详情及来源保存在同一份本地 Excel。</p>"+Object.entries(a.audit).map(([k,v])=>`<p><b>${escape(k)}</b><br>${escape(v)}</p>`).join("")+table(["真实样本时间","成交价","股数","成交序号"],a.rows.slice(0,8).map(r=>[r[0],fmt(r[1]),r[2],r[6]])))};
let feedKey="";
function refreshNews(){
 const entry=s.news.at(-1);
 const key=[room(),s.room,s.day,s.dayRound||s.demo?.round||1,entry?.[0],entry?.[2]].join("/");
 $("news").hidden=!entry;
 if(key===feedKey)return;
 feedKey=key;
 $("newsTicker").getAnimations().forEach(a=>a.cancel());
 $("newsTime").textContent=entry?time(entry[0]):"";
 $("newsMood").textContent=entry?.[1]||"";$("newsMood").className=entry?.[1]==="偏多"?"red":entry?.[1]==="偏空"?"green":"muted";
 $("newsTitle").textContent=entry?.[2]||"";$("newsSummary").textContent=entry?.[3]||"";
 if(entry&&playing&&!document.hidden&&!matchMedia("(prefers-reduced-motion: reduce)").matches){
  $("newsTicker").animate([{transform:"translateY(85%)",opacity:.3},{transform:"translateY(0)",opacity:1}],{duration:1100,easing:"ease-out"})
 }
}
$("news").onclick=()=>modal("当日模拟快讯",'<div class="news-list">'+[...s.news].reverse().map(n=>
 `<article><small>${time(n[0])} · ${n[1]}</small><h3>${escape(n[2])}</h3><p>${escape(n[3]||"")}</p></article>`).join("")+'</div>');
async function manageStorage(){
 stop();if(playbackRequest)await playbackRequest;
 if(busy||!s)return;
 const scopeMode=room();
 try{
  const info=await get(api("storage"));
  const other=new URL(location.href);other.searchParams.set("workspace",isTest?"main":"test");other.searchParams.set("mode",scopeMode==="auto"?"lab":scopeMode);
  const backup=`<a href="${api("backup")}" download="金三角-${bookName}-${new Date().toISOString().slice(0,10)}.sqlite">下载本账本备份</a>`;
  function totals(keys){
   return table(["范围","已用账户名","当前场次委托 / 成交 / 流水","交易日记录","销户存档","暂存历史场次"],keys.map(k=>[modeNames[k],info[k].accounts,[info[k].orders,info[k].trades,info[k].ledger].join(" / "),info[k].days,info[k].closed,info[k].saved]))
  }
  function overview(){
   modal("数据管理 · "+bookName,`<div class="ledger-info"><p>刷新或关闭网页会保存当前进度。正式账本与测试账本各自保存账户、订单和盈亏，共用同一份工行历史行情。</p><a class="ledger-switch" href="${other.href}">进入${isTest?"正式":"测试"}账本 →</a>　${backup}</div><div class="scroll">${totals(Object.keys(modeNames))}</div><div class="ledger-actions"><button id="clearMode">清理${modeNames[scopeMode]}记录</button>${isTest?'<button id="clearTest">清空整个测试账本</button>':""}</div>`);
   $("clearMode").onclick=()=>confirmClear("mode");
   if($("clearTest"))$("clearTest").onclick=()=>confirmClear("all")
  }
  function confirmClear(scope){
   const keys=scope==="all"?Object.keys(modeNames):[scopeMode],target=bookName+" · "+(scope==="all"?"全部模式":modeNames[scopeMode]);
   modal("确认清理数据",`<p><strong>${target}</strong></p><div class="scroll">${totals(keys)}</div><p>确认后删除上述范围的账户、委托、成交、资金流水和场次存档，并恢复初始市场。已用名称可重新开户。</p><p>${backup}</p><div class="ledger-actions"><button id="keepRecords">保留记录</button><button class="clear-confirm" id="confirmClear">确认清理${target}</button></div><p id="clearMessage" role="status"></p>`);
   $("keepRecords").onclick=overview;
   $("confirmClear").onclick=async e=>{
    const button=e.currentTarget;button.disabled=true;
    try{
     const revisions=Object.fromEntries(keys.map(k=>[k,info[k].rev]));
     const r=await fetch("/api/clear",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({workspace,mode:scopeMode,scope,confirm:true,revisions})});
     if(!r.ok){const d=await r.json();throw Error(d.error||"清理失败")}
     if(scopeMode==="auto"){
      const address=new URL(location.href);address.searchParams.set("mode","lab");location.replace(address)
     }else location.reload()
    }catch(err){$("clearMessage").textContent=err.message+"。返回数据管理后可重新核对。";$("keepRecords").onclick=manageStorage}
   }
  }
  overview()
 }catch(err){notice(err.message,true)}
}
$("workspaceMenu").classList.toggle("testing",isTest);
$("workspaceMenu").textContent=bookName+" ▾";
$("workspaceMenu").onclick=$("storage").onclick=manageStorage;
let sparkHistory=null,sparkArchiveCount=-1,sparkReference=null,sparkSize="";
function drawSpark(){
 const canvas=$("quoteSpark"),rect=canvas.getBoundingClientRect(),dpr=devicePixelRatio||1;
 if(!s||!rect.width)return;
 const size=[rect.width,rect.height,dpr].join("/");
 if(sparkHistory===bars&&sparkArchiveCount===s.archives.length&&sparkReference===s.day&&sparkSize===size)return;
 sparkHistory=bars;sparkArchiveCount=s.archives.length;sparkReference=s.day;sparkSize=size;
 const byDay=new Map(bars.slice(-30).filter(b=>b.date<s.day).map(b=>[b.date,b.close]));
 for(const b of s.archives.slice(-30))byDay.set(b.date,b.close);
 const prices=[...byDay.values()].slice(-30);
 canvas.width=Math.round(rect.width*dpr);canvas.height=Math.round(rect.height*dpr);
 if(prices.length<2)return;
 const g=canvas.getContext("2d"),w=rect.width,h=rect.height,min=Math.min(...prices),span=Math.max(1,Math.max(...prices)-min);
 g.scale(dpr,dpr);g.lineWidth=1.7;g.strokeStyle="#a8d8f4";g.beginPath();
 prices.forEach((p,i)=>{const x=2+i/(prices.length-1)*(w-4),y=h-3-(p-min)/span*(h-6);if(i)g.lineTo(x,y);else g.moveTo(x,y)});g.stroke();
 g.lineTo(w-2,h);g.lineTo(2,h);g.closePath();const gradient=g.createLinearGradient(0,0,0,h);gradient.addColorStop(0,"#80c7fb44");gradient.addColorStop(1,"#80c7fb00");g.fillStyle=gradient;g.fill()
}
new ResizeObserver(drawSpark).observe($("quoteSpark"));
let tapeView=false,tapeKey="";
function renderTape(){
 $("ladderPane").hidden=tapeView;$("printsPane").hidden=!tapeView;
 $("ladderTab").setAttribute("aria-pressed",String(!tapeView));$("printsTab").setAttribute("aria-pressed",String(tapeView));
 if(!tapeView||!s)return;
 const key=[room(),s.room,s.day,s.dayRound,s.rev,s.printCount].join("/");
 if(key===tapeKey)return;tapeKey=key;
 const rows=s.public.slice(-8).reverse();
 $("livePrints").innerHTML=table(["成交时间","价格","手数"],rows.map(([t,p,n])=>[preciseTime(t),colored(fmt(p),p-s.prev),big(n/100)]),"等待首笔成交");
 $("morePrints").disabled=!rows.length
}
$("ladderTab").onclick=()=>{tapeView=false;renderTape()};
$("printsTab").onclick=()=>{tapeView=true;renderTape()};
$("morePrints").onclick=()=>mode==="history"?$("dayTicks").click():openRecords("market");
const focusChart=document.querySelector(".chartpanel");
$("expandChart").onclick=async()=>{
 try{if(document.fullscreenElement===focusChart)await document.exitFullscreen();else await focusChart.requestFullscreen()}catch{notice("当前浏览器窗口无法放大图表。",true)}
};
document.addEventListener("fullscreenchange",()=>{
 const active=document.fullscreenElement===focusChart;
 $("expandChart").textContent=active?"⛶ 还原":"⛶ 放大";$("expandChart").setAttribute("aria-label",active?"还原图表":"放大图表");draw()
});
$("maToggle").setAttribute("aria-pressed",String(showMA));
$("maToggle").onclick=()=>{showMA=!showMA;localStorage.setItem("chartMA",showMA?"on":"off");$("maToggle").setAttribute("aria-pressed",String(showMA));draw()};
const requestedRoom=new URL(location.href).searchParams.get("mode") || sessionStorage.getItem(storagePrefix+"tradingMode");
load(["history","sim"].includes(requestedRoom)?requestedRoom:"lab",requestedRoom==="auto");
