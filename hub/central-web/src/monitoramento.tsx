import { useEffect, useState } from "react";
import { ExternalLink, RefreshCw } from "lucide-react";
import { ambientes, type Ambiente } from "./resumo";
import "./monitoramento.css";

const workflows = {
  producao: ["NfInfraMonitor01", "NfApiMonitorProd", "NfApiEnvio081700"],
  homologacao: ["NfInfraHmlTest01", "NfApiMonitorHml1"],
};
const schedules = {
  "30 * * * * *": "A cada minuto",
  "0 24 * * * *": "A cada hora, no minuto 24",
  "0 0 8,17 * * *": "Às 08h e 17h",
};
const mailStates = {
  aceito: "Envio aceito",
  entregue: "Entrega confirmada",
  pendente: "Pendente",
  falha: "Falha",
};
const executions = { success: "Concluída", error: "Falha", running: "Em execução", canceled: "Cancelada", waiting: "Aguardando" };
const results = {
  acumulado: "Erros acumulados",
  alerta: "Alerta registrado",
  teste: "Teste",
  hml_ok: "Ensaio concluído",
  sem_erros: "Sem erros novos",
  sem_envio: "Sem envio necessário",
  recuperado: "Recuperação",
  enviado: "Relatório gerado",
};
const formatDate = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short", timeStyle: "medium", timeZone: "America/Belem",
});
const clock = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "America/Belem",
});
const number = new Intl.NumberFormat("pt-BR");

type Delivery = {
  destino: string;
  estado: string | null;
  hora: number | null;
  tentativas_falhas: number | null;
};
type Run = {
  id: number;
  hora: number | null;
  status: string | null;
  modo: string | null;
  resultado: string | null;
  erros: number | null;
  envios: number | null;
  duracao_ms: number | null;
  entregas: Delivery[];
};
type Routine = {
  id: string;
  nome: string;
  agenda: keyof typeof schedules | null;
  ativa: boolean;
  consulta_entregas: boolean | null;
  execucoes: Run[];
};
type Snapshot = { atualizado: number | null; rotinas: Routine[] };

function asObject(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error();
  return value as Record<string, unknown>;
}

function readCount(value: unknown) {
  const n = typeof value === "string" && /^\d+$/.test(value) ? Number(value) : value;
  return typeof n === "number" && Number.isSafeInteger(n) && n >= 0 ? n : null;
}

function readDate(value: unknown) {
  const n = readCount(value);
  return n !== null && n <= 8_640_000_000_000 ? n : null;
}

function label<T extends Record<string, string>>(values: T, key: unknown) {
  return typeof key === "string" && Object.hasOwn(values, key) ? values[key as keyof T] : null;
}

function parseSnapshot(payload: unknown, ambiente: Ambiente): Snapshot {
  const data = asObject(payload);
  if (data.ambiente !== ambiente || !Array.isArray(data.rotinas)) throw new Error();
  const expectedEnv = ambiente === "producao" ? "prod" : "hml";
  const seen = new Set<string>();
  const rotinas = data.rotinas.map((raw) => {
    const r = asObject(raw);
    if (typeof r.id !== "string" || r.env !== expectedEnv || !workflows[ambiente].includes(r.id)
      || seen.has(r.id) || typeof r.nome !== "string" || typeof r.ativa !== "boolean"
      || !Array.isArray(r.execucoes)) throw new Error();
    seen.add(r.id);
    const execucoes = r.execucoes.slice(0, 120).map((rawRun) => {
      const e = asObject(rawRun);
      const id = readCount(e.id);
      if (id === null) throw new Error();
      const entregas: Delivery[] = Array.isArray(e.entregas) ? e.entregas.slice(0, 20).map((rawDelivery, i) => {
        const m = asObject(rawDelivery);
        return {
          destino: m.destino === "Responsável" || m.destino === "TI" ? m.destino : `Destinatário ${i + 1}`,
          estado: typeof m.estado === "string" && Object.hasOwn(mailStates, m.estado) ? m.estado : null,
          hora: readDate(m.hora), tentativas_falhas: readCount(m.tentativas_falhas),
        };
      }) : [];
      return {
        id, hora: readDate(e.hora), status: label(executions, e.status),
        modo: e.modo === "trigger" ? "Agendada" : e.modo === "cli" || e.modo === "manual" ? "Manual" : null,
        resultado: label(results, e.resultado),
        erros: readCount(e.erros), envios: readCount(e.envios), duracao_ms: readCount(e.duracao_ms), entregas,
      };
    });
    return {
      id: r.id, nome: r.nome,
      agenda: label(schedules, r.agenda) ? r.agenda as keyof typeof schedules : null,
      ativa: r.ativa, consulta_entregas: typeof r.consulta_entregas === "boolean" ? r.consulta_entregas : null,
      execucoes: execucoes.sort((a, b) => (b.hora ?? 0) - (a.hora ?? 0) || b.id - a.id),
    };
  });
  return { atualizado: readDate(data.atualizado), rotinas };
}

function predicted(routine: Routine, reference: number | null) {
  if (!routine.ativa || !routine.agenda || reference === null) return null;
  if (routine.agenda === "30 * * * * *") return Math.floor((reference - 30) / 60) * 60 + 90;
  const first = Math.floor(reference / 60) * 60 + 60;
  for (let i = 0; i < 1440; i++) {
    const candidate = first + i * 60;
    const hhmm = clock.format(new Date(candidate * 1000));
    if (routine.agenda === "0 24 * * * *" ? hhmm.endsWith(":24") : hhmm === "08:00" || hhmm === "17:00") return candidate;
  }
  return null;
}

const date = (value: number | null) => value === null ? "Sem registro" : formatDate.format(new Date(value * 1000));
const metric = (value: number | null) => value === null ? "Sem registro" : number.format(value);

function Recipients({ deliveries }: { deliveries: Delivery[] }) {
  if (!deliveries.length) return <p>Sem recibos por destinatário nesta execução.</p>;
  return <ul className="monitor-recipients">{deliveries.map((d, i) => (
    <li key={i}>
      <strong>{d.destino}</strong>
      <span className="monitor-status" data-status={d.estado ?? "ausente"}>{label(mailStates, d.estado) ?? "Sem estado comprovado"}</span>
      <span>{date(d.hora)}</span>
      {d.tentativas_falhas !== null && <small>Tentativas anteriores com falha · {metric(d.tentativas_falhas)}</small>}
    </li>
  ))}</ul>;
}

function Details({ run, routine }: { run: Run; routine: Routine }) {
  return <details className="monitor-run">
    <summary>{date(run.hora)} · {run.status ?? "Sem estado registrado"}</summary>
    <dl className="monitor-facts">
      <div><dt>Disparo</dt><dd>{run.modo ?? "Sem registro"}</dd></div>
      <div><dt>Resultado</dt><dd>{run.resultado ?? "Sem resultado identificado"}</dd></div>
      <div><dt>Erros acumulados no recibo</dt><dd>{metric(run.erros)}</dd></div>
      <div><dt>Envios no recibo</dt><dd>{metric(run.envios)}</dd></div>
      {run.duracao_ms !== null && <div><dt>Duração</dt><dd>{metric(run.duracao_ms)} ms</dd></div>}
    </dl>
    <Recipients deliveries={run.entregas} />
    <a href={`https://n8n.nexoflowhub.com.br/workflow/${routine.id}/executions/${run.id}`} target="_blank" rel="noopener noreferrer">
      Abrir execução no n8n <ExternalLink size={13} aria-hidden="true" />
    </a>
  </details>;
}

function RoutineCard({ routine, reference }: { routine: Routine; reference: number | null }) {
  const [shown, setShown] = useState(10);
  return <article className="panel monitor-routine">
    <h3>{routine.nome}</h3>
    <dl className="monitor-facts">
      <div><dt>Automação</dt><dd>{routine.ativa ? "Ativa" : routine.agenda ? "Inativa" : "Manual"}</dd></div>
      <div><dt>Frequência</dt><dd>{label(schedules, routine.agenda) ?? "Sem agenda registrada"}</dd></div>
      <div><dt>Última verificação</dt><dd>{date(routine.execucoes[0]?.hora ?? null)}</dd></div>
      <div><dt>Próxima prevista</dt><dd>{date(predicted(routine, reference))}</dd></div>
    </dl>
    <details>
      <summary>Detalhes técnicos e histórico ({routine.execucoes.length})</summary>
      <p>ID da rotina no n8n · <code>{routine.id}</code></p>
      {routine.consulta_entregas === false && <p>Consulta de entregas indisponível.</p>}
      {routine.execucoes.length === 0 && <p>Sem execuções disponíveis neste recorte.</p>}
      {routine.execucoes.slice(0, shown).map((run) => <Details key={run.id} run={run} routine={routine} />)}
      {routine.execucoes.length > shown && <button type="button" className="refresh" onClick={() => setShown(shown + 10)}>Ver mais execuções</button>}
    </details>
  </article>;
}

export function Monitoramento({ ambiente }: { ambiente: Ambiente }) {
  const [state, setState] = useState<Snapshot | "erro" | "restrito">();
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    let current = true;
    fetch(`/api/central/v1/monitoramento?ambiente=${ambiente}`, {
      credentials: "same-origin", cache: "no-store", signal: controller.signal,
    }).then(async response => {
      if (response.status === 403 && !response.redirected) {
        if (current) setState("restrito");
        return;
      }
      if (!response.ok || response.redirected || !response.headers.get("content-type")?.includes("application/json")) throw new Error();
      const data = parseSnapshot(await response.json(), ambiente);
      if (current) setState(data);
    }).catch(() => {
      if (current) setState("erro");
    }).finally(() => clearTimeout(timer));
    return () => { current = false; clearTimeout(timer); controller.abort(); };
  }, [ambiente, refresh]);

  const data = typeof state === "object" ? state : undefined;
  const receipts = data?.rotinas.flatMap(routine => routine.execucoes
    .filter(run => run.entregas.length > 0).map(run => ({ run, routine })))
    .sort((a, b) => (b.run.hora ?? 0) - (a.run.hora ?? 0) || b.run.id - a.run.id) ?? [];
  const latest = receipts[0];
  return <section className="monitoramento">
    <div className="title-row">
      <div>
        <h1>Monitoramento</h1>
        <p className="updated">{ambientes[ambiente]} · Horários de Belém{data?.atualizado ? ` · Atualizado em ${date(data.atualizado)}` : ""}</p>
      </div>
      <button type="button" className="refresh" onClick={() => { setState(undefined); setRefresh(refresh + 1); }}>
        <RefreshCw size={16} aria-hidden="true" /> Atualizar
      </button>
    </div>
    {state === undefined && <p role="status">Consultando o monitoramento…</p>}
    {state === "erro" && <p className="error-panel" role="alert">Monitoramento indisponível para este ambiente. Atualize para tentar novamente.</p>}
    {state === "restrito" && <p role="alert">Acesso ao monitoramento restrito ao Super Admin autorizado neste ambiente.</p>}
    {data && <>
      <section className="panel monitor-routine">
        <h2>Último recibo de e-mail</h2>
        {latest ? <>
          <p>{latest.routine.nome} · {date(latest.run.hora)}{latest.run.resultado ? ` · ${latest.run.resultado}` : ""}</p>
          <Recipients deliveries={latest.run.entregas} />
          <p>Envio aceito indica que o provedor recebeu a solicitação. Entrega confirmada indica que o servidor de destino aceitou o e-mail.</p>
          <details>
            <summary>Histórico de disparos com recibo ({receipts.length})</summary>
            {receipts.map(({ run, routine }) => <Details key={`${routine.id}:${run.id}`} run={run} routine={routine} />)}
          </details>
        </> : <p>Sem recibos de e-mail disponíveis neste ambiente.</p>}
      </section>
      <h2>Como estão as rotinas?</h2>
      {data.rotinas.length === 0 && <p>Sem rotinas disponíveis neste recorte.</p>}
      <div className="monitor-grid">
        {data.rotinas.map(routine => <RoutineCard key={routine.id} routine={routine} reference={data.atualizado} />)}
      </div>
      <p className="updated">Histórico limitado às últimas 120 verificações por rotina.</p>
    </>}
  </section>;
}
