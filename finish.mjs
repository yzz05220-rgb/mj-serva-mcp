// A separate Ego round, after all browser work and the idle grace period.
async function finishIdle() {
  const name = "MJ Serva Windows";
  const entries = (await listTaskSpaces()).filter(s=>s.name===name);
  if (!entries.length) return "already closed";
  const entry = entries[0];
  if (entries.length!==1 || entry.pinned || entry.createdBy!=="agent" || entry.ownership!=="agent")
    return "preserved user control";
  const task = typeof useTaskSpace==="function" ? await useTaskSpace(name) : await taskSpace(name);
  const tabs = await task.tabs();
  if (tabs.length!==1 || tabs[0].label!=="p1" || tabs[0].openedBy!=="agent" || tabs[0].url!==cfg.url)
    return "preserved changed tabs";
  const safe = await task.page("p1").evaluate(c=>{
    const field=document.querySelector('textarea[aria-label=Prompt]');
    return location.href===c.url && field?.value==="" &&
      document.querySelector('[aria-label="My account"]')?.innerText.trim()===c.owner &&
      !document.querySelector('[role=dialog]') &&
      document.querySelector('[data-prompt-dropdown-name=attachments]')?.ariaLabel==="Attachments";
  },cfg);
  if (!safe) return "preserved draft or changed page";
  await task.finish({keep:[]});
  return "closed";
}
console.log("MJ_RESULT="+JSON.stringify(await finishIdle()));
