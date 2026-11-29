import { useState } from "react";
import { Banknote, Boxes, ChartNoAxesColumn, Package, ReceiptText, ShoppingBag, Store } from "lucide-react";
import "./ifood.css";

export const paginasIfood = {
  geral: "Visão geral",
  vendas: "Vendas",
  pedidos: "Pedidos",
  estoque: "Estoque",
} as const;

export type PaginaIfood = keyof typeof paginasIfood;

export function paginaIfoodDoHash(hash: string): PaginaIfood {
  const pagina = hash.slice("#ifood/".length);
  return hash.startsWith("#ifood/") && Object.hasOwn(paginasIfood, pagina)
    ? pagina as PaginaIfood : "geral";
}

export function enderecoIfood(pagina: PaginaIfood) {
  return pagina === "geral" ? "/#ifood" : "/#ifood/" + pagina;
}

const redes = {
  todas: "Todas as redes",
  farma: "FarmaLíder",
  pets: "Pets Líder",
  supermercado: "Supermercado",
} as const;

const indicadores = {
  vendas: { titulo: "Vendas brutas", Icon: Banknote },
  faturamento: { titulo: "Faturamento", Icon: ReceiptText },
  pedidos: { titulo: "Pedidos", Icon: ShoppingBag },
  estoque: { titulo: "Itens com estoque baixo", Icon: Boxes },
} as const;

const categorias = {
  geral: ["vendas", "faturamento", "pedidos", "estoque"],
  vendas: ["vendas", "faturamento", "pedidos"],
  pedidos: ["pedidos"],
  estoque: ["estoque"],
} as const satisfies Record<PaginaIfood, readonly (keyof typeof indicadores)[]>;

function AreaVazia({ titulo, texto, Icon }: {
  titulo: string;
  texto: string;
  Icon: typeof ChartNoAxesColumn;
}) {
  return (
    <section className="panel ifood-panel" aria-label={titulo}>
      <h2>{titulo}</h2>
      <div className="ifood-empty">
        <span><Icon size={22} aria-hidden="true" /></span>
        <p>{texto}</p>
      </div>
    </section>
  );
}

export function Ifood({ pagina }: { pagina: PaginaIfood }) {
  const [rede, setRede] = useState<keyof typeof redes>("todas");
  return (
    <div className="ifood">
      <div className="ifood-heading">
        <div>
          <p className="ifood-kicker">Acompanhamento de lojas</p>
          <h1>{paginasIfood[pagina]}</h1>
        </div>
        <p className="ifood-status" role="status"><span aria-hidden="true" /> Aguardando conexão com o iFood</p>
      </div>

      <div className="ifood-filtros" role="group" aria-label="Rede e loja">
        <label>Rede
          <select aria-label="Rede" value={rede} onChange={(event) => setRede(event.target.value as keyof typeof redes)}>
            {Object.entries(redes).map(([id, nome]) => <option key={id} value={id}>{nome}</option>)}
          </select>
        </label>
        <label>Loja
          <select disabled aria-label="Loja"><option>Lojas ainda não vinculadas</option></select>
        </label>
      </div>

      <section className="ifood-kpis" aria-label="Indicadores iFood">
        {categorias[pagina].map((id) => {
          const { titulo, Icon } = indicadores[id];
          return (
            <article className="panel ifood-kpi" key={id}>
              <span className="ifood-kpi-icon"><Icon size={19} aria-hidden="true" /></span>
              <h2>{titulo}</h2>
              <p aria-label="Indicador aguardando dados">—</p>
            </article>
          );
        })}
      </section>

      {pagina === "geral" && (
        <div className="ifood-panels">
          <AreaVazia titulo="Evolução de vendas" texto="O gráfico será exibido após a primeira coleta de vendas." Icon={ChartNoAxesColumn} />
          <AreaVazia titulo="Lojas da rede" texto={`${redes[rede]} · aguardando vínculo das lojas.`} Icon={Store} />
        </div>
      )}
      {pagina === "vendas" && (
        <div className="ifood-panels">
          <AreaVazia titulo="Vendas e faturamento por dia" texto="Aguardando o histórico de vendas do iFood." Icon={ChartNoAxesColumn} />
          <AreaVazia titulo="Faturamento por loja" texto="Aguardando o vínculo das lojas da rede." Icon={Store} />
        </div>
      )}
      {pagina === "pedidos" && (
        <div className="ifood-panels">
          <AreaVazia titulo="Pedidos por situação" texto="O gráfico será exibido após a primeira coleta de pedidos." Icon={ChartNoAxesColumn} />
          <AreaVazia titulo="Pedidos da rede" texto="Aguardando os pedidos das lojas vinculadas." Icon={ShoppingBag} />
        </div>
      )}
      {pagina === "estoque" && (
        <div className="ifood-panels">
          <AreaVazia titulo="Estoque por loja" texto="Aguardando a primeira posição de estoque." Icon={Boxes} />
          <AreaVazia titulo="Produtos com estoque baixo" texto="Os alertas aparecem após a conexão do estoque." Icon={Package} />
        </div>
      )}
    </div>
  );
}
