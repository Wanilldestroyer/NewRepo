'use strict';
let session=null, currentView='overview', cache={}, saveAction=null;
const $=id=>document.getElementById(id);
const labels={draft:'Черновик',active:'Активирован',cancelled:'Отменён',registered:'Зарегистрирован',approved:'Одобрен',rejected:'Отклонён',paid:'Выплачен'};
const roles={admin:'Администратор',agent:'Агент',viewer:'Наблюдатель'};
const titles={overview:'Обзор портфеля',clients:'Клиенты',policies:'Страховые полисы',payments:'Платежи по полисам',claims:'Страховые случаи',audit:'Журнал действий'};
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const rub=cents=>new Intl.NumberFormat('ru-RU',{style:'currency',currency:'RUB'}).format(cents/100);
const badge=s=>`<span class="badge ${esc(s)}">${esc(labels[s]||s)}</span>`;
const writable=()=>session?.role!=='viewer';
const today=()=>new Date().toLocaleDateString('sv-SE');
async function api(path,method='GET',data){
  const headers={};if(session)headers.Authorization=`Bearer ${session.token}`;
  if(data!==undefined)headers['Content-Type']='application/json';
  const response=await fetch('/api'+path,{method,headers,body:data===undefined?undefined:JSON.stringify(data)});
  const value=await response.json();
  if(!response.ok){if(response.status===401&&session){session=null;showLogin();}throw new Error(value.error||'Ошибка запроса');}
  return value;
}
function showLogin(){$('workspace').hidden=true;$('loginScreen').hidden=false;$('editor').close();}
$('loginForm').addEventListener('submit',async e=>{e.preventDefault();$('loginError').textContent='';try{session=await api('/login','POST',Object.fromEntries(new FormData(e.target)));$('loginScreen').hidden=true;$('workspace').hidden=false;$('account').textContent=`${session.login} · ${roles[session.role]}`;$('auditNav').hidden=session.role!=='admin';await render('overview');}catch(error){$('loginError').textContent=error.message;}});
$('logout').onclick=async()=>{try{await api('/logout','POST',{});}catch{}session=null;showLogin();};
$('navigation').onclick=e=>{const view=e.target.dataset.view;if(view)render(view).catch(noticeError);};
function noticeError(error){$('notice').textContent=error.message;}
function table(headers,rows){return rows.length?`<div class="table-wrap"><table><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`:'<div class="panel empty">Записей пока нет</div>';}
function button(action,id,title){return `<button data-action="${action}" data-id="${id}">${esc(title)}</button>`;}
async function render(view){
 currentView=view;$('pageTitle').textContent=titles[view];document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active',b.dataset.view===view));
 const content=$('content');
 if(view==='overview'){
  const s=await api('/report');
  const stats=[['Полисы',s.policies,`${s.active} активировано`],['Начисленные премии',rub(s.premium_cents),'По неотменённым полисам'],['Полученные платежи',rub(s.paid_cents),'За весь период'],['Остаток к оплате',rub(s.debt_cents),'Включая черновики'],['Открытые случаи',s.open_claims,'Зарегистрированы или одобрены'],['Учтённые выплаты',rub(s.claim_paid_cents),'По случаям со статусом «Выплачен»']];
  content.innerHTML=`<div class="stats">${stats.map(x=>`<div class="stat"><span>${x[0]}</span><strong>${esc(x[1])}</strong><small>${x[2]}</small></div>`).join('')}</div><div class="panel"><h2>Порядок работы с полисом</h2><div class="flow"><span>1. Карточка клиента</span><span>2. Черновик полиса</span><span>3. Полная оплата</span><span>4. Активация</span></div><p class="report-note">Статус «Активирован» отражает оформление договора. Срок страховой защиты определяется датами полиса. При регистрации случая сервер проверяет дату события.</p></div><div class="panel"><h2>Сводка для сверки</h2><p class="report-note">Показатели рассчитаны по всей базе. Остаток равен начисленным премиям за вычетом поступлений. Выплаты учитываются отдельно и не уменьшают сумму премий. Учебные тарифы не предназначены для реальных страховых расчётов.</p><button id="printReport" class="secondary">Печать сводки</button></div>`;
  $('printReport').onclick=()=>window.print();return;
 }
 cache[view]=await api('/'+view);const rows=cache[view];
 let toolbar='';if(writable()&&['clients','policies','payments','claims'].includes(view))toolbar=button('new',0,{clients:'Добавить клиента',policies:'Оформить полис',payments:'Внести платёж',claims:'Зарегистрировать случай'}[view]);
 let html='';
 if(view==='clients')html=table(['Клиент','Телефон','Email','Действия'],rows.map(r=>[esc(r.full_name),esc(r.phone),esc(r.email),writable()?button('edit',r.id,'Изменить'):'Просмотр']));
 if(view==='policies')html=table(['Полис и клиент','Продукт и срок','Сумма / премия','Оплачено','Статус','Действия'],rows.map(r=>[`${esc(r.number)}<small>${esc(r.full_name)}</small>`,`${esc(r.product_name)}<small>${esc(r.start_date)} — ${esc(r.end_date)}</small>`,`${rub(r.sum_cents)}<small>Премия ${rub(r.premium_cents)}</small>`,rub(r.paid_cents),badge(r.status),writable()&&r.status==='draft'?button('activate',r.id,'Активировать')+button('cancel',r.id,'Отменить'):'—']));
 if(view==='payments')html=table(['Квитанция','Полис','Сумма','Дата'],rows.map(r=>[esc(r.receipt),esc(r.number),rub(r.amount_cents),esc(r.paid_date)]));
 if(view==='claims')html=table(['Случай / полис','Событие','Заявлено / одобрено','Статус','Решение'],rows.map(r=>[`№ ${r.id}<small>${esc(r.number)}</small>`,`${esc(r.event_date)}<small>${esc(r.description)}</small>`,`${rub(r.requested_cents)}<small>${rub(r.approved_cents)}</small>`,badge(r.status),session.role==='admin'?(r.status==='registered'?button('approve',r.id,'Одобрить')+button('reject',r.id,'Отклонить'):r.status==='approved'?button('pay',r.id,'Учесть выплату'):esc(r.decision_note)):esc(r.decision_note)]));
 if(view==='audit')html=table(['Время UTC','Сотрудник','Действие','Сущность','ID'],rows.map(r=>[esc(r.created_at),esc(r.login),esc(r.action),esc(r.entity),r.entity_id]));
 content.innerHTML=`<div class="toolbar">${view==='clients'?'<input id="search" placeholder="Поиск по имени или телефону" aria-label="Поиск клиентов">':'<span class="report-note">Записей: '+rows.length+'</span>'}${toolbar}</div>${html}`;
 content.onclick=e=>{const b=e.target.closest('[data-action]');if(b)action(b.dataset.action,Number(b.dataset.id)).catch(noticeError);};
 if(view==='clients')$('search').oninput=()=>{const term=$('search').value.toLocaleLowerCase();content.querySelectorAll('tbody tr').forEach(r=>r.hidden=!r.textContent.toLocaleLowerCase().includes(term));};
}
function field(name,label,type='text',value='',options=null){return {name,label,type,value,options};}
function editor(title,fields,callback){
 $('editTitle').textContent=title;$('formError').textContent='';
 $('editFields').innerHTML=fields.map(f=>`<label>${esc(f.label)}${f.options?`<select name="${f.name}" required>${f.options.map(o=>`<option value="${esc(o[0])}" ${String(o[0])===String(f.value)?'selected':''}>${esc(o[1])}</option>`).join('')}</select>`:f.type==='textarea'?`<textarea name="${f.name}" required>${esc(f.value)}</textarea>`:`<input name="${f.name}" type="${f.type}" value="${esc(f.value)}" ${f.name==='email'?'':'required'} ${f.type==='number'?'min="0.01" step="0.01"':''}>`}</label>`).join('');
 saveAction=callback;$('editor').showModal();
}
$('closeDialog').onclick=()=>$('editor').close();
$('editForm').onsubmit=async e=>{e.preventDefault();$('formError').textContent='';$('saveButton').disabled=true;try{await saveAction(Object.fromEntries(new FormData(e.target)));$('editor').close();$('notice').textContent='Операция выполнена';await render(currentView);}catch(error){$('formError').textContent=error.message;}finally{$('saveButton').disabled=false;}};
async function action(kind,id){
 const view=currentView;
 if(view==='clients'){
  const r=kind==='edit'?cache.clients.find(x=>x.id===id):{};
  return editor(kind==='edit'?'Изменение клиента':'Новый клиент',[field('full_name','ФИО','text',r.full_name||''),field('phone','Телефон +7XXXXXXXXXX','tel',r.phone||''),field('email','Email','email',r.email||'')],d=>api('/clients'+(id?'/'+id:''),id?'PUT':'POST',id?{...d,version:r.version}:d));
 }
 if(view==='policies'&&kind==='new'){
  const [clients,products]=await Promise.all([api('/clients'),api('/products')]);
  if(!clients.length)throw new Error('Сначала добавьте клиента');
  return editor('Оформление полиса',[field('number','Номер полиса'),field('client_id','Клиент','text','',clients.map(c=>[c.id,c.full_name])),field('product_id','Продукт','text','',products.map(p=>[p.id,`${p.name} · ${p.rate_bp/100}%`])),field('sum','Страховая сумма, руб.','number'),field('start_date','Начало срока','date',today()),field('end_date','Окончание срока','date',today()),field('object_description','Объект страхования')],d=>api('/policies','POST',{...d,client_id:Number(d.client_id),product_id:Number(d.product_id)}));
 }
 if(view==='policies')return editor(kind==='activate'?'Активация полиса':'Отмена неоплаченного черновика',[],()=>api(`/policies/${id}/${kind}`,'POST',{}));
 if(view==='payments'||view==='claims'&&kind==='new'){
  const policies=(await api('/policies')).filter(p=>view==='payments'?p.status!=='cancelled'&&p.paid_cents<p.premium_cents:p.status==='active');
  if(!policies.length)throw new Error(view==='payments'?'Нет полисов с остатком к оплате':'Нет активированных полисов');
  const pf=field('policy_id','Полис','text','',policies.map(p=>[p.id,`${p.number} · ${view==='payments'?'остаток '+rub(p.premium_cents-p.paid_cents):p.full_name}`]));
  const fields=view==='payments'?[pf,field('amount','Сумма, руб.','number'),field('receipt','Уникальный номер квитанции'),field('paid_date','Дата платежа','date',today())]:[pf,field('event_date','Дата события','date',today()),field('requested','Заявленная сумма, руб.','number'),field('description','Описание события','textarea')];
  return editor(view==='payments'?'Новый платёж':'Регистрация страхового случая',fields,d=>api('/'+view,'POST',{...d,policy_id:Number(d.policy_id)}));
 }
 if(view==='claims'){
  const fields=kind==='pay'?[]:kind==='approve'?[field('approved','Одобренная сумма, руб.','number'),field('decision_note','Обоснование решения','textarea')]:[field('decision_note','Причина отказа','textarea')];
  return editor({approve:'Одобрение страхового случая',reject:'Отклонение страхового случая',pay:'Учёт произведённой выплаты'}[kind],fields,d=>api(`/claims/${id}/${kind}`,'POST',d));
 }
}
