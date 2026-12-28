/* OMNIFACTORY Automation Studio — declarative graph UI; no eval or arbitrary code. */
(()=>{
'use strict';
const $=id=>document.getElementById(id);
const API='/api/v1/automation',SAVE='omnifactory:automation-studio:v2:';
const SCENE={width:1950,height:1260};
const kindNames={trigger:'Trigger',set:'Переменная',condition:'IF / ELSE',transform:'Преобразование',
 http:'HTTP / REST',google_docs:'Google Docs',google_sheets:'Google Sheets',
 facebook_page:'Facebook Page',instagram:'Instagram',approval:'Согласование',end:'Завершение'};
const kindIcons={trigger:'◉',set:'≔',condition:'◇',transform:'↔',http:'⇄',
 google_docs:'▤',google_sheets:'▦',facebook_page:'f',instagram:'◎',approval:'⏸',end:'■'};
const defaults={
 trigger:{},set:{variable:'value',value:'{{customer}}'},condition:{variable:'value',operator:'equals',value:'Алексей'},
 transform:{variable:'value',operation:'strip'},http:{method:'GET',url:'https://api.example.com/path',save_as:'response'},
 google_docs:{action:'create',title:'Новый документ',credential:'OMNI_CREDENTIAL_GOOGLE',save_as:'document'},
 google_sheets:{action:'append',spreadsheet_id:'',range:'Sheet1!A1',rows:[['{{customer}}']],credential:'OMNI_CREDENTIAL_GOOGLE'},
 facebook_page:{action:'publish',page_id:'',message:'Привет!',credential:'OMNI_CREDENTIAL_FACEBOOK'},
 instagram:{action:'publish_image',account_id:'',image_url:'https://example.com/image.jpg',caption:'',
  credential:'OMNI_CREDENTIAL_INSTAGRAM'},approval:{},end:{}
};
const demo=()=>({name:'Обработка входящих заявок',start:'start',nodes:[
 {id:'start',kind:'trigger',next:'name',config:{}},
 {id:'name',kind:'set',next:'check',config:{variable:'value',value:'{{customer}}'}},
 {id:'check',kind:'condition',true_target:'vip',false_target:'normal',
  config:{variable:'value',operator:'equals',value:'Алексей'}},
 {id:'vip',kind:'set',next:'endvip',config:{variable:'segment',value:'VIP'}},
 {id:'normal',kind:'set',next:'endnormal',config:{variable:'segment',value:'Standard'}},
 {id:'endvip',kind:'end',config:{}},{id:'endnormal',kind:'end',config:{}}]});
const fresh=()=>({name:'Новая автоматизация',start:'start',nodes:[
 {id:'start',kind:'trigger',next:'finish',config:{}},
 {id:'finish',kind:'end',config:{}}]});
let workflow=demo(),selected='start',cloudId=null,revision=null,counter=1,pending=null;
let positions={},storageKey=null,savedGraph=null,sessionOwner=false;
let hubProviders=[],hubReadiness={},hubNotice='',inputValid=true,inputRows=[];
const el=(tag,cls,txt)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(txt!==undefined)x.textContent=txt;return x;};
const button=(label,callback,cls='auto-small-button')=>{const b=el('button',cls,label);b.type='button';b.addEventListener('click',callback);return b;};
const status=(text,bad=false)=>{const n=$('auto-status');n.textContent=text;n.classList.toggle('error',bad);};
function versionState(){
 const dirty=cloudId&&savedGraph!==JSON.stringify(workflow);
 const target=$('auto-version-state');
 target.textContent=cloudId?'Сохранённая версия r'+revision+(dirty?' · есть изменения в черновике':' · без изменений'):
  'Новый черновик · ещё не сохранён в аккаунте';
}
function persist(){
 versionState();if(!storageKey||workflow.nodes.some(n=>secretKeys(n.config)))return;
 try{localStorage.setItem(storageKey,JSON.stringify({workflow,positions,cloudId,revision,savedGraph}));}catch(_){}
}
function backupDraft(){if(storageKey&&!workflow.nodes.some(n=>secretKeys(n.config)))try{localStorage.setItem(storageKey+':backup',JSON.stringify({workflow,positions,cloudId,revision,savedGraph}));}catch(_){}}

function byId(id){return workflow.nodes.find(x=>x.id===id);}
function point(id,index=0){if(!positions[id])positions[id]={x:55+index%4*340,y:60+Math.floor(index/4)*245};return positions[id];}
function nodeId(){let id;do{id='node'+counter++;}while(byId(id));return id;}
function layoutReset(){positions={};cloudId=null;revision=null;savedGraph=null;selected=workflow.start;counter=1;pending=null;
 $('auto-name').value=workflow.name;$('auto-workflows').value='';render();inspector();persist();}
function newFlow(factory){
 if(!window.confirm(storageKey?'Создать новый граф? Черновик этого аккаунта останется в резерве браузера.':'Создать новый граф? Черновик ещё не сохранён.'))return;
 backupDraft();
 workflow=factory();layoutReset();status('Новая схема готова к настройке.');
}
function edges(){
 const svg=$('auto-svg');if(!svg)return;svg.replaceChildren();
 const surface=svg.parentElement,base=surface.getBoundingClientRect();
 const cards=new Map(Array.from(surface.querySelectorAll('.auto-node')).map(card=>[card.dataset.node,card]));
 const center=port=>{const rect=port.getBoundingClientRect();return {x:rect.left+rect.width/2-base.left,y:rect.top+rect.height/2-base.top};};
 for(const n of workflow.nodes){
  const card=cards.get(n.id);if(!card)continue;
  const targets=n.kind==='condition'?[n.true_target,n.false_target]:n.next?[n.next]:[];
  const outputs=card.querySelectorAll('.auto-output');
  targets.forEach((dest,index)=>{
   const input=cards.get(dest)?.querySelector('.auto-input'),output=outputs[index];if(!input||!output)return;
   const {x,y}=center(output),{x:X,y:Y}=center(input),bend=Math.max(55,Math.abs(X-x)*.45);
   const path=document.createElementNS('http://www.w3.org/2000/svg','path');
   path.setAttribute('d',`M${x},${y} C${x+bend},${y} ${X-bend},${Y} ${X},${Y}`);
   path.setAttribute('class','auto-edge');svg.append(path);
  });
 }
}
function arrangeGraph(redraw=true){
 const levels=new Map(),queue=[[workflow.start,0]],lanes={};
 for(let i=0;i<queue.length;i++){
  const [id,level]=queue[i];if(levels.has(id)||!byId(id))continue;levels.set(id,level);
  const n=byId(id);for(const dest of (n.kind==='condition'?[n.true_target,n.false_target]:[n.next]))
   if(dest&&!levels.has(dest))queue.push([dest,level+1]);
 }
 positions={};let maxLevel=Math.max(0,...levels.values());
 for(const [id,level] of levels){const row=lanes[level]||0;lanes[level]=row+1;positions[id]={x:55+340*level,y:60+245*row};}
 for(const n of workflow.nodes)if(!levels.has(n.id)){maxLevel++;positions[n.id]={x:55+340*maxLevel,y:60};}
 if(redraw){render();inspector();persist();status('Узлы расположены по переходам.');}
}
function freePosition(preferred,exclude){
 const occupied=Object.entries(positions).filter(([id])=>id!==exclude&&byId(id)).map(([,p])=>p);
 const clear=(x,y)=>occupied.every(p=>Math.abs(p.x-x)>=290||Math.abs(p.y-y)>=210);
 if(clear(preferred.x,preferred.y))return preferred;
 // Keep the existing user layout; find a nearby non-overlapping slot.
 for(let col=0;col<80;col++)for(let row=0;row<10;row++){
  const x=55+340*col,y=60+245*row;if(clear(x,y))return {x,y};
 }
 return {x:preferred.x,y:preferred.y+245};
}
function connect(target){
 if(!pending)return;
 const source=byId(pending.id);if(!source||!byId(target))return;
 if(source.kind==='condition'){
  if(pending.index===0)source.true_target=target;else source.false_target=target;
 }else if(source.kind!=='end')source.next=target;
 pending=null;render();inspector();persist();status('Связь создана.');
}
function render(){
 const canvas=$('auto-canvas');canvas.replaceChildren();
 workflow.nodes.forEach((n,i)=>point(n.id,i));
 const points=workflow.nodes.map(n=>positions[n.id]);
 SCENE.width=Math.max(1950,...points.map(p=>p.x+315));SCENE.height=Math.max(1260,...points.map(p=>p.y+250));
 const surface=el('div','auto-surface');surface.style.width=SCENE.width+'px';surface.style.height=SCENE.height+'px';
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.id='auto-svg';
 svg.setAttribute('width',SCENE.width);svg.setAttribute('height',SCENE.height);
 svg.setAttribute('viewBox',`0 0 ${SCENE.width} ${SCENE.height}`);surface.append(svg);
 $('auto-node-count').textContent=workflow.nodes.length+' узлов';
 workflow.nodes.forEach((n,i)=>{
  const p=point(n.id,i),card=el('section','auto-node kind-'+n.kind+(selected===n.id?' selected':''));
  card.style.left=p.x+'px';card.style.top=p.y+'px';
  card.dataset.node=n.id;
  const head=el('div','auto-node-head');
  head.append(el('span','',kindIcons[n.kind]+' '+n.id),el('strong','',kindNames[n.kind]));
  head.title='Перетащить блок';card.append(head);
  const input=button('',()=>pending?connect(n.id):status('Выбери выход первого блока.'),'auto-port auto-input');
  input.setAttribute('aria-label','Вход '+n.id);card.append(input);
  const detail=n.kind==='condition'?(n.config.variable||'')+' '+(n.config.operator||'equals')+' '+(n.config.value||''):
   n.kind==='set'?n.config.variable+' = '+String(n.config.value||''):
   n.kind==='http'?n.config.method+' '+(n.config.url||''):
   n.kind==='trigger'?'Начало запуска':
   n.kind==='end'?'Завершить процесс':kindNames[n.kind];
  card.append(el('p','auto-node-description',detail));
  const outs=n.kind==='condition'?[{label:'ДА',index:0},{label:'НЕТ',index:1}]:
   n.kind==='end'?[]:[{label:'ДАЛЕЕ',index:0}];
  for(const outgoing of outs){
   const row=el('div','auto-output-row',outgoing.label);
   const port=button('',()=>{
    pending={id:n.id,index:outgoing.index};
    status('Выход '+n.id+' выбран. Нажми вход целевого блока.');
   },'auto-port auto-output');
   port.style.top='50%';
   port.setAttribute('aria-label','Выход '+outgoing.label+' '+n.id);
   row.append(port);card.append(row);
  }
  card.addEventListener('click',e=>{if(e.target.closest('.auto-port'))return;selected=n.id;render();inspector();});
  head.addEventListener('pointerdown',e=>{
   if(e.button!==0)return;
   e.preventDefault();head.setPointerCapture(e.pointerId);
   const sx=e.clientX,sy=e.clientY,ox=p.x,oy=p.y;
   const move=ev=>{p.x=Math.max(0,Math.min(SCENE.width-290,ox+ev.clientX-sx));
    p.y=Math.max(0,Math.min(SCENE.height-175,oy+ev.clientY-sy));
    card.style.left=p.x+'px';card.style.top=p.y+'px';edges();};
   const stop=()=>{head.removeEventListener('pointermove',move);
    head.removeEventListener('pointerup',stop);head.removeEventListener('pointercancel',stop);persist();};
   head.addEventListener('pointermove',move);head.addEventListener('pointerup',stop);
   head.addEventListener('pointercancel',stop);
  });
  surface.append(card);
 });
 canvas.append(surface);edges();
}
function addNode(kind,preset=null){
 if(!defaults[kind]||workflow.nodes.length>=80)return status('Лимит 80 узлов.',true);
 if(kind==='trigger'&&workflow.nodes.some(n=>n.kind==='trigger'))
  return status('Триггер уже существует. Старт можно выбрать в инспекторе.',true);
 const id=nodeId(),last=byId(selected);
 const n={id,kind,config:structuredClone(preset||defaults[kind])};
 if(kind==='condition'){n.true_target=null;n.false_target=null;}
 else if(kind!=='end')n.next=null;
 if(last&&last.kind!=='end'&&last.kind!=='condition'&&last.next&&kind!=='condition'){
  n.next=n.kind==='end'?undefined:last.next;
  last.next=id;
 }
 workflow.nodes.push(n);
 const p=point(selected);
 positions[id]=freePosition({x:p.x+340,y:p.y},id);
 if(workflow.nodes.length===3&&!workflow.nodes.some(item=>item.kind==='condition'))arrangeGraph(false);
 selected=id;render();inspector();persist();status(kindNames[kind]+' добавлен. Настройте параметры.');
}
function removeSelected(){
 if(selected===workflow.start)return status('Сначала назначь другой стартовый блок.',true);
 if(workflow.nodes.length<=1)return;
 const id=selected;workflow.nodes=workflow.nodes.filter(x=>x.id!==id);
 for(const n of workflow.nodes){if(n.next===id)n.next=null;
  if(n.true_target===id)n.true_target=null;if(n.false_target===id)n.false_target=null;}
 delete positions[id];selected=workflow.start;render();inspector();persist();
 status('Блок удалён. Проверь связи.');
}
function control(parent,label,key,type='text',choices=null){
 const n=byId(selected);if(!n)return;
 const wrap=el('label','auto-inspector-field');wrap.append(el('span','',label));
 let ctrl;if(choices){ctrl=el('select');for(const [value,caption] of choices){
  const opt=el('option','',caption);opt.value=value;ctrl.append(opt);}
  ctrl.value=String(n.config[key]??choices[0][0]);
 }else if(type==='textarea'){ctrl=el('textarea');ctrl.rows=4;
  ctrl.value=typeof n.config[key]==='object'?JSON.stringify(n.config[key],null,2):String(n.config[key]||'');
 }else{ctrl=el('input');ctrl.type=type;ctrl.value=String(n.config[key]??'');}
 ctrl.addEventListener('change',()=>{
  try{
   if(key==='credential'&&ctrl.value&&!/^OMNI_CREDENTIAL_[A-Z0-9_]{1,47}$/.test(ctrl.value)){
    ctrl.value=String(n.config[key]||'');return status('Указывайте только имя OMNI_CREDENTIAL_…, никогда не сам токен.',true);
   }
   n.config[key]=type==='textarea'&&['rows','body'].includes(key)?JSON.parse(ctrl.value||'null'):ctrl.value;
   persist();render();status('Параметр '+label+' обновлён.');
  }catch(err){ctrl.value=typeof n.config[key]==='object'?JSON.stringify(n.config[key],null,2):String(n.config[key]??'');status('Ожидается корректный JSON: '+err.message,true);}
 });
 wrap.append(ctrl);parent.append(wrap);
 if(!choices&&!['credential','save_as','rows','body','variable'].includes(key))mappingPicker(wrap,ctrl);
 if(!choices&&key==='variable')mappingPicker(wrap,ctrl,true);
 return ctrl;
}
function inspector(){
 const root=$('auto-inspector-body');root.replaceChildren();
 const n=byId(selected);if(!n)return;
 root.append(el('h3','',kindNames[n.kind]+' / '+n.id));
 root.append(el('p','auto-muted','Изменения параметров сохраняются в черновике браузера.'));
 root.append(button('Назначить стартовым',()=>{workflow.start=n.id;persist();render();inspector();}));
 root.append(button('Удалить узел',removeSelected,'auto-small-button danger'));
 const choices=[['','Нет связи'],...workflow.nodes.map(n=>[n.id,n.id+' · '+kindNames[n.kind]])];
 function target(key,label){
  const wrap=el('label','auto-inspector-field');wrap.append(el('span','',label));
  const select=el('select');choices.forEach(([v,t])=>{
   const opt=el('option','',t);opt.value=v;select.append(opt);});
  select.value=n[key]||'';select.addEventListener('change',()=>{
   n[key]=select.value||null;persist();render();
  });wrap.append(select);root.append(wrap);
 }
 if(n.kind==='set'||n.kind==='condition'||n.kind==='transform')control(root,'Переменная','variable');
 if(n.kind==='set'||n.kind==='condition')typedValue(root,n);
 if(n.kind==='condition')control(root,'Оператор','operator','text',[
  ['equals','Равно'],['not_equals','Не равно'],['contains','Содержит'],
  ['not_empty','Не пусто'],['greater','Больше'],['less','Меньше']]);
 if(n.kind==='transform')control(root,'Операция','operation','text',[
  ['strip','Удалить пробелы'],['uppercase','Верхний регистр'],['lowercase','Нижний регистр']]);
 if(n.kind==='http'){
  control(root,'Метод','method','text',[['GET','GET'],['POST','POST']]);
  control(root,'HTTPS URL','url');control(root,'JSON-тело','body','textarea');
 }
 if(n.kind==='google_docs')control(root,'Заголовок документа','title');
 if(n.kind==='google_sheets'){
  control(root,'ID таблицы','spreadsheet_id');control(root,'Диапазон','range');
  sheetsEditor(root,n);
 }
 if(n.kind==='facebook_page'){
  control(root,'ID страницы','page_id');control(root,'Текст публикации','message','textarea');
 }
 if(n.kind==='instagram'){
  control(root,'ID Instagram Professional','account_id');control(root,'Ссылка на изображение','image_url');
  control(root,'Подпись','caption','textarea');
 }
 if(['http','google_docs','google_sheets','facebook_page','instagram'].includes(n.kind)){
  control(root,'Секрет оператора (имя, не токен)','credential');
  control(root,'Сохранить ответ в переменную','save_as');
  root.append(el('p','auto-muted','Не вводи секреты в параметры узла. Указывай только имя переменной окружения вида OMNI_CREDENTIAL_...'));
 }
 if(n.kind==='trigger')root.append(el('p','auto-muted','Событие получает тестовые поля ниже. У сохранённой схемы Webhook включается отдельно, только для dry-run.'));
 root.append(button('Входные данные и проверка ↓',()=>$('auto-input-builder').scrollIntoView({block:'start'})));
 if(n.kind==='condition'){target('true_target','Если ДА / TRUE');target('false_target','Если НЕТ / FALSE');}
 else if(n.kind!=='end')target('next','Следующий шаг');
}
async function request(path,options={}){
 const response=await fetch(API+path,{credentials:'same-origin',cache:'no-store',...options});
 if(!response.ok){
  const body=await response.json().catch(()=>({}));
  throw Error(response.status===401?'Войди в аккаунт OmniFactory.':
   response.status===503?'Не применены миграции базы Automation.':
   typeof body.detail==='string'?body.detail:Array.isArray(body.detail)?body.detail.slice(0,3).map(x=>(x.loc||[]).join('.')+': '+x.msg).join('; '):'HTTP '+response.status);
 }
 return response.status===204?null:response.json();
}
async function csrf(){
 const response=await fetch('/api/v1/builder/projects/csrf',{credentials:'same-origin'});
 if(!response.ok)throw Error('Для изменения нужен вход в аккаунт.');
 return (await response.json()).csrf_token;
}
async function listWorkflows(){
 try{
  const body=await request('/workflows'),select=$('auto-workflows');
  select.replaceChildren();const empty=el('option','','— Выбрать —');empty.value='';select.append(empty);
  for(const w of body.workflows){const op=el('option','',w.name+' · r'+w.revision);
   op.value=w.id;select.append(op);}
  select.value=cloudId||'';
  status('Сервер доступен: '+body.workflows.length+' сохранённых workflows.');
 }catch(err){status(err.message,true);}
}
async function saveWorkflow(asCopy=false){
 try{
  workflow.name=$('auto-name').value.trim();
  if(workflow.nodes.some(node=>secretKeys(node.config)))throw Error('Удалите пароли, токены и ключи из настроек.');
  const token=await csrf();
  const snapshot=JSON.stringify(workflow), id=asCopy?null:cloudId;
  const response=await request(id?'/workflows/'+id:'/workflows',{
   method:id?'PUT':'POST',
   headers:{'Content-Type':'application/json','X-Omni-CSRF':token},
   body:JSON.stringify({definition:JSON.parse(snapshot),revision:id?revision:null})
  });
  cloudId=response.id;revision=response.revision;savedGraph=snapshot;persist();
  await listWorkflows();void refreshSchedule();status('Сценарий сохранён: версия '+revision);
 }catch(err){status('Ошибка сохранения: '+err.message,true);}
}
async function installTemplate(){
 const slug=$('auto-template').value;
 if(!/^[a-z0-9-]+$/.test(slug))return status('Недопустимый шаблон.',true);
 if(!window.confirm('Создать отдельный workflow по готовому шаблону? Текущий черновик сохранится локально.'))return;
 try{
  backupDraft();
  const result=await request('/templates/'+encodeURIComponent(slug)+'/install',{
   method:'POST',headers:{'X-Omni-CSRF':await csrf()}
  });
  cloudId=result.id;revision=result.revision;workflow=result.definition;savedGraph=JSON.stringify(workflow);
  selected=workflow.start;positions={};counter=1;
  $('auto-name').value=workflow.name;render();inspector();persist();
  await listWorkflows();void loadRuns();void refreshSchedule();
  status('Шаблон установлен в аккаунт: '+workflow.name+' · версия '+revision);
 }catch(err){status('Не удалось установить шаблон: '+err.message,true);}
}
async function loadWorkflow(){
 const id=$('auto-workflows').value;
 if(!id)return status('Выбери сценарий.',true);
 if(!window.confirm(storageKey?'Открыть выбранный сценарий? Черновик этого аккаунта останется в резерве.':'Открыть выбранный сценарий? Черновик ещё не сохранён.'))return;
 try{
  backupDraft();
  const data=await request('/workflows/'+encodeURIComponent(id));
  workflow=data.definition;cloudId=data.id;revision=data.revision;savedGraph=JSON.stringify(workflow);
  selected=workflow.start;positions={};counter=1;
  $('auto-name').value=workflow.name;render();inspector();persist();
  status('Открыт сценарий '+workflow.name+' · версия '+revision);void loadRuns();void refreshSchedule();
 }catch(err){status('Не удалось открыть: '+err.message,true);}
}
async function analyzeWorkflow(){
 try{
  workflow.name=$('auto-name').value.trim();
  const response=await request('/analyze',{
   method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify(workflow)
  });
  const root=$('auto-review');root.replaceChildren();
  root.append(el('strong','', 'Проверено '+response.nodes_reachable+' / '+response.nodes_total+' узлов'));
  for(const issue of response.warnings){
   root.append(el('p','auto-warning',issue.node+' · '+issue.message));
  }
  for(const recommendation of response.recommendations)
   root.append(el('p','auto-tip',recommendation));
  root.append(el('small','',response.limitations));
  status('Проверка схемы завершена. Это не проверка подключённых API.');
 }catch(err){status('Не удалось проверить граф: '+err.message,true);}
}
async function runWorkflow(){
 if(!cloudId)return status('Для сохранённого запуска сначала сохраните сценарий. Черновик можно проверить отдельно.',true);
 if(savedGraph!==JSON.stringify(workflow)&&!window.confirm('Запустить именно сохранённую версию r'+revision+'? Изменения черновика не будут использованы.'))return;
 try{
  const inputs=readTestInputs();
  const result=await request('/workflows/'+cloudId+'/runs',{
   method:'POST',headers:{'Content-Type':'application/json','X-Omni-CSRF':await csrf()},
   body:JSON.stringify({input:inputs,live:false})
  });
  const root=$('auto-trace');root.replaceChildren();
  root.append(el('strong','auto-run-state','Статус: '+result.status+' · '+result.mode));
  renderTraceSteps(root,result.trace);
  status('Run ID: '+result.id+' — журнал сохранён.');void loadRuns();
 }catch(err){status('Ошибка тестового запуска: '+err.message,true);}
}
async function loadRuns(){
 if(!cloudId)return;
 try{const rows=(await request('/workflows/'+cloudId+'/runs')).runs;
  const root=$('auto-runs');root.replaceChildren();
  for(const row of rows.slice(0,15))root.append(el('div','auto-history-row',
   row.status+' · '+row.mode+' · r'+row.revision+' · '+new Date(row.created_at).toLocaleString()));
  if(!rows.length)root.textContent='Запусков ещё нет.';
 }catch(err){status(err.message,true);}
}
async function refreshSchedule(){
 if(!cloudId)return;
 try{
  const response=await request('/workflows/'+cloudId+'/schedule');
  const row=response.schedule;
  if(row){
   $('auto-schedule-minutes').value=row.interval_minutes;
   $('auto-schedule-status').textContent=(row.enabled?'Активно':'Отключено')+
    ' · Следующий запуск '+new Date(row.next_run_at).toLocaleString()+
    ' · нужен запущенный scheduler worker';
  }else $('auto-schedule-status').textContent='Расписание не настроено. Выполнение только в dry-run.';
 }catch(err){$('auto-schedule-status').textContent=err.message;}
}
async function configureSchedule(){
 if(!cloudId)return status('Сначала сохрани workflow.',true);
 try{
  const minutes=Number($('auto-schedule-minutes').value);
  if(!Number.isInteger(minutes)||minutes<5||minutes>10080)
   return status('Интервал должен быть от 5 до 10080 минут.',true);
  const result=await request('/workflows/'+cloudId+'/schedule',{
   method:'PUT',headers:{'Content-Type':'application/json','X-Omni-CSRF':await csrf()},
   body:JSON.stringify({interval_minutes:minutes,enabled:true})
  });
  status('Расписание сохранено. Worker должен быть запущен отдельно; режим: '+result.mode);
  void refreshSchedule();
 }catch(err){status('Ошибка расписания: '+err.message,true);}
}
async function removeSchedule(){
 if(!cloudId)return;
 if(!window.confirm('Отключить расписание этого процесса?'))return;
 try{
  await request('/workflows/'+cloudId+'/schedule',{
   method:'DELETE',headers:{'X-Omni-CSRF':await csrf()}});
  status('Расписание отключено.');void refreshSchedule();
 }catch(err){status('Ошибка: '+err.message,true);}
}
async function webhook(){
 if(!cloudId)return status('Сначала сохрани workflow.',true);
 if(!window.confirm('Создать или заменить Webhook-токен? Прежний токен перестанет работать.'))return;
 try{
  const result=await request('/workflows/'+cloudId+'/webhook',{
   method:'POST',headers:{'X-Omni-CSRF':await csrf()}});
  const root=$('auto-webhook-info');root.hidden=false;root.replaceChildren();
  root.append(el('strong','','Webhook токен (показывается только сейчас)'));
  const token=el('code','',result.token);root.append(token);
  root.append(el('code','',result.url_path));
  root.append(el('p','','Передавай токен в X-Omni-Webhook-Token по HTTPS. Сейчас запускается только dry-run.'));
  status('Webhook активирован: токен сохранён на сервере только в виде SHA-256.');
 }catch(err){status(err.message,true);}
}
function secretKeys(value){
 if(!value||typeof value!=='object')return false;
 if(Array.isArray(value))return value.some(secretKeys);
 const forbidden=new Set(['access_token','api_key','password','client_secret','authorization','bearer_token','private_key','refresh_token','secret','token']);
 return Object.entries(value).some(([key,item])=>forbidden.has(key.toLowerCase())||secretKeys(item));
}
function readTestInputs(){
 if(!inputValid)throw Error('Исправьте входные переменные перед запуском.');
 const values=JSON.parse($('auto-input').value||'{}');
 if(!values||Array.isArray(values)||typeof values!=='object')throw Error('Входные данные должны быть объектом.');
 return values;
}
function variableNames(){
 const names=new Set();
 try{Object.keys(readTestInputs()).forEach(key=>names.add(key));}catch(_){}
 workflow.nodes.forEach(n=>{if(['set','transform'].includes(n.kind))names.add(n.config.variable);if(n.config.save_as)names.add(n.config.save_as);});
 return Array.from(names).filter(x=>typeof x==='string'&&/^[A-Za-z][A-Za-z0-9_-]{0,39}$/.test(x)).sort();
}
function mappingPicker(parent,ctrl,direct=false){
 const variables=variableNames();if(!variables.length)return;
 const select=el('select','auto-mapping-select');
 select.setAttribute('aria-label',direct?'Выбрать переменную':'Подставить переменную');
 const empty=el('option','',direct?'Выбрать переменную…':'Добавить ссылку на данные…');empty.value='';select.append(empty);
 variables.forEach(name=>{const op=el('option','',name);op.value=name;select.append(op);});
 select.addEventListener('change',()=>{
  if(!select.value)return;
  if(direct)ctrl.value=select.value;
  else{const value='{{'+select.value+'}}',a=ctrl.selectionStart??ctrl.value.length,b=ctrl.selectionEnd??a;
   ctrl.value=ctrl.value.slice(0,a)+value+ctrl.value.slice(b);}
  ctrl.dispatchEvent(new Event('change'));select.value='';
 });parent.append(select);
}
function valueType(value){
 return value===null?'null':Array.isArray(value)||typeof value==='object'?'json':
  typeof value==='number'?'number':typeof value==='boolean'?'boolean':'string';
}
function parseTyped(type,value){
 if(type==='string')return value;
 if(type==='number'){if(value.trim()===''||!Number.isFinite(Number(value)))throw Error('Укажите число');return Number(value);}
 if(type==='boolean'){if(!['true','false'].includes(value.trim()))throw Error('Укажите true или false');return value.trim()==='true';}
 if(type==='null')return null;
 return JSON.parse(value);
}
function typeSelect(value){
 const ctrl=el('select');
 Object.entries({string:'Текст',number:'Число',boolean:'Да / нет (true / false)',null:'Пусто (null)',json:'JSON'}).forEach(([key,label])=>{
  const option=el('option','',label);option.value=key;ctrl.append(option);});
 ctrl.value=value;return ctrl;
}
function typedValue(root,node){
 const wrap=el('label','auto-inspector-field');wrap.append(el('span','','Тип значения'));
 const type=typeSelect(valueType(node.config.value??''));wrap.append(type);root.append(wrap);
 const valueWrap=el('label','auto-inspector-field');valueWrap.append(el('span','','Значение или ссылка на переменную'));
 const ctrl=el('textarea');ctrl.rows=3;ctrl.value=typeof node.config.value==='object'?JSON.stringify(node.config.value):String(node.config.value??'');
 function change(){try{node.config.value=parseTyped(type.value,ctrl.value);persist();render();status('Значение обновлено.');}
  catch(error){type.value=valueType(node.config.value??'');ctrl.value=typeof node.config.value==='object'?JSON.stringify(node.config.value):String(node.config.value??'');status('Некорректное значение: '+error.message,true);}}
 ctrl.addEventListener('change',change);type.addEventListener('change',()=>{
  // A type switch should leave a valid editable value rather than a stale graph.
  try{parseTyped(type.value,ctrl.value);}catch(_){ctrl.value={string:'',number:'0',boolean:'false',null:'null',json:'{}'}[type.value];}
  change();
 });valueWrap.append(ctrl);root.append(valueWrap);
 mappingPicker(valueWrap,ctrl);
}
function syncInputs(){
 try{
  const parsed={};
  for(const row of inputRows){
   if(!/^[A-Za-z][A-Za-z0-9_-]{0,39}$/.test(row.name)||Object.prototype.hasOwnProperty.call(parsed,row.name))throw Error('Имена переменных должны быть уникальными, латинскими.');
   Object.defineProperty(parsed,row.name,{value:parseTyped(row.type,row.value),enumerable:true});
  }
  $('auto-input').value=JSON.stringify(parsed,null,2);inputValid=true;
 }catch(error){inputValid=false;status(error.message,true);}
}
function renderInputRows(){
 const root=$('auto-input-fields');root.replaceChildren();
 inputRows.forEach((row,index)=>{
  const wrapper=el('div','auto-input-row'),name=el('input'),value=el('input');
  const names=el('label','','Имя');name.value=row.name;name.maxLength=40;name.setAttribute('aria-label','Имя входа '+(index+1));names.append(name);
  const types=el('label','','Тип'),type=typeSelect(row.type);type.setAttribute('aria-label','Тип входа '+(index+1));types.append(type);
  const values=el('label','','Значение');value.value=row.value;value.setAttribute('aria-label','Значение входа '+(index+1));values.append(value);
  name.addEventListener('input',()=>{row.name=name.value;syncInputs();});value.addEventListener('input',()=>{row.value=value.value;syncInputs();});
  type.addEventListener('change',()=>{row.type=type.value;syncInputs();});
  wrapper.append(names,types,values,button('Удалить',()=>{inputRows.splice(index,1);renderInputRows();syncInputs();}));
  root.append(wrapper);
 });
}
function loadInputRows(){
 try{
  const data=JSON.parse($('auto-input').value||'{}');if(!data||Array.isArray(data)||typeof data!=='object')throw Error('Нужен JSON-объект');
  inputRows=Object.entries(data).map(([name,value])=>({name,type:valueType(value),value:typeof value==='object'?JSON.stringify(value):String(value)}));
  renderInputRows();syncInputs();
 }catch(error){inputValid=false;status('Входные данные: '+error.message,true);}
}
function sheetsEditor(root,node){
 const sheet=el('div','auto-sheet');
 const caption=el('p','auto-muted','Таблица строк. В ячейке можно ввести текст или ссылку {{variable}}.');root.append(caption,sheet);
 if(!Array.isArray(node.config.rows)||!node.config.rows.every(Array.isArray)){
  sheet.append(el('p','auto-muted','Некорректные строки. Исправьте или восстановите шаблон.'));
  sheet.append(button('Восстановить пример',()=>{node.config.rows=[['{{reference}}']];persist();inspector();}));return;
 }
 for(const [i,row] of node.config.rows.entries()){
  const group=el('div','auto-sheet-row');group.append(el('strong','','Строка '+(i+1)));
  for(const [j,cell] of row.entries()){
   const label=el('label','','Ячейка '+(j+1)),value=el('input','auto-sheet-cell');value.value=typeof cell==='object'?JSON.stringify(cell):String(cell??'');value.setAttribute('aria-label','Строка '+(i+1)+', ячейка '+(j+1));
   value.addEventListener('change',()=>{row[j]=value.value;persist();render();});label.append(value);
   mappingPicker(label,value);label.append(button('Удалить ячейку',()=>{row.splice(j,1);persist();inspector();}));group.append(label);
  }
  group.append(button('＋ Ячейка',()=>{if(row.length<20){row.push('');persist();inspector();}}),
               button('Удалить строку',()=>{node.config.rows.splice(i,1);persist();inspector();}));
  sheet.append(group);
 }
 sheet.append(button('＋ Строка',()=>{if(node.config.rows.length<25){node.config.rows.push(['']);persist();inspector();}}));
 const advanced=el('details');advanced.append(el('summary','','Расширенный режим: JSON строк'));
 const raw=control(advanced,'Массив строк','rows','textarea');raw.addEventListener('change',()=>inspector());root.append(advanced);
}
const stateLabels={pending_setup:'Зарегистрировано, не авторизовано',authorized_unverified:'Авторизовано, права не подтверждены',
 healthy:'Прошлая проверка токена: успешно',reauthorization_required:'Нужна повторная авторизация',
 missing_permissions:'Не хватает разрешений',disconnected:'Отключено'};
const gateLabels={platform_live_disabled:'Внешние запуски отключены оператором',http_live_disabled:'HTTPS live отключён',egress_proxy_missing:'Нет egress-прокси',host_allowlist_missing:'Нет списка разрешённых хостов'};
const availabilityLabels={engine:'Узел движка · тестирование',dry_run:'Только тестовый запуск',
 separate:'Отдельный модуль',catalog_only:'Справочник · без исполняемого узла'};
const statusLabels={completed:'Завершено',failed:'Ошибка',awaiting_approval:'Ожидает согласования',step_limit:'Лимит шагов',
 dry_run:'Смоделировано',true:'Да',false:'Нет'};
function renderHub(){
 const root=$('auto-catalog-list');root.replaceChildren();
 const query=$('auto-catalog-search').value.trim().toLocaleLowerCase(),filter=$('auto-catalog-filter').value;
 let shown=0;
 for(const provider of hubProviders){
  if(filter==='available'&&!provider.operations.length||!['available','all'].includes(filter)&&provider.availability!==filter)continue;
  const term=[provider.title,provider.group,provider.auth,provider.note,...provider.described.map(x=>x.operation),...provider.operations.map(x=>x.title)].join(' ').toLocaleLowerCase();
  if(query&&!term.includes(query))continue;shown++;
  const card=el('article','auto-catalog-card');
  card.dataset.provider=provider.key;
  card.append(el('span','auto-catalog-label',provider.group+' · '+availabilityLabels[provider.availability]),el('h3','',provider.title),el('p','',provider.note));
  const state=hubReadiness[provider.key];
  if(provider.availability==='engine'){
   const stateBox=el('div','auto-catalog-state');
   if(state){
    stateBox.append(el('strong','',state.gate==='operator_gate_ready'?'Настройки платформы включены':'Внешний запуск ограничен настройками'));
    if(state.credential_configured!==null)stateBox.append(el('p','',state.credential_configured?'Типовой секрет оператора настроен':'Типовой секрет оператора не настроен'));
    for(const reason of state.reasons)if(gateLabels[reason])stateBox.append(el('p','',gateLabels[reason]));
    stateBox.append(el('p','','Подключения реестра: '+state.connections.length));
    for(const connection of state.connections.slice(0,3))stateBox.append(el('p','',connection.label+' · '+(stateLabels[connection.stored_status]||'Неизвестно')+' · '+new Date(connection.updated_at).toLocaleString('ru-RU')));
    stateBox.append(el('p','','Права, ресурс и сеть сейчас не проверялись. OAuth реестра не передаётся движку.'));
   } else stateBox.append(el('p','','Настройки: доступны владельцу аккаунта после входа; права не проверены.'));
   card.append(stateBox);
  }
  for(const operation of provider.operations){
   const add=button('＋ '+operation.title,()=>{
    if(operation.kind==='trigger'){
     const existing=workflow.nodes.find(n=>n.kind==='trigger');
     if(existing){selected=existing.id;render();inspector();$('auto-input-builder').scrollIntoView({block:'start'});
      return status('Входное событие уже есть: задайте входные поля. Webhook настраивается отдельно.');}
    }
    addNode(operation.kind,operation.config);
    $('auto-inspector-body').scrollIntoView({block:'nearest'});
   },'auto-catalog-add');
   add.dataset.operation=operation.id;card.append(add);
  }
  if(provider.workspace_url){const link=el('a','auto-catalog-link','Открыть существующий модуль ↗');link.href=provider.workspace_url;card.append(link);}
  if(provider.described.length){
   const details=el('details');details.append(el('summary','','Справочные операции (не кнопки запуска)'));
   const list=el('ul');provider.described.forEach(component=>list.append(el('li','',component.direction+': '+component.operation+' · '+component.fields.join(', '))));
   details.append(list);card.append(details);
  }
  root.append(card);
 }
 $('auto-catalog-count').textContent=shown+' / '+hubProviders.length+' сервисов';
 if(!shown)root.append(el('p','','Ничего не найдено. Измените поиск или фильтр.'));
 $('auto-catalog-status').textContent=hubNotice;
}
async function refreshHub(){
 const button=$('auto-catalog-refresh');button.disabled=true;
 try{
  hubProviders=(await request('/studio/catalog')).providers;hubReadiness={};
  if(sessionOwner){try{const data=await request('/studio/readiness');hubReadiness=Object.fromEntries(data.connectors.map(c=>[c.kind,c]));
   hubNotice='Показано состояние сохранённых подключений и настроек. Ни одного внешнего вызова.';}
   catch(error){hubNotice='Состояние подключений недоступно: '+error.message;}}
  else hubNotice='Каталог доступен. Реальные настройки видит только владелец аккаунта.';
  renderHub();
 }catch(error){$('auto-catalog-status').textContent='Каталог недоступен: '+error.message;}
 finally{button.disabled=false;}
}
function renderTraceSteps(root,trace){
 for(const step of trace){
  const line=el('div','auto-trace-step');line.append(el('strong','',step.step?String(step.step).padStart(2,'0'):'—'),
   el('span','',step.node||'Лимит'),el('span','',kindNames[step.kind]||step.kind||'Движок'),
   el('em','',statusLabels[step.outcome]||step.outcome||'Готово'));
  if(step.error)line.append(el('span','auto-trace-error',step.error));
  if(step.parameter_preview!==undefined){const detail=el('details','auto-parameter-preview');
   detail.append(el('summary','','Параметры после подстановки (не сетевой запрос)'),el('pre','auto-preview-vars',step.parameter_preview+(step.preview_truncated?' … (сокращено)':'')));
   line.append(detail);}
  root.append(line);
 }
}
async function previewDraft(){
 const target=$('auto-review'),trace=$('auto-trace');
 try{
  workflow.name=$('auto-name').value.trim();
  const result=await request('/studio/preview',{method:'POST',headers:{'Content-Type':'application/json','X-Omni-CSRF':await csrf()},
   body:JSON.stringify({definition:workflow,input:readTestInputs()})});
  target.replaceChildren();trace.replaceChildren();
  const review=result.review;target.append(el('strong','',review.valid?'Структура и данные проверены':'Исправьте граф или входные данные'));
  target.append(el('p','',review.reachable+' / '+review.nodes+' узлов; самый длинный путь: '+review.longest_path+' шагов.'));
  for(const issue of review.issues){
   const item=button(issue.node+' · '+issue.message,()=>{if(!byId(issue.node))return;selected=issue.node;render();inspector();$('auto-inspector-body').scrollIntoView({block:'nearest'});},'auto-issue-node');
   if(issue.level==='warning')item.classList.add('auto-warning');
   target.append(item);
  }
  if(!result.result){trace.textContent='Предпросмотр остановлен до выполнения из-за ошибок.';target.scrollIntoView({block:'start'});return status('Найдены ошибки, внешних действий нет.',true);}
  trace.append(el('strong','auto-run-state','Черновик · '+(statusLabels[result.result.status]||result.result.status)+' · без внешних вызовов'));
  renderTraceSteps(trace,result.result.trace);
  const vars=el('details');vars.append(el('summary','','Итоговые тестовые переменные'),el('pre','auto-preview-vars',JSON.stringify(result.result.variables,null,2)));trace.append(vars);
  status('Предпросмотр завершён; ничего не отправлено и не сохранено как запуск.',result.result.status==='failed');trace.scrollIntoView({block:'start'});
 }catch(error){trace.textContent='Предпросмотр не выполнен.';status('Ошибка проверки: '+error.message,true);}
}
async function exportDraft(){
 try{
  workflow.name=$('auto-name').value.trim();
  const data=await request('/studio/export',{method:'POST',headers:{'Content-Type':'application/json','X-Omni-CSRF':await csrf()},
    body:JSON.stringify({definition:workflow})});
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)+'\n'],{type:'application/json'}));
  const link=el('a');link.href=url;link.download='omnifactory-workflow-draft.json';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  status('Схема выгружена без ссылок на секреты оператора.');
 }catch(error){status('Выгрузка не выполнена: '+error.message,true);}
}
async function importDraft(event){
 const file=event.target.files[0];event.target.value='';if(!file)return;
 if(file.size>65536)return status('Файл должен быть не больше 64 КБ.',true);
 try{
  const definition=JSON.parse(await file.text());
  const result=await request('/studio/import',{method:'POST',headers:{'Content-Type':'application/json','X-Omni-CSRF':await csrf()},
   body:JSON.stringify({definition})});
  if(!window.confirm('Открыть импорт как новый черновик? Существующий серверный сценарий останется неизменным.'))return;
  backupDraft();workflow=result.definition;layoutReset();status('Импорт проверен. Это новая схема, сохраните в аккаунте отдельно.');
 }catch(error){status('Импорт не выполнен: '+error.message,true);}
}
async function boot(){
 const actions=document.querySelectorAll('.auto-toolbar button,#auto-library button');
 actions.forEach(button=>button.disabled=true);
 try{
  const context=await request('/studio/session');sessionOwner=context.owner;
  if(/^[a-f0-9]{64}$/.test(context.scope))storageKey=SAVE+context.scope;
 }catch(_){storageKey=null;}
 if(storageKey)try{
  const saved=JSON.parse(localStorage.getItem(storageKey)||'null');
  if(saved?.workflow?.nodes?.length&&saved.workflow.nodes.length<=80&&saved.workflow.nodes.every(node=>defaults[node.kind])){
   workflow=saved.workflow;cloudId=saved.cloudId||null;revision=saved.revision||null;savedGraph=saved.savedGraph||null;
   for(const [id,p] of Object.entries(saved.positions||{}))if(workflow.nodes.some(n=>n.id===id)&&p&&Number.isFinite(p.x)&&Number.isFinite(p.y))positions[id]={x:p.x,y:p.y};
  }
 }catch(_){}
 selected=workflow.start;$('auto-name').value=workflow.name;loadInputRows();render();inspector();versionState();
 actions.forEach(button=>button.disabled=false);
 status('Граф готов. Проверьте черновик без внешних действий.');
 void refreshHub();void listWorkflows();
}
$('auto-new').addEventListener('click',()=>newFlow(fresh));
$('auto-demo').addEventListener('click',()=>newFlow(demo));
$('auto-install-template').addEventListener('click',installTemplate);
$('auto-save').addEventListener('click',()=>saveWorkflow(false));
$('auto-copy').addEventListener('click',()=>saveWorkflow(true));
$('auto-export').addEventListener('click',exportDraft);
$('auto-import').addEventListener('change',importDraft);
$('auto-preview').addEventListener('click',previewDraft);
$('auto-load').addEventListener('click',loadWorkflow);
$('auto-analyze').addEventListener('click',analyzeWorkflow);
$('auto-run').addEventListener('click',runWorkflow);
$('auto-refresh-runs').addEventListener('click',loadRuns);
$('auto-webhook').addEventListener('click',webhook);
$('auto-schedule-save').addEventListener('click',configureSchedule);
$('auto-schedule-remove').addEventListener('click',removeSchedule);
$('auto-name').addEventListener('input',e=>{workflow.name=e.target.value;persist();});
document.querySelectorAll('[data-kind]').forEach(btn=>btn.addEventListener('click',()=>addNode(btn.dataset.kind)));
$('auto-arrange').addEventListener('click',()=>arrangeGraph());
$('auto-catalog-search').addEventListener('input',renderHub);
$('auto-catalog-filter').addEventListener('change',renderHub);
$('auto-catalog-refresh').addEventListener('click',refreshHub);
$('auto-input').addEventListener('change',loadInputRows);
$('auto-input-add').addEventListener('click',()=>{let i=1;while(inputRows.some(row=>row.name==='input'+i))i++;
 inputRows.push({name:'input'+i,type:'string',value:''});renderInputRows();syncInputs();});
void boot();
})();