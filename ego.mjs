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
      const entry=jobs[id]??={prefix:card.innerText.trim().slice(0,100),images:[]};
      if(a.querySelector('img') && card.innerText.includes("Rerun")) entry.images.push(+index);
      if(action==="detail" && c.job===id && +index===c.index){a.click();return true}
    }
    if(action==="detail") throw Error("Image not in folder");
    if(action==="status") return {jobs,options,draft:!!field.value};
    if(action==="clear"){
      if(field.value===c.line){field.select();document.execCommand("delete")}
      return !field.value;
    }
    const expected=["Image","Attachments",...c.defaults,"Settings"];
    if(action==="fill"){
      if(field.value || !["Settings","Settings · Relax"].includes(options[4]) ||
         options.length!==5 || expected.slice(0,4).some((v,i)=>options[i]!==v))
        throw Error("Draft or unexpected defaults: "+options.join(", "));
      field.focus();
      if(!document.execCommand("insertText",false,c.line)) throw Error("Cannot fill");
      return true;
    }
    const settings=options[4]?.split(" · ")||[];
    const sends=field.parentElement.parentElement.parentElement.querySelectorAll("button.group-button");
    if(field.value!==c.line || document.activeElement!==field || sends.length!==1 || sends[0].disabled ||
       options.length!==5 || options[0]!=="Image · "+c.aspect || options[1]!=="Attachments" ||
       !(options[2]===expected[2] || (c.style && options[2].startsWith("Styles · "))) ||
       !(options[3]===expected[3] || (c.personal && options[3].startsWith("Personalization · "))) ||
       settings[0]!=="Settings" || !settings.includes("raw") || !settings.includes("Relax") ||
       /fast|turbo|draft/i.test(options[4])) throw Error("Unsafe prompt or send control: "+options.join(", "));
    if(action==="send") sends[0].click();
    return {ready:true,options,submitted:action==="send"};
  },{c:cfg,action});
  if(cfg.mode==="status") return inspect("status");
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
  let armed=false, filled=false;
  try {
    filled=await inspect("fill");
    await wait(800);
    const result=await inspect("check");
    if(!cfg.submit) return result;
    const {writeFileSync}=await import("node:fs");
    const before=await inspect("status");
    writeFileSync(cfg.ledger,JSON.stringify({...cfg.record,previous:Object.keys(before.jobs)}),{flag:"wx"});
    armed=true;
    return await inspect("send");
  } finally {
    if(filled && !armed && !await inspect("clear")) throw Error("Draft preserved; verify manually");
  }
}
console.log("MJ_RESULT="+JSON.stringify(await run()));
