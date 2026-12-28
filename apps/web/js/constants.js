const KEY='leo-workflow-v1', FLOW=['idea','approved','scripted','produced','published','analyzed'];
const NAME={idea:'Idea',approved:'Script',scripted:'Production',produced:'Final review',published:'Published',analyzed:'Analyzed',blocked:'Blocked',rejected:'Rejected'};
const NEXT={idea:'Gate 1: approve the idea',approved:'Gate 2: review the script',scripted:'Run production agents',produced:'Gate 3: watch and post',published:'Add 7-day metrics',analyzed:'Read the diagnosis',blocked:'Over budget: raise the limit',rejected:'No further action'};
const CHECKS=['Delivers what the hook promises','Every factual claim has a source','Brand voice, one call to action','No personal data','Assets licensed, AI label decided','Subtitles will match the voice'];
const SEG=[{id:'marketing_professionals',name:'Marketing professionals',ok:true},{id:'students',name:'Students',ok:true},{id:'sme_owners',name:'Small business owners',ok:false}];
const TABS={approvals:'Approvals',pipeline:'Pipeline',insights:'Insights',setup:'Setup'};

