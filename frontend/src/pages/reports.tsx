import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, ChevronDown, ChevronUp, Download, PackageSearch, ReceiptText, TrendingUp } from "lucide-react";
import {
  useGetDashboardStats,
  useListProducts,
  apiUrl,
} from "@/api-client";
import { LoadingRows, PageHeader } from "@/components/app-shell";

const money = (value: number) => new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 2 }).format(value);

function monthStart() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-01`;
}

function today() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

type PeriodSummary = { salesTotal: number; salesCount: number; movementCount: number };

function downloadReport(kind: "inventory" | "sales" | "movements", dateFrom: string, dateTo: string) {
  const params = new URLSearchParams({ kind });
  if (kind !== "inventory") {
    params.set("dateFrom", dateFrom);
    params.set("dateTo", dateTo);
  }
  const link = document.createElement("a");
  link.href = apiUrl(`reports/export/?${params.toString()}`);
  link.download = `defini-${kind}.csv`;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export default function Reports() {
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [reportOpen, setReportOpen] = useState(false);
  const statsQuery = useGetDashboardStats({ request: { credentials: "include" } });
  const productsQuery = useListProducts({}, { request: { credentials: "include" } });
  const summaryQuery = useQuery<PeriodSummary>({
    queryKey: ["reports-summary", dateFrom, dateTo],
    queryFn: async ({ signal }) => {
      const params = new URLSearchParams({ dateFrom, dateTo });
      const response = await fetch(apiUrl(`reports/summary/?${params.toString()}`), { credentials: "include", signal });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error || "No se pudo consultar el resumen del período.");
      return data as PeriodSummary;
    },
  });

  const products = productsQuery.data ?? [];
  const lowStock = products.filter((product) => product.isLowStock);
  const stats = statsQuery.data;

  return <div className="reports-page">
    <PageHeader eyebrow="SEGUIMIENTO DEL NEGOCIO" title="Resumen y reportes" subtitle="Consulta ventas, alertas y valor del inventario. Descarga los datos del período seleccionado." />

    {(statsQuery.isError || productsQuery.isError || summaryQuery.isError) && <div className="notice-banner error" role="alert"><span className="notice-icon"><AlertCircle size={17} /></span><span>Algunos datos no pudieron cargarse. Revisa la conexión o vuelve a intentar.</span></div>}

    <section className="report-metrics" aria-label="Resumen de inventario">
      <article className="report-metric"><span className="report-metric-icon"><PackageSearch size={18} /></span><div><small>PRODUCTOS ACTIVOS</small><strong>{stats?.totalProducts ?? "—"}</strong></div></article>
      <article className="report-metric"><span className="report-metric-icon warning"><AlertCircle size={18} /></span><div><small>STOCK CRÍTICO</small><strong>{stats?.lowStockProducts ?? "—"}</strong></div></article>
      <article className="report-metric"><span className="report-metric-icon"><TrendingUp size={18} /></span><div><small>VALOR DEL INVENTARIO</small><strong>{stats ? money(stats.totalValue) : "—"}</strong></div></article>
      <article className="report-metric"><span className="report-metric-icon"><ReceiptText size={18} /></span><div><small>VENTAS DE HOY</small><strong>{stats ? money(stats.totalSalesToday) : "—"}</strong><small>{stats?.totalSalesCount ?? 0} ventas activas históricas</small></div></article>
      <article className="report-metric"><span className="report-metric-icon warning"><AlertCircle size={18} /></span><div><small>PRODUCTOS POR VENCER</small><strong>{stats?.expiringProducts ?? "—"}</strong></div></article>
      <article className="report-metric"><span className="report-metric-icon"><PackageSearch size={18} /></span><div><small>MOVIMIENTOS REGISTRADOS</small><strong>{stats?.recentMovements ?? "—"}</strong></div></article>
    </section>

    <section className="users-card report-section">
      <div className="list-heading"><div><h2>Generar reportes</h2><p>Los archivos incluyen todos los registros del período seleccionado.</p></div><button className="secondary-button report-toggle" aria-expanded={reportOpen} aria-controls="report-options" onClick={() => setReportOpen(!reportOpen)}>{reportOpen ? <><ChevronUp size={16} /> Ocultar opciones</> : <><ChevronDown size={16} /> Generar reporte</>}</button></div>
      {reportOpen && <div id="report-options" className="report-expand-panel">
        <p className="report-panel-hint">Selecciona el período para ventas y movimientos. El inventario se exporta con sus datos actuales.</p>
        <div className="report-controls">
          <div className="form-field"><label htmlFor="report-date-from">Desde</label><input id="report-date-from" type="date" value={dateFrom} max={dateTo} onChange={(event) => setDateFrom(event.target.value)} /></div>
          <div className="form-field"><label htmlFor="report-date-to">Hasta</label><input id="report-date-to" type="date" value={dateTo} min={dateFrom} onChange={(event) => setDateTo(event.target.value)} /></div>
          <div className="report-actions"><button className="secondary-button" onClick={() => downloadReport("inventory", dateFrom, dateTo)}><Download size={15} /> Inventario</button><button className="secondary-button" onClick={() => downloadReport("sales", dateFrom, dateTo)}><Download size={15} /> Ventas</button><button className="secondary-button" onClick={() => downloadReport("movements", dateFrom, dateTo)}><Download size={15} /> Movimientos</button></div>
        </div>
      </div>}
      <div className="report-period-summary"><span>Ventas activas del período</span><strong>{summaryQuery.isLoading ? "Cargando…" : money(summaryQuery.data?.salesTotal ?? 0)}</strong><span>{summaryQuery.data?.salesCount ?? 0} ventas · {summaryQuery.data?.movementCount ?? 0} movimientos</span></div>
    </section>

    <section className="users-card report-section">
      <div className="list-heading"><div><h2>Productos con stock crítico</h2><p>Productos con existencia igual o inferior al mínimo configurado.</p></div><span className="count-pill">{productsQuery.isLoading ? "Cargando" : `${lowStock.length} productos`}</span></div>
      {productsQuery.isLoading ? <LoadingRows count={3} /> : productsQuery.isError ? <div className="state-panel error-state"><h3>No fue posible cargar el inventario</h3></div> : lowStock.length === 0 ? <div className="state-panel empty-state"><h3>No hay productos en stock crítico</h3><p>El inventario está por encima de los mínimos registrados.</p></div> : <div className="user-table-wrap"><table className="inventory-table report-stock-table"><thead><tr><th>CÓDIGO</th><th>PRODUCTO</th><th>TIPO</th><th>STOCK ACTUAL</th><th>STOCK MÍNIMO</th><th>PROVEEDOR</th></tr></thead><tbody>{lowStock.map((product) => <tr key={product.id}><td data-label="Código"><span className="username-cell product-code">{product.id}</span></td><td data-label="Producto">{product.name}</td><td data-label="Tipo">{product.categoryName || "—"}</td><td data-label="Stock actual"><strong className="stock-value low">{product.currentStock} {product.unit}</strong></td><td data-label="Stock mínimo">{product.minStock} {product.unit}</td><td data-label="Proveedor">{product.supplier || "—"}</td></tr>)}</tbody></table></div>}
    </section>
  </div>;
}
