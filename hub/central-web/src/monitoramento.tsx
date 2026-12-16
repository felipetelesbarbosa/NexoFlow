import { useEffect, useState, type ReactNode } from "react";
import {
  createLucideIcon, Activity, ArrowUpRight, CalendarClock, ChevronDown, CircleAlert, CircleCheck, Clock3,
  ExternalLink, History, Info, Mail, RefreshCw, Send, Server,
} from "lucide-react";
import { ambientes, type Ambiente } from "./resumo";
import "./monitoramento.css";

export const MonitorSearch = createLucideIcon("MonitorSearch", [
  ["circle", { cx: 10, cy: 10, r: 8, key: "lens" }],
  ["path", { d: "m16 16 6 6M4.8 10h2.5L9 6l2 8 1.8-4h2.4", key: "pulse" }],
]);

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
  sem_mudanca: "Sem alteração",
  falha: "Alerta de falha",
  recuperacao: "Recuperação",
  lembrete: "Lembrete",
  validado: "Validado",
  concorrente: "Outra execução em curso",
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
const calendar = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short", timeZone: "America/Belem",
});
const number = new Intl.NumberFormat("pt-BR");

type Delivery = {
  destino: string;
  estado: MailState | null;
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
          destino: m.destino === "Responsável" || m.destino === "E-Commerce" ? "E-Commerce" : m.destino === "TI" ? "TI" : `Destinatário ${i + 1}`,
          estado: label(mailStates, m.estado) ? m.estado as MailState : null,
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

const deliveryDetails = {
  aceito: { Icon: Send, description: "O provedor aceitou a solicitação de envio." },
  entregue: { Icon: CircleCheck, description: "O servidor de destino confirmou o recebimento." },
  pendente: { Icon: Clock3, description: "O recibo ainda indica processamento pendente." },
  falha: { Icon: CircleAlert, description: "O recibo registrou uma falha." },
};
type MailState = keyof typeof deliveryDetails;

function ReceiptStatus({ status }: { status: MailState | null }) {
  const Icon = status === null ? Info : deliveryDetails[status].Icon;
  return <span className="monitor-status" data-status={status ?? "ausente"}>
    <Icon size={14} aria-hidden="true" />
    {status === null ? "Sem estado comprovado" : mailStates[status]}
  </span>;
}

function Recipients({ deliveries }: { deliveries: Delivery[] }) {
  if (!deliveries.length) return <p className="monitor-muted">Sem recibos por destinatário nesta execução.</p>;
  return <ul className="monitor-recipients">{deliveries.map((d, i) => (
    <li key={i}>
      <div className="monitor-recipient-heading">
        <strong>{d.destino}</strong>
        <ReceiptStatus status={d.estado} />
      </div>
      <span className="monitor-muted">{date(d.hora)}</span>
      {d.tentativas_falhas !== null && d.tentativas_falhas > 0 &&
        <small className="monitor-muted">Tentativas anteriores com falha · {metric(d.tentativas_falhas)}</small>}
    </li>
  ))}</ul>;
}

function Disclosure({ children }: { children: ReactNode }) {
  return <summary>
    <span className="monitor-summary-label">{children}</span>
    <ChevronDown size={16} className="monitor-chevron" aria-hidden="true" />
  </summary>;
}

function Details({ run, routine, showSource = false }: { run: Run; routine: Routine; showSource?: boolean }) {
  return <details className="monitor-run">
    <Disclosure>{showSource && routine.nome + " · "}{date(run.hora)} · {run.status ?? "Sem estado registrado"}</Disclosure>
    <dl className="monitor-facts">
      <div><dt>Disparo</dt><dd>{run.modo ?? "Sem registro"}</dd></div>
      <div><dt>Resultado</dt><dd>{run.resultado ?? "Sem resultado identificado"}</dd></div>
      <div><dt>Erros acumulados no recibo</dt><dd>{metric(run.erros)}</dd></div>
      <div><dt>Envios no recibo</dt><dd>{metric(run.envios)}</dd></div>
      {run.duracao_ms !== null && <div><dt>Duração</dt><dd>{metric(run.duracao_ms)} ms</dd></div>}
    </dl>
    <Recipients deliveries={run.entregas} />
    <a className="monitor-execution-link" href={executionLink(routine, run)} target="_blank" rel="noopener noreferrer">
      Abrir execução no n8n <ExternalLink size={14} aria-hidden="true" />
    </a>
  </details>;
}

function executionLink(routine: Routine, run: Run) {
  return `https://n8n.nexoflowhub.com.br/workflow/${routine.id}/executions/${run.id}`;
}

function RoutineTime({ value, empty }: { value: number | null; empty: string }) {
  if (value === null) return <span className="monitor-muted">{empty}</span>;
  const instant = new Date(value * 1000);
  return <time dateTime={instant.toISOString()} title={date(value)}>
    <strong>{clock.format(instant)}</strong>
    <span>{calendar.format(instant)}</span>
  </time>;
}

function RoutineCard({ routine, reference }: { routine: Routine; reference: number | null }) {
  const [shown, setShown] = useState(10);
  const isInfra = routine.id.toLowerCase().startsWith("nfinfra");
  const Icon = isInfra ? Server : routine.agenda === "0 0 8,17 * * *" ? Mail : Activity;
  const latest = routine.execucoes[0];
  const failed = latest?.status === "Falha";
  const outcome = failed ? latest.status : latest?.resultado ?? latest?.status ?? "Sem resultado registrado";
  const automation = routine.ativa ? "Ativa" : routine.agenda ? "Inativa" : "Manual";
  return <article className="panel monitor-routine">
    <div className="monitor-routine-top">
      <span className="monitor-icon" data-tone={isInfra ? "infra" : "api"}><Icon size={21} aria-hidden="true" /></span>
      <span className="monitor-status" data-active={routine.ativa}>{automation}</span>
    </div>
    <div className="monitor-routine-title">
      <h3>{routine.nome}</h3>
      <p className="monitor-muted">{label(schedules, routine.agenda) ?? "Sem agenda automática"}</p>
    </div>
    <dl className="monitor-times">
      <div><dt><Clock3 size={14} aria-hidden="true" /> Última execução</dt>
        <dd><RoutineTime value={latest?.hora ?? null} empty="Sem registro" /></dd></div>
      <div><dt><CalendarClock size={14} aria-hidden="true" /> Próxima prevista</dt>
        <dd><RoutineTime value={predicted(routine, reference)} empty={routine.ativa && routine.agenda ? "Sem previsão disponível" : "Sem agenda"} /></dd></div>
    </dl>
    <div className="monitor-outcome">
      <span className="monitor-muted">Último resultado</span>
      <strong data-error={failed || latest?.resultado === results.falha}>{outcome}</strong>
    </div>
    {latest?.erros != null && latest.erros > 0 &&
      <p className="monitor-notice">Erros identificados · {metric(latest.erros)}</p>}
    {latest?.envios === 0 && <p className="monitor-muted">Sem disparo nesta rodada</p>}
    <details className="monitor-disclosure">
      <Disclosure><History size={16} aria-hidden="true" /> Histórico e detalhes ({routine.execucoes.length})</Disclosure>
      <div className="monitor-disclosure-body">
        <p className="monitor-muted">ID no n8n · <code>{routine.id}</code></p>
        {routine.consulta_entregas === false && <p>Consulta de entregas indisponível.</p>}
        {routine.execucoes.length === 0 && <p>Sem execuções disponíveis neste recorte.</p>}
        {routine.execucoes.length === 120 && <p className="monitor-muted">O histórico mostra as últimas 120 execuções.</p>}
        {routine.execucoes.slice(0, shown).map((run) => <Details key={run.id} run={run} routine={routine} />)}
        {routine.execucoes.length > shown && <button type="button" className="refresh" onClick={() => setShown(shown + 10)}>Ver mais execuções</button>}
      </div>
    </details>
  </article>;
}

export function Monitoramento({ ambiente }: { ambiente: Ambiente }) {
  const [state, setState] = useState<Snapshot | "erro" | "restrito">();
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const interval = setInterval(() => setRefresh(value => value + 1), 60_000);
    return () => clearInterval(interval);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    let current = true;
    fetch(`/api/central/v1/monitoramento?ambiente=${ambiente}`, {
      credentials: "same-origin", cache: "no-store", signal: controller.signal,
    }).then(async response => {
      if (response.status === 401 || response.status === 403 || response.redirected) {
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
  return <section className="monitoramento" aria-labelledby="monitor-title">
    <div className="monitor-page-header">
      <div>
        <div className="monitor-page-title">
          <h1 id="monitor-title">Monitoramento</h1>
          <span className="monitor-environment" data-env={ambiente}>{ambientes[ambiente]}</span>
        </div>
        <p className="monitor-page-meta">
          <span>FarmaLíder e Pets Líder</span>
          <span><Clock3 size={14} aria-hidden="true" /> {data?.atualizado != null ? `Atualizado em ${date(data.atualizado)} · Belém` : "Horário de Belém"}</span>
        </p>
      </div>
      <button type="button" className="refresh" aria-label="Atualizar" onClick={() => { setState(undefined); setRefresh(refresh + 1); }}>
        <RefreshCw size={16} aria-hidden="true" /> <span className="monitor-refresh-label">Atualizar</span>
      </button>
    </div>
    {state === undefined && <p role="status">Consultando o monitoramento…</p>}
    {state === "erro" && <p className="error-panel" role="alert">Monitoramento indisponível para este ambiente. Atualize para tentar novamente.</p>}
    {state === "restrito" && <p role="alert">Acesso ao monitoramento restrito ao Super Admin autorizado neste ambiente.</p>}
    {data && <>
      {data.atualizado === null || Date.now() / 1000 - data.atualizado > 180
        ? <p role="status" className="monitor-notice">Atualização atrasada ou sem horário. Confira os horários das execuções.</p>
        : null}
      {data.rotinas.some(routine => routine.consulta_entregas === false) &&
        <p role="status" className="monitor-notice">Consulta de entregas indisponível. Exibindo os últimos registros.</p>}
      <section className="monitor-section" aria-labelledby="monitor-routines-title">
        <h2 id="monitor-routines-title">Rotinas</h2>
        {data.rotinas.length === 0
          ? <p className="panel monitor-empty">Sem rotinas disponíveis neste recorte.</p>
          : <div className="monitor-grid">
            {data.rotinas.map(routine => <RoutineCard key={routine.id} routine={routine} reference={data.atualizado} />)}
          </div>}
      </section>
      <section className="monitor-section" aria-labelledby="monitor-mail-title">
        <h2 id="monitor-mail-title">Envios de e-mail</h2>
        <div className="panel monitor-mail">
          {latest ? <>
            <div className="monitor-mail-header">
              <span className="monitor-icon"><Mail size={21} aria-hidden="true" /></span>
              <div>
                <h3>Último recibo</h3>
                <p className="monitor-muted">{latest.routine.nome} · {date(latest.run.hora)}</p>
              </div>
              <a className="monitor-mail-link" href={executionLink(latest.routine, latest.run)} target="_blank" rel="noopener noreferrer">
                Ver execução <ArrowUpRight size={15} aria-hidden="true" />
              </a>
            </div>
            <Recipients deliveries={latest.run.entregas} />
            <div className="monitor-mail-disclosures">
              <details className="monitor-disclosure">
                <Disclosure><History size={16} aria-hidden="true" /> Histórico de disparos ({receipts.length})</Disclosure>
                <div className="monitor-disclosure-body">
                  {receipts.map(({ run, routine }) => <Details key={`${routine.id}:${run.id}`} run={run} routine={routine} showSource />)}
                </div>
              </details>
              <details className="monitor-disclosure">
                <Disclosure><Info size={16} aria-hidden="true" /> Entenda os estados</Disclosure>
                <dl className="monitor-legend">
                  {(Object.keys(deliveryDetails) as MailState[]).map(status => <div key={status}>
                    <dt><ReceiptStatus status={status} /></dt>
                    <dd>{deliveryDetails[status].description}</dd>
                  </div>)}
                </dl>
              </details>
            </div>
          </> : <p className="monitor-muted">Sem recibos de e-mail disponíveis neste ambiente.</p>}
        </div>
      </section>
    </>}
  </section>;
}
