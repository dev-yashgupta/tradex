import {useEffect,useState} from "react";
import {Activity,BrainCircuit,RefreshCw,ShieldCheck,Wifi,Wallet,Radar,Bot,Radio,Signal} from "lucide-react";
const API="http://127.0.0.1:8000";
const WS="ws://127.0.0.1:8000/ws/market";
type Candidate={symbol:string;last_price:number;change_pct:number;quote_volume:number;score:number};
type FuturesCandidate={symbol:string;last_price:number;change_pct:number;quote_volume:number;funding_rate:number;score:number};
type AgentRun={id:number;agent:string;status:string;summary:string;created_at:string};
type Quote={bid:number;ask:number;spread_bps:number|null;book_imbalance:number};
export default function App(){
 const [health,setHealth]=useState<any>(null),[market,setMarket]=useState<Candidate[]>([]),[futures,setFutures]=useState<FuturesCandidate[]>([]),[runs,setRuns]=useState<AgentRun[]>([]),[portfolio,setPortfolio]=useState<any>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
 const [wsState,setWsState]=useState("CONNECTING"),[feeds,setFeeds]=useState<Record<string,any>>({}),[spotQuotes,setSpotQuotes]=useState<Record<string,Quote>>({}),[futureQuotes,setFutureQuotes]=useState<Record<string,Quote>>({}),[lastTrades,setLastTrades]=useState<Record<string,any>>({});
 async function refresh(){try{const [h,m,r,p,f]=await Promise.all([fetch(API+"/api/health"),fetch(API+"/api/market/scan"),fetch(API+"/api/agents/runs"),fetch(API+"/api/paper/portfolio"),fetch(API+"/api/market/futures/scan").then(x=>x.ok?x.json():{items:[]}).catch(()=>({items:[]}))]);if(!h.ok||!m.ok||!r.ok||!p.ok)throw Error();setHealth(await h.json());setMarket((await m.json()).items);setRuns(await r.json());setPortfolio(await p.json());setFutures(f.items??[]);setError("")}catch{setError("Backend unavailable. Start FastAPI on port 8000.")}}
 async function investigate(){setBusy(true);try{const r=await fetch(API+"/api/agents/run-cycle",{method:"POST"});if(!r.ok)throw Error();await refresh()}catch{setError("Agent run failed. Check backend logs and configured API keys.")}finally{setBusy(false)}}
 useEffect(()=>{
  let socket:WebSocket|undefined, retry=1000, stopped=false, timer:number|undefined;
  function connect(){
   if(stopped)return;
   socket=new WebSocket(WS);
   socket.onopen=()=>{setWsState("CONNECTED");retry=1000};
   socket.onmessage=(message)=>{
    try{
     const event=JSON.parse(message.data);
     if(event.type==="initial_snapshot"){
      const next:Record<string,any>={};(event.feeds??[]).forEach((f:any)=>next[f.feed]=f);setFeeds(next);
      (event.latest??[]).forEach((e:any)=>applyEvent(e));
     }else if(event.type==="feed_status"){setFeeds((prev)=>({...prev,[event.feed]:event}));}
     else if(event.type==="market_event"){applyEvent(event);}
    }catch{/* Ignore malformed events without breaking the feed. */}
   };
   socket.onclose=()=>{setWsState("RECONNECTING");if(!stopped){timer=window.setTimeout(connect,retry);retry=Math.min(30000,retry*2)}};
   socket.onerror=()=>socket?.close();
  }
  function applyEvent(event:any){
   if(event.type!=="market_event")return;
   const payload=event.payload??{};
   if(event.kind==="book_ticker"){
    const quote={bid:Number(payload.bid),ask:Number(payload.ask),spread_bps:payload.spread_bps==null?null:Number(payload.spread_bps),book_imbalance:Number(payload.book_imbalance??0)};
    if(event.market==="spot")setSpotQuotes(prev=>({...prev,[event.symbol]:quote}));
    else if(event.market==="futures_public")setFutureQuotes(prev=>({...prev,[event.symbol]:quote}));
   }else if(event.kind==="agg_trade"){
    setLastTrades(prev=>({...prev,[event.market+":"+event.symbol]:payload}));
   }
  }
  connect();
  return ()=>{stopped=true;if(timer)window.clearTimeout(timer);socket?.close()};
 },[]);
 useEffect(()=>{refresh();const t=setInterval(refresh,15000);return()=>clearInterval(t)},[]);
 const feedKeys=["spot","futures_public","futures_market","watchlist"];
 return <main className="shell"><aside className="sidebar"><div className="brand"><div className="brandmark"><Bot/></div><div><b>TRADEX / ORBIT</b><small>MULTI-AGENT AI</small></div></div><nav><span className="active"><Activity/> Overview</span><span><Radar/> Market scanner</span><span><BrainCircuit/> Agent control</span><span><ShieldCheck/> Risk guardian</span></nav><div className="sidebottom">● PAPER MODE ONLY</div></aside><section className="content"><header><div><small className="eyebrow">AUTONOMOUS MARKET INTELLIGENCE</small><h1>Command Center</h1><p>Agent-led research · Risk-gated paper execution</p></div><button onClick={refresh}><RefreshCw size={16}/> Refresh</button></header>{error&&<div className="alert">{error}</div>}<div className="banner"><span>● FULL AUTONOMY: PAPER TRADING</span><b>LIVE ORDERS DISABLED</b></div><div className="metrics"><Metric icon={<Wifi/>} label="Backend" value={health?.status??"—"} sub={health?.workers_running+" background workers"}/><Metric icon={<Radio/>} label="Market WebSocket" value={wsState} sub="Binance public feeds"/><Metric icon={<BrainCircuit/>} label="Agent runs" value={String(runs.length)} sub="Recent history"/><Metric icon={<Wallet/>} label="Paper equity" value={portfolio?"$"+portfolio.equity.toLocaleString():"—"} sub={portfolio?.open_positions+" simulated positions"}/></div>
 <div className="sectionhead"><div><small className="eyebrow">LIVE CONNECTIONS</small><h2>Market feed health</h2></div><span className="muted">Reconnect + stale detection enabled</span></div><div className="feedgrid">{feedKeys.map(key=>{const f=feeds[key]??{};const ok=f.state==="connected"&&!f.stale;return <div className="feedcard" key={key}><div><Signal size={15}/><b>{key.replaceAll("_"," ")}</b></div><span className={ok?"feedok":"feedwarn"}>{f.state??"STARTING"}{f.stale?" · STALE":""}</span><small>{f.last_event_kind?("Last event: "+f.last_event_kind):f.reason??"Waiting for data"}</small><small>{f.last_event_age_seconds!=null?f.last_event_age_seconds+"s since event":""}</small></div>})}</div>
 <div className="sectionhead"><div><small className="eyebrow">AGENT OPERATIONS</small><h2>Agent workspace</h2></div><button className="primary" disabled={busy} onClick={investigate}>{busy?"Investigating…":<><BrainCircuit size={16}/> Run agent cycle now</>}</button></div><div className="panel">{["chief_orchestrator","market_scanner","futures_market_scanner","market_context_analyst","independent_research","risk_guardian","paper_executor"].map(n=><div className="agent" key={n}><div className="agenticon"><Bot/></div><div><b>{n.split("_").join(" ")}</b><small>{runs.find(r=>r.agent===n)?.summary??"Waiting for next run"}</small></div><span className="tag">{runs.find(r=>r.agent===n)?.status??"IDLE"}</span></div>)}</div>
 <div className="sectionhead"><div><small className="eyebrow">BINANCE SPOT PUBLIC DATA</small><h2>Spot opportunities</h2></div><span className="muted">REST snapshot + live WebSocket BBO</span></div><div className="panel tablewrap"><table><thead><tr><th>Symbol</th><th>Last price</th><th>Bid</th><th>Ask</th><th>Spread (bps)</th><th>24h change</th><th>Quote volume</th></tr></thead><tbody>{market.map(c=>{const q=spotQuotes[c.symbol];return <tr key={c.symbol}><td><b>{c.symbol}</b></td><td>{c.last_price.toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{q?.bid?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td>{q?.ask?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td>{q?.spread_bps?.toFixed(2)??"—"}</td><td className={c.change_pct>=0?"positive":"negative"}>{c.change_pct.toFixed(2)}%</td><td>{(c.quote_volume/1e6).toFixed(2)}M</td></tr>})}</tbody></table></div>
 <div className="sectionhead"><div><small className="eyebrow">BINANCE USDⓈ-M PUBLIC DATA</small><h2>Futures research watchlist</h2></div><span className="muted">Research only · No futures orders</span></div><div className="panel tablewrap"><table><thead><tr><th>Contract</th><th>Last price</th><th>Bid</th><th>Ask</th><th>24h change</th><th>24h volume</th><th>Funding rate</th></tr></thead><tbody>{futures.slice(0,20).map(c=>{const q=futureQuotes[c.symbol];return <tr key={c.symbol}><td><b>{c.symbol}</b></td><td>{c.last_price.toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{q?.bid?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td>{q?.ask?.toLocaleString(undefined,{maximumFractionDigits:6})??"—"}</td><td className={c.change_pct>=0?"positive":"negative"}>{c.change_pct.toFixed(2)}%</td><td>{(c.quote_volume/1e6).toFixed(2)}M</td><td>{(c.funding_rate*100).toFixed(4)}%</td></tr>})}</tbody></table></div>
 <div className="sectionhead"><div><small className="eyebrow">RECENT ORDER FLOW</small><h2>Last aggregate trades</h2></div><span className="muted">From live public trade streams</span></div><div className="panel tablewrap"><table><thead><tr><th>Market</th><th>Symbol</th><th>Last trade</th><th>Size</th><th>Aggressor</th><th>Buy flow ratio</th></tr></thead><tbody>{Object.entries(lastTrades).slice(0,16).map(([key,t]:any)=><tr key={key}><td>{key.split(":")[0]}</td><td><b>{key.split(":")[1]}</b></td><td>{Number(t.price).toLocaleString(undefined,{maximumFractionDigits:6})}</td><td>{Number(t.quote_quantity).toLocaleString(undefined,{maximumFractionDigits:2})}</td><td className={t.aggressor==="buy"?"positive":"negative"}>{t.aggressor}</td><td>{t.flow_buy_ratio!=null?(Number(t.flow_buy_ratio)*100).toFixed(1)+"%":"—"}</td></tr>)}</tbody></table></div>
 <div className="sectionhead"><div><small className="eyebrow">AUDIT TRAIL</small><h2>Recent agent activity</h2></div></div><div className="panel">{runs.length?runs.map(r=><div className="activityrow" key={r.id}><span>●</span><div><b>{r.agent}</b><p>{r.summary}</p></div><time>{new Date(r.created_at).toLocaleTimeString()}</time></div>):<p className="muted empty">No agent activity recorded yet.</p>}</div><footer>TRADEX / ORBIT · Autonomous paper mode · Market streams are public data only · Live orders disabled</footer></section></main>
}
function Metric({icon,label,value,sub}:any){return <div className="metric"><div className="metricicon">{icon}</div><small>{label}</small><strong>{value}</strong><span>{sub}</span></div>}
