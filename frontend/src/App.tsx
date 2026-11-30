import {useEffect,useState} from "react";
import {Activity,BrainCircuit,RefreshCw,ShieldCheck,Wifi,Wallet,Radar,Bot,Radio,Signal} from "lucide-react";
const WS=(window.location.protocol==="https:"?"wss:":"ws:")+"//"+window.location.host+"/ws/market";
async function apiFetch(path:string,init?:RequestInit){const response=await fetch(path,init);if(!response.ok){let detail="";try{const body=await response.clone().json();detail=body.detail??body.message??JSON.stringify(body)}catch{detail=await response.text()}throw new Error(`${init?.method??"GET"} ${path} failed (${response.status}): ${detail||response.statusText}`)}return response;}
const localDateInput=(d:Date)=>{const shifted=new Date(d.getTime()-d.getTimezoneOffset()*60000);return shifted.toISOString().slice(0,16)};
type Candidate={symbol:string;last_price:number;change_pct:number;quote_volume:number;score:number};
type FuturesCandidate={symbol:string;last_price:number;change_pct:number;quote_volume:number;funding_rate:number;score:number};
type AgentRun={id:number;agent:string;status:string;summary:string;created_at:string};
type Quote={bid:number;ask:number;spread_bps:number|null;book_imbalance:number};
export default function App(){
 const [health,setHealth]=useState<any>(null),[market,setMarket]=useState<Candidate[]>([]),[futures,setFutures]=useState<FuturesCandidate[]>([]),[runs,setRuns]=useState<AgentRun[]>([]),[portfolio,setPortfolio]=useState<any>(null),[signals,setSignals]=useState<any[]>([]),[futurePositions,setFuturePositions]=useState<any[]>([]),[backtestHistory,setBacktestHistory]=useState<any[]>([]),[btReport,setBtReport]=useState<any>(null),[btBusy,setBtBusy]=useState(false),[btError,setBtError]=useState(""),[btSymbol,setBtSymbol]=useState("BTCUSDT"),[btMarket,setBtMarket]=useState("spot"),[btInterval,setBtInterval]=useState("1m"),[btStrategy,setBtStrategy]=useState("sma_cross"),[btLeverage,setBtLeverage]=useState("1"),[btStart,setBtStart]=useState(()=>localDateInput(new Date(Date.now()-7*86400000))),[btEnd,setBtEnd]=useState(()=>localDateInput(new Date())),[wfHistory,setWfHistory]=useState<any[]>([]),[wfReport,setWfReport]=useState<any>(null),[wfBusy,setWfBusy]=useState(false),[wfError,setWfError]=useState(""),[control,setControl]=useState<any>(null),[controlBusy,setControlBusy]=useState(false),[killArmed,setKillArmed]=useState(false),[resetArmed,setResetArmed]=useState(false),[controlError,setControlError]=useState(""),[aiUsage,setAiUsage]=useState<any>(null),[aiTraces,setAiTraces]=useState<any[]>([]),[portfolioHistory,setPortfolioHistory]=useState<any>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
 const [wsState,setWsState]=useState("CONNECTING"),[wsError,setWsError]=useState(""),[feeds,setFeeds]=useState<Record<string,any>>({}),[spotQuotes,setSpotQuotes]=useState<Record<string,Quote>>({}),[futureQuotes,setFutureQuotes]=useState<Record<string,Quote>>({}),[lastTrades,setLastTrades]=useState<Record<string,any>>({});
 async function refresh(){try{const [h,m,r,p,f,s,fp,bh,wh,ctl,usage,traces,ph]=await Promise.all([apiFetch("/api/health"),apiFetch("/api/market/scan"),apiFetch("/api/agents/runs"),apiFetch("/api/paper/portfolio"),apiFetch("/api/market/futures/scan").then(x=>x.ok?x.json():{items:[]}).catch(()=>({items:[]})),apiFetch("/api/market/signals").then(x=>x.ok?x.json():{signals:[]}).catch(()=>({signals:[]})),apiFetch("/api/paper/futures/positions").then(x=>x.ok?x.json():[]).catch(()=>[]),apiFetch("/api/backtests/recent?limit=10").then(x=>x.ok?x.json():[]).catch(()=>[]),apiFetch("/api/backtests/walk-forward/recent?limit=10").then(x=>x.ok?x.json():[]).catch(()=>[]),apiFetch("/api/system/control").then(x=>x.ok?x.json():null).catch(()=>null),apiFetch("/api/ai/usage?limit=100").then(x=>x.ok?x.json():null).catch(()=>null),apiFetch("/api/ai/traces?limit=25").then(x=>x.ok?x.json():[]).catch(()=>[]),apiFetch("/api/paper/portfolio/history?limit=1440").then(x=>x.ok?x.json():null).catch(()=>null)]);if(!h.ok||!m.ok||!r.ok||!p.ok)throw Error();setHealth(await h.json());setMarket((await m.json()).items);setRuns(await r.json());setPortfolio(await p.json());setFutures(f.items??[]);setSignals(s.signals??[]);setFuturePositions(fp??[]);setBacktestHistory(bh??[]);setWfHistory(wh??[]);setControl(ctl);setAiUsage(usage);setAiTraces(traces??[]);setPortfolioHistory(ph);setError("")}catch(e:any){setError(e?.message??"Backend unavailable. Start FastAPI on port 8000.")}}

 async function runBacktest(compare:boolean){
  setBtBusy(true);setBtError("");setBtReport(null);
  try{
   const payload={symbol:btSymbol.trim().toUpperCase(),market:btMarket,strategy:btStrategy,strategies:["sma_cross","vwap_momentum"],interval:btInterval,start_time_ms:new Date(btStart).getTime(),end_time_ms:new Date(btEnd).getTime(),starting_balance:10000,fee_rate:null,slippage_bps:5,risk_per_trade_pct:0.25,max_exposure_pct:20,stop_pct:0.004,take_profit_rr:1.8,leverage:Number(btLeverage),train_fraction:0.7};
   const response=await apiFetch((compare?"/api/backtests/compare":"/api/backtests/run"),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
   const data=await response.json();if(!response.ok)throw Error(data.detail??"Backtest failed");
   setBtReport(data);await refresh();
  }catch(e:any){setBtError(e?.message??"Backtest failed. Check backend logs.");}
  finally{setBtBusy(false);}
 }

 async function runWalkForward(){
  setWfBusy(true);setWfError("");setWfReport(null);
  try{
   const payload={symbol:btSymbol.trim().toUpperCase(),market:btMarket,strategies:["sma_cross","vwap_momentum"],interval:btInterval,start_time_ms:new Date(btStart).getTime(),end_time_ms:new Date(btEnd).getTime(),starting_balance:10000,fee_rate:null,slippage_bps:5,risk_per_trade_pct:0.25,max_exposure_pct:20,leverage:Number(btLeverage),folds:3,initial_train_fraction:0.5,minimum_training_trades:5,stop_pct_grid:[0.002,0.003,0.004,0.006],take_profit_rr_grid:[1.5,1.8,2.0,2.5]};
   const response=await apiFetch("/api/backtests/walk-forward",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
   const data=await response.json();if(!response.ok)throw Error(data.detail??"Walk-forward study failed");
   setWfReport(data);await refresh();
  }catch(e:any){setWfError(e?.message??"Walk-forward study failed. Check backend logs.");}
  finally{setWfBusy(false);}
 }

 async function controlAction(action:string){
  setControlBusy(true);setControlError("");
  try{
   const endpoint=action==="pause"?"/api/system/pause":action==="resume"?"/api/system/resume":action==="kill"?"/api/system/kill-switch":"/api/system/reset-kill-switch";
   const response=await apiFetch(endpoint,{
    method:"POST",
    headers:action==="reset"?{"Content-Type":"application/json"}:undefined,
    body:action==="reset"?JSON.stringify({confirmation:"RESET ORBIT"}):undefined
   });
   const data=await response.json();
   if(!response.ok)throw Error(data.detail??"Control action failed");
   setControl(data);setKillArmed(false);setResetArmed(false);await refresh();
  }catch(e:any){setControlError(e?.message??"Control action failed.");}
  finally{setControlBusy(false);}
 }
 async function investigate(){setBusy(true);try{const r=await apiFetch("/api/agents/run-cycle",{method:"POST"});if(!r.ok)throw Error();await refresh()}catch{setError("Agent run failed. Check backend logs and configured API keys.")}finally{setBusy(false)}}
 useEffect(()=>{
  let socket:WebSocket|undefined,retry=1000,stopped=false,timer:number|undefined,disabledByServer=false;
  function scheduleReconnect(message:string){
   if(stopped||disabledByServer)return;
   setWsState("RECONNECTING");setWsError(message);
   if(timer)window.clearTimeout(timer);
   timer=window.setTimeout(connect,retry);retry=Math.min(30000,retry*2);
  }
  function connect(){
   if(stopped||disabledByServer)return;
   setWsState(retry===1000?"CONNECTING":"RECONNECTING");
   try{socket=new WebSocket(WS)}catch(error){scheduleReconnect("Could not create the market WebSocket. Check the dashboard URL and Vite server.");return}
   socket.onopen=()=>{if(stopped){socket?.close(1000,"React development effect cleanup");return}setWsState("CONNECTED");setWsError("");retry=1000};
   socket.onmessage=(message)=>{
    try{
     const event=JSON.parse(message.data);
     if(event.type==="initial_snapshot"){
      const next:Record<string,any>={};(event.feeds??[]).forEach((f:any)=>next[f.feed]=f);setFeeds(next);(event.latest??[]).forEach((e:any)=>applyEvent(e));
     }else if(event.type==="feed_status"){
      setFeeds((prev)=>({...prev,[event.feed]:event}));
      if(event.state==="disabled"){disabledByServer=true;setWsState("DISABLED");setWsError("Market streaming is disabled by the backend. Set MARKET_STREAMING_ENABLED=true in backend/.env and restart FastAPI.");}
     }else if(event.type==="market_event"){applyEvent(event)}
    }catch{/* Ignore malformed or non-JSON frames. */}
   };
   socket.onerror=()=>{setWsError("WebSocket handshake failed. Check that FastAPI is running on 127.0.0.1:8000 and that the Vite /ws proxy is active.");};
   socket.onclose=(event)=>{
    if(stopped||disabledByServer)return;
    const detail=event.reason?event.reason:(event.code&&event.code!==1000?("close code "+event.code):"connection closed before the feed was ready");
    scheduleReconnect("Market WebSocket disconnected ("+detail+"). Retrying automatically; verify the backend terminal and /api/health.");
   };
  }
  function applyEvent(event:any){
   if(event.type!=="market_event")return;
   const payload=event.payload??{};
   if(event.kind==="book_ticker"){
    const quote={bid:Number(payload.bid),ask:Number(payload.ask),spread_bps:payload.spread_bps==null?null:Number(payload.spread_bps),book_imbalance:Number(payload.book_imbalance??0)};
    if(event.market==="spot")setSpotQuotes(prev=>({...prev,[event.symbol]:quote}));
    else if(event.market==="futures_public")setFutureQuotes(prev=>({...prev,[event.symbol]:quote}));
   }else if(event.kind==="agg_trade"){setLastTrades(prev=>({...prev,[event.market+":"+event.symbol]:payload}))}
  }
  connect();
  return()=>{stopped=true;if(timer)window.clearTimeout(timer);if(socket?.readyState===WebSocket.OPEN||socket?.readyState===WebSocket.CLOSING)socket.close(1000,"Dashboard unmounted");/* If CONNECTING, onopen closes it after the handshake. This avoids aborting the initial StrictMode dev handshake. */};
 },[]);
 useEffect(()=>{refresh();const t=setInterval(refresh,10000);return()=>clearInterval(t)},[]);
 const feedKeys=["spot","futures_public","futures_market","watchlist"];
 const equityPoints=(portfolioHistory?.points??[]).filter((point:any)=>point.marking_complete);
 const equityValues=equityPoints.map((point:any)=>Number(point.equity));
 const equityMin=equityValues.length?Math.min(...equityValues):0;
 const equityMax=equityValues.length?Math.max(...equityValues):1;
 const equityRange=Math.max(1,equityMax-equityMin);
 const equityPolyline=equityValues.map((value:number,index:number)=> {
  const x=equityValues.length<=1?0:index/(equityValues.length-1)*720;
  const y=145-(value-equityMin)/equityRange*130;
  return x.toFixed(1)+","+y.toFixed(1);
 }).join(" ");

 return <main className="shell"><aside className="sidebar"><div className="brand"><div className="brandmark"><Bot/></div><div><b>TRADEX / ORBIT</b><small>MULTI-AGENT AI</small></div></div><div className="sidebottom">● PAPER MODE ONLY</div></aside><section className="content"><header><div><small className="eyebrow">AUTONOMOUS MARKET INTELLIGENCE</small><h1>Command Center</h1><p>Agent-led research · Risk-gated paper execution</p></div><button onClick={refresh}><RefreshCw size={16}/> Refresh</button></header>{error&&<div className="alert">{error}</div>}
 <div className="controlbar">
  <div className="controlinfo"><small className="eyebrow">AUTONOMOUS ENGINE CONTROL</small>
   <b className={control?.kill_switch?"control-killed":control?.paused?"control-paused":"control-active"}>{control?.kill_switch?"KILL SWITCH LATCHED":control?.paused?"AUTONOMY PAUSED":"AUTONOMOUS PAPER ACTIVE"}</b>
   <span>{control?.new_entries_allowed?"New paper entries allowed after all signal and risk gates.":"New proposals are blocked."} Existing paper positions continue to be monitored.</span>
  </div>
  <div className="controlactions">
   {control?.kill_switch ? (
    <button className="danger" disabled={controlBusy} onClick={()=>{if(resetArmed){controlAction("reset")}else{setResetArmed(true)}}}>{resetArmed?"Confirm reset":"Reset kill switch"}</button>
   ) : (
    <>
     <button disabled={controlBusy} onClick={()=>controlAction(control?.paused?"resume":"pause")}>{control?.paused?"Resume":"Pause"}</button>
     <button className="danger" disabled={controlBusy} onClick={()=>{if(killArmed){controlAction("kill")}else{setKillArmed(true)}}}>{killArmed?"Confirm kill switch":"Kill switch"}</button>
    </>
   )}
   {(killArmed||resetArmed)&&<button disabled={controlBusy} onClick={()=>{setKillArmed(false);setResetArmed(false)}}>Cancel</button>}
  </div>
  {controlError&&<div className="controlerror">{controlError}</div>}
 </div>
 <div className="banner"><span>● SIGNAL-TRIGGERED PAPER MODE</span><b>LIVE ORDERS DISABLED</b></div><div className="metrics"><Metric icon={<BrainCircuit/>} label="Auto agent" value={(health?.worker_status?.autonomous_worker?.state??"STARTING").replaceAll("_"," ").toUpperCase()} sub={health?.worker_status?.autonomous_worker?.last_cycle_status??"Waiting for fresh signal"}/><Metric icon={<Radio/>} label="Fresh trade signals" value={String(signals.length)} sub="Only new signals trigger research"/><Metric icon={<Wallet/>} label="Paper equity" value={portfolio?(portfolio.marking_complete===false?"Mark pending":"$"+portfolio.equity.toLocaleString()):"—"} sub={portfolio?.open_positions+" simulated positions"}/><Metric icon={<ShieldCheck/>} label="Entry permission" value={control?.new_entries_allowed?"ENABLED":"BLOCKED"} sub={control?.paused?"Paused":control?.kill_switch?"Kill switch active":"Risk checks required"}/></div>
 {wsError&&<div className="alert" role="status">{wsError} If it persists, open <a href="http://127.0.0.1:8000/api/health" target="_blank" rel="noreferrer">backend health</a> and <a href="http://127.0.0.1:8000/api/market/stream/status" target="_blank" rel="noreferrer">market feed status</a>.</div>}
 {portfolio?.marking_complete===false&&<div className="alert">Portfolio valuation is incomplete. ORBIT has set available balance to zero and blocked new entries until all open positions receive fresh marks. {(portfolio.marking_warnings??[]).join(" ")}</div>}
 <details className="advanced-section"><summary>System health & portfolio performance</summary>
<div className="feedgrid worker-health-grid">{Object.entries(health?.worker_status??{}).map(([name,w]:any)=><div className="feedcard" key={name}><div><Activity size={15}/><b>{name.replaceAll("_"," ")}</b></div><span className={w.consecutive_failures>0?"feedwarn":w.state==="ok"?"feedok":"muted"}>{w.state?.toUpperCase()??"STARTING"}{w.consecutive_failures>0?" · "+w.consecutive_failures+" failures":""}</span><small>{w.last_success_age_seconds!=null?"Last success "+w.last_success_age_seconds+"s ago":"No successful cycle recorded yet"}</small><small>{w.last_error?"Last error: "+w.last_error:""}</small></div>)}</div>

 <div className="sectionhead"><div><small className="eyebrow">PAPER FORWARD TEST</small><h2>Equity history & drawdown</h2></div><span className="muted">Persisted by the position monitor</span></div>
 <div className="panel forward-panel">
  <div className="metrics backtest-metrics">
   <Metric icon={<Wallet/>} label="Recorded snapshots" value={String(portfolioHistory?.snapshot_count??0)} sub="Durable paper account history"/>
   <Metric icon={<Activity/>} label="Maximum drawdown" value={portfolioHistory?.complete_snapshot_count?Number(portfolioHistory.max_drawdown_pct??0).toFixed(2)+"%":"—"} sub="Fully marked samples only"/>
   <Metric icon={<ShieldCheck/>} label="Complete samples" value={String(portfolioHistory?.complete_snapshot_count??0)} sub={"Incomplete "+(portfolioHistory?.incomplete_snapshot_count??0)}/>
   <Metric icon={<Wallet/>} label="Current unrealized P&L" value={portfolio?.unrealized_pnl!=null?Number(portfolio.unrealized_pnl).toFixed(2):"—"} sub={"Realized "+Number(portfolio?.realized_pnl??0).toFixed(2)}/>
  </div>
  {equityPoints.length>1 ? (
   <div className="equity-chart">
    <svg viewBox="0 0 720 160" role="img" aria-label="Paper account equity history">
     <line x1="0" y1="145" x2="720" y2="145" stroke="currentColor" opacity="0.18"/>
     <polyline points={equityPolyline} fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round"/>
    </svg>
    <div className="equity-chart-labels"><span>{"Low $"+equityMin.toLocaleString(undefined,{maximumFractionDigits:2})}</span><span>{"High $"+equityMax.toLocaleString(undefined,{maximumFractionDigits:2})}</span></div>
   </div>
  ) : (
   <p className="muted empty">Forward-test history is collecting. A trend appears after at least two fully marked snapshots.</p>
  )}
  <p className="muted">Incomplete valuation samples are excluded from the curve. This is a simulated paper ledger, not exchange-account performance.</p>
 </div>
 
</details>
<details className="advanced-section"><summary>Market feed diagnostics</summary>
<div className="sectionhead"><div><small className="eyebrow">LIVE CONNECTIONS</small><h2>Market feed health</h2></div><span className="muted">Reconnect + stale detection enabled</span></div><div className="feedgrid">{feedKeys.map(key=>{const f=feeds[key]??{};const ok=f.state==="connected"&&!f.stale;return <div className="feedcard" key={key}><div><Signal size={15}/><b>{key.replaceAll("_"," ")}</b></div><span className={ok?"feedok":"feedwarn"}>{f.state??"STARTING"}{f.stale?" · STALE":""}</span><small>{f.last_event_kind?("Last event: "+f.last_event_kind):f.reason??"Waiting for data"}</small><small>{f.last_event_age_seconds!=null?f.last_event_age_seconds+"s since event":""}</small></div>})}</div>
 
</details>
<div className="sectionhead"><div><small className="eyebrow">AGENT OPERATIONS</small><h2>Agent workspace</h2></div><button className="primary" disabled={busy} onClick={investigate}>{busy?"Investigating…":<><BrainCircuit size={16}/> Run agent cycle now</>}</button></div><div className="panel">{["chief_orchestrator","market_scanner","futures_market_scanner","scalping_analytics","market_context_analyst","independent_research","risk_guardian","paper_executor","futures_paper_executor"].map(n=><div className="agent" key={n}><div className="agenticon"><Bot/></div><div><b>{n.split("_").join(" ")}</b><small>{runs.find(r=>r.agent===n)?.summary??"Waiting for next run"}</small></div><span className="tag">{runs.find(r=>r.agent===n)?.status??"IDLE"}</span></div>)}</div>

 <details className="advanced-section"><summary>AI usage & provider diagnostics</summary>
<div className="sectionhead"><div><small className="eyebrow">AI RUNTIME OBSERVABILITY</small><h2>Provider usage & agent traces</h2></div><span className="muted">Last 100 calls · no raw prompts stored</span></div>
 <div className="metrics ai-metrics">
  <Metric icon={<BrainCircuit/>} label="AI calls" value={String(aiUsage?.totals?.calls??0)} sub={"Max "+(aiUsage?.max_agent_calls_per_cycle??"—")+" per cycle"}/>
  <Metric icon={<Activity/>} label="Tokens processed" value={Number(aiUsage?.totals?.total_tokens??0).toLocaleString()} sub={"Input "+Number(aiUsage?.totals?.input_tokens??0).toLocaleString()+" · Output "+Number(aiUsage?.totals?.output_tokens??0).toLocaleString()}/>
  <Metric icon={<Wifi/>} label="Provider failures" value={String((aiUsage?.totals?.errors??0)+(aiUsage?.totals?.timeouts??0))} sub={"Errors "+(aiUsage?.totals?.errors??0)+" · Timeouts "+(aiUsage?.totals?.timeouts??0)}/>
  <Metric icon={<Wallet/>} label="Estimated AI cost" value={aiUsage?.cost_estimate_configured?"$"+Number(aiUsage?.totals?.estimated_cost_usd??0).toFixed(4):aiUsage?.cost_estimate_partial?"Partial $"+Number(aiUsage?.totals?.partial_cost_estimate_usd??0).toFixed(4):"Not configured"} sub={aiUsage?.cost_estimate_configured?"Complete token-rate estimate":aiUsage?.cost_estimate_partial?"Some calls lack complete rate/usage data":"Set current provider rates in backend/.env"}/>
 </div>
 <div className="panel tablewrap"><table><thead><tr><th>Time</th><th>Agent</th><th>Provider / model</th><th>Status</th><th>Latency</th><th>Input tokens</th><th>Output tokens</th><th>Cost estimate</th><th>Details</th></tr></thead><tbody>{aiTraces.map(t=><tr key={t.id}><td>{new Date(t.created_at).toLocaleTimeString()}</td><td><b>{t.agent}</b></td><td>{t.provider} / {t.model}</td><td><span className="tag">{t.status}</span></td><td>{t.duration_ms} ms</td><td>{t.input_tokens??"—"}</td><td>{t.output_tokens??"—"}</td><td>{t.estimated_cost_usd!=null?"$"+Number(t.estimated_cost_usd).toFixed(6):"—"}</td><td>{t.error_type||t.summary}</td></tr>)}</tbody></table>{aiTraces.length===0&&<p className="muted empty">No AI calls recorded. Configure provider keys and run an autonomous agent cycle.</p>}</div>
 <div className="muted ai-runtime-note">Limits: {aiUsage?.provider_timeout_seconds??"—"}s per provider · {aiUsage?.cycle_timeout_seconds??"—"}s per cycle · {aiUsage?.max_concurrent_calls??"—"} concurrent requests. Dollar total appears only when every returned call has both rates and token usage; otherwise any known subtotal is labelled partial.</div>
 
</details>
<div className="sectionhead"><div><small className="eyebrow">REAL-TIME TECHNICAL FEATURES</small><h2>Scalping watch signals</h2></div><span className="muted">Python indicators · AI reviews before proposals</span></div><div className="panel tablewrap"><table><thead><tr><th>Market</th><th>Symbol</th><th>Signal</th><th>Score L/S</th><th>RSI</th><th>Momentum</th><th>Volume ratio</th><th>Spread</th><th>Depth imbalance</th><th>Depth age</th><th>Flow buy %</th></tr></thead><tbody>{signals.map(s=><tr key={s.market+":"+s.symbol}><td>{s.market==="spot"?"Spot":"Futures"}</td><td><b>{s.symbol}</b></td><td className={s.signal==="long_watch"?"positive":"negative"}>{s.signal}</td><td>{s.features?.long_score??0} / {s.features?.short_score??0}</td><td>{s.features?.rsi_14?.toFixed(1)??"—"}</td><td>{s.features?.momentum_5m_pct?.toFixed(3)??"—"}%</td><td>{s.features?.volume_ratio?.toFixed(2)??"—"}x</td><td>{s.features?.spread_bps?.toFixed(2)??"—"} bps</td><td>{s.features?.depth_imbalance!=null?s.features.depth_imbalance.toFixed(3):"—"}</td><td>{s.features?.depth_age_seconds!=null?s.features.depth_age_seconds.toFixed(2)+"s":"—"}</td><td>{s.features?.trade_buy_ratio!=null?(s.features.trade_buy_ratio*100).toFixed(1)+"%":"—"}</td></tr>)}</tbody></table>{signals.length===0&&<p className="muted empty">Waiting for 21 closed 1-minute candles and confirming live order-book/trade data.</p>}</div>
 <div className="sectionhead"><div><small className="eyebrow">BINANCE SPOT PUBLIC DATA</small><h2>Spot opportunities</h2></div><span className="muted">REST snapshot + live WebSocket BBO</span></div><div className="panel tablewrap"><table><thead><tr><th>Symbol</th><th>Last price</th><th>Bid</th><th>Ask</th><th>Spread (bps)</th><th>24h change</th><th>Quote volume</th></tr></thead><tbody>{market.map(c=>{const q=spotQuotes[c.symbol];return <tr key={c.symbol}><td><b>{c.symbol}</b></td><td>{c.last_price.toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{q?.bid?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td>{q?.ask?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td>{q?.spread_bps?.toFixed(2)??"—"}</td><td className={c.change_pct>=0?"positive":"negative"}>{c.change_pct.toFixed(2)}%</td><td>{(c.quote_volume/1e6).toFixed(2)}M</td></tr>})}</tbody></table></div>
 <div className="sectionhead"><div><small className="eyebrow">BINANCE USDⓈ-M PUBLIC DATA</small><h2>Futures research watchlist</h2></div><span className="muted">Funding & mark price · Paper simulator below</span></div><div className="panel tablewrap"><table><thead><tr><th>Contract</th><th>Last price</th><th>Bid</th><th>Ask</th><th>24h change</th><th>24h volume</th><th>Funding rate</th></tr></thead><tbody>{futures.slice(0,20).map(c=>{const q=futureQuotes[c.symbol];return <tr key={c.symbol}><td><b>{c.symbol}</b></td><td>{c.last_price.toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{q?.bid?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td>{q?.ask?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td className={c.change_pct>=0?"positive":"negative"}>{c.change_pct.toFixed(2)}%</td><td>{(c.quote_volume/1e6).toFixed(2)}M</td><td>{(c.funding_rate*100).toFixed(4)}%</td></tr>})}</tbody></table></div>
 <div className="sectionhead"><div><small className="eyebrow">ISOLATED FUTURES PAPER TRADING</small><h2>Simulated futures positions</h2></div><span className="muted">Max 5x · Approximate liquidation model</span></div><div className="panel tablewrap"><table><thead><tr><th>Contract</th><th>Direction</th><th>Leverage</th><th>Entry</th><th>Mark</th><th>Est. liquidation</th><th>Unrealized P&L</th><th>Funding cashflow</th><th>Status</th></tr></thead><tbody>{futurePositions.map(p=><tr key={p.id}><td><b>{p.symbol}</b></td><td className={p.side==="long"?"positive":"negative"}>{p.side}</td><td>{p.leverage}x</td><td>{Number(p.entry_price).toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{Number(p.mark_price).toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{Number(p.estimated_liquidation_price).toLocaleString(undefined,{maximumFractionDigits:6})}</td><td className={Number(p.unrealized_pnl)>=0?"positive":"negative"}>{Number(p.unrealized_pnl).toFixed(3)}</td><td>{Number(p.funding_cashflow).toFixed(4)}</td><td>{p.status}</td></tr>)}</tbody></table>{futurePositions.length===0&&<p className="muted empty">No Futures paper positions yet. ORBIT only creates one after a fresh matching streaming signal and risk validation.</p>}</div>

 <details className="advanced-section"><summary>Backtesting & walk-forward research</summary>
<div className="sectionhead"><div><small className="eyebrow">HISTORICAL STRATEGY RESEARCH</small><h2>Backtesting lab</h2></div><span className="muted">Closed-candle OHLCV simulation · No live orders</span></div>
 <div className="panel backtest-panel"><div className="backtest-controls">
  <label>Symbol<input value={btSymbol} onChange={e=>setBtSymbol(e.target.value.toUpperCase())} placeholder="BTCUSDT"/></label>
  <label>Market<select value={btMarket} onChange={e=>{setBtMarket(e.target.value);setBtLeverage("1")}}><option value="spot">Spot</option><option value="futures">USDⓈ-M Futures</option></select></label>
  <label>Interval<select value={btInterval} onChange={e=>setBtInterval(e.target.value)}>{["1m","3m","5m","15m","30m","1h","2h","4h"].map(x=><option key={x} value={x}>{x}</option>)}</select></label>
  <label>Strategy<select value={btStrategy} onChange={e=>setBtStrategy(e.target.value)}><option value="sma_cross">SMA crossover</option><option value="vwap_momentum">VWAP + momentum</option></select></label>
  <label>Leverage<select value={btLeverage} disabled={btMarket==="spot"} onChange={e=>setBtLeverage(e.target.value)}>{[1,2,3,4,5].map(x=><option key={x} value={x}>{x}x</option>)}</select></label>
  <label>Start (local time)<input type="datetime-local" value={btStart} onChange={e=>setBtStart(e.target.value)}/></label>
  <label>End (local time)<input type="datetime-local" value={btEnd} onChange={e=>setBtEnd(e.target.value)}/></label></div>
  <div className="backtest-actions"><button className="primary" disabled={btBusy} onClick={()=>runBacktest(false)}>{btBusy?"Running…":"Run selected strategy"}</button><button disabled={btBusy} onClick={()=>runBacktest(true)}>Compare both strategies</button><span className="muted">20,000 candle cap · 70/30 chronological split</span></div>
  {btError&&<div className="alert">{btError}</div>}
  {btReport&&<div className="backtest-result"><div className="backtest-result-head"><b>Latest report · {btReport.symbol}</b><span className="tag">{btReport.market?.toUpperCase()} / {btReport.interval}</span></div>
   <div className="metrics backtest-metrics">{(btReport.comparison??[{strategy:btReport.strategy,...btReport.metrics,out_of_sample_metrics:btReport.out_of_sample_metrics}]).map((m:any)=><div className="metric" key={m.strategy}><small>{m.strategy?.replaceAll("_"," ")}</small><strong>{m.return_pct?.toFixed(2)??"0.00"}%</strong><span>Return · {m.total_trades??0} trades · Win {m.win_rate_pct??0}%</span><span>PF {m.profit_factor??"—"} · DD {m.max_drawdown_pct??0}%</span></div>)}</div>
   {btReport.metrics&&<p className="muted">Out-of-sample: {btReport.out_of_sample_metrics?.total_trades??0} trades · {btReport.out_of_sample_metrics?.return_pct??0}% return · {btReport.out_of_sample_metrics?.max_drawdown_pct??0}% drawdown. Backtest ID #{btReport.backtest_id}.</p>}
   {btReport.reports&&<p className="muted">Saved report IDs: {btReport.reports.map((x:any)=>"#"+x.backtest_id).join(", ")}</p>}
  </div>}
 </div>
 <div className="sectionhead"><div><small className="eyebrow">PERSISTED REPORTS</small><h2>Recent backtests</h2></div></div>
 <div className="panel tablewrap"><table><thead><tr><th>ID</th><th>Symbol</th><th>Market</th><th>Strategy</th><th>Interval</th><th>Trades</th><th>Win rate</th><th>Net profit</th><th>Profit factor</th><th>Max DD</th></tr></thead><tbody>{backtestHistory.map(r=><tr key={r.id}><td>#{r.id}</td><td><b>{r.symbol}</b></td><td>{r.market}</td><td>{r.strategy}</td><td>{r.interval}</td><td>{r.metrics?.total_trades??0}</td><td>{r.metrics?.win_rate_pct??0}%</td><td>{Number(r.metrics?.net_profit??0).toFixed(2)}</td><td>{r.metrics?.profit_factor??"—"}</td><td>{r.metrics?.max_drawdown_pct??0}%</td></tr>)}</tbody></table>{backtestHistory.length===0&&<p className="muted empty">No saved backtests yet. Run a strategy to create the first report.</p>}</div>

 <div className="sectionhead"><div><small className="eyebrow">ROBUSTNESS VALIDATION</small><h2>Walk-forward research</h2></div><span className="muted">Train on earlier windows · Test on unseen periods</span></div>
 <div className="panel backtest-panel">
  <div className="backtest-actions"><button className="primary" disabled={wfBusy} onClick={runWalkForward}>{wfBusy?"Validating folds…":"Run 3-fold walk-forward study"}</button><span className="muted">Expanding train windows · 32 parameter combinations max per fold</span></div>
  {wfError&&<div className="alert">{wfError}</div>}
  {wfReport&&<div className="backtest-result">
   <div className="backtest-result-head"><b>Walk-forward report · {wfReport.symbol}</b><span className="tag">{wfReport.market?.toUpperCase()} / {wfReport.interval}</span></div>
   <div className="metrics backtest-metrics">
    <div className="metric"><small>Tested folds</small><strong>{wfReport.tested_fold_count??0}/{wfReport.fold_count??0}</strong><span>Skipped {wfReport.skipped_fold_count??0}</span></div>
    <div className="metric"><small>Positive test folds</small><strong>{((wfReport.out_of_sample_positive_fold_ratio??0)*100).toFixed(0)}%</strong><span>Consistency across unseen periods</span></div>
    <div className="metric"><small>Aggregate OOS return</small><strong>{wfReport.aggregate_out_of_sample_metrics?.return_pct?.toFixed(2)??"0.00"}%</strong><span>{wfReport.aggregate_out_of_sample_metrics?.total_trades??0} validation trades</span></div>
    <div className="metric"><small>OOS max drawdown</small><strong>{wfReport.aggregate_out_of_sample_metrics?.max_drawdown_pct?.toFixed(2)??"0.00"}%</strong><span>Closed-trade equity measure</span></div>
   </div>
   <div className="tablewrap"><table><thead><tr><th>Fold</th><th>Train candles</th><th>Test candles</th><th>Selected strategy</th><th>Stop</th><th>Target R/R</th><th>Train trades</th><th>Test trades</th><th>Test net P&L</th><th>Test DD</th></tr></thead><tbody>{(wfReport.folds??[]).map((f:any)=><tr key={f.fold}><td>{f.fold}</td><td>{f.train_end-f.train_start}</td><td>{f.test_end-f.test_start}</td><td>{f.selected_parameters?.strategy??f.status}</td><td>{f.selected_parameters?.stop_pct!=null?(f.selected_parameters.stop_pct*100).toFixed(2)+"%":"—"}</td><td>{f.selected_parameters?.take_profit_rr??"—"}</td><td>{f.training_metrics?.total_trades??0}</td><td>{f.out_of_sample_trade_count??0}</td><td>{f.out_of_sample_metrics?.net_profit?.toFixed(2)??"—"}</td><td>{f.out_of_sample_metrics?.max_drawdown_pct?.toFixed(2)??"—"}%</td></tr>)}</tbody></table></div>
   <p className="muted">Research only: results are not automatically promoted to autonomous paper trading. Walk-forward ID #{wfReport.walk_forward_id}.</p>
  </div>}
 </div>
 <div className="sectionhead"><div><small className="eyebrow">SAVED VALIDATION REPORTS</small><h2>Recent walk-forward studies</h2></div></div>
 <div className="panel tablewrap"><table><thead><tr><th>ID</th><th>Symbol</th><th>Market</th><th>Interval</th><th>Tested folds</th><th>Positive folds</th><th>OOS trades</th><th>OOS return</th><th>Max DD</th></tr></thead><tbody>{wfHistory.map(r=><tr key={r.id}><td>#{r.id}</td><td><b>{r.symbol}</b></td><td>{r.market}</td><td>{r.interval}</td><td>{r.tested_fold_count}</td><td>{((r.out_of_sample_positive_fold_ratio??0)*100).toFixed(0)}%</td><td>{r.aggregate_metrics?.total_trades??0}</td><td>{r.aggregate_metrics?.return_pct?.toFixed(2)??"0.00"}%</td><td>{r.aggregate_metrics?.max_drawdown_pct?.toFixed(2)??"0.00"}%</td></tr>)}</tbody></table>{wfHistory.length===0&&<p className="muted empty">No walk-forward studies saved yet.</p>}</div>
 
</details>
<details className="advanced-section"><summary>Recent order flow</summary>
<div className="sectionhead"><div><small className="eyebrow">RECENT ORDER FLOW</small><h2>Last aggregate trades</h2></div><span className="muted">From live public trade streams</span></div><div className="panel tablewrap"><table><thead><tr><th>Market</th><th>Symbol</th><th>Last trade</th><th>Quote size</th><th>Aggressor</th><th>Buy flow ratio</th></tr></thead><tbody>{Object.entries(lastTrades).slice(0,16).map(([key,t]:any)=><tr key={key}><td>{key.split(":")[0]}</td><td><b>{key.split(":")[1]}</b></td><td>{Number(t.price).toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{Number(t.quote_quantity).toLocaleString(undefined,{maximumFractionDigits:2})}</td><td className={t.aggressor==="buy"?"positive":"negative"}>{t.aggressor}</td><td>{t.flow_buy_ratio!=null?(Number(t.flow_buy_ratio)*100).toFixed(1)+"%":"—"}</td></tr>)}</tbody></table></div>
 
</details>
<div className="sectionhead"><div><small className="eyebrow">AUDIT TRAIL</small><h2>Recent agent activity</h2></div></div><div className="panel">{runs.length?runs.map(r=><div className="activityrow" key={r.id}><span>●</span><div><b>{r.agent}</b><p>{r.summary}</p></div><time>{new Date(r.created_at).toLocaleTimeString()}</time></div>):<p className="muted empty">No agent activity recorded yet.</p>}</div><footer>TRADEX / ORBIT · Autonomous paper mode · Futures liquidation estimate is illustrative · Live orders disabled</footer></section></main>
}
function Metric({icon,label,value,sub}:any){return <div className="metric"><div className="metricicon">{icon}</div><small>{label}</small><strong>{value}</strong><span>{sub}</span></div>}
