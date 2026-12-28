// HTML rendering only. Reads the global state S.
const rail=v=>{
  const i=FLOW.indexOf(v.status), gates={0:v.approvals.idea,1:v.approvals.script,3:v.approvals.final_video};
  return '<ol class="flex items-center gap-1" aria-label="Progress: '+NAME[v.status]+'">'+FLOW.map((s,k)=>
    '<li class="h-1.5 flex-1 rounded '+(i>=0&&k<=i?'bg-brand':'bg-line')+'" title="'+NAME[s]+'"></li>'+(k in gates?'<li class="gate '+(gates[k]?'ok':'')+'" title="Approval gate"></li>':'')).join('')+'</ol>';
};
const quick=v=>{
  const a={idea:['g1','Approve idea'],approved:v.script.v?['open','Review script ('+v.checks.filter(Boolean).length+' of 6 checked)']:['draft','Run Script agent'],scripted:['produce','Run production agents'],produced:['open','Watch and record post'],published:['open','Add metrics'],blocked:['produce','Retry production']}[v.status];
  return a?'<button class="btn pri w-full" data-act="'+a[0]+'" data-id="'+v.id+'">'+a[1]+'</button>':'';
};
const row=v=>'<div class="bg-card border border-line rounded-xl p-3 space-y-2"><button class="block w-full text-left space-y-2" data-act="open" data-id="'+v.id+'"><span class="block font-bold">'+esc(v.title)+'</span>'+rail(v)+
  '<span class="block '+(/idea|approved|produced|blocked/.test(v.status)?'text-wait':'text-mute')+'">'+NEXT[v.status]+(v.master?' (variant)':'')+'</span></button>'+quick(v)+'</div>';
const list=(title,items,empty)=>'<section class="mb-6"><h2 class="font-bold mb-2">'+title+'</h2><div class="grid gap-3 lg:grid-cols-2">'+(items.map(row).join('')||'<p class="text-mute">'+empty+'</p>')+'</div></section>';

const VIEWS={
  approvals(){
    const mine=S.videos.filter(v=>/^(idea|approved|produced|blocked)$/.test(v.status));
    return ['<span class="text-wait">'+mine.length+'</span> waiting for you',
      list('Your decisions',mine,'Nothing to approve. Add a new idea.')+list('Next steps',S.videos.filter(v=>/^(scripted|published)$/.test(v.status)),'No videos in production or awaiting metrics.')];
  },
  pipeline(){
    const cols=FLOW.concat(['blocked','rejected']).filter(s=>FLOW.includes(s)||S.videos.some(v=>v.status===s));
    return ['Pipeline','<div class="flex flex-col gap-4 md:flex-row md:overflow-x-auto pb-2">'+cols.map(s=>{const a=S.videos.filter(v=>v.status===s);
      return '<section class="md:w-60 md:flex-none"><h2 class="font-bold mb-2">'+NAME[s]+' <span class="text-mute">'+a.length+'</span></h2><div class="space-y-2">'+(a.map(row).join('')||'<p class="text-mute border border-dashed border-line rounded-xl p-3">Empty</p>')+'</div></section>'}).join('')+'</div>'];
  },
  insights(){
    const rows=S.videos.filter(v=>v.posts.length).map(v=>{const m=v.metrics.at(-1)||{};
      return '<tr class="border-t border-line"><td class="p-2">'+esc(v.title)+'</td>'+['views','early_hold_pct','avg_watch_pct','shares'].map(k=>'<td class="p-2 text-right">'+(m[k]??'—')+'</td>').join('')+'</tr>'}).join('');
    return ['Insights','<div class="overflow-x-auto bg-card border border-line rounded-xl mb-6"><table class="w-full min-w-[520px]"><thead><tr class="text-mute"><th class="p-2 text-left">Video</th><th class="p-2">Views</th><th class="p-2">Early hold %</th><th class="p-2">Watched %</th><th class="p-2">Shares</th></tr></thead><tbody>'+(rows||'<tr><td class="p-3" colspan="5">No posts yet.</td></tr>')+'</tbody></table></div>'+
      '<section class="bg-card border border-line rounded-xl p-4 max-w-md"><h2 class="font-bold mb-2">Size a variant test</h2><div class="grid grid-cols-2 gap-3"><label>Current click rate %<input id="p1" type="number" value="3" step="0.1" class="field calc"></label><label>Rate to detect %<input id="p2" type="number" value="4" step="0.1" class="field calc"></label></div><p id="n" class="mt-3 font-bold"></p><p class="text-mute">Random split, 5% two-sided significance, 80% power.</p></section>'];
  },
  setup(){
    return ['Setup','<div class="max-w-md space-y-4"><label class="block">Campaign goal<input id="goal" class="field" value="'+esc(S.goal)+'"></label><label class="block">Cost limit per video (USD)<input id="limit" type="number" min="0" step="0.5" class="field" value="'+S.limit+'"></label><button class="btn pri" data-act="setup">Save settings</button><h2 class="font-bold">Segments</h2>'+
      SEG.map(s=>'<p class="flex justify-between gap-3 border-b border-line pb-2"><span>'+s.name+'</span><span class="'+(s.ok?'text-go':'text-wait')+'">'+(s.ok?'Consent recorded':'No consent, cannot use')+'</span></p>').join('')+'<button class="btn" data-act="reset">Reset demo data</button></div>'];
  }
};

const record=v=>({schema_version:'2.0',revision:v.rev,campaign_id:'campaign-2027-001',video_id:v.id,master_video_id:v.master,series:v.series,topic:v.title,objective:'audience_growth',status:v.status,hook_type:v.hook,experiment:v.master?{experiment_id:'exp-001',variable:'personalization',arm:v.segment}:null,
  audience:{segment_id:v.segment,personalization_level:v.segment?'segment':'none',consent_purpose:v.segment?'marketing_content':null},script:{version:v.script.v},production:v.production,approvals:v.approvals,approval_log:v.log,posts:v.posts,metrics:v.metrics,cost:{currency:'USD',total:v.cost,limit:S.limit}});

const inp=(id,label,type='number')=>'<label>'+label+'<input id="'+id+'" type="'+type+'" min="0" class="field"></label>';
const act=(a,label,cls='pri')=>'<button class="btn '+cls+'" data-act="'+a+'">'+label+'</button>';
function diagnose(v){
  const m=v.metrics.at(-1); if(!m)return '';
  const per=k=>m[k]==null||!m.views?null:m[k]/m.views*1000;
  if(m.early_hold_pct!=null&&m.early_hold_pct<50)return 'Viewers leave early. Test a new opening on the same topic.';
  if(m.avg_watch_pct!=null&&m.avg_watch_pct<40)return 'Viewers drop in the middle. Cut or reorder a beat.';
  if(per('shares')!=null&&per('shares')<5)return 'Watched but rarely shared. Add a checklist or example.';
  return 'No weak point found in the values entered. Compare with your median, then try a series.';
}
function panel(v){
  switch(v.status){
    case 'idea':return act('g1','Approve idea')+act('reject','Reject idea','');
    case 'approved':return v.script.v?CHECKS.map((c,i)=>'<label class="flex gap-3 items-center w-full min-h-[36px]"><input type="checkbox" class="chk w-5 h-5" data-i="'+i+'" '+(v.checks[i]?'checked':'')+'>'+c+'</label>').join('')+'<p class="w-full text-wait">'+v.checks.filter(Boolean).length+' of 6 checks ticked. Tick all 6 to approve.</p><button class="btn pri" data-act="g2" '+(v.checks.every(Boolean)?'':'disabled')+'>Approve script</button>':act('draft','Run Script agent');
    case 'scripted':return act('produce','Run production agents');
    case 'blocked':return '<p class="w-full">Production would cost more than the limit. Raise it in Setup, then retry.</p>'+act('produce','Retry production');
    case 'produced':return '<p class="w-full">Watch the full video, post it by hand, then record the post.</p><label class="w-full">Channel<select id="ch" class="field"><option value="tiktok">TikTok</option><option value="youtube">YouTube</option><option value="facebook">Facebook</option></select></label><label class="w-full">Post ID<input id="pid" class="field"></label>'+act('g3','Approve and record post');
    case 'published':return '<div class="grid grid-cols-2 gap-2 w-full">'+inp('views','Views')+inp('early_hold_pct','Early hold %')+inp('avg_watch_pct','Watched %')+inp('shares','Shares')+'</div>'+act('metrics','Save 7-day metrics');
    case 'analyzed':return '<p class="font-bold">'+diagnose(v)+'</p><p class="text-mute">Demo thresholds: early hold 50%, watched 40%, 5 shares per 1,000 views.</p>';
    default:return '<p>This idea was rejected.</p>';
  }
}
function detail(v){
  const locked=/published|analyzed|rejected/.test(v.status);
  let h='<h2 class="text-lg font-bold mb-2">'+esc(v.title)+'</h2>'+rail(v)+'<p class="my-2 text-mute">'+NEXT[v.status]+'. Cost $'+v.cost.toFixed(2)+' of $'+S.limit+'.</p><div class="flex flex-wrap gap-2 bg-card border border-line rounded-xl p-3">'+panel(v)+'</div>';
  if(v.script.v)h+='<label class="block mt-4 font-bold">Script, version '+v.script.v+'<textarea id="script" rows="5" class="field font-normal" '+(locked?'readonly':'')+'>'+esc(v.script.text)+'</textarea></label>'+(locked?'':'<p class="text-mute mb-2">Saving a change clears the script and final approvals.</p>'+act('edit','Save script',''));
  if(!v.master&&v.approvals.idea&&!locked)h+='<h3 class="font-bold mt-4 mb-2">Create a segment variant</h3><div class="flex flex-wrap gap-2">'+SEG.map(s=>'<button class="btn" data-act="variant" data-seg="'+s.id+'" '+(!s.ok||S.videos.some(x=>x.master===v.id&&x.segment===s.id)?'disabled':'')+'>'+s.name+(s.ok?'':' (no consent)')+'</button>').join('')+'</div>';
  return h+'<details class="mt-4"><summary class="min-h-[44px] font-bold cursor-pointer">State record (JSON)</summary><button class="btn mb-2" data-act="copy">Copy JSON</button><pre id="json" class="overflow-x-auto text-xs bg-card border border-line rounded-xl p-3">'+esc(JSON.stringify(record(v),null,2))+'</pre></details>';
}
function calc(){
  const a=+$('#p1').val()/100,b=+$('#p2').val()/100,m=(a+b)/2;
  if(!(a>0&&b>0&&a<1&&b<1&&a!==b)){$('#n').text('Enter two different rates between 0 and 100.');return}
  const n=((1.95996*Math.sqrt(2*m*(1-m))+0.84162*Math.sqrt(a*(1-a)+b*(1-b)))/(b-a))**2;
  $('#n').text(Math.ceil(n).toLocaleString('en-US')+' people per group');
}
