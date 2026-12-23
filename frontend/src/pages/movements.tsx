import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import {
  AlertCircle,
  ArrowDownToLine,
  ArrowUpFromLine,
  ChevronDown,
  ChevronUp,
  Check,
  History,
  Plus,
  X,
} from "lucide-react";
import {
  getListMovementsQueryKey,
  getListProductsQueryKey,
  useCreateMovement,
  useListMovements,
  useListProducts,
} from "@/api-client";
import type { CreateMovementRequest } from "@/api-client";
import { LoadingRows, PageHeader } from "@/components/app-shell";
import { useAuth } from "@/hooks/use-auth";

const movementSchema = z.object({
  productId: z.string().min(1, "Selecciona un producto."),
  type: z.enum(["entrada", "salida", "ajuste"]),
  quantity: z.coerce.number().finite().positive("La cantidad debe ser mayor que cero."),
  notes: z.string().optional(),
  supplier: z.string().optional(),
  receivedDate: z.string().optional(),
});

function localDateInputValue() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

type MovementFields = z.infer<typeof movementSchema>;
type Feedback = { type: "success" | "error"; text: string };

function apiMessage(error: unknown) {
  const issue = error as {
    message?: string;
    data?: { error?: string; detail?: string };
    response?: { data?: { error?: string; detail?: string } };
  };
  return (
    issue?.data?.error ||
    issue?.data?.detail ||
    issue?.response?.data?.error ||
    issue?.response?.data?.detail ||
    issue?.message ||
    "No se pudo completar el movimiento."
  );
}

function movementLabel(type: string) {
  if (type === "entrada") return "Entrada";
  if (type === "salida") return "Salida";
  return "Ajuste";
}

export default function Movements() {
  const { user } = useAuth();
  const client = useQueryClient();
  const [productIdFilter, setProductIdFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [movementOffset, setMovementOffset] = useState(0);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [movementFormOpen, setMovementFormOpen] = useState(false);
  const isAdmin = user?.role === "admin";

  useEffect(() => { setMovementOffset(0); }, [productIdFilter, typeFilter, dateFrom, dateTo]);

  const productsQuery = useListProducts({}, { request: { credentials: "include" } });
  const movementParams = useMemo(() => ({
    limit: 200,
    offset: movementOffset,
    ...(productIdFilter ? { productId: productIdFilter } : {}),
    ...(typeFilter ? { type: typeFilter as "entrada" | "salida" | "ajuste" } : {}),
    ...(dateFrom ? { dateFrom } : {}),
    ...(dateTo ? { dateTo } : {}),
  }), [productIdFilter, typeFilter, dateFrom, dateTo, movementOffset]);
  const movementsQuery = useListMovements(movementParams, { request: { credentials: "include" } });
  const createMovement = useCreateMovement({ request: { credentials: "include" } });
  const form = useForm<MovementFields>({
    resolver: zodResolver(movementSchema),
    defaultValues: { productId: "", type: "entrada", quantity: 1, notes: "", supplier: "", receivedDate: localDateInputValue() },
  });
  const products = productsQuery.data ?? [];
  const selectedProduct = products.find((product) => product.id === form.watch("productId"));

  const submit = form.handleSubmit((values) => {
    if (!isAdmin && !values.notes?.trim()) {
      form.setError("notes", { type: "required", message: "Escribe el motivo del movimiento." });
      return;
    }
    const payload: CreateMovementRequest = {
      productId: values.productId,
      type: values.type,
      quantity: values.quantity,
      notes: values.notes?.trim() || undefined,
      ...(values.type === "entrada" ? { supplier: values.supplier?.trim() || undefined, receivedDate: values.receivedDate || undefined } : {}),
    };
    setFeedback(null);
    createMovement.mutate(
      { data: payload },
      {
        onSuccess: () => {
          void client.invalidateQueries({ queryKey: getListProductsQueryKey() });
          void client.invalidateQueries({ queryKey: getListMovementsQueryKey() });
          setFeedback({ type: "success", text: "Movimiento registrado y stock actualizado." });
          setMovementOffset(0);
          form.reset({ ...values, quantity: 1, notes: "", supplier: "", receivedDate: localDateInputValue() });
        },
        onError: (error) => setFeedback({ type: "error", text: apiMessage(error) }),
      },
    );
  });

  return (
    <div className="movements-page">
      <PageHeader
        eyebrow="CONTROL DE EXISTENCIAS"
        title="Movimientos"
        subtitle="Registra entradas y salidas y consulta el historial del stock."
        action={<button className="primary-button" onClick={() => setMovementFormOpen(!movementFormOpen)} aria-expanded={movementFormOpen} aria-controls="movement-create-form">{movementFormOpen ? <><ChevronUp size={16} /> Cerrar formulario</> : <><ChevronDown size={16} /> Registrar movimiento</>}</button>}
      />

      {feedback && (
        <div className={`notice-banner ${feedback.type}`} role={feedback.type === "error" ? "alert" : "status"}>
          <span className="notice-icon">{feedback.type === "success" ? <Check size={17} /> : <AlertCircle size={17} />}</span>
          <span>{feedback.text}</span>
          <button onClick={() => setFeedback(null)} aria-label="Cerrar mensaje"><X size={16} /></button>
        </div>
      )}

      {movementFormOpen && (
        <section id="movement-create-form" className="users-card movement-create-card form-expand-panel" aria-label="Registrar movimiento">
          <div className="list-heading">
            <div><h2>Registrar movimiento</h2><p>El inventario ajusta el stock al guardar la operación.</p></div>
          </div>
          {productsQuery.isError ? (
            <div className="inline-query-error" role="alert">
              <AlertCircle size={15} /> No se pudieron cargar los productos.
              <button type="button" className="text-link" onClick={() => productsQuery.refetch()}>Reintentar</button>
            </div>
          ) : products.length === 0 && !productsQuery.isLoading ? (
            <div className="state-panel empty-state">
              <div className="state-icon"><History size={22} /></div>
              <h3>No hay productos para mover</h3>
              <p>Primero registra productos en el inventario.</p>
            </div>
          ) : (
            <form className="movement-form" onSubmit={submit} noValidate>
              <div className="movement-form-grid">
                <div className="form-field">
                  <label htmlFor="movement-product">Producto <span>*</span></label>
                  <select id="movement-product" {...form.register("productId")} aria-invalid={!!form.formState.errors.productId} disabled={productsQuery.isLoading}>
                    <option value="">Selecciona un producto</option>
                    {products.map((product) => <option key={product.id} value={product.id}>{product.id} · {product.name}</option>)}
                  </select>
                  {form.formState.errors.productId && <small className="field-error">{form.formState.errors.productId.message}</small>}
                  {selectedProduct && <small className="field-hint">Stock actual: {selectedProduct.currentStock} {selectedProduct.unit}</small>}
                </div>
                <div className="form-field">
                  <label htmlFor="movement-type">Tipo de operación <span>*</span></label>
                  <select id="movement-type" {...form.register("type")}>
                    <option value="entrada">Entrada de inventario (+)</option>
                    <option value="salida">Salida de inventario (−)</option>
                    {isAdmin && <option value="ajuste">Ajuste de stock</option>}
                  </select>
                </div>
                <div className="form-field">
                  <label htmlFor="movement-quantity">Cantidad <span>*</span></label>
                  <input id="movement-quantity" type="number" min="0.0001" step="any" {...form.register("quantity", { valueAsNumber: true })} aria-invalid={!!form.formState.errors.quantity} />
                  {form.formState.errors.quantity && <small className="field-error">{form.formState.errors.quantity.message}</small>}
                </div>
                <div className="form-field">
                  <label htmlFor="movement-notes">Nota o motivo {isAdmin ? <span>Opcional</span> : <span>*</span>}</label>
                  <input id="movement-notes" required={!isAdmin} {...form.register("notes")} aria-invalid={!!form.formState.errors.notes} placeholder="Compra, devolución, consumo…" />
                  {form.formState.errors.notes && <small className="field-error">{form.formState.errors.notes.message}</small>}
                </div>
                {form.watch("type") === "entrada" && <>
                  <div className="form-field"><label htmlFor="movement-supplier">Proveedor <span>Opcional</span></label><input id="movement-supplier" maxLength={255} {...form.register("supplier")} placeholder="Proveedor de esta recepción" /></div>
                  <div className="form-field"><label htmlFor="movement-received-date">Fecha de recepción <span>Opcional</span></label><input id="movement-received-date" type="date" {...form.register("receivedDate")} /></div>
                </>}
              </div>
              <div className="movement-form-footer">
                <span>{isAdmin ? "Los ajustes quedan registrados con el saldo anterior y el nuevo." : "El motivo es obligatorio y las salidas que superan las existencias se rechazan."}</span>
                <button className="primary-button" type="submit" disabled={createMovement.isPending || productsQuery.isLoading || products.length === 0}>
                  {createMovement.isPending ? <><span className="button-spinner" /> Guardando</> : <><Plus size={16} /> Registrar movimiento</>}
                </button>
              </div>
            </form>
          )}
        </section>
      )}
      {!isAdmin && <div className="movement-readonly-note"><AlertCircle size={15} /> Puedes registrar entradas y salidas con motivo. Los ajustes de stock requieren administración.</div>}

      <section className="filter-panel movement-filters" aria-label="Filtros de movimientos">
        <div className="form-field">
          <label htmlFor="movement-filter-product">Producto</label>
          <select id="movement-filter-product" value={productIdFilter} onChange={(event) => setProductIdFilter(event.target.value)}>
            <option value="">Todos los productos</option>
            {products.map((product) => <option key={product.id} value={product.id}>{product.id} · {product.name}</option>)}
          </select>
        </div>
        <div className="form-field">
          <label htmlFor="movement-filter-type">Tipo</label>
          <select id="movement-filter-type" value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
            <option value="">Todos los movimientos</option>
            <option value="entrada">Entradas</option>
            <option value="salida">Salidas</option>
            <option value="ajuste">Ajustes</option>
          </select>
        </div>
        <div className="form-field">
          <label htmlFor="movement-filter-from">Desde</label>
          <input id="movement-filter-from" type="date" value={dateFrom} onChange={(event) => setDateFrom(event.target.value)} />
        </div>
        <div className="form-field">
          <label htmlFor="movement-filter-to">Hasta</label>
          <input id="movement-filter-to" type="date" value={dateTo} onChange={(event) => setDateTo(event.target.value)} />
        </div>
        <div className="movement-results-count">
          {movementsQuery.isLoading ? "Cargando…" : `${movementsQuery.data?.length ?? 0} registros`}
        </div>
        <div className="movement-form-footer">
          <span>Página {Math.floor(movementOffset / 200) + 1} · {movementsQuery.data?.length ?? 0} registros</span>
          <div className="row-actions">
            <button className="secondary-button" disabled={movementOffset === 0 || movementsQuery.isFetching} onClick={() => setMovementOffset(Math.max(0, movementOffset - 200))}>Más recientes</button>
            <button className="secondary-button" disabled={(movementsQuery.data?.length ?? 0) < 200 || movementsQuery.isFetching} onClick={() => setMovementOffset(movementOffset + 200)}>Más antiguos</button>
          </div>
        </div>
      </section>

      <section className="users-card" aria-label="Historial de movimientos">
        <div className="list-heading">
          <div><h2>Historial</h2><p>Las operaciones más recientes aparecen primero.</p></div>
        </div>
        {movementsQuery.isLoading ? <LoadingRows count={4} /> : movementsQuery.isError ? (
          <div className="state-panel error-state" role="alert">
            <div className="state-icon"><AlertCircle size={22} /></div>
            <h3>No fue posible cargar los movimientos</h3>
            <p>{apiMessage(movementsQuery.error)}</p>
            <button className="secondary-button" onClick={() => movementsQuery.refetch()}>Reintentar</button>
          </div>
        ) : !movementsQuery.data?.length ? (
          <div className="state-panel empty-state">
            <div className="state-icon"><History size={22} /></div>
            <h3>Aún no hay movimientos</h3>
            <p>Cuando registres una entrada o salida, aparecerá aquí.</p>
          </div>
        ) : (
          <div className="user-table-wrap">
            <table className="inventory-table movement-table">
              <thead><tr><th>FECHA</th><th>CÓDIGO</th><th>PRODUCTO</th><th>TIPO</th><th>CANTIDAD</th><th>STOCK ANTERIOR</th><th>STOCK NUEVO</th><th>USUARIO</th><th>NOTA</th></tr></thead>
              <tbody>
                {movementsQuery.data.map((movement) => (
                  <tr key={movement.id} data-testid={`row-movement-${movement.id}`}>
                    <td data-label="Fecha">{new Date(movement.createdAt).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</td>
                    <td data-label="Código"><span className="username-cell product-code">{movement.id}</span></td>
                    <td data-label="Producto">{movement.productName}</td>
                    <td data-label="Tipo"><span className={`movement-type ${movement.type}`}>{movement.type === "entrada" ? <ArrowDownToLine size={13} /> : <ArrowUpFromLine size={13} />}{movementLabel(movement.type)}</span></td>
                    <td data-label="Cantidad" className={movement.type === "entrada" ? "movement-quantity incoming" : "movement-quantity outgoing"}>
                      {movement.type === "entrada" ? "+" : movement.type === "salida" ? "−" : ""}{movement.quantity}
                    </td>
                    <td data-label="Stock anterior">{movement.previousStock}</td>
                    <td data-label="Stock nuevo"><strong>{movement.newStock}</strong></td>
                    <td data-label="Usuario">{movement.createdBy || "—"}</td>
                    <td data-label="Nota" className="movement-notes" title={movement.notes || ""}>{movement.supplier || movement.receivedDate ? <small>{movement.supplier || "Proveedor sin registrar"} · {movement.receivedDate || "Fecha sin registrar"}<br /></small> : null}{movement.notes || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
