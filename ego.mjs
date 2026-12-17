// Windows launcher prepends a JSON-encoded cfg object on stdin.
const task = await taskSpace("MJ Serva Windows"), p = task.page("p1");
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
  if (url === "about:blank" || url.startsWith("chrome://newtab")) {
    await p.goto(cfg.url,{timeout:30000});
  }
  if (await p.url() !== cfg.url) throw Error("Unexpected page in MJ Serva Windows");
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
      return t?.includes("GENERAL ACCESS") && t.split(/\n+/).map(s=>s.trim());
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
  const inspect = action=>p.evaluate(({c,action})=>{
    if(location.href!==c.url || document.querySelector('[role=dialog]')) throw Error("Folder changed");
    const field=document.querySelector('textarea[aria-label=Prompt]');
    const options=[...document.querySelectorAll('[data-prompt-dropdown]')].map(b=>b.ariaLabel);
    const jobs={};
    for(const a of document.querySelectorAll('a[href^="/jobs/"]')){
      const id=a.pathname.split('/')[2], index=new URL(a.href).searchParams.get("index");
      if(!/^[0-9a-f-]{36}$/.test(id)||! /^[0-3]$/.test(index)) continue;
      const card=a.parentElement.parentElement.parentElement;
      const entry=jobs[id]??={prefix:card.innerText.trim().slice(0,100),images:[],parameters:[...card.querySelectorAll("button")].map(b=>b.innerText.trim()).filter(t=>t.startsWith("--")).map(t=>t.split("\n")[0])};
      if(a.querySelector('img') && card.innerText.includes("Rerun")) entry.images.push(+index);
      if(action==="detail" && c.job===id && +index===c.index && location.href===c.url){a.click();return true}
    }
    if(action==="detail") throw Error("Image not in folder");
    if(action==="status") return {jobs,options,draft:!!field.value};
    throw Error("Unknown operation");
  },{c:cfg,action});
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
