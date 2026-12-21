/* Public metadata is rendered as text. Only explicit actions call models or Zotero. */
"use strict";
const Explorer = (() => {
  const root = document.getElementById("view-explorer");
  const $ = id => root.querySelector("#xp-" + id);
  const esc = API.esc;
  const endpoint = "/api/explore";
  const modes = {sentence:"一句话找文献", keyword:"关键词检索", similar:"相似论文", research:"综合调研"};
  const hints = {
    sentence:"例如：找近五年用分子模拟研究 MOF 分离乙烷和乙烯的英文论文，只看中科院一区和二区，排除综述",
    keyword:"输入关键词或英文检索式，例如 MOF ethane ethylene separation",
    similar:"粘贴种子论文的 DOI、DOI 链接或完整论文标题",
    research:"描述研究问题，例如不同力场如何影响 MOF 的高通量筛选排名？"
  };
  const tabs = {overview:"探索概览",papers:"文献列表",ai:"AI 调研",graph:"引文网络",log:"检索记录"};
  const btn = (a,t,v="",cls="secondary small-btn") =>
    `<button type="button" data-action="${a}" data-value="${esc(v)}" class="${cls}">${esc(t)}</button>`;
  const tabbar = (action,names,current) => `<div class="xp-tabs">${Object.entries(names).map(([k,v]) =>
    `<button type="button" data-action="${action}" data-value="${k}" aria-pressed="${current===k}">${v}</button>`).join("")}</div>`;
  const empty = msg => `<div class="xp-muted">${esc(msg)}</div>`;
  const date = s => esc(String(s||"").replace("T"," ").slice(0,16));
  const meta = p => [p.year,p.abstract_zh?"已译摘要":p.abstract_source?.startsWith("OpenAIRE")?"文献描述":hasAbstract(p)?"有摘要":"缺摘要",p.citations!=null ? `引用 ${p.citations}` : "",p.oa?"开放获取":"",p.saved?"已入库":"",p.zotero?"已在 Zotero":"",p.new?"新增":""].filter(Boolean).map(esc).join(" · ");
  const model = () => btn("settings","模型 API · "+(data.model||"前往设置"));
  let data={}, id=0, version=0, mode="keyword", tab="overview", active=0, filter="", busy=false, timer;
  const selected=new Set();
  let question="",draft=null;
  let syncState=null, syncTimer=null, syncSeq=0;
  const SYNC_POLL_MS=1500, SYNC_TIMEOUT_MS=15000;
  const post=(action,body={})=>API.post(endpoint,{action,...body});
  function stopSyncPoll(){
    clearTimeout(syncTimer);
    syncTimer=null;
    if(syncState)syncState.polling=false;
  }
  function notice(text,err=false) {
    $("notice").className=text?(err?"xp-warning":"xp-busy"):"";
    $("notice").textContent=text;
  }
  async function task(fn,msg="正在加载…") {
    if (busy) return;
    busy=true;
    clearTimeout(timer);
    if(msg)notice(msg);
    try {
      const feedback=await fn();
      if(msg||feedback) notice(feedback||"");
    } catch(e) { notice(e.message,true); }
    finally {
      busy=false;
      if (data.abstract_job?.running || (id?[data.item]:data.items||[]).some(x=>x?.status==="running")) {
        timer=setTimeout(()=>{if(!root.hidden) task(()=>refresh(true),"");},3000);
      }
    }
  }
  async function refresh(poll=false) {
    const next=await API.get(endpoint+(id?`?id=${id}${version?"&version="+version:""}`:""));
    if(poll && id && next.version===data.version && next.item.id===data.item?.id &&
       next.item.status===data.item.status && (next.abstract_job?.running || data.abstract_job?.running)){
      data=next;
      renderAbstractStatus();
      if(tab==="papers" && $("list")) redrawPapers();
      return;
    }
    if(next.version!==data.version || next.item?.id!==data.item?.id){
      selected.clear(); question=""; active=0;
    }
    data=next;
    if (id) detail();
    else if(poll && $("history")) historyList();
    else home();
  }
  function load() {
    if (!$("content")) root.innerHTML='<div id="xp-notice" role="status"></div><div id="xp-content"></div><dialog class="xp-dialog" id="xp-modal"></dialog>';
    task(()=>refresh());
  }
  async function open(n,v=0,page="overview") {
    const prev=[id,version,tab];
    const nextId=Number(n);
    if(nextId!==id){stopSyncPoll();syncState=null;}
    id=nextId; version=Number(v); tab=page;
    try { await refresh(); }
    catch(e) { [id,version,tab]=prev; throw e; }

    root.scrollIntoView();
  }
  function home() {
    $("content").innerHTML=`<header class="view-head row"><div class="xp-fill"><h2>文献探索</h2>
      <p class="lede">从研究问题或一篇论文出发。每次探索单独保存，选中的文献才加入文献库。</p></div>${model()}</header>
      <form class="xp-box" id="xp-search">
        <div id="xp-modes"></div>
        <textarea aria-label="检索内容" id="xp-query" rows="3" maxlength="3000" required></textarea>
        <p class="xp-meta" id="xp-sentence" hidden>用中文描述需求。提交后将调用 ${esc(data.model||"当前模型")} 生成英文检索式和筛选条件，可能产生费用。系统按英文题名、摘要及期刊指标筛选。手动指定的年份、类型及非默认篇数优先。未指定篇数时返回最多 50 篇。</p>
        <div class="xp-group" id="xp-seed"><input class="xp-fill" id="xp-focus" maxlength="1000" placeholder="想重点比较什么？可填英文关键词">
          <label>从 PDF 提取 DOI<input style="width:180px" type="file" accept=".pdf" id="xp-pdf"></label></div>
        <label id="xp-use"><input type="checkbox" id="xp-auto"> 使用当前模型提取英文检索词，会将问题发送至所选 API</label>
        <div class="xp-group"><label>年份 <input id="xp-start" type="number" min="1000" max="2100" placeholder="起始"></label>
          至 <input aria-label="截止年份" id="xp-end" type="number" min="1000" max="2100" placeholder="截止">
          <select id="xp-type" aria-label="文献类型"><option value="">所有类型</option><option value="article">研究论文</option><option value="review">综述</option></select>
          <label>返回篇数<input id="xp-limit" type="number" min="1" max="200" value="50" required></label>
          <span class="xp-fill"></span><button type="submit" id="xp-submit">开始探索 →</button></div>
        <details><summary>数据来源与命名</summary><div class="xp-group">
        <label><input name="source" type="checkbox" value="openalex" checked> OpenAlex</label>
        <label><input name="source" type="checkbox" value="crossref" checked> Crossref</label>
        <label><input name="source" type="checkbox" value="s2"> Semantic Scholar</label>
        <input class="xp-fill" id="xp-name" maxlength="180" placeholder="探索名称（可选）"></div></details>
      </form>
      <div class="xp-group"><h3 class="xp-fill">我的探索 · ${data.items.length}</h3>
      <input id="xp-find" type="search" placeholder="搜索名称或检索内容">
      <select id="xp-filter" aria-label="筛选历史"><option value="">全部活动记录</option><option value="starred">已收藏</option><option value="interval">持续追踪</option>
      ${Object.entries(modes).map(([k,v])=>`<option value="${k}">${v}</option>`).join("")}<option value="archived">已归档</option></select></div>
      <div id="xp-history"></div>`;
    if(draft){
      for(const [name,value] of Object.entries(draft.fields)) $(name).value=value;
      root.querySelectorAll("input[name=source]").forEach(el=>{el.checked=draft.sources.includes(el.value);});
      draft=null;
    }
    switchMode(mode);
    $("filter").value=filter;
    $("filter").onchange=e=>{filter=e.target.value;historyList();};
    $("find").oninput=historyList;
    $("search").onsubmit=e=>{
      e.preventDefault();
      task(async()=>{
        const val=k=>$(k).value.trim();
        const sources=[...root.querySelectorAll("input[name=source]:checked")].map(x=>x.value);
        if(!sources.length || !val("query")) throw Error("请输入检索内容并至少选择一个来源。");
        const result=await post("create",{mode,sources,name:val("name"),query:val("query"),focus:mode==="similar"?val("focus"):"",
          year_from:Number(val("start")),year_to:Number(val("end")),type:val("type"),limit:Number(val("limit")),use_ai:mode==="research"&&$("auto").checked});
        await open(result.id,0,mode==="sentence"?"papers":"overview");
      },"正在创建探索…");
    };
    $("pdf").onchange=e=>{
      const file=e.target.files[0];
      if(file) task(async()=>{
        if(file.size>15*1024*1024)throw Error("请选择 15 MiB 以内的 PDF。");
        const raw=await new Promise((resolve,reject)=>{
          const reader=new FileReader();
          reader.onload=()=>resolve(reader.result.split(",")[1]);
          reader.onerror=()=>reject(Error("读取 PDF 失败"));
          reader.readAsDataURL(file);
        });
        $("query").value=(await post("pdf",{data:raw})).doi;
        return "请核对提取出的 DOI 再开始探索。";
      },"正在提取 DOI…");
    };
    historyList();
  }
  function switchMode(value) {
    mode=value;
    $("modes").innerHTML=tabbar("mode",modes,mode);
    $("query").placeholder=hints[mode];
    $("sentence").hidden=mode!=="sentence";
    $("submit").textContent=mode==="sentence"?"生成英文检索式并筛选 →":"开始探索 →";
    $("seed").hidden=mode!=="similar";
    $("use").hidden=mode!=="research";
  }
  function historyList(){
    const list=data.items.filter(x=>(filter==="archived"?x.archived:!x.archived && (!filter||x.mode===filter||x[filter])) &&
      (x.name+" "+x.query).toLowerCase().includes($("find").value.toLowerCase()));
    $("history").innerHTML=list.map(x=>`<article class="xp-box">
      <div class="row"><span class="xp-label">${modes[x.mode]} · ${date(x.updated)}</span>
        ${x.status==="running"?"检索中…":x.status==="error"?"检索失败":""}${x.interval?`<span class="xp-mark">每 ${Number(x.interval)} 天</span>`:""}
        <span class="xp-fill"></span>${btn("star",x.starred?"★ 已收藏":"☆ 收藏",x.id)}${btn("archive",x.archived?"恢复":"归档",x.id)}</div>
      ${btn("open",x.name||x.query,x.id,"xp-text")}
      <div class="row"><span class="xp-meta xp-fill">${esc(x.count)} 篇候选 · ${Number(x.saved_count||0)} 已入库 · ${Number(x.zotero_count||0)} 已在 Zotero · 版本 ${Number(x.version)}</span>
      ${btn("open","查看结果 →",x.id)}</div></article>`).join("")||empty(data.items.length?"没有匹配的探索。":"还没有探索记录。上方输入关键词，或从 DOI 开始。");
  }
  function detail(){
    const x=data.item;
    $("content").innerHTML=`<div class="row">${btn("home","← 我的探索")}<span class="xp-fill"></span>${model()}</div>
      <header class="view-head"><div class="xp-group"><h2 class="xp-fill">${esc(x.name||x.query)}</h2>
        ${btn("rename","重命名")}${btn("refine","调整条件并新建")}${x.status==="running"?"":btn("update","更新检索","","")}</div>
        <p class="lede">${modes[x.mode]} · ${esc(x.query)} ${esc(x.focus)}</p></header>
      ${x.status==="running"?'<p class="xp-mark">正在检索，完成后自动刷新。可以返回查看其他记录。</p>':""}
      ${data.intent?intentSummary(data.intent):""}
      ${[x.error,...(data.warnings||[])].filter(Boolean).map(w=>`<div class="xp-warning">${esc(w)}</div>`).join("")}
      <div class="xp-group"><select aria-label="版本" id="xp-version">
        ${data.versions.map(v=>`<option value="${Number(v.version)}" ${v.version==data.version?"selected":""}>版本 ${Number(v.version)} · ${date(v.created)} · ${Number(v.count)} 篇</option>`).join("")}
      </select><span class="xp-fill"></span><span class="xp-meta">服务运行时追踪</span>
      <select id="xp-interval" aria-label="更新频率">${[0,1,7,30].map(i=>`<option value="${i}" ${i==x.interval?"selected":""}>${i?"每 "+i+" 天":"不自动更新"}</option>`).join("")}</select>
      ${x.interval?'<label>追踪新增展示于今日精选 <select id="xp-highlight"><option value="">不展示</option>'+[0,5,6,7,8,9].map(n=>'<option value="'+n+'" '+(x.highlight===n?'selected':'')+'>检索分 ≥ '+n+'</option>').join("")+'</select></label>':""}</div>
      <div class="xp-abstract-bar" id="xp-abstractBar" role="status"></div>
      <div class="xp-sync-bar" id="xp-syncBar" role="status" hidden></div>
      <div id="xp-tabs"></div><div id="xp-body"></div>`;
    $("version").onchange=e=>task(()=>open(id,e.target.value,tab));
    if($("highlight")) $("highlight").onchange=e=>task(async()=>{
      try {await post("edit",{id,highlight:e.target.value===""?null:Number(e.target.value)});await refresh();}
      catch(err){e.target.value=x.highlight??"";throw err;}
    });
    $("interval").onchange=e=>task(async()=>{
      try {await post("edit",{id,interval:Number(e.target.value)}); await refresh();}
      catch(err){e.target.value=x.interval;throw err;}
    });
    renderAbstractStatus();
    renderSyncStatus();
    renderTab();
  }
  function intentSummary(r){
    const tags=[r.year_from&&r.year_from+" 年起",r.year_to&&"截至 "+r.year_to+" 年",
      {article:"研究论文",review:"综述"}[r.type],r.top&&"中科院 TOP",
      r.cas.length&&"中科院 "+r.cas.join("/")+" 区",r.jcr.length&&"JCR "+r.jcr.join("/"),
      r.scu.length&&"川大 "+r.scu.join("/"),r.exclude.length&&"排除 "+r.exclude.join("、"),"最多 "+r.limit+" 篇"];
    return `<details class="xp-box"><summary><b>英文检索与筛选依据</b> · ${esc(r.concepts.map(g=>g.label).join(" + "))} · ${Number(data.total)} 篇候选中命中 ${Number(data.matched)} 篇</summary>
      <p>${esc(tags.filter(Boolean).join(" · "))}</p>
      ${r.queries.map(q=>`<div class="xp-note">${esc(q)}</div>`).join("")}
      ${r.concepts.map(g=>`<p><b>${esc(g.label)}</b> · ${esc(g.terms.join(" / "))}</p>`).join("")}
      <p class="xp-meta">${esc(r.model)} 生成检索条件。每组至少命中一个词，按检索时可用的题名和摘要判断。后续补查不会改变本版筛选结果。</p></details>`;
  }
  function chart(key,title){
    const counts=new Map();
    for(const x of data.papers) {
      let values=[x[key]];
      if(key==="authors")values=(x.authors||"").split(/[,;] */);
      if(key==="terms")values=(x.title.toLowerCase().match(/[a-z0-9]{3,}/g)||[])
        .filter(w=>!["and","the","via","for","from","into","with","using","through","based","over","their","toward","towards"].includes(w));
      for(const value of new Set(values)) if(value)counts.set(value,(counts.get(value)||0)+1);
    }
    const entries=[...counts].sort((a,b)=>b[1]-a[1]).slice(0,6);
    return `<section class="xp-box"><strong>${title}</strong>${entries.map(([k,n])=>`<div class="row xp-meta"><span class="xp-fill">${esc(k)}</span>${n}</div>
      <div class="xp-bar" style="width:${n*100/entries[0][1]}%"></div>`).join("")||" · 暂无数据"}</section>`;
  }
  function renderTab(){
    const ps=data.papers;
    $("tabs").innerHTML=tabbar("tab",tabs,tab);
    const body=$("body");
    if(tab==="log"){
      body.innerHTML=`<div class="xp-box"><b>原始请求</b><div class="xp-note">${esc(data.item.query)} ${esc(data.item.focus)}</div>
        <p>实际检索 · 版本 ${Number(data.version)}</p><div class="xp-note">${esc((data.queries||[]).join("\\n"))}</div>
        <p class="xp-meta">创建于 ${date(data.item.created)} · 上次更新 ${date(data.item.updated)}</p>
        ${btn("delete","删除探索","","danger")}</div>`;
      return;
    }
    if(!ps.length) {body.innerHTML=empty(data.item.status==="running"?"正在汇总候选文献…":"暂无结果。请查看检索记录或调整检索条件。");return;}
    if(tab==="overview"){
      body.innerHTML=`<div class="xp-strip">${[[data.total??ps.length,"去重后候选"],[ps.length,"本版保留"],[ps.filter(p=>p.new).length,"新增"],[ps.filter(p=>p.saved).length,"已入库"],[ps.filter(p=>p.zotero).length,"已在 Zotero"]].map(([n,t])=>`<div class="xp-box xp-meta"><strong>${Number(n)}</strong>${t}</div>`).join("")}</div>
        <div class="row"><b class="xp-fill">优先阅读 · 按检索相关性</b>${btn("tab","全部文献 →","papers")}</div>
        ${ps.slice(0,5).map((p,i)=>row(p,i,false)).join("")}
        <div class="xp-layout">${chart("journal","主要期刊")}${chart("year","发表年份 · 按数量")}</div>
        <div class="xp-layout">${chart("terms","标题高频词 · 篇数")}${chart("authors","常见作者 · 按署名统计")}</div>`;
    }else if(tab==="papers") papers();
    else if(tab==="ai") ai();
    else if(tab==="graph") graph();
  }
  function journalLine(p){
    const badges=[];
    const zone=Number(p.cas_zone);
    const local=p.metric_source!=="cas2025";
    if([1,2,3,4].includes(zone)) badges.push(`<span class="xp-badge xp-z${zone}">中科院 ${zone}区</span>`);
    if(p.cas_top) badges.push('<span class="xp-badge xp-top">TOP</span>');
    if(/^Q[1-4]$/.test(p.jcr)) badges.push(`<span class="xp-badge xp-jcr">JCR ${esc(p.jcr)}</span>`);
    if(Number.isFinite(p.impact_factor)) badges.push(`<span class="xp-badge xp-if">IF ${esc(p.impact_factor)}</span>`);
    if(local && badges.length) badges.push('<span class="xp-meta">本地参考</span>');
    if(p.scu_grade) badges.unshift(`<span class="xp-badge xp-scu" title="四川大学 · ${esc(p.scu_field||"学科未注明")} · 目录第 ${Number(p.scu_page)} 页">川大 ${esc(p.scu_grade)}</span>`);
    const tip=local ? "本地期刊指标 · "+date(p.metric_date) : "2025 版 · 中科院大类分区及 Top · JCR 最佳分区与影响因子 · journal-rank-data";
    return `<div class="xp-publication"><strong>${esc(p.journal||"未提供刊名")}</strong>
      ${badges.length?`<span class="xp-badges" title="${tip}">${badges.join("")}</span>`:'<span class="xp-badge">分区未匹配</span>'}</div>`;
  }
  function rankMatch(p,filter){
    if(!filter)return true;
    if(filter==="top")return p.cas_top;
    if(filter==="none")return !p.cas_zone&&!p.jcr;
    return filter===p.jcr||filter===String(p.cas_zone);
  }
  function translatedTitle(p){
    if(!p.title_zh || p.title_zh===p.title)return "";
    const source=[p.title_model||p.model,p.title_time].filter(Boolean).join(" · ");
    return `<div class="xp-zh" title="${esc(source)}" lang="zh-CN">${esc(p.title_zh)}</div>`;
  }
  function row(p,i,selectable){
    return `<div class="xp-item ${selectable&&i===active?"active":""}" data-index="${i}">
      ${selectable?`<input type="checkbox" aria-label="选择第 ${i+1} 篇" data-check="${i}" ${selected.has(p.key)?"checked":""}>`:""}
      <div class="xp-fill">${journalLine(p)}<div class="xp-meta"><span class="xp-label">#${i+1} · ${Number(p.score).toFixed(1)}</span>
      ${p.ai_score!=null?`<span class="xp-mark">AI ${esc(p.ai_score)}</span>`:""} ${meta(p)}</div>
      ${btn("pick",p.title,i,"xp-text")}${translatedTitle(p)}
      <div class="xp-meta">${esc(p.ai_reason||p.reason)}</div></div></div>`;
  }
  function papers(){
    const journals=[...new Set(data.papers.map(p=>p.journal).filter(Boolean))].sort();
    $("body").innerHTML=`<div class="xp-group"><input class="xp-fill" id="xp-term" type="search" placeholder="中英文标题、作者、DOI、摘要">
      <select id="xp-journal" style="max-width:210px" aria-label="期刊"><option value="">全部期刊</option>${journals.map(j=>`<option>${esc(j)}</option>`).join("")}</select>
      <select id="xp-rank" aria-label="期刊等级"><option value="">全部等级</option>
        <option value="top">中科院 TOP</option>${[1,2,3,4].map(z=>`<option value="${z}">中科院 ${z}区</option>`).join("")}
        ${[1,2,3,4].map(q=>`<option value="Q${q}">JCR Q${q}</option>`).join("")}
        <option value="none">分区未匹配</option></select>
      <select id="xp-scu" aria-label="川大分级" ${data.scu_available?"":"disabled"}>
        <option value="">${data.scu_available?"川大全部等级":"川大目录未加载"}</option>
        ${["A","A-","B","C","D","E"].map(g=>`<option value="${g}">川大 ${g}</option>`).join("")}
        <option value="none">川大未匹配</option></select>
      <select id="xp-abstractFilter" aria-label="摘要状态"><option value="">全部摘要状态</option><option value="available">有摘要或描述</option><option value="missing">缺摘要和描述</option><option value="translated">已译摘要</option><option value="pending">有摘要或描述待翻译</option></select>
      <select id="xp-flags" aria-label="范围"><option value="">全部候选</option><option value="new">本版新增</option><option value="oa">开放获取</option><option value="saved">已入库</option><option value="zotero">已在 Zotero</option></select>
      <select id="xp-min" aria-label="最低检索相关性"><option value="0">全部分数</option><option value="5">≥ 5 分</option><option value="7">≥ 7 分</option><option value="8">≥ 8 分</option><option value="9">≥ 9 分</option></select>
      <select id="xp-sort" aria-label="排序"><option value="">检索相关性</option><option value="year">最新发表</option><option value="citations">被引最多</option><option value="ai_score">AI 评分</option><option value="impact_factor">影响因子</option></select>
      </div>
      <div class="row">${btn("all","全选筛选结果")}${btn("clear","清空选择")}<span class="xp-fill xp-meta" id="xp-count"></span>
      ${btn("translate","翻译标题")}${btn("translateAbstract","翻译摘要")}${btn("save","加入文献库")}${btn("zotero","导入 Zotero")}${btn("tab","AI 调研","ai","")}</div>
      <div class="xp-layout"><div class="xp-list" id="xp-list"></div><aside class="xp-panel xp-box" id="xp-panel"></aside></div>`;
    for(const key of ["term","journal","rank","scu","flags","sort","min","abstractFilter"]) $(key).oninput=renderList;
    renderList();
  }
  function matches(){
    const val=k=>$(k).value;
    const term=val("term").trim().toLowerCase(), journal=val("journal"), rank=val("rank"), flag=val("flags"), sort=val("sort");
    const state=val("abstractFilter"), scu=val("scu");
    const accepts=p=>!state || ({available:hasAbstract(p),missing:!hasAbstract(p),translated:p.abstract_zh,pending:hasAbstract(p)&&!p.abstract_zh})[state];
    const list=data.papers.map((p,i)=>({p,i})).filter(({p})=>accepts(p)&&(!scu||(p.scu_grade||"none")===scu)&&rankMatch(p,rank)&&(!journal||p.journal===journal)&&(!flag||p[flag])&&p.score>=Number(val("min"))&&
      [p.title,p.title_zh,p.abstract,p.abstract_zh,p.doi,p.authors].join(" ").toLowerCase().includes(term));
    if(sort) list.sort((a,b)=>(b.p[sort]??-1)-(a.p[sort]??-1));
    return list;
  }
  function renderList(){
    const list=matches();
    if(!list.some(x=>x.i===active)) active=list[0]?.i??0;
    $("list").innerHTML=list.map(({p,i})=>row(p,i,true)).join("")||empty("没有匹配的论文");
    $("count").textContent=`匹配 ${list.length} 篇 · 共选 ${selected.size} 篇`;
    $("panel").hidden=!list.length;
    if(list.length) panel();
  }
  function hasAbstract(p){
    return Boolean(p.abstract?.trim());
  }
  function renderAbstractStatus(){
    const bar=$("abstractBar");
    const job=data.abstract_job||{};
    const count=data.papers.filter(hasAbstract).length;
    const descriptions=data.papers.filter(p=>hasAbstract(p)&&p.abstract_source?.startsWith("OpenAIRE")).length;
    const missing=data.papers.filter(p=>!hasAbstract(p)&&p.doi).length;
    bar.hidden=!data.papers.length;
    bar.innerHTML=`<b>原文摘要 ${count-descriptions} / ${data.papers.length}${descriptions?` · 文献描述 ${descriptions} 篇`:""}</b>
      <span class="xp-meta">已译 ${data.papers.filter(p=>p.abstract_zh).length} 篇</span>
      <span class="xp-meta xp-fill">${job.running?`正在补全 ${Number(job.done)}/${Number(job.total)} · 已补 ${Number(job.found)} 篇`:esc(job.message||"")}</span>
      ${missing&&!job.running?btn("abstracts",`补全本版缺失摘要（${missing}）`):""}`;
  }
  function abstractView(p){
    if(!hasAbstract(p)){
      const errors=Array.isArray(p.abstract_errors)?p.abstract_errors.filter(Boolean):[];
      return `<div class="xp-group"><b>暂无原文摘要</b>${data.abstract_job?.running||!p.doi?"":btn("abstractOne","补全此篇摘要")}</div>
        ${errors.length?`<details class="xp-meta"><summary>查看补查记录</summary>${esc(errors.join("；"))}</details>`:""}`;
    }
    const source=esc(p.abstract_source||"检索结果");
    const ref=/^https?:\/\//i.test(p.abstract_url)?`<a href="${esc(p.abstract_url)}" target="_blank" rel="noopener noreferrer">${source} ↗</a>`:source;
    return `${p.abstract_zh?`<b>${p.abstract_source?.startsWith("OpenAIRE")?"文献描述译文":"中文摘要译文"}</b><span class="xp-meta"> · ${esc(p.abstract_model||"AI 翻译")}</span>
        <div lang="zh-CN" class="xp-note xp-abstract-zh">${esc(p.abstract_zh)}</div>`:""}
      <div class="xp-group"><b>${p.abstract_source?.startsWith("OpenAIRE")?"文献描述（未经出版社核验）":"原文摘要"}</b>${p.abstract_zh?"":btn("translateAbstractOne","翻译此篇摘要")}</div>
      <div class="xp-meta">来源 · ${ref} ${date(p.abstract_date)}</div>
      <div class="xp-note">${esc(p.abstract)}</div>`;
  }
  function redrawPapers(){
    const listTop=$("list").scrollTop, panelTop=$("panel").scrollTop, previous=active;
    renderList();
    $("list").scrollTop=listTop;
    if(active===previous)$("panel").scrollTop=panelTop;
  }
  async function fillAbstracts(single){
    if(data.abstract_job?.running)return "本版摘要正在补全";
    const keys=(single?[data.papers[active]]:data.papers).filter(p=>!hasAbstract(p)&&p.doi).map(p=>p.key);
    if(!keys.length)return "本版摘要已齐全";
    await post("abstracts",{id,version:data.version,keys});
    data.abstract_job={running:true,total:keys.length,done:0,found:0};
    await refresh(true);
  }
  async function translateAbstracts(single){
    const scope=single?[data.papers[active]]:selected.size?data.papers.filter(p=>selected.has(p.key)):matches().map(x=>x.p);
    const pending=scope.filter(p=>hasAbstract(p)&&!p.abstract_zh);
    if(!pending.length)return "没有可翻译的摘要。已跳过缺少原文或已有译文的论文。";
    let done=0;
    const version=data.version;
    for(let i=0;i<pending.length;i+=3){
      notice(`正在翻译摘要 · 已保存 ${done} / ${pending.length}`);
      const group=pending.slice(i,i+3);
      try{
        const result=await post("translateAbstract",{id,version,keys:group.map(p=>p.key)});
        for(const paper of group){
          const translated=result.translations.find(t=>t.key===paper.key&&t.abstract_zh);
          if(translated){
            paper.abstract_zh=translated.abstract_zh;
            paper.abstract_model=translated.abstract_model;
            done++;
          }
        }
        renderAbstractStatus();
        redrawPapers();
        if(!group.every(p=>p.abstract_zh))throw Error(result.message||"未返回有效译文");
      }catch(e){throw Error(`已保存 ${done} 篇摘要译文。 ${e.message}`);}
    }
    return `已保存 ${done} 篇摘要译文`+(done<pending.length?`，另有 ${pending.length-done} 篇未返回有效译文，可重试`:"");
  }
  function panel(){
    const p=data.papers[active];
    const link=p.doi?"https://doi.org/"+p.doi:p.url;
    $("panel").innerHTML=`<div class="xp-label">#${active+1} · ${esc((p.sources||[]).join(" / "))}</div>
      ${journalLine(p)}<h3>${esc(p.title)}</h3>${translatedTitle(p)}<div class="xp-meta">${esc(p.authors)}<br>${meta(p)}</div>
      ${data.scu_available?`<div class="xp-meta">${p.scu_grade?`川大 ${esc(p.scu_grade)} · ${esc(p.scu_field||"学科未注明")} · 目录第 ${Number(p.scu_page)} 页`:"川大分级未匹配"} · <a href="https://chromewebstore.google.com/detail/aikhhfekpgfmdcoloneojoijaaoomnen" target="_blank" rel="noopener noreferrer">分级助手${p.scu_version?" v"+esc(p.scu_version):""} ↗</a> · <a href="https://lib.scu.edu.cn/" target="_blank" rel="noopener noreferrer">校图书馆核对 ↗</a></div>`:""}
      ${p.metric_source==="cas2025"?'<div class="xp-meta">2025 版 · 中科院大类 / JCR 最佳分区 · <a href="https://github.com/yeahzelin/journal-rank-data" target="_blank" rel="noopener noreferrer">指标来源 ↗</a></div>':""}
      <div>${/^https?:\/\//i.test(link)?`<a href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(p.doi||"访问原文")} ↗</a>`:""}</div>
      <div class="xp-group">${p.article_id?`<a href="/article/${Number(p.article_id)}" target="_blank" rel="noopener">文献库详情</a>`:btn("single","加入文献库")}
      ${p.zotero_key&&/^[A-Z0-9]{8}$/.test(p.zotero_key)?`<a href="zotero://select/library/items/${esc(p.zotero_key)}">打开 Zotero</a>`:""}
      ${!p.title_zh?btn("translateOne","翻译此标题"):""}${p.doi?btn("expand","以此篇继续探索"):""}</div>
      <b>匹配依据</b><p>${esc(p.reason)}</p>
      ${p.ai_reason||p.summary_zh?`<b>AI 解读 · ${esc(p.model)} · ${esc(p.basis)} · ${date(p.evaluated_at)} UTC</b><p>${esc(p.ai_reason)}</p><p>${esc(p.difference)}</p><p>${esc(p.summary_zh)}</p>`:""}
      ${abstractView(p)}
      ${p.others?.length?`<div class="xp-meta">也出现于 ${esc(p.others.join("、"))}</div>`:""}`;
    $("panel").scrollTop=0;
  }
  function ai(){
    const prompts=["总结研究现状与主要证据","用表格比较研究对象、方法、数据与局限","分析研究空白并说明证据范围","根据所选文献撰写有引用的综述草稿"];
    $("body").innerHTML=`<div class="xp-box"><b>${selected.size?"已选 "+selected.size+" 篇":"默认前 "+Math.min(10,data.papers.length)+" 篇"}</b>
      <div class="xp-group">${btn("tab","调整选文","papers")}${btn("score","评分、翻译与推荐理由")}</div>
      <p class="xp-meta">每次最多 20 篇。点击评分或提问，会将检索内容、选文题录和可用摘要发送至 ${esc(data.model||"当前模型")}，可能产生费用。结果需对照原文。</p>
      <div class="xp-group">${prompts.map(t=>btn("prompt",t,t)).join("")}</div>
      <textarea id="xp-question" maxlength="3000" rows="3" placeholder="围绕所选论文提问…">${esc(question)}</textarea>
      <div class="xp-group">${btn("ask","提交问题","","")}</div></div>
      ${data.answers.map(a=>`<div class="xp-box"><div class="xp-meta">${date(a.created)} · ${esc(a.model)} · 版本 ${Number(a.version)}</div>
      <h3>${esc(a.question)}</h3><div class="xp-note">${esc(a.answer)}</div>
      <div class="xp-group">${data.papers.map((p,i)=>a.keys?.includes(p.key)?btn("pick","#"+(i+1),i):"").join("")}</div></div>`).join("")}`;
    $("question").oninput=e=>question=e.target.value;
  }
  function network(ps){
    const nodes=ps.map((p,i)=>({p,i})).filter(({p})=>p.in_seed_refs||p.cites_seed||p.shared_refs).slice(0,20);
    if(!nodes.length)return empty("暂未取得当前结果与种子的引用关系。");
    const marks=nodes.map(({p,i},j)=>{
      const a=2*Math.PI*j/nodes.length;
      const x=Math.round(310+244*Math.sin(a)), y=Math.round(180-143*Math.cos(a));
      const color=p.cites_seed?"#346538":p.in_seed_refs?"#b4553a":"#746996";
      return {line:`<line x1="310" y1="180" x2="${x}" y2="${y}" stroke="${color}" opacity=".5" stroke-width="${Math.min(4,1+p.shared_refs/4)}"/>`,
        node:`<g class="xp-node" role="button" tabindex="0" aria-label="${esc(p.title)}" data-action="pick" data-value="${i}">
          <title>${esc(p.title)}</title><circle cx="${x}" cy="${y}" r="18" fill="${color}"/>
          <text x="${x}" y="${y+5}" text-anchor="middle" fill="white">${i+1}</text></g>`};
    });
    return `<div class="xp-map"><svg viewBox="0 0 620 360" aria-label="引用关系图">${marks.map(m=>m.line).join("")}
      <circle cx="310" cy="180" r="32" fill="var(--ink)"/><text x="310" y="185" fill="white" text-anchor="middle">种子</text>
      ${marks.map(m=>m.node).join("")}</svg>
      <div class="xp-meta">前 20 个关联节点 · 编号对应原排名 · <span style="color:#346538">● 引用种子</span> · <span style="color:#b4553a">● 种子引用</span> · <span style="color:#746996">● 仅共同参考</span></div></div>`;
  }
  function graph(){
    const ps=data.papers;
    if(!data.seed?.title) {
      $("body").innerHTML=empty("需要种子论文。请在文献列表选择一篇，点击「以此篇继续探索」。");
      return;
    }
    const branch=(t,fn)=>`<section class="xp-box"><b>${t} · ${ps.filter(fn).length}</b>
      ${ps.map((p,i)=>fn(p)?`<div class="xp-item">${btn("pick",`#${i+1}  ${p.title}${p.shared_refs?" · 共同参考 "+p.shared_refs:""}`,i,"xp-text")}</div>`:"").join("")}</section>`;
    $("body").innerHTML=`<div class="xp-meta">以本版候选中的已知关系展示。点击论文查看详情，同一篇可出现在多组。</div>
      <div class="xp-box"><div class="xp-label">种子论文</div><strong>${esc(data.seed.title)}</strong>${network(ps)}</div>
      <div class="xp-layout">${branch("↗ 种子引用",p=>p.in_seed_refs)}${branch("↙ 引用种子",p=>p.cites_seed)}</div>
      ${branch("共同参考文献",p=>p.shared_refs>0)}`;
  }
  function collectionPicker(){
    const picker=$("picker"), tree=$("tree"), search=$("collectionSearch"), child=$("child");
    const toggle=$("addChild"), summary=$("destination");
    let current=null;
    function update(){
      const path=current?.path||"我的文库";
      $("chosen").textContent=current?path:"使用默认分类";
      toggle.textContent=child.hidden?(current?"＋ 新建子分类":"＋ 新建顶级分类"):"取消新建";
      summary.textContent=child.hidden?"":path+" / "+(child.value.trim()||"请输入新分类名")+"（确认时创建，同级同名则复用）";
      $("modal").querySelector('[data-action="confirm"]').disabled=!child.hidden&&!child.value.trim();
    }
    toggle.onclick=()=>{
      child.hidden=!child.hidden;
      picker.open=false;
      update();
      if(!child.hidden)child.focus();
    };
    child.oninput=update;
    picker.ontoggle=()=>{if(picker.open)search.focus();};
    function setup(rows){
      const byKey=new Map(rows.map(r=>[r.key,r]));
      const children=new Map();
      for(const row of rows){
        const names=[row.name], seen=new Set([row.key]);
        let parent=byKey.get(row.parent);
        while(parent&&!seen.has(parent.key)){
          names.unshift(parent.name);
          seen.add(parent.key);
          parent=byKey.get(parent.parent);
        }
        row.path=names.join(" / ");
        const key=byKey.has(row.parent)?row.parent:"";
        if(!children.has(key))children.set(key,[]);
        children.get(key).push(row);
      }
      const expanded=new Set();
      function draw(){
        const q=search.value.trim().toLowerCase();
        tree.replaceChildren();
        function button(text,fn){
          const b=document.createElement("button");
          b.type="button"; b.textContent=text; b.onclick=fn;
          return b;
        }
        function line(row,depth){
          const div=document.createElement("div");
          div.style.paddingLeft=depth*16+"px";
          const key=row?.key, open=expanded.has(key);
          if(!q&&children.has(key)){
            const arrow=button(open?"▾":"▸",()=>{open?expanded.delete(key):expanded.add(key);draw();});
            arrow.setAttribute("aria-label",(open?"收起 ":"展开 ")+row.name);
            arrow.setAttribute("aria-expanded",String(open));
            div.append(arrow);
          }else if(!q)div.append(document.createElement("span"));
          const select=button(row?(q?row.path:row.name):"使用默认分类",()=>{
            current=row; picker.open=false; search.value=""; update(); draw();
          });
          select.title=row?.path||"使用默认分类";
          select.setAttribute("aria-pressed",String(current===row));
          div.append(select);tree.append(div);
          if(!q&&open)for(const sub of children.get(key)||[])line(sub,depth+1);
        }
        if(!q)line(null,0);
        for(const row of q?rows.filter(r=>r.path.toLowerCase().includes(q)):children.get("")||[])line(row,0);
        if(!tree.children.length)tree.textContent="没有匹配的分类";
      }
      search.oninput=draw;
      draw();
    }
    async function loadTree(){
      tree.textContent="正在读取 Zotero 分类…";
      const note=$("desktopNote");
      if(note)note.textContent="";
      try{
        const result=await post("zoteroCollections");
        setup(result.collections);
        if(note&&result.desktop?.message)note.textContent=result.desktop.message;
      }catch(e){
        tree.textContent="读取分类失败，请检查连接和读取权限。";
        const retry=document.createElement("button");
        retry.type="button";retry.textContent="重试";retry.onclick=loadTree;
        tree.append(retry);
      }
    }
    update();loadTree();
    return ()=>{
      if(!child.hidden&&!child.value.trim())throw Error("请输入新分类名称");
      return current||!child.hidden?{collection_key:current?.key||"",new_collection:child.hidden?"":child.value.trim()}:{};
    };
  }
  function syncLink(target){
    if(!target)return "";
    const coll=/^[A-Z0-9]{8}$/.test(target.collection_key||"")?target.collection_key:"";
    const items=(target.item_keys||[]).filter(k=>/^[A-Z0-9]{8}$/.test(k));
    if(coll&&items.length===1){
      return `<a href="zotero://select/library/collections/${esc(coll)}/items/${esc(items[0])}">在 Zotero 中定位</a>`;
    }
    if(coll){
      return `<a href="zotero://select/library/collections/${esc(coll)}">在 Zotero 中查看分类</a>`;
    }
    if(items.length===1){
      return `<a href="zotero://select/library/items/${esc(items[0])}">在 Zotero 中查看</a>`;
    }
    return "";
  }
  function renderSyncStatus(){
    const bar=$("syncBar");
    if(!bar)return;
    if(!syncState||syncState.eid!==id||syncState.version!==data.version){
      bar.hidden=true;
      bar.innerHTML="";
      return;
    }
    const s=syncState.sync||{};
    const st=s.status||"unavailable";
    const labels={
      synced:["xp-sync-ok","桌面已同步"],
      pending:["xp-sync-pending","等待同步"],
      unavailable:["xp-sync-warn","桌面端不可用"],
      timeout:["xp-sync-warn","同步超时"]
    };
    const [cls,label]=labels[st]||["xp-sync-warn","待核验"];
    const elapsed=Math.max(0,Math.floor((Date.now()-syncState.startedAt)/1000));
    const waitText=st==="pending"&&syncState.polling?`（已等待 ${elapsed}s / ${Math.round(SYNC_TIMEOUT_MS/1000)}s）`:"";
    const targetName=syncState.target?.collection_name?` · 分类「${syncState.target.collection_name}」`:"";
    const link=st==="synced"?syncLink(syncState.target):"";
    const recheck=st==="synced"?"":btn("recheckSync",st==="pending"?"立即检测":"重新检测");
    bar.hidden=false;
    bar.dataset.status=st;
    bar.innerHTML=`<div class="xp-sync-head">
        <span class="xp-badge xp-sync-cloud">云端已保存</span>
        <span class="xp-badge ${cls}">${esc(label)}</span>
        <span class="xp-meta xp-fill">${esc(syncState.cloudSummary)}${esc(targetName)}${esc(waitText)}</span>
        ${link}${recheck}${btn("dismissSync","关闭")}
      </div>
      <div class="xp-meta">${esc(s.message||"")}${s.hint?" "+esc(s.hint):""}</div>`;
  }
  async function runSyncCheck(seq,manual=false){
    if(!syncState||seq!==syncSeq||!syncState.target)return;
    try{
      const res=await post("zoteroSyncStatus",{target:syncState.target});
      if(!syncState||seq!==syncSeq)return;
      if(res.status==="synced"||res.status==="unavailable"){
        syncState.sync=res;
        stopSyncPoll();
        renderSyncStatus();
        return;
      }
      if(Date.now()>=syncState.deadline){
        syncState.sync={
          ...res,
          status:"timeout",
          reason:"timeout",
          message:"云端已保存，但桌面端在限定时间内尚未同步完成。",
          hint:"Zotero 本地 API 暂不支持外部直接触发同步，请在 Zotero 桌面端右上角点击同步按钮（无需重启），再点击「重新检测」。云端记录已安全保存，无需重复导入。"
        };
        stopSyncPoll();
        renderSyncStatus();
        return;
      }
      syncState.sync=res;
      syncState.polling=true;
      renderSyncStatus();
      clearTimeout(syncTimer);
      syncTimer=setTimeout(()=>{
        if(!root.hidden&&syncState&&seq===syncSeq)runSyncCheck(seq,false);
      },SYNC_POLL_MS);
    }catch(e){
      if(!syncState||seq!==syncSeq)return;
      syncState.sync={
        ...(syncState.sync||{}),
        cloud_saved:true,
        status:"unavailable",
        desktop_reachable:false,
        message:manual?"暂无法核验桌面同步状态（云端记录已保存）。":"轮询桌面同步状态中断（云端记录已保存）。",
        hint:"可稍后点击「重新检测」，无需重复导入。"
      };
      stopSyncPoll();
      renderSyncStatus();
    }
  }
  function beginSyncTracking(result){
    stopSyncPoll();
    if(!result?.zotero_target||!result?.zotero_sync)return;
    syncSeq++;
    const seq=syncSeq;
    syncState={
      eid:id,
      version:data.version,
      cloudSummary:result.message||"Zotero 云端已保存",
      target:result.zotero_target,
      sync:result.zotero_sync,
      startedAt:Date.now(),
      deadline:Date.now()+SYNC_TIMEOUT_MS,
      polling:result.zotero_sync.status==="pending"
    };
    renderSyncStatus();
    if(syncState.sync.status==="pending"){
      syncTimer=setTimeout(()=>{
        if(!root.hidden&&syncState&&seq===syncSeq)runSyncCheck(seq,false);
      },SYNC_POLL_MS);
    }
  }
  function recheckSync(){
    if(!syncState?.target)return;
    stopSyncPoll();
    syncSeq++;
    const seq=syncSeq;
    syncState.startedAt=Date.now();
    syncState.deadline=Date.now()+SYNC_TIMEOUT_MS;
    syncState.polling=true;
    syncState.sync={
      ...(syncState.sync||{}),
      status:"pending",
      message:"正在重新检测 Zotero 桌面端同步状态…"
    };
    renderSyncStatus();
    return runSyncCheck(seq,true);
  }
  let readDestination;
  function zotero(){
    if(!selected.size||selected.size>50) throw Error("请选择 1 至 50 篇论文。");
    const d=$("modal");
    d.innerHTML=`<h3>导入 Zotero · ${selected.size} 篇</h3>
      <p>确认后将同时保存至本地文献库。已记录在 Zotero 的有 ${data.papers.filter(p=>selected.has(p.key)&&p.zotero).length} 篇。将按 DOI 查重。</p>
      <div class="xp-meta" id="xp-desktopNote" aria-live="polite"></div>
      <div class="xp-group"><b class="xp-fill">目标分类</b><button type="button" class="secondary small-btn" id="xp-addChild"></button></div>
      <details id="xp-picker"><summary id="xp-chosen"></summary>
        <input type="search" id="xp-collectionSearch" placeholder="搜索分类名称或路径" aria-label="搜索分类">
        <div id="xp-tree"></div>
      </details>
      <input hidden id="xp-child" maxlength="180" placeholder="新分类名称" aria-label="新分类名称">
      <div class="xp-meta" id="xp-destination" aria-live="polite"></div>
      <div class="xp-group">附加标签<input id="xp-tag" class="xp-fill" placeholder="可选"></div>
      <p class="xp-meta">以下选项只适用于新条目。</p>
      <div class="xp-group"><label><input type="checkbox" id="xp-note">附加 AI 笔记</label><label><input type="checkbox" id="xp-attach">尝试获取开放 PDF</label></div>
      <div class="xp-group">${btn("cancel","取消")}${btn("confirm","确认导入","","")}</div>`;
    readDestination=collectionPicker();
    d.showModal();
  }
  async function translateTitles(single){
    const scope=single?[data.papers[active]]:selected.size
      ?data.papers.filter(p=>selected.has(p.key)):matches().map(x=>x.p);
    const pending=scope.filter(p=>!p.title_zh);
    if(!scope.length)return "当前没有匹配的文献";
    if(!pending.length)return "已有中文译名，无需重复翻译";
    const label=single?"当前论文":selected.size?"已勾选的文献":"当前筛选结果";
    if(!confirm(`${label}中有 ${pending.length} 篇待翻译。仅向 ${data.model||"当前模型"} 发送标题和编号，可能产生费用。继续吗？`))return;
    let done=0;
    const version=data.version;
    const byKey=new Map(pending.map(p=>[p.key,p]));
    for(let i=0;i<pending.length;i+=10){
      notice(`正在翻译标题 · 已完成 ${done} / ${pending.length}`);
      try{
        const result=await post("translate",{id,version,keys:pending.slice(i,i+10).map(p=>p.key)});
        for(const row of result.titles){
          if(byKey.has(row.key)){Object.assign(byKey.get(row.key),row);done++;}
        }
        const top=$("list").scrollTop;
        renderList();
        $("list").scrollTop=top;
      }catch(e){throw Error(`已保存 ${done} 篇译名。 ${e.message}`);}
    }
    return `已保存 ${done} 篇中文译名`+(done<pending.length?`，另有 ${pending.length-done} 篇未返回有效译名，可重试`:"");
  }
  async function action(a,v){
    switch(a){
      case "settings":
        if(!id){
          const fields=Object.fromEntries(["query","focus","start","end","type","limit","name"].map(k=>[k,$(k).value]));
          draft={fields,sources:[...root.querySelectorAll("input[name=source]:checked")].map(x=>x.value)};
        }
        showView("settings");return;
      case "mode":switchMode(v);return;
      case "home":return open(0);
      case "open":return open(v);
      case "tab":tab=v;renderTab();return;
      case "star":case "archive":{
        const key=a==="star"?"starred":"archived";
        await post("edit",{id:Number(v),[key]:!data.items.find(x=>x.id==v)[key]});
        return refresh(true);
      }
      case "refine":{
        const x=data.item;
        mode=x.mode; await open(0);
        for(const [field,value] of Object.entries({query:x.query,focus:x.focus,start:x.year_from,end:x.year_to,type:x.type,limit:x.limit})){
          $(field).value=value||"";
        }
        root.querySelectorAll("input[name=source]").forEach(el=>{el.checked=x.sources.includes(el.value);});
        $("query").focus(); return;
      }
      case "rename":{
        const name=prompt("探索名称",data.item.name);
        if(name?.trim()){await post("edit",{id,name:name.trim()});await refresh();}
        return;
      }
      case "update":
        if(data.item.use_ai&&!data.item.keywords&&!confirm("重新检索可能调用当前模型，确认更新？"))return;
        await post("update",{id});
        return open(id);
      case "delete":
        if(confirm("永久删除该探索、各版本和 AI 问答？已保存的文献库与 Zotero 条目保留。")){
          await post("delete",{id});await open(0);
        }
        return;
      case "pick":
        active=Number(v);
        if(tab!=="papers"){tab="papers"; renderTab(); $("list").querySelector(".active")?.scrollIntoView({block:"nearest"});}
        else renderList();
        if(matchMedia("(max-width:1000px)").matches) $("panel").scrollIntoView({block:"start"});
        return;
      case "expand":{
        const doi=data.papers[active].doi;
        mode="similar"; await open(0); $("query").value=doi; $("query").focus();return;
      }
      case "all":matches().forEach(({p})=>selected.add(p.key));renderList();return;
      case "clear":selected.clear();renderList();return;
      case "prompt":$("question").value=question=v;return;
      case "abstracts":case "abstractOne":return fillAbstracts(a==="abstractOne");
      case "translateAbstract":case "translateAbstractOne":return translateAbstracts(a==="translateAbstractOne");
      case "translate":case "translateOne":return translateTitles(a==="translateOne");
      case "zotero":return zotero();
      case "recheckSync":return recheckSync();
      case "dismissSync":stopSyncPoll();syncState=null;renderSyncStatus();return;
      case "cancel":$("modal").close();return;
    }
    const payload={id,version:data.version,keys:[...selected]};
    if(a==="single"){a="save";payload.keys=[data.papers[active].key];}
    if(a==="confirm"){
      a="zotero";
      stopSyncPoll();
      Object.assign(payload,{...readDestination(),tag:$("tag").value.trim(),pdf:$("attach").checked,note:$("note").checked});
      $("modal").close();
    }
    if(a==="ask"||a==="score"){
      if(!selected.size) payload.keys=data.papers.slice(0,10).map(p=>p.key);
      if(payload.keys.length>20) throw Error("每次最多选择 20 篇。");
      if(a==="ask"){
        if(!question.trim()) throw Error("请输入问题。");
        payload.question=question.trim();
      }
    }
    if(!payload.keys.length)throw Error("请先勾选文献。");
    const result=await post(a,payload);
    if(a==="ask")question="";
    if(a==="score")tab="papers";
    await refresh();
    if(a==="zotero")beginSyncTracking(result);
    return result.message||"已完成";
  }
  root.addEventListener("click",e=>{
    const b=e.target.closest("[data-action]");
    if(!b)return;
    const {action:a,value:v}=b.dataset;
    const msg=({ask:"正在生成回答…",score:"正在分析文献…",confirm:"正在导入 Zotero…",recheckSync:"",dismissSync:""})[a];
    task(()=>action(a,v),msg===undefined?"正在处理…":msg);
  });
  root.addEventListener("keydown",e=>{
    if((e.key==="Enter"||e.key===" ")&&e.target.matches(".xp-node")){
      e.preventDefault();
      task(()=>action("pick",e.target.dataset.value));
    }
  });
  root.addEventListener("change",e=>{
    if(!e.target.matches("[data-check]"))return;
    const key=data.papers[Number(e.target.dataset.check)].key;
    if(e.target.checked)selected.add(key);else selected.delete(key);
    $("count").textContent=`匹配 ${matches().length} 篇 · 共选 ${selected.size} 篇`;
  });
  function showHit(hit){
    if(busy)return;
    id=hit.id;version=hit.version;tab="papers";active=hit.rank-1;
    selected.clear();question="";
    data={version,item:{id}};
    showView("explorer");
  }
  return {load,showHit};
})();
