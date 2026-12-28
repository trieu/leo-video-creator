// Stands in for FastAPI: the workflow rules below belong on the server.
function video(n,title,status,extra){
  const i=FLOW.indexOf(status);
  return Object.assign({id:'video-2027-W01-0'+n,master:null,title,series:'how-to',hook:'surprising_result',status,rev:1,segment:null,
    script:{v:i>0?1:0,text:i>0?'Hook: '+title+'\nValue: two clear examples.\nCall to action: follow for part two.':''},
    checks:CHECKS.map(()=>i>1),production:{storyboard_version:i>2?1:0,asset_status:i>2?'completed':'pending',render_status:i>2?'completed':'pending'},
    approvals:{idea:i>0,script:i>1,final_video:i>3},log:[],posts:i>3?[{channel:'tiktok',post_id:'demo-'+n,published_at:'2027-01-08T19:00:00+07:00',url:null}]:[],metrics:[],cost:i>2?1.8:0},extra);
}
const seed=()=>({limit:5,goal:'Grow an audience interested in AI marketing',videos:[
  video(1,'AI marketing in 2027: what changes first','idea'),
  video(2,'One prompt, three audiences','approved'),
  video(3,'Stop guessing your hook','scripted'),
  video(4,'Read a retention curve in 30 seconds','produced'),
  video(5,'Why your best video did not sell','published')]});


const MockBackend=(()=>{
  let db;
  try{db=JSON.parse(localStorage.getItem(KEY))}catch(e){}
  if(!db||!db.videos)db=seed();
  const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(db))}catch(e){}};
  const fail=m=>{throw new Error(m)};
  const find=id=>db.videos.find(v=>v.id===id)||fail('Video not found.');
  const need=(v,...s)=>s.includes(v.status)||fail('Not allowed while the video is in '+NAME[v.status]+'.');
  const log=(v,gate,decision)=>v.log.push({gate,decision,script_version:v.script.v,by:'admin@leo.local',at:new Date().toISOString()});
  const add=(title,status,extra)=>db.videos.unshift(Object.assign(video(1,title,status,extra),{id:'video-'+Date.now()}));
  const ACTIONS={
    'approve-idea'(v){need(v,'idea');v.approvals.idea=true;v.status='approved';log(v,'idea','approved')},
    reject(v){need(v,'idea');v.status='rejected';log(v,'idea','rejected')},
    draft(v){need(v,'approved');v.script={v:v.script.v+1,text:'Hook (0–3 s): '+v.title+'\nContext: why it matters now.\nValue: two concrete examples.\nPayoff: the answer to the hook.\nCall to action: follow for part two.'}},
    check(v,b){need(v,'approved');v.checks[b.index]=b.value},
    'approve-script'(v){need(v,'approved');v.checks.every(Boolean)||fail('Tick all 6 checks first.');v.approvals.script=true;v.status='scripted';log(v,'script','approved')},
    produce(v){need(v,'scripted','blocked');v.approvals.script||fail('Approve the script first.');
      if(v.cost+1.8>db.limit){v.status='blocked';return}
      v.cost+=1.8;v.production={storyboard_version:1,asset_status:'completed',render_status:'completed'};v.status='produced'},
    'record-post'(v,b){need(v,'produced');b.post_id||fail('Enter the post ID from the channel.');
      db.videos.some(x=>x.posts.some(p=>p.channel===b.channel&&p.post_id===b.post_id))&&fail('This post is already recorded.');
      v.approvals.final_video=true;log(v,'final_video','approved');v.posts.push({channel:b.channel,post_id:b.post_id,published_at:new Date().toISOString(),url:null});v.status='published'},
    metrics(v,b){need(v,'published');b.views==null&&fail('Enter at least the views.');const p=v.posts[0];
      const{revision,...m}=b;v.metrics.push({channel:p.channel,post_id:p.post_id,age_hours:168,collected_at:new Date().toISOString(),source:'manual',distribution:'organic',...m});v.status='analyzed'},
    script(v,b){need(v,'approved','scripted','produced','blocked');b.text!==v.script.text||fail('No changes to save.');
      v.script={v:v.script.v+1,text:b.text};v.checks=CHECKS.map(()=>false);v.approvals.script=v.approvals.final_video=false;v.status='approved';v.production={storyboard_version:0,asset_status:'pending',render_status:'pending'}},
    variant(v,b){const s=SEG.find(x=>x.id===b.segment);
      (!v.master&&v.approvals.idea&&s&&s.ok)||fail('This variant is not allowed.');
      const kids=db.videos.filter(x=>x.master===v.id);(kids.length<3&&!kids.some(x=>x.segment===s.id))||fail('That variant exists or the limit of 3 is reached.');
      add(v.title+' for '+s.name.toLowerCase(),'approved',{master:v.id,segment:s.id})}
  };
  return{
    async login({email,password}){
      (email==='admin@leo.local'&&password==='leo123')||fail('Email or password is incorrect.');
      return{token:'demo-token',user:{name:'Leo Admin',email,role:'Content lead'}};
    },
    async getState(){return JSON.parse(JSON.stringify(db))},
    async createVideo({title,series}){title||fail('Enter a topic first.');add(title,'idea',{series:series||'how-to'});save()},
    async action(id,name,body){const v=find(id);body.revision===v.rev||fail('This video changed. Reload and try again.');ACTIONS[name](v,body);v.rev++;save()},
    async saveSettings(b){db.goal=b.goal;db.limit=b.limit;save()},
    async reset(){db=seed();save()}
  };
})();
const Api=CONFIG.USE_MOCK?MockBackend:HttpBackend;
