import {useEffect, useRef, useState} from "react";
import {ArrowLeft, ArrowRight, BookOpen, Captions, Check, CircleHelp, ListVideo, Play, Search, X} from "lucide-react";
import {lessons} from "./academy-lessons";
import "./academy.css";

const normalize = (s:string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
const stamp = (n:number) => Math.floor(n/60)+":"+String(Math.floor(n%60)).padStart(2,"0");
const path = location.protocol === "file:" ? "./media/" : "/assets/academy-v1/";
export const academyProgress = () => ({times:new Map<number, number>(), done:new Set<number>(), last:-1});
const totalMinutes = Math.round(lessons.reduce((n,v)=>n+v.duration,0)/60);

export function Academy({manual,initial=0,session}:{
  manual?:(i:number)=>void,initial?:number,session?:ReturnType<typeof academyProgress>
}) {
 const local=useRef(academyProgress());
 const state=session??local.current;
 const [index,select]=useState(initial);
 const [term,search]=useState("");
 const [cc,caption]=useState(false);
 const [started,start]=useState(false);
 const [busy,loading]=useState(false);
 const [error,fail]=useState(false);
 const [ccError,failCC]=useState(false);
 const [count,finish]=useState(state.done.size);
 const [retry,reload]=useState(0);
 const player=useRef<HTMLVideoElement>(null);
 const input=useRef<HTMLInputElement>(null);
 const target=useRef<number|null>(null);
 const lesson=lessons[index], src=path+lesson.id;
 const resume=state.times.get(index)??0;
 const last=state.last;
 function play(time:number) {
   const v=player.current;
   if(!v||error)return;
   start(true);loading(true);
   if(v.readyState) v.currentTime=time;
   else target.current=time;
   void v.play().catch(err=>{
     if(v===player.current && err.name!=="AbortError"){loading(false);start(false);fail(!!v.error)}
   });
   requestAnimationFrame(()=>v.focus({preventScroll:true}));
 }
 function open(i:number,time?:number) {
   if(i===index){
     if(time!==undefined) play(time);
   }else{
     const previous=player.current;
     if(previous&&!previous.ended&&previous.currentTime>=1){
       state.times.set(index,Math.floor(previous.currentTime));state.last=index;
     }
     target.current=time??null;
     fail(false);failCC(false);loading(false);start(false);select(i);
   }
   requestAnimationFrame(()=>{
     const wrap=player.current?.parentElement;
     wrap?.scrollIntoView({block:"center"});
     if(time===undefined) wrap?.querySelector("button")?.focus({preventScroll:true});
   });
 }
 useEffect(()=>{
   const tracks=player.current?.textTracks;
   function sync(){if(tracks?.[0])caption(tracks[0].mode==="showing")}
   tracks?.addEventListener("change",sync);
   return ()=>tracks?.removeEventListener("change",sync);
 },[index,retry]);
 const q=normalize(term.trim());
 const found=lessons.map((l,i)=>({l,i,hit:q?l.segments.find(s=>normalize(s.text).includes(q)):undefined}))
  .filter(({l,i,hit})=>hit||normalize([l.title,l.question,l.goal,...sections[i]].join(" ")).includes(q));
 return <section className="academy" aria-label="Academy do NexoFlow">
  <div className="ac-head">
   <div><small>MÉTRICAS · DELIVERY</small><h2 tabIndex={-1}>Academy</h2></div>
   <div className="ac-progress">
    <span>{count} de {lessons.length} aulas concluídas</span><span>{totalMinutes} min</span>
    <progress aria-label="Progresso nesta sessão" max={lessons.length} value={count}/>
   </div>
  </div>
  <div className="ac-grid">
   <div className="ac-focus">
    <div className="ac-screen">
     <video ref={player} key={src+retry} controls={started} playsInline preload="metadata" tabIndex={started?0:-1}
      aria-label={lesson.title} onError={()=>{fail(true);loading(false)}}
      onWaiting={()=>loading(true)} onPlaying={()=>{start(true);loading(false)}}
      onPause={()=>loading(false)}
      onTimeUpdate={e=>{
       const v=e.currentTarget;
       if(!v.ended&&v.currentTime>=1){state.times.set(index,Math.floor(v.currentTime));state.last=index}
      }}
      onEnded={()=>{
       state.times.delete(index);state.done.add(index);finish(state.done.size);start(false);
      }}
      onLoadedMetadata={e=>{
       const v=e.currentTarget;
       if(v.textTracks[0]) v.textTracks[0].mode=cc?"showing":"disabled";
       const time=target.current;target.current=null;
       if(time!==null)play(time);
      }} src={src+".mp4"}>
      <track kind="captions" label="Português (Brasil)" srcLang="pt-BR" src={src+".vtt"} onError={()=>failCC(true)}/>
     </video>
     {!started&&!error&&<button className="ac-cover" type="button" onClick={()=>play(resume)}>
      <span>Aula {lesson.id} · {stamp(lesson.duration)}</span>
      <strong>{lesson.title}</strong>
      <span className="ac-play"><Play size={16} fill="currentColor"/>{resume?"Continuar em "+stamp(resume):"Assistir à aula"}</span>
     </button>}
     {busy&&started&&!error&&<span role="status">Carregando vídeo…</span>}
     {error&&<div role="alert">Vídeo indisponível. Consulte a transcrição ou
      <button type="button" onClick={()=>{fail(false);start(false);failCC(false);reload(retry+1)}}>Tente novamente</button></div>}
    </div>
    <div className="ac-tools">
     <span>Dados simulados · Voz por IA</span>
     <button type="button" aria-pressed={cc} disabled={ccError} onClick={()=>{
       const track=player.current?.textTracks[0];
       if(track){track.mode=cc?"disabled":"showing";caption(!cc)}
     }}><Captions size={18}/>Legendas</button>
    </div>
    {ccError&&<p role="alert">Legendas indisponíveis. Consulte a transcrição.</p>}
    <div aria-live="polite"><h3>{lesson.question}</h3><p>{lesson.goal}</p></div>
    <div className="ac-actions">
     <button type="button" disabled={!index} onClick={()=>{search("");open(index-1)}}><ArrowLeft size={16}/>Anterior</button>
     <button className="ac-jump" type="button" onClick={()=>input.current?.focus()}><ListVideo size={17}/>Aulas</button>
     {index<lessons.length-1&&<button type="button" className="ac-next" onClick={()=>{search("");open(index+1)}}>Próxima<ArrowRight size={16}/></button>}
    </div>
    <details key={lesson.id}><summary>Transcrição e atalhos por trecho</summary>
     {lesson.segments.map(s=><button type="button" className="ac-line" key={s.at} onClick={()=>open(index,s.at)}><b>{stamp(s.at)}</b><span>{s.text}</span></button>)}
    </details>
    <details key={"guide"+lesson.id}><summary>Guia rápido · {lesson.title}</summary>
     <p>{sections[index][1]}</p><strong>O que conferir</strong><p>{sections[index][2]}</p>
    </details>
    {manual&&<button className="ac-manual" type="button" onClick={()=>manual(index)}><BookOpen size={17}/>Consultar Manual do NexoFlow</button>}
   </div>
   <aside aria-label="Aulas disponíveis">
    <h3>Trilha de aprendizado</h3>
    {last>=0&&last!==index&&state.times.has(last)&&<button className="ac-resume" type="button" onClick={()=>{search("");open(last,state.times.get(last))}}>Continuar {lessons[last].title} · {stamp(state.times.get(last)!)}</button>}
    <label><Search size={17}/><input type="search" aria-label="Pesquisar por assunto" value={term} ref={input} onChange={e=>search(e.target.value)} placeholder="Pesquisar por assunto"/></label>
    <div className="ac-list">
    {!found.length&&<p role="status">Nenhuma aula encontrada. <button type="button" onClick={()=>{search("");input.current?.focus()}}>Limpar pesquisa</button></p>}
    {found.map(({l,i,hit})=><button key={l.id} type="button" aria-current={index===i?"step":undefined} onClick={()=>open(i,hit?.at)}>
     <span>{state.done.has(i)?<Check size={16} aria-label="Concluída"/>:l.id}</span>
     <span><strong>{l.title}</strong>{hit&&<small>Ir para {stamp(hit.at)}</small>}</span>
     <time>{stamp(l.duration)}</time></button>)}
    </div>
    <p className="ac-note">O progresso fica nesta sessão da Academy.</p>
   </aside>
  </div>
 </section>
}

const sections = [
 ["resumo","Confira o segmento e aplique o período. Em Evolução diária, alterne entre Faturamento e Pedidos. Veja os dias de maior movimento e compare o ticket médio.","Se o dia está em andamento, compare com o mesmo horário ou espere a conclusão da leitura. Sem cobertura não significa loja fechada."],
 ["vendas","Em Vendas por dia, clique no título da coluna para ordenar. Confira a soma de produtos e frete na mesma data. Para calcular o ticket médio, divida o faturamento pelos pedidos válidos.","Um vínculo em conferência pode pertencer a um pedido já incluído. Não acrescente esse valor outra vez."],
 ["clientes","Confira quantas pessoas compraram. Compare pedidos por cliente e receita média por cliente. Use a tabela para ver a última compra no recorte.","Uma pessoa pode ter vários pedidos. A receita média por cliente e o ticket por pedido têm divisores diferentes."],
 ["pedidos-por-cliente","Em Pedidos e produtos por cliente, digite parte do nome e pressione Pesquisar. Compare referência, emissão, quantidade e valor. Limpe a pesquisa para voltar à lista.","Se não encontrar a compra, confira a data de emissão e a paginação. Nome restrito depende da permissão do perfil. Mesmo nome e valor não provam duplicidade."],
 ["produtos","Use Buscar no ranking e digite parte do produto. Confira o código e ordene por Unidades ou Receita. Para comparar com Vendas, exclua o frete.","A lista exibe até 50 produtos. Uma ausência no ranking não comprova falta de vendas. Veja se há itens incompletos."],
 ["abc","Comece pela receita por classe. A participação acumulada inclui as linhas anteriores. Clique em Consultar pares para encontrar produtos no mesmo pedido.","Sem código ou com receita em conferência, a classificação pode ficar indisponível. Confira o período e a cobertura de produtos."],
 ["anuncios","Use o mesmo período e confira o fuso da conta. Divida o investimento pelos pedidos confirmados para obter o CPA. Para o ROAS, divida a receita confirmada pelo investimento. O CAC do período divide o investimento pelos compradores distintos, inclusive os recorrentes. Na aula, os quatro pedidos são da mesma pessoa.","Não compare um índice em análise com zero. Confira o gasto e use a mesma seleção de anúncios, conta, período e revisão."],
 ["pedidos-dos-anuncios","Em Buscar por, escolha Campanha, Grupo de anúncios ou Anúncio. Preencha ID na Meta e clique em Buscar pedidos. Compare Data da conversa, Emissão do pedido, Vínculo e Receita. No PET a compra pode ocorrer até 168 horas após o clique, inclusive.","Se estiver vazio, revise o nível do ID e o dia do clique no fuso da conta. Se os dados mudaram, aplique o período novamente."],
 ["atendimentos","Confira os desfechos das conversas e a última atualização. Para analisar a demora, separe espera, primeira resposta e duração dos atendimentos humanos encerrados.","Conversa sem desfecho pode indicar que o cliente deixou de responder. Tempos ausentes não comprovam espera zero."],
 ["avaliacoes","Compare a distribuição por estrelas com o total de respostas. O CSAT é a parcela de notas 4 e 5. Em Pesquisar atendente, digite parte do nome. Em Comentários das avaliações, use Exportar comentários em XLSX se a opção estiver disponível.","Limpe a pesquisa se a tabela estiver vazia. Confira a atualização. A nota média considera todas as notas e não equivale ao percentual de satisfação."],
 ["base","Use Nome do cliente para localizar o cadastro no histórico publicado. Confira contatos vinculados, receita e última compra. O LTV exibido resume o gasto médio no histórico disponível. Em Cidades com mais contatos, pesquise a cidade.","Sem compra identificada indica que o vínculo não foi localizado. Não conclua que a pessoa nunca comprou. Para analisar só uma semana, abra Meus clientes."]
];
export function LearningCenter({page}:{page:string}) {
 const current=Math.max(0,sections.findIndex(s=>s[0]===page));
 const session=useRef(academyProgress());
 const helpTrigger=useRef<HTMLButtonElement>(null);
 const panel=useRef<HTMLDialogElement>(null);
 const [view,set]=useState("home");
 const [idx,setIndex]=useState(current);
 const [term,find]=useState("");
 function show(v:string,i=idx){
   setIndex(i);set(v);find("");
   if(panel.current)panel.current.scrollTop=0;
   requestAnimationFrame(()=>panel.current?.querySelector<HTMLElement>(".nfContent h2")?.focus({preventScroll:true}));
 }
 function start(){
  show("home",current);
  panel.current?.showModal();
 }
 const entries=sections.map(([slug,how,why],i)=>({slug,how,why,i,l:lessons[i]}))
   .filter(x=>normalize([x.l.title,x.l.question,x.how,x.why].join(" ")).includes(normalize(term.trim())));
 return <div className="nfLearn">
  <button type="button" className="nfHelp" ref={helpTrigger} onClick={start} aria-haspopup="dialog" aria-label="Ajuda do Métricas">
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M9 9a3 3 0 1 1 4 3c-1 .5-1 1-1 2M12 16v2"/></svg><span>Ajuda</span>
  </button>
  <dialog className={"nfDrawer "+view} ref={panel} aria-label="Central de aprendizagem" onKeyDown={e=>{if(e.key==="Escape"&&!e.nativeEvent.isComposing&&!document.fullscreenElement){e.preventDefault();e.currentTarget.close()}}} onClose={()=>{set("home");helpTrigger.current?.focus({preventScroll:true})}} onClick={e=>{if(e.target===e.currentTarget && e.clientX<e.currentTarget.getBoundingClientRect().left)e.currentTarget.close()}}>
   <div className="nfBar"><button type="button" onClick={()=>show("home")} disabled={view==="home"}>{view==="home"?"Ajuda do Métricas":"← Voltar à ajuda"}</button><button type="button" aria-label="Fechar ajuda" onClick={()=>panel.current?.close()}><X size={18}/></button></div>
   <div className="nfContent">
    {view==="home"&&<>
     <small>NEXOFLOW MÉTRICAS</small>
     <h2 tabIndex={-1}>Como podemos ajudar?</h2>
     <p>Você está em <strong>{lessons[current].title}</strong>. Consulte o guia ou assista à aula sem sair do relatório.</p>
     <button className="nfTile" onClick={()=>show("guide",current)}><b><BookOpen size={21}/></b><span><strong>Manual do NexoFlow</strong>Aprenda a usar os filtros, entender os indicadores e resolver dúvidas.</span></button>
     <button className="nfTile" onClick={()=>show("video",current)}><b><Play size={21}/></b><span><strong>Academy</strong>Veja a demonstração de {lessons[current].title} ou escolha outra das 11 aulas.</span></button>
     <button type="button" className="nfTile" onClick={()=>{show("guide",current);requestAnimationFrame(()=>{const help=panel.current?.querySelector<HTMLDetailsElement>(".nfContent>details:last-child");if(help){help.open=true;help.querySelector("summary")?.focus();help.scrollIntoView({block:"center"})}})}}><b><CircleHelp size={21}/></b><span><strong>Problemas comuns</strong>Carregamento, dados parciais, permissões e PDF.</span></button>
    </>}
    {view==="video"&&<Academy session={session.current} initial={idx} manual={i=>show("guide",i)}/>}
    {view==="guide"&&<>
     <small>GUIA DO MÉTRICAS · DELIVERY</small><h2 tabIndex={-1}>Manual do NexoFlow</h2>
     <p>Escolha o segmento e confira as datas antes de aplicar um período. Feche a ajuda para continuar de onde parou.</p>
     <input type="search" aria-label="Pesquisar no manual" value={term} placeholder="Pesquisar por assunto ou problema" onChange={e=>find(e.target.value)}/>
     {entries.sort((a,b)=>Number(b.i===idx)-Number(a.i===idx)).map(({i,l,how,why})=><details key={i+term+idx} open={!!term||i===idx}><summary>{l.title}</summary><strong>{l.question}</strong><p>{how}</p><strong>O que conferir</strong><p>{why}</p><button onClick={()=>show("video",i)}>Assistir à aula · {stamp(l.duration)}</button></details>)}
     {!entries.length&&<p role="status">Nenhum assunto encontrado. Tente outra palavra.</p>}
     <details open={!!term}><summary>Problemas comuns</summary><p><b>Falha ao carregar ou tempo esgotado.</b> Verifique a conexão e tente um período menor. Se persistir, informe a aba, o período e o horário ao responsável, sem dados pessoais.</p><p><b>Dados parciais.</b> Use apenas os valores confirmados. Confira a próxima atualização antes de fechar o relatório.</p><p><b>Acesso restrito.</b> Confira a conta e o segmento. Solicite ao administrador a revisão do perfil.</p><p><b>PDF.</b> Use Exportar PDF e confira o período e a seção selecionada na prévia antes de salvar.</p></details>
    </>}
   </div>
  </dialog>
 </div>
}
