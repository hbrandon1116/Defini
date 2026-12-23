import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Ban, Check, ChevronDown, ChevronUp, Minus, Printer, Plus, ReceiptText, Search, ShoppingCart, Trash2, X } from "lucide-react";
import {
  getGetDashboardStatsQueryKey,
  getGetSaleQueryKey,
  getListMovementsQueryKey,
  getListProductsQueryKey,
  getListSalesQueryKey,
  apiUrl,
  fetchWithCsrf,
  useCreateSale,
  useCancelSale,
  useGetSale,
  useListProducts,
  useListSales,
} from "@/api-client";
import type { CreateSaleRequest } from "@/api-client";
import { ConfirmDialog, LoadingRows, PageHeader } from "@/components/app-shell";
import { useAuth } from "@/hooks/use-auth";

type DraftLine = { productId: string; quantity: number };
type Feedback = { type: "success" | "error"; text: string };

const money = (value: number) => new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 2 }).format(value);

function apiMessage(error: unknown) {
  const issue = error as { message?: string; data?: { error?: string } };
  return issue?.data?.error || issue?.message || "No se pudo registrar la venta.";
}

export default function Sales() {
  const salesPageSize = 200;
  const [salesOffset, setSalesOffset] = useState(0);
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const client = useQueryClient();
  const productsQuery = useListProducts({}, { request: { credentials: "include" } });
  const salesQuery = useListSales({ limit: salesPageSize, offset: salesOffset }, { request: { credentials: "include" } });
  const createSale = useCreateSale({ request: { credentials: "include" } });
  const cancelSale = useCancelSale({ request: { credentials: "include" } });
  const [lines, setLines] = useState<DraftLine[]>([]);
  const [productToAdd, setProductToAdd] = useState("");
  const [catalogSearch, setCatalogSearch] = useState("");
  const [catalogCategory, setCatalogCategory] = useState("");
  const [customer, setCustomer] = useState("");
  const [customerDocument, setCustomerDocument] = useState("");
  const [notes, setNotes] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [invoiceId, setInvoiceId] = useState<string | null>(null);
  const [saleFormOpen, setSaleFormOpen] = useState(false);
  const [cancelTarget, setCancelTarget] = useState<string | null>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [requestPending, setRequestPending] = useState(false);
  const invoiceQuery = useGetSale(invoiceId ?? "", {
    request: { credentials: "include" },
    query: { queryKey: getGetSaleQueryKey(invoiceId ?? ""), enabled: Boolean(invoiceId) },
  });

  const products = productsQuery.data ?? [];
  const sales = salesQuery.data ?? [];
  const categories = [...new Set(products.map((product) => product.categoryName).filter((category): category is string => Boolean(category)))];
  const visibleProducts = useMemo(() => {
    const query = catalogSearch.trim().toLocaleLowerCase("es");
    return products.filter((product) => product.currentStock > 0 && !product.isExpired && product.price != null && product.price > 0 &&
      (!query || product.name.toLocaleLowerCase("es").includes(query)) &&
      (!catalogCategory || product.categoryName === catalogCategory));
  }, [products, catalogSearch, catalogCategory]);
  const total = useMemo(() => lines.reduce((sum, line) => {
    const product = products.find((item) => item.id === line.productId);
    return sum + (product?.price ?? 0) * line.quantity;
  }, 0), [lines, products]);

  const addLine = (productId = productToAdd) => {
    if (!productId) return;
    const product = products.find((item) => item.id === productId);
    if (!product || product.currentStock <= 0 || product.isExpired || product.price == null || product.price <= 0) return;
    const found = lines.find((line) => line.productId === productId);
    if (found) {
      if (found.quantity + 1 > product.currentStock) {
        setFeedback({ type: "error", text: `Solo hay ${product.currentStock} ${product.unit} disponibles de ${product.name}.` });
        return;
      }
      setLines(lines.map((line) => line.productId === productId ? { ...line, quantity: line.quantity + 1 } : line));
    } else {
      setLines([...lines, { productId, quantity: Math.min(1, product.currentStock) }]);
    }
    setFeedback(null);
    setProductToAdd("");
  };

  const updateQuantity = (productId: string, quantity: number) => {
    setLines(lines.map((line) => line.productId === productId ? { ...line, quantity } : line));
  };

  const submit = () => {
    if (!customer.trim()) {
      setFeedback({ type: "error", text: "Escribe el nombre del cliente para continuar." });
      return;
    }
    if (!customerDocument.trim()) {
      setFeedback({ type: "error", text: "Escribe el documento o NIT del cliente para continuar." });
      return;
    }
    if (!lines.length || lines.some((line) => {
      const product = products.find((item) => item.id === line.productId);
      return !Number.isFinite(line.quantity) || line.quantity <= 0 || !product || line.quantity > product.currentStock;
    })) {
      setFeedback({ type: "error", text: "Revisa los productos y las cantidades. No pueden superar el stock disponible." });
      return;
    }
    const payload: CreateSaleRequest = {
      items: lines.map((line) => ({
        productId: line.productId,
        quantity: line.quantity,
        unitPrice: products.find((product) => product.id === line.productId)?.price ?? 0,
      })),
      customerInfo: customer.trim(),
      customerDocument: customerDocument.trim(),
      notes: notes.trim() || undefined,
    };
    setFeedback(null);
    createSale.mutate({ data: payload }, {
      onSuccess: (sale) => {
        setSalesOffset(0);
        void client.invalidateQueries({ queryKey: getListProductsQueryKey() });
        void client.invalidateQueries({ queryKey: getListMovementsQueryKey() });
        void client.invalidateQueries({ queryKey: getListSalesQueryKey() });
        void client.invalidateQueries({ queryKey: getGetDashboardStatsQueryKey() });
        setLines([]);
        setCustomer("");
        setCustomerDocument("");
        setNotes("");
        setInvoiceId(sale.id);
        setFeedback({ type: "success", text: `Venta ${sale.id} registrada. El stock se descontó del inventario.` });
      },
      onError: (error) => setFeedback({ type: "error", text: apiMessage(error) }),
    });
  };

  const printInvoice = () => window.print();
  const cancelRegisteredSale = (id: string) => {
    setCancelReason("");
    setCancelTarget(id);
  };

  const confirmCancelSale = () => {
    if (!cancelTarget) return;
    const id = cancelTarget;
    if (!isAdmin) {
      setRequestPending(true);
      setFeedback(null);
      void fetchWithCsrf(apiUrl("sale-cancellation-requests/"), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ saleId: id, reason: cancelReason.trim() || undefined }),
      }).then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data?.error || "No se pudo enviar la solicitud.");
        setCancelTarget(null);
        setFeedback({ type: "success", text: `Se envió a administración la solicitud para anular ${id}.` });
        await Promise.all([
          client.invalidateQueries({ queryKey: ["sale-cancellation-requests"] }),
          client.invalidateQueries({ queryKey: getListSalesQueryKey() }),
        ]);
      }).catch((error: unknown) => {
        setCancelTarget(null);
        setFeedback({ type: "error", text: error instanceof Error ? error.message : "No se pudo enviar la solicitud." });
      }).finally(() => setRequestPending(false));
      return;
    }
    cancelSale.mutate({ id }, {
      onSuccess: () => {
        void client.invalidateQueries({ queryKey: getListProductsQueryKey() });
        void client.invalidateQueries({ queryKey: getListMovementsQueryKey() });
        void client.invalidateQueries({ queryKey: getListSalesQueryKey() });
        void client.invalidateQueries({ queryKey: getGetDashboardStatsQueryKey() });
        void client.invalidateQueries({ queryKey: getGetSaleQueryKey(id) });
        setCancelTarget(null);
        setFeedback({ type: "success", text: `Venta ${id} anulada. El stock fue devuelto al inventario.` });
      },
      onError: (error) => {
        setCancelTarget(null);
        setFeedback({ type: "error", text: apiMessage(error) });
      },
    });
  };

  return (
    <div className="sales-page">
      <PageHeader eyebrow="VENTAS E INVENTARIO" title="Ventas" subtitle="Registra ventas, valida existencias y consulta o imprime facturas." action={<button className="primary-button" onClick={() => setSaleFormOpen(!saleFormOpen)} aria-expanded={saleFormOpen} aria-controls="sale-create-form">{saleFormOpen ? <><ChevronUp size={16} /> Cerrar formulario</> : <><ChevronDown size={16} /> Nueva venta</>}</button>} />

      {feedback && <div className={`notice-banner ${feedback.type}`} role={feedback.type === "error" ? "alert" : "status"}>
        <span className="notice-icon">{feedback.type === "success" ? <Check size={17} /> : <AlertCircle size={17} />}</span>
        <span>{feedback.text}</span><button onClick={() => setFeedback(null)} aria-label="Cerrar mensaje"><X size={16} /></button>
      </div>}

      {saleFormOpen && <section id="sale-create-form" className="users-card sale-create-card form-expand-panel">
        <div className="sale-workspace">
          <section className="sale-catalog" aria-label="Catálogo de productos">
            <div className="sale-panel-heading"><div><h2>Productos</h2><p>Selecciona artículos disponibles para agregarlos al carrito.</p></div><span className="count-pill">{visibleProducts.length} disponibles</span></div>
            <div className="sale-catalog-filters">
              <label className="sale-search"><Search size={16} /><input aria-label="Buscar productos" value={catalogSearch} onChange={(event) => setCatalogSearch(event.target.value)} placeholder="Buscar por nombre…" /></label>
              <select aria-label="Filtrar por tipo" value={catalogCategory} onChange={(event) => setCatalogCategory(event.target.value)}><option value="">Todos los tipos</option>{categories.map((category) => <option key={category} value={category}>{category}</option>)}</select>
            </div>
            {productsQuery.isError ? <div className="state-panel error-state"><p>No se pudieron cargar los productos.</p><button className="text-link" onClick={() => productsQuery.refetch()}>Reintentar</button></div> : visibleProducts.length === 0 ? <div className="state-panel empty-state"><h3>{productsQuery.isLoading ? "Cargando productos…" : "Sin productos disponibles"}</h3><p>Revisa el inventario o cambia los filtros.</p></div> : <div className="sale-product-grid">
              {visibleProducts.map((product) => {
                const quantity = lines.find((line) => line.productId === product.id)?.quantity ?? 0;
                return <article className={`sale-product-card ${quantity ? "selected" : ""}`} key={product.id}>
                  <div className="sale-product-top"><span className="sale-product-mark"><ShoppingCart size={15} /></span>{quantity > 0 && <span className="sale-selected-count">{quantity}</span>}</div>
                  <div className="sale-product-copy"><strong>{product.name}</strong><span>{product.categoryName || "Producto"} · {product.currentStock} {product.unit}</span></div>
                  <div className="sale-product-bottom"><strong>{money(product.price ?? 0)}</strong><button type="button" onClick={() => addLine(product.id)} aria-label={`Agregar ${product.name}`}><Plus size={16} /></button></div>
                </article>;
              })}
            </div>}
          </section>

          <aside className="sale-cart-panel" aria-label="Carrito de venta">
            <div className="sale-panel-heading sale-cart-heading"><div><h2><ShoppingCart size={17} /> Carrito <span>{lines.length}</span></h2><p>Revisa cantidades y datos de compra.</p></div><button className="text-link sale-clear-cart" onClick={() => setLines([])} disabled={!lines.length}>Limpiar</button></div>
            <div className="sale-cart-lines">
              {lines.length === 0 ? <div className="sale-cart-empty"><ShoppingCart size={22} /><strong>El carrito está vacío</strong><span>Agrega productos del catálogo para comenzar.</span></div> : lines.map((line) => {
                const product = products.find((item) => item.id === line.productId);
                if (!product) return null;
                return <article className="sale-cart-line" key={line.productId}>
                  <div className="sale-cart-line-head"><div><strong>{product.name}</strong><span>{money(product.price ?? 0)} por {product.unit}</span></div><button className="table-action delete-action" type="button" onClick={() => setLines(lines.filter((item) => item.productId !== line.productId))} aria-label={`Quitar ${product.name}`}><Trash2 size={15} /></button></div>
                  <div className="sale-cart-line-bottom"><div className="sale-quantity-control"><button type="button" onClick={() => line.quantity <= 1 ? setLines(lines.filter((item) => item.productId !== line.productId)) : updateQuantity(line.productId, line.quantity - 1)} aria-label={`Reducir ${product.name}`}><Minus size={13} /></button><input aria-label={`Cantidad de ${product.name}`} type="number" min="0.0001" max={product.currentStock} step="0.0001" value={line.quantity} onChange={(event) => updateQuantity(line.productId, Number(event.target.value))} /><button type="button" onClick={() => addLine(product.id)} aria-label={`Aumentar ${product.name}`}><Plus size={13} /></button></div><strong>{money((product.price ?? 0) * line.quantity)}</strong></div>
                  <small className="sale-stock-hint">Disponibles: {product.currentStock} {product.unit}</small>
                </article>;
              })}
            </div>
            <div className="sale-customer-fields">
              <div className="form-field"><label htmlFor="sale-customer">Nombre o razón social <span>Obligatorio</span></label><input id="sale-customer" value={customer} onChange={(event) => setCustomer(event.target.value)} placeholder="Nombre completo" maxLength={255} required aria-required="true" /></div>
              <div className="form-field"><label htmlFor="sale-customer-document">NIT o documento <span>Obligatorio</span></label><input id="sale-customer-document" value={customerDocument} onChange={(event) => setCustomerDocument(event.target.value)} placeholder="NIT o número de identificación" maxLength={30} required aria-required="true" /></div>
              <div className="form-field"><label htmlFor="sale-notes">Nota <span>Opcional</span></label><input id="sale-notes" value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="Observaciones de la venta" /></div>
            </div>
            <div className="sale-checkout"><div><span>Total de la venta</span><strong>{money(total)}</strong></div><button className="primary-button" onClick={submit} disabled={createSale.isPending || productsQuery.isLoading || !lines.length}>{createSale.isPending ? <><span className="button-spinner" /> Registrando</> : <><ReceiptText size={16} /> Cobrar</>}</button></div>
          </aside>
        </div>
      </section>}

      <section className="users-card sale-history-card">
        <div className="list-heading"><div><h2>Historial de ventas</h2><p>Consulta la venta y vuelve a imprimir su factura.</p></div><span className="count-pill">{sales.length} en esta página</span></div>
        {salesQuery.isLoading ? <LoadingRows count={4} /> : salesQuery.isError ? <div className="state-panel error-state" role="alert"><div className="state-icon"><AlertCircle size={22} /></div><h3>No fue posible cargar las ventas</h3><p>{apiMessage(salesQuery.error)}</p><button className="secondary-button" onClick={() => salesQuery.refetch()}>Reintentar</button></div> : sales.length === 0 ? <div className="state-panel empty-state"><div className="state-icon"><ReceiptText size={22} /></div><h3>Aún no hay ventas registradas</h3><p>Cuando registres una venta, aparecerá en este historial.</p></div> : <div className="user-table-wrap"><table className="inventory-table sales-history-table"><thead><tr><th>FACTURA</th><th>FECHA</th><th>CLIENTE</th><th>ESTADO</th><th>TOTAL</th><th>ACCIONES</th></tr></thead><tbody>{sales.map((sale) => <tr key={sale.id}><td data-label="Factura"><span className="username-cell product-code">{sale.id}</span></td><td data-label="Fecha">{new Date(sale.createdAt).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</td><td data-label="Cliente">{typeof sale.customerInfo === "string" ? sale.customerInfo : "—"}</td><td data-label="Estado"><span className={`sale-status ${sale.status}`}>{sale.status === "cancelada" ? "Cancelada" : "Activa"}</span></td><td data-label="Total"><strong>{money(sale.total)}</strong></td><td data-label="Acciones"><div className="row-actions"><button className="secondary-button compact-button" onClick={() => setInvoiceId(sale.id)}><Printer size={14} /> Factura</button>{sale.status === "activa" && <button className="table-action delete-action" disabled={cancelSale.isPending || requestPending} onClick={() => cancelRegisteredSale(sale.id)} title={isAdmin ? "Anular venta" : "Solicitar anulación a administración"} aria-label={`${isAdmin ? "Anular" : "Solicitar anulación de"} venta ${sale.id}`}><Ban size={15} /></button>}</div></td></tr>)}</tbody></table></div>}
        {(salesOffset > 0 || sales.length === salesPageSize) && <div className="sale-history-pagination">
          <span>Página {Math.floor(salesOffset / salesPageSize) + 1}</span>
          <div className="row-actions">
            {salesOffset > 0 && <button className="secondary-button" disabled={salesQuery.isFetching} onClick={() => setSalesOffset(Math.max(0, salesOffset - salesPageSize))}>Más recientes</button>}
            {sales.length === salesPageSize && <button className="secondary-button" disabled={salesQuery.isFetching} onClick={() => setSalesOffset(salesOffset + salesPageSize)}>Más antiguas</button>}
          </div>
        </div>}
      </section>

      {invoiceId && <div className="modal-backdrop invoice-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setInvoiceId(null); }}>
        <section className="invoice-dialog" role="dialog" aria-modal="true" aria-labelledby="invoice-title">
          <header className="invoice-actions"><h2>Factura de venta</h2><div><button className="primary-button" onClick={printInvoice}><Printer size={16} /> Imprimir</button><button className="icon-button" onClick={() => setInvoiceId(null)} aria-label="Cerrar factura"><X size={18} /></button></div></header>
          {invoiceQuery.isLoading ? <LoadingRows count={3} /> : invoiceQuery.isError || !invoiceQuery.data ? <div className="form-api-error"><AlertCircle size={16} /> No se pudo cargar la factura.</div> : <div className="invoice-print">
            <header className="invoice-brand">
              <div className="invoice-brand-lockup"><span className="invoice-logo-mark">D</span><div><strong>Distribuciones Defini S.A.S.</strong><small>NIT 11111111111 · Cali, Colombia</small></div></div>
              <div className="invoice-document-type"><span>COMPROBANTE</span><strong>Factura de venta</strong></div>
            </header>
            <div className="invoice-meta">
              <div><small>NÚMERO DE FACTURA</small><strong id="invoice-title">{invoiceQuery.data.invoiceNumber || invoiceQuery.data.id}</strong></div>
              <div><small>FECHA Y HORA</small><strong>{new Date(invoiceQuery.data.createdAt).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" })}</strong></div>
            </div>
            <div className="invoice-authorization"><span>Resolución de facturación 111111111111111</span><span>Prefijo DEF · Rango DEF-000001 a DEF-999999</span><span>Vigencia: 01 ene 2026 – 31 dic 2026</span></div>
            {invoiceQuery.data.status === "cancelada" && <div className="invoice-cancelled">VENTA ANULADA</div>}
            <section className="invoice-customer-card" aria-label="Datos del cliente">
              <small>CLIENTE</small>
              <strong>{typeof invoiceQuery.data.customerInfo === "string" && invoiceQuery.data.customerInfo.trim() ? invoiceQuery.data.customerInfo : "Consumidor final"}</strong>
              <span>NIT / documento: {invoiceQuery.data.customerDocument || "222222222222"}</span>
              {invoiceQuery.data.createdBy && <span>Atendido por {invoiceQuery.data.createdBy}</span>}
            </section>
            <section className="invoice-items-section" aria-label="Detalle de la compra">
              <div className="invoice-section-heading"><h3>Detalle de la compra</h3><span>{invoiceQuery.data.items.length} {invoiceQuery.data.items.length === 1 ? "producto" : "productos"}</span></div>
              <table className="inventory-table invoice-items-table"><thead><tr><th>PRODUCTO</th><th>CANTIDAD</th><th>PRECIO UNITARIO</th><th>IVA</th><th>SUBTOTAL</th></tr></thead><tbody>{invoiceQuery.data.items.map((item) => <tr key={item.id}><td data-label="Producto">{item.productName}</td><td data-label="Cantidad">{item.quantity} {item.unit}</td><td data-label="Precio unitario">{money(item.unitPrice)}</td><td data-label={`IVA ${item.taxRate ?? 0}%`}>{money(item.taxAmount ?? 0)}</td><td data-label="Subtotal"><strong>{money(item.subtotal)}</strong></td></tr>)}</tbody></table>
            </section>
            <div className="invoice-summary">
              {invoiceQuery.data.notes && <p className="invoice-notes"><small>NOTA</small><span>{invoiceQuery.data.notes}</span></p>}
              <div className="invoice-tax-summary"><div><span>Subtotal antes de impuestos</span><strong>{money(invoiceQuery.data.items.reduce((sum, item) => sum + item.subtotal - (item.taxAmount ?? 0), 0))}</strong></div><div><span>IVA incluido (19%)</span><strong>{money(invoiceQuery.data.items.reduce((sum, item) => sum + (item.taxAmount ?? 0), 0))}</strong></div></div>
              <div className="invoice-grand-total"><span>Total pagado</span><strong>{money(invoiceQuery.data.total)}</strong></div>
            </div>
            <footer className="invoice-thanks"><strong>Gracias por tu compra</strong><span>Conserva este comprobante para cualquier consulta.</span><small>{invoiceQuery.data.invoiceNumber || invoiceQuery.data.id}</small></footer>
          </div>}
        </section>
      </div>}

      {cancelTarget && <ConfirmDialog
        title={isAdmin ? "Anular esta venta" : "Solicitar anulación"}
        description={isAdmin ? <>La venta <strong>{cancelTarget}</strong> quedará anulada, el stock regresará al inventario y el movimiento quedará registrado.</> : <>Tu solicitud para anular <strong>{cancelTarget}</strong> se enviará a administración. El stock no cambiará hasta que sea aprobada.</>}
        confirmLabel={isAdmin ? "Anular venta" : "Enviar solicitud"}
        pendingLabel={isAdmin ? "Anulando…" : "Enviando…"}
        isPending={cancelSale.isPending || requestPending}
        onConfirm={confirmCancelSale}
        onCancel={() => setCancelTarget(null)}
      >{!isAdmin && <div className="form-field"><label htmlFor="cancellation-reason">Motivo <span>Opcional</span></label><textarea id="cancellation-reason" value={cancelReason} onChange={(event) => setCancelReason(event.target.value)} placeholder="Indica por qué solicitas anular esta venta." rows={3} /></div>}</ConfirmDialog>}
    </div>
  );
}
