// Ego supplies p, cfg, wait and until. Only operate on the dedicated folder tab.
const fieldSelector = 'textarea[aria-label="Prompt"]';
const read = () => p.evaluate(() => ({
  url:location.href, text:document.querySelector('textarea[aria-label=Prompt]')?.value,
  labels:[...document.querySelectorAll("button[data-prompt-dropdown-name]")].map(e=>e.ariaLabel)
}));
const dropdown = async (key, fn) => {
  const selector = '[data-prompt-dropdown-name="'+key+'"]';
  if (!await p.evaluate(s=>document.querySelector(s)?.ariaExpanded==="false",selector))
    throw Error("Close open menus before using "+key);
  await p.evaluate(s=>document.querySelector(s).click(),selector);
  try {
    await until(()=>p.evaluate(()=>!!document.querySelector('[role=dialog]')));
    await wait(200);
    return await fn();
  } finally {
    await p.evaluate(s=>{const e=document.querySelector(s);if(e?.ariaExpanded==="true")e.click()},selector);
    await wait(150);
  }
};
const clickLabel = async name => {
  await until(()=>p.evaluate(name=>{
    const buttons=[...document.querySelectorAll('[role=dialog] button')].filter(
      b=>!b.disabled && (b.ariaLabel===name || (!b.ariaLabel && b.innerText===name)));
    if(buttons.length!==1)return false;
    buttons[0].click();return true;
  },name));
  await wait(220);
};
async function clearChoice(which) {
  await p.evaluate(which=>{
    const b=document.querySelector('[aria-label="Clear '+which+'"]');
    if(!b) throw Error("Cannot clear "+which);
    b.click();
  },which);
  await wait(230);
}
async function setBoard(name) {
  const current=(await read()).labels[2];
  if(current===(name ? "Styles · "+name : "Styles"))return;
  if(current!=="Styles")await clearChoice("Styles");
  if(!name)return;
  await dropdown("styles",async()=>{
    if(!await p.evaluate(()=>[...document.querySelectorAll('[role=dialog] button')].some(b=>b.innerText==="Moodboards"))){
      await p.evaluate(()=>document.querySelector('[role=dialog] button[aria-label^="Back"]')?.click());
      await wait(200);
    }
    await clickLabel("Moodboards");
    await clickLabel(name);
    await clickLabel("Use");
  });
  if((await read()).labels[2]!=="Styles · "+name)throw Error("Moodboard not applied");
}
async function setPerson(enabled, strength) {
  const current=(await read()).labels[3];
  const name=cfg.person.name;
  if(!enabled && current!=="Personalization")await clearChoice("Personalization");
  if(!enabled || (current.startsWith("Personalization · "+name) && strength===undefined))return;
  await dropdown("profiles",async()=>{
    if(current==="Personalization")await clickLabel(name);
    if(strength!==undefined){
      await clickLabel("Stylize");
      await p.fill('input[type=text][aria-label=Stylize]',String(strength));
      await p.evaluate(()=>document.querySelector('input[type=text][aria-label=Stylize]').blur());
      await wait(240);
    }
  });
}
async function checkInitial() {
  const s=await read();
  if(s.url!==cfg.url || s.text!=="" || s.labels.length!==5 ||
     !["Image","Image · Thinking"].includes(s.labels[0]) || s.labels[1]!=="Attachments" ||
     !["Styles",cfg.defaults[0]].includes(s.labels[2]) ||
     !["Personalization",cfg.defaults[1]].includes(s.labels[3]) ||
     !["Settings","Settings · Relax","Settings · Fast"].includes(s.labels[4]))throw Error("Existing draft, attachments or changed page defaults. Preserved.");
  return s;
}
async function restoreInitial(before){
  if((await read()).url!==cfg.url)throw Error("Folder changed; restore manually");
  const [,,style,personal]=before.labels;
  if((await read()).labels[2]!==style)await setBoard(style==="Styles"?"":style.slice("Styles · ".length));
  if((await read()).labels[3]!==personal)await setPerson(personal!=="Personalization",Number(personal.match(/stylize (\d+)/)?.[1]||100));
  const after=await read();
  if(after.text || JSON.stringify(after.labels)!==JSON.stringify(before.labels))
    throw Error("Check the composer: initial settings could not be restored");
}
async function dragSource(src) {
  await p.evaluate(async src=>{
    const cell=document.querySelector('[data-grid-cell="'+src.job+'@'+src.index+'"]');
    const field=document.querySelector('textarea[aria-label=Prompt]');
    if(!cell || !field || field.value)throw Error("Source image missing or composer changed");
    const data=new DataTransfer();
    const fire=(e,type)=>e.dispatchEvent(new DragEvent(type,{dataTransfer:data,cancelable:true,bubbles:true}));
    fire(cell,"dragstart");
    try {
      fire(field,"dragenter");await new Promise(r=>setTimeout(r,160));
      fire(field,"dragover");fire(field,"drop");
    } finally {fire(cell,"dragend")}
  },src);
  await wait(400);
}
async function attachments(sources) {
  for(const src of sources){
    if(src.file){
      if(!cfg.submit && !cfg.upload)throw Error("Local uploads require upload=true for preflight");
      await dropdown("attachments",async()=>{
        await p.setInputFiles('[role=dialog] input[type=file]',[src.file]);
        await until(()=>p.evaluate(()=>!!document.querySelector('[role=dialog] [aria-label^="Remove Image"]')));
      });
    }else await dragSource(src);
  }
  const observed=await dropdown("attachments",async()=>await until(()=>p.evaluate(n=>{
    const d=document.querySelector('[role=dialog]');
    const edits=[...d.querySelectorAll('button[aria-label^="Edit Image"]')];
    if(edits.length!==n || edits.some(b=>b.getAttribute('aria-pressed')!=="true"))return false;
    const urls=[...d.querySelectorAll('img')].slice(0,n).map(b=>b.src);
    return urls.length===n && urls.every(s=>s.startsWith("https://cdn.midjourney.com/")) && urls;
  },sources.length)));
  for(const [i,src] of sources.entries()){
    if(src.job && !observed[i].includes("/"+src.job+"/0_"+src.index+"_"))throw Error("Wrong edit image or order");
  }
  return observed;
}
async function details() {
  const values=await dropdown("profiles",()=>p.evaluate(()=>{
    const d=document.querySelector('[role=dialog]');
    const s=d.querySelector('input[aria-label=Stylize]');
    return {stylize:Number(s?.getAttribute("aria-valuenow")),display:s?.getAttribute("aria-valuetext"),
      weights:[...d.querySelectorAll('[role=slider]')].map(e=>[e.ariaLabel,e.getAttribute("aria-valuetext")]),
      profiles:[...d.querySelectorAll('button[aria-label^="Remove "]')].map(e=>e.ariaLabel.slice(7))};
  }));
  const settings=await dropdown("settings",()=>p.evaluate(()=>{
    const d=document.querySelector('[role=dialog]');
    return {model:d.querySelector('button')?.innerText,
      selected:[...d.querySelectorAll('[aria-pressed=true]')].map(b=>b.innerText),
      sliders:[...d.querySelectorAll("input[type=range]")].map(s=>[s.ariaLabel,s.getAttribute('aria-valuetext')])};
  }));
  // Midjourney uses a non-linear slider. Ask the UI instead of dividing by 1000.
  const percentMode=settings.selected.includes("%");
  if(!percentMode && !settings.selected.includes("Value"))throw Error("Unknown parameter display mode");
  const setDisplay=mode=>dropdown("settings",async()=>{
    await clickLabel(mode);
    if(!await p.evaluate(mode=>[...document.querySelectorAll('[role=dialog] button[aria-pressed=true]')].some(b=>b.innerText===mode),mode))
      throw Error("Parameter display mode did not change");
  });
  let alternate;
  try{
    await setDisplay(percentMode?"Value":"%");
    alternate=await dropdown("profiles",()=>p.evaluate(()=>{
      const slider=document.querySelector('[role=dialog] input[aria-label=Stylize]');
      return [slider?.getAttribute("aria-valuenow"),slider?.getAttribute("aria-valuetext")];
    }));
  }finally{await setDisplay(percentMode?"%":"Value")}
  const percent=percentMode?values.display:alternate[1];
  return {...values,...settings,stylize:percentMode?Number(alternate[0]):values.stylize,
    stylize_percent:/^\d+%$/.test(percent)?percent:null};
}
async function compose(inspect) {
  const before=await checkInitial(), plan=cfg.plan;
  if(await p.evaluate(()=>/out of fast (?:gpu )?(?:hours|time)|no fast (?:gpu )?(?:hours|time) (?:left|remaining)|not enough fast (?:gpu )?(?:hours|time)/i.test(
    [...document.querySelectorAll('[role=alert],[role=status],[role=dialog],form')].map(e=>e.innerText).join("\n"))))
    throw Error("Fast time unavailable. Queue paused.");
  if(!cfg.person?.code || !cfg.person.name || plan.profile!==cfg.person.name ||
     plan.codes[0]!==cfg.person.code || !plan.line.split(" --p ")[1]?.split(" ").some(
       code=>code.split("::")[0]===cfg.person.code))
    throw Error("Missing required personal profile. Reconnect the MJ MCP before retrying.");
  const sources=plan.sources;
  let filled=false, attached=false, sent=false;
  try {
    await setBoard(plan.board);
    await setPerson(true);
    let images=[];
    if(sources.length){
      attached=true;
      images=await attachments(sources);
    }
    const input=await read();
    if(input.url!==cfg.url || input.text!=="")throw Error("Composer changed");
    filled=await p.evaluate(line=>{
      const f=document.querySelector('textarea[aria-label=Prompt]');
      if(!f||f.value)return false;
      f.focus();return document.execCommand("insertText",false,line);
    },plan.line);
    if(!filled)throw Error("Prompt not filled");
    await wait(680);
    const observed=await details();
    const s=await read();
    const [image,files,style,profile,settings]=s.labels;
    const problems=[];
    if(s.url!==cfg.url || s.text!==plan.line || s.labels.length!==5)throw Error("Prompt changed");
    if(image.replace(" · Thinking","")!=="Image · "+plan.aspect)problems.push("aspect");
    if(files!==input.labels[1])problems.push("attachments changed");
    if(!plan.style_reference && style!==(plan.board?"Styles · "+plan.board:"Styles"))
      problems.push("moodboard");
    if(plan.style_reference && !style.startsWith("Styles · "))problems.push("style reference");
    const names=profile.split(" · ").slice(1).filter(x=>!/^stylize /.test(x));
    if(JSON.stringify(names)!==JSON.stringify([cfg.person.name]) ||
       JSON.stringify(observed.profiles)!==JSON.stringify([cfg.person.name]))problems.push("personal profile");
    if(observed.stylize!==plan.stylize)problems.push("stylize");
    if(plan.weights)problems.push("moodboard weight cannot be verified");
    const speeds=observed.selected.filter(v=>["Fast","Relax","Turbo"].includes(v));
    if(speeds.length!==1 || !["Fast","Relax"].includes(speeds[0]) ||
       (plan.speed!=="Web" && speeds[0]!==plan.speed) ||
       /turbo|draft/i.test(settings) || settings.includes(speeds[0]==="Fast"?"Relax":"Fast"))
      problems.push("speed not verified");
    observed.speed=speeds.length===1?speeds[0]:null;
    if(!observed.selected.includes(plan.raw?"Raw":"Standard"))problems.push("Raw/Standard");
    if(plan.version && observed.model!==plan.version)problems.push("version");
    const checked={options:s.labels,observed,images,problems};
    const result={...checked,ready:!problems.length,submitted:false};
    if(problems.length || !cfg.submit)return result;
    const {writeFileSync}=await import("node:fs");
    const prev=await inspect("status");
    await p.evaluate(()=>document.querySelector('textarea[aria-label=Prompt]').focus());
    const safe=await p.evaluate(c=>{
      const f=document.querySelector('textarea[aria-label=Prompt]');
      const send=f?.parentElement.parentElement.parentElement.querySelectorAll("button.group-button");
      const labels=[...document.querySelectorAll("button[data-prompt-dropdown-name]")].map(b=>b.ariaLabel);
      return location.href===c.url && document.activeElement===f && f.value===c.line &&
        JSON.stringify(labels)===JSON.stringify(c.labels) && !document.querySelector('[role=dialog]') &&
        send.length===1 && !send[0].disabled;
    },{url:cfg.url,line:plan.line,labels:s.labels});
    if(!safe)throw Error("Send control or composer changed");
    const priorRejections=prev.rejected.filter(body=>body===plan.body).length;
    writeFileSync(cfg.ledger,JSON.stringify({...cfg.record,checked,previous:Object.keys(prev.jobs),priorRejections}),{flag:"wx"});
    await p.evaluate(c=>{
      const f=document.querySelector('textarea[aria-label=Prompt]');
      const send=f.parentElement.parentElement.parentElement.querySelectorAll("button.group-button");
      const labels=[...document.querySelectorAll("button[data-prompt-dropdown-name]")].map(b=>b.ariaLabel);
      if(location.href!==c.url || f.value!==c.line || document.activeElement!==f ||
         JSON.stringify(labels)!==JSON.stringify(c.labels) || send.length!==1 || send[0].disabled)
        throw Error("Submission cancelled; check ledger");
      send[0].click();
    },{url:cfg.url,line:plan.line,labels:s.labels});
    sent=true;
    await until(async()=>!(await read()).text);
    // Bind the new card before a later submission can push it out of view.
    for(let i=0;i<14;i++){
      await wait(450);
      const snapshot=await inspect("status");
      if(Object.keys(snapshot.jobs).some(id=>!(id in prev.jobs)) ||
         snapshot.rejected.filter(body=>body===plan.body).length>priorRejections)
        return {...result,submitted:true,snapshot};
    }
    return {...result,submitted:true,snapshot:await inspect("status")};
  } finally {
    const s=await read();
    if(s.url===cfg.url && (!s.text || (filled && s.text===plan.line && !sent))){
      if(s.text){
        await p.evaluate(line=>{
          const f=document.querySelector('textarea[aria-label=Prompt]');
          if(f.value===line){f.focus();f.select();document.execCommand("delete")}
        },plan.line);
        await wait(320);
      }
      if(attached && (await read()).labels[1]!=="Attachments")await clearChoice("Attachments");
      await restoreInitial(before);
    }else if(filled)throw Error("Composer changed. Check draft and request status, do not resubmit.");
  }
}
// The detail editor has no independent speed indicator in the current UI.
// Verify the actual selection/reframe, undo it and never submit on this surface.
async function regionPreview(inspect) {
  const before=await checkInitial();
  await inspect("detail");
  const reframe=cfg.plan.reframe;
  let changed=false;
  try {
    await until(()=>p.evaluate(c=>location.origin==="https://www.midjourney.com" &&
      location.pathname==="/jobs/"+c.job && new URL(location.href).searchParams.get("index")===String(c.index) &&
      document.querySelector("textarea[data-edit-composer]")?.value==="",cfg));
    await p.evaluate(name=>{
      const e=document.querySelector("textarea[data-edit-composer]");
      [...e.parentElement.parentElement.querySelectorAll("button")].find(b=>b.innerText===name).click();
    },reframe?"Reframe":"Select");
    await until(()=>p.evaluate(()=>document.querySelector('button[aria-label=Undo]')?.disabled===true));
    if(reframe){
      await until(()=>p.evaluate(ratio=>{
        const b=[...document.querySelectorAll("button")].find(e=>(e.ariaLabel||e.title)==="Set aspect ratio to "+ratio);
        if(!b)return false;
        b.click();return true;
      },reframe));
      changed=true;
      await until(()=>p.evaluate(r=>document.querySelector('input[aria-label="Aspect ratio"]')?.value===r,reframe));
    }else{
      const [x,y,w,h]=cfg.plan.region;
      const box=await p.evaluate(()=>{
        const e=document.querySelector("canvas.cursor-none");
        if(!e)throw Error("Selection canvas unavailable");
        return e.getBoundingClientRect().toJSON();
      });
      const width=w*box.width,height=h*box.height;
      const size=Math.floor(Math.min(70,width*0.7,height*0.7));
      if(size<5)throw Error("Selection too small");
      await p.fill('input[aria-label="Brush size"]',String(size));
      await p.evaluate(()=>document.querySelector('input[aria-label="Brush size"]').blur());
      const left=box.x+x*box.width+size/2,top=box.y+y*box.height+size/2;
      const rows=Math.ceil((height-size)/(size*.6));
      await p.mouse.move(left,top);
      await p.mouse.down();
      changed=true;
      try{
        for(let i=0;i<=rows;i++){
          const yy=top+(height-size)*i/rows;
          await p.mouse.move(left+(i%2?width-size:0),yy);
          await p.mouse.move(left+(i%2?0:width-size),yy,{steps:5});
        }
      }finally{await p.mouse.up()}
    }
    await until(()=>p.evaluate(()=>document.querySelector('button[aria-label=Undo]')?.disabled===false));
    await p.fill("textarea[data-edit-composer]",cfg.plan.body);
    await wait(220);
    if(!await p.evaluate(v=>document.querySelector("textarea[data-edit-composer]")?.value===v,cfg.plan.body))
      throw Error("Edit text not applied");
    return {ready:false,submitted:false,preview_verified:true,region:cfg.plan.region,reframe,
      problems:["The detail editor does not confirm Relax. No edit was submitted."]};
  }finally{
    await p.evaluate(text=>{
      const f=document.querySelector("textarea[data-edit-composer]");
      if(f && f.value===text){f.focus();f.select();document.execCommand("delete")}
    },cfg.plan.body);
    if(changed)await p.evaluate(()=>document.querySelector('button[aria-label=Undo]:not([disabled])')?.click());
    await wait(200);
    await p.evaluate(()=>document.querySelector('button[title=Close]')?.click());
    await until(async()=>await p.url()===cfg.url);
    await restoreInitial(before);
  }
}
