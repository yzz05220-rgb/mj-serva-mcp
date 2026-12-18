// Windows launcher prepends a JSON-encoded cfg object on stdin.
const spaceName = "MJ Serva Windows";
const existing = (await listTaskSpaces()).find(s=>s.name===spaceName);
if(existing && (existing.ownership!=="agent" || existing.createdBy!=="agent"))
  throw Error("MJ Serva Windows is under user control. Preserved.");
const task = await taskSpace(spaceName), p = task.page("p1");
const wait = ms => p.waitForTimeout(ms);
async function until(fn) {
  for (let i=0;i<40;i++) {
    const value = await fn();
    if (value) return value;
    await wait(250);
  }
  throw Error("Midjourney control timed out");
}
async function run() {
  const url = await p.url();
  if (url === "about:blank" || /^chrome:\/\/(newtab|new-tab-page|new-tab-page-third-party)\/?$/.test(url)) {
    await p.goto(cfg.url,{timeout:30000});
  }
  if (await p.url() !== cfg.url) throw Error("Unexpected page in MJ Serva Windows");
  if(cfg.refresh){
    await checkInitial();
    if(await p.evaluate(()=>!!document.querySelector('[role=dialog]')))throw Error("Folder dialog open");
    await p.goto(cfg.url,{timeout:30000});
  }
  if(await p.evaluate(()=>/正在进行安全验证|Performing security verification|Verify you are human/i.test(document.body.innerText)))
    throw Error("Midjourney security verification pending. Preserved.");
  await until(()=>p.evaluate(()=>document.querySelector('textarea[aria-label=Prompt]') != null));
  await until(()=>p.evaluate(owner=>{
    const buttons=[...document.querySelectorAll("button")].filter(b=>b.innerText==="Share");
    if (document.querySelector('[aria-label="My account"]')?.innerText.trim()!==owner ||
        buttons.length!==1 || document.querySelector('[role=dialog]')) return false;
    buttons[0].click();
    return true;
  },cfg.owner));
  try {
    const lines=await until(()=>p.evaluate(()=>{
      const t=document.querySelector('[role=dialog]')?.innerText;
      return t?.includes("GENERAL ACCESS") && t.includes("Owner") &&
        /GENERAL ACCESS\s+\S/.test(t) && t.split(/\n+/).map(s=>s.trim());
    }));
    const i=lines.indexOf("Add"), j=lines.indexOf("GENERAL ACCESS");
    const members=lines.slice(i+1,j);
    if (lines[0]!==`Share “${cfg.name}”` || i<0 || lines[j+1]!=="Private" ||
        !(members.length===3 || (members.length===4 && members[0].length===1)) ||
        JSON.stringify(members.slice(-3))!==JSON.stringify([cfg.owner,"you","Owner"]))
      throw Error("Private folder ownership mismatch");
  } finally {
    await p.evaluate(()=>document.querySelector('[role=dialog] button[aria-label=Close]')?.click());
    await wait(350);
  }
  // Only List exposes the complete prompt and per-card moderation result.
  if(await p.evaluate(()=>{
    const b=document.querySelector('button[aria-label=List][aria-pressed=false]');
    if(!b)return false;
    b.click();return true;
  })){
    await until(()=>p.evaluate(()=>!!document.querySelector('button[aria-label=List][aria-pressed=true]')));
    await wait(600);
  }
  const inspect = action=>p.evaluate(({c,action})=>{
    if(location.href!==c.url || document.querySelector('[role=dialog]')) throw Error("Folder changed");
    const field=document.querySelector('textarea[aria-label=Prompt]');
    const options=[...document.querySelectorAll('[data-prompt-dropdown]')].map(b=>b.ariaLabel);
    const jobs={};
    for(const a of document.querySelectorAll('a[href^="/jobs/"]')){
      const id=a.pathname.split('/')[2], index=new URL(a.href).searchParams.get("index");
      if(!/^[0-9a-f-]{36}$/.test(id)||! /^[0-3]$/.test(index)) continue;
      const card=a.parentElement.parentElement.parentElement;
      const prefix=card.innerText.trim().replace(/^(?:(?:Starting\.*|Waiting to start|Queued|\d+%)\s*\n)+/i,"").split(/\n--/)[0];
      const entry=jobs[id]??={prefix,images:[],parameters:[...card.querySelectorAll("button")].map(b=>b.innerText.trim()).filter(t=>t.startsWith("--")).map(t=>t.split("\n")[0])};
      if(a.querySelector('img') && card.innerText.includes("Rerun") &&
         !card.innerText.split("\n").includes("Cancel") &&
         !/^(Starting|Queued|Waiting to start|\d+%)/i.test(card.innerText.trim())) entry.images.push(+index);
      if(action==="detail" && c.job===id && +index===c.index && location.href===c.url){a.click();return true}
    }
    if(action==="detail") throw Error("Image not in folder");
    if(action==="status"){
      const rejected=[];
      for(const card of document.querySelectorAll("#pageScroll > div")){
        if(!/^Sorry! The AI Moderator is unsure about this prompt\./.test(card.innerText))continue;
        const body=card.lastElementChild?.innerText?.split(/\n--|\n\+ use prompt/)[0]?.trim();
        if(body)rejected.push(body);
      }
      return {jobs,rejected,options,draft:!!field.value};
    }
    throw Error("Unknown operation");
  },{c:cfg,action});
  // The folder virtualizes older cards. Scroll its own container, not the window.
  async function locate(job){
    for(let i=0;i<64;i++){
      const moved=await p.evaluate(({job,i})=>{
        if(job && document.querySelector('a[href^="/jobs/'+job+'?"]'))return false;
        const d=document.getElementById("pageScroll");
        if(!d)return false;
        const old=d.scrollTop;
        d.scrollTop=i===0?0:old+d.clientHeight*0.85;
        return old!==d.scrollTop || (i===0 && !!job);
      },{job,i});
      if(!moved)break;
      await wait(240);
      if(!job)break;
    }
  }
  await locate(cfg.job || cfg.plan?.sources?.find(s=>s.job)?.job || "");
  if(cfg.mode==="status") return inspect("status");
  if(cfg.mode==="catalog")return {editor:await details(), ...await inspect("status")};
  if(cfg.mode==="download"){
    await inspect("detail");
    try {
      await until(()=>p.evaluate(c=>{
        if(location.origin!=="https://www.midjourney.com" || location.pathname!=="/jobs/"+c.job ||
           new URL(location.href).searchParams.get("index")!==String(c.index)) return false;
        const b=document.querySelector('button[title="Download image"]');
        if(!b || b.disabled) return false;
        b.click();return true;
      },cfg));
      await wait(1100);
      return {started:true};
    } finally {
      await p.evaluate(()=>document.querySelector('button[title=Close]')?.click());
      await until(async()=>await p.url()===cfg.url);
    }
  }
  return cfg.mode==="region" ? regionPreview(inspect) : compose(inspect);
}
console.log("MJ_RESULT="+JSON.stringify(await run()));
