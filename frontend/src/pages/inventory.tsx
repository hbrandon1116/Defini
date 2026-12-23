import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { z } from "zod";
import {
  AlertCircle,
  AlertTriangle,
  Boxes,
  CalendarClock,
  Check,
  Edit3,
  PackagePlus,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import {
  getListProductsQueryKey,
  useCreateProduct,
  useDeleteProduct,
  useListCategories,
  useListProducts,
  useUpdateProduct,
} from "@/api-client";
import type { CreateProductRequest, Product } from "@/api-client";
import { ConfirmDialog, LoadingRows, PageHeader } from "@/components/app-shell";
import { useAuth } from "@/hooks/use-auth";

const schema = z.object({
  name: z.string().trim().min(1, "El nombre es obligatorio."),
  description: z.string().optional(),
  categoryId: z.string().min(1, "Selecciona un tipo de producto."),
  unit: z.string().trim().min(1, "La unidad es obligatoria."),
  currentStock: z.coerce.number().finite().min(0, "La existencia no puede ser negativa."),
  minStock: z.coerce.number().finite().min(0, "El mínimo no puede ser negativo."),
  price: z.coerce.number().finite().min(0, "El precio no puede ser negativo.").optional(),
  costPrice: z.coerce.number().finite().min(0, "El costo no puede ser negativo."),
  expiryDate: z.string().optional(),
  supplier: z.string().max(255, "El proveedor no puede superar 255 caracteres.").optional(),
  receivedDate: z.string().optional(),
});

type ProductFields = z.infer<typeof schema>;
type Feedback = { type: "success" | "error"; text: string };
type ProductFilter = "all" | "low" | "expiry";

function apiMessage(error: unknown) {
  const issue = error as {
    message?: string;
    response?: { data?: { error?: string; detail?: string } };
  };
  return (
    issue?.response?.data?.error ||
    issue?.response?.data?.detail ||
    issue?.message ||
    "No se pudo completar la solicitud. Intenta de nuevo."
  );
}

function formattedDate(date: string) {
  const parsed = new Date(`${date}T00:00:00`);
  return Number.isNaN(parsed.valueOf())
    ? date
    : parsed.toLocaleDateString("es-CO");
}

function localDateInputValue() {
  const now = new Date();
  const offset = now.getTimezoneOffset() * 60_000;
  return new Date(now.getTime() - offset).toISOString().slice(0, 10);
}

function ExpiryStatus({ product }: { product: Product }) {
  if (!product.expiryDate) return <span className="expiry-muted">Sin fecha</span>;
  if (product.isExpired) {
    return <span className="expiry-badge expired"><CalendarClock size={13} /> Vencido</span>;
  }
  if (product.isExpiringSoon) {
    return <span className="expiry-badge soon"><CalendarClock size={13} /> Próximo</span>;
  }
  return <span>{formattedDate(product.expiryDate)}</span>;
}

export default function Inventory() {
  const { user } = useAuth();
  const client = useQueryClient();
  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [productFilter, setProductFilter] = useState<ProductFilter>("all");
  const [modalOpen, setModalOpen] = useState(false);
  const [editingProduct, setEditingProduct] = useState<Product | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Product | null>(null);
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  // Cargamos el inventario completo para que los contadores de alertas no cambien
  // cuando el usuario filtra la tabla.
  const productsQuery = useListProducts({}, { request: { credentials: "include" } });
  const categoriesQuery = useListCategories({ request: { credentials: "include" } });
  const createProduct = useCreateProduct({ request: { credentials: "include" } });
  const updateProduct = useUpdateProduct({ request: { credentials: "include" } });
  const deleteProduct = useDeleteProduct({ request: { credentials: "include" } });
  const form = useForm<ProductFields>({
    resolver: zodResolver(schema),
    defaultValues: {
      name: "",
      description: "",
      categoryId: "",
      unit: "unidad",
      currentStock: 0,
      minStock: 0,
      price: undefined,
      costPrice: undefined,
      expiryDate: "",
      supplier: "",
      receivedDate: localDateInputValue(),
    },
  });
  const isAdmin = user?.role === "admin";
  const products = productsQuery.data ?? [];
  const categories = categoriesQuery.data ?? [];
  const lowStockProducts = products.filter((product) => product.isLowStock);
  const expiredProducts = products.filter((product) => product.isExpired);
  const expiringSoonProducts = products.filter((product) => product.isExpiringSoon);
  const expiryAlerts = expiredProducts.length + expiringSoonProducts.length;

  const filteredProducts = useMemo(() => {
    const normalizedSearch = search.trim().toLocaleLowerCase("es");
    return products.filter((product) => {
      const matchesSearch =
        !normalizedSearch ||
        product.name.toLocaleLowerCase("es").includes(normalizedSearch) ||
        product.id.toLocaleLowerCase("es").includes(normalizedSearch);
      const matchesCategory = !categoryFilter || product.categoryId === categoryFilter;
      const matchesAlert =
        productFilter === "all" ||
        (productFilter === "low" && product.isLowStock) ||
        (productFilter === "expiry" && (product.isExpired || product.isExpiringSoon));
      return matchesSearch && matchesCategory && matchesAlert;
    });
  }, [products, search, categoryFilter, productFilter]);

  const refreshProducts = () => {
    void client.invalidateQueries({ queryKey: getListProductsQueryKey() });
  };

  const openCreate = () => {
    createProduct.reset();
    updateProduct.reset();
    setEditingProduct(null);
    setFeedback(null);
    form.reset({
      name: "",
      description: "",
      categoryId: "",
      unit: "unidad",
      currentStock: 0,
      minStock: 0,
      price: undefined,
      costPrice: undefined,
      expiryDate: "",
      supplier: "",
      receivedDate: localDateInputValue(),
    });
    setModalOpen(true);
  };

  const openEdit = (product: Product) => {
    createProduct.reset();
    updateProduct.reset();
    setEditingProduct(product);
    setFeedback(null);
    form.reset({
      name: product.name,
      description: product.description ?? "",
      categoryId: product.categoryId ?? "",
      unit: product.unit,
      currentStock: product.currentStock,
      minStock: product.minStock,
      price: product.price ?? undefined,
      costPrice: product.costPrice ?? undefined,
      expiryDate: product.expiryDate ?? "",
      supplier: product.supplier ?? "",
      receivedDate: product.receivedDate ?? "",
    });
    setModalOpen(true);
  };

  const closeModal = () => {
    if (!createProduct.isPending && !updateProduct.isPending) setModalOpen(false);
  };

  const submit = form.handleSubmit((values) => {
    const payload: CreateProductRequest = {
      name: values.name.trim(),
      description: values.description?.trim() || undefined,
      categoryId: values.categoryId,
      unit: values.unit.trim(),
      currentStock: values.currentStock,
      minStock: values.minStock,
      price: values.price ?? null,
      costPrice: values.costPrice,
      expiryDate: values.expiryDate || null,
      supplier: values.supplier?.trim() || null,
      receivedDate: values.receivedDate || null,
    };
    const callbacks = {
      onSuccess: () => {
        refreshProducts();
        setModalOpen(false);
        setFeedback({
          type: "success",
          text: editingProduct ? "Producto actualizado." : "Producto agregado al inventario.",
        });
      },
      onError: (error: unknown) => setFeedback({ type: "error", text: apiMessage(error) }),
    };
    if (editingProduct) {
      updateProduct.mutate({ id: editingProduct.id, data: payload }, callbacks);
    } else {
      createProduct.mutate({ data: payload }, callbacks);
    }
  });

  const removeProduct = (product: Product) => setDeleteTarget(product);

  const confirmRemoveProduct = () => {
    if (!deleteTarget) return;
    const product = deleteTarget;
    setFeedback(null);
    deleteProduct.mutate(
      { id: product.id },
      {
        onSuccess: () => {
          refreshProducts();
          setDeleteTarget(null);
          setFeedback({ type: "success", text: `“${product.name}” se movió a la papelera.` });
        },
        onError: (error) => {
          setDeleteTarget(null);
          setFeedback({ type: "error", text: apiMessage(error) });
        },
      },
    );
  };

  const busy = createProduct.isPending || updateProduct.isPending;

  return (
    <div className="inventory-page">
      <PageHeader
        eyebrow="CONTROL DE EXISTENCIAS"
        title="Inventario"
        subtitle="Consulta productos, stock y fechas de vencimiento."
        action={
          isAdmin ? (
            <button className="primary-button" onClick={openCreate} data-testid="button-create-product">
              <Plus size={17} /> Nuevo producto
            </button>
          ) : undefined
        }
      />

      {feedback && (
        <div className={`notice-banner ${feedback.type}`} role={feedback.type === "error" ? "alert" : "status"} data-testid="status-product-feedback">
          <span className="notice-icon">{feedback.type === "success" ? <Check size={17} /> : <AlertCircle size={17} />}</span>
          <span>{feedback.text}</span>
          <button onClick={() => setFeedback(null)} aria-label="Cerrar mensaje"><X size={16} /></button>
        </div>
      )}

      <section className="inventory-alerts" aria-label="Alertas del inventario">
        <button
          className={`inventory-alert stock-alert ${productFilter === "low" ? "selected" : ""}`}
          onClick={() => setProductFilter(productFilter === "low" ? "all" : "low")}
          aria-pressed={productFilter === "low"}
          data-testid="button-filter-low-stock"
        >
          <span className="inventory-alert-icon"><AlertTriangle size={17} /></span>
          <span><strong>{lowStockProducts.length}</strong><small>En stock crítico</small></span>
          <span className="inventory-alert-hint">Al nivel mínimo o por debajo</span>
        </button>
        <button
          className={`inventory-alert expiry-alert ${productFilter === "expiry" ? "selected" : ""}`}
          onClick={() => setProductFilter(productFilter === "expiry" ? "all" : "expiry")}
          aria-pressed={productFilter === "expiry"}
          data-testid="button-filter-expiry"
        >
          <span className="inventory-alert-icon"><CalendarClock size={17} /></span>
          <span><strong>{expiryAlerts}</strong><small>Vencidos o por vencer</small></span>
          <span className="inventory-alert-hint">{expiredProducts.length} vencidos · {expiringSoonProducts.length} próximos</span>
        </button>
      </section>

      <div className="inventory-toolbar">
        <label className="inventory-search" style={{ display: "flex", alignItems: "center", gap: 9 }}>
          <Search size={16} aria-hidden="true" />
          <input
            aria-label="Buscar producto"
            placeholder="Buscar por nombre o código…"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            data-testid="input-search-products"
            style={{ border: 0, outline: 0, minWidth: 0, flex: 1, background: "transparent", color: "inherit" }}
          />
        </label>
        <select
          className="inventory-search"
          aria-label="Filtrar por tipo"
          value={categoryFilter}
          onChange={(event) => setCategoryFilter(event.target.value)}
          data-testid="select-product-category-filter"
        >
          <option value="">Todos los tipos</option>
          {categories.map((category) => <option key={category.id} value={category.id}>{category.name}</option>)}
        </select>
        {productFilter !== "all" && (
          <button className="secondary-button inventory-clear-filter" onClick={() => setProductFilter("all")}>
            Quitar filtro
          </button>
        )}
      </div>

      {categoriesQuery.isError && (
        <div className="inline-query-error" role="alert">
          <AlertCircle size={15} /> No se pudieron cargar los tipos de producto.
          <button type="button" className="text-link" onClick={() => categoriesQuery.refetch()}>Reintentar</button>
        </div>
      )}

      <section className="users-card" aria-label="Productos" data-testid="panel-product-list">
        <div className="list-heading">
          <div><h2>Productos</h2><p>Existencias y movimientos registrados para tu equipo.</p></div>
          <span className="count-pill" data-testid="text-product-count">
            {productsQuery.isLoading ? "Cargando" : `${filteredProducts.length} ${filteredProducts.length === 1 ? "producto" : "productos"}`}
          </span>
        </div>
        {productsQuery.isLoading ? <LoadingRows count={5} /> : productsQuery.isError ? (
          <div className="state-panel error-state" role="alert" data-testid="state-products-error">
            <div className="state-icon"><AlertCircle size={22} /></div>
            <h3>No fue posible cargar el inventario</h3>
            <p>{apiMessage(productsQuery.error)}</p>
            <button className="secondary-button" onClick={() => productsQuery.refetch()} data-testid="button-retry-products">Reintentar</button>
          </div>
        ) : filteredProducts.length === 0 ? (
          <div className="state-panel empty-state" data-testid="state-products-empty">
            <div className="state-icon"><Boxes size={22} /></div>
            <h3>{products.length === 0 ? "El inventario está vacío" : "No hay coincidencias"}</h3>
            <p>{products.length === 0 ? "Los productos que registres aparecerán en esta lista." : "Prueba con otra búsqueda o quita los filtros activos."}</p>
            {isAdmin && products.length === 0 && <button className="secondary-button" onClick={openCreate}><Plus size={16} /> Agregar primer producto</button>}
          </div>
        ) : (
          <div className="user-table-wrap">
            <table className="inventory-table sprint3-inventory-table">
              <thead>
                <tr><th>CÓDIGO</th><th>PRODUCTO</th><th>TIPO</th><th>PROVEEDOR</th><th>RECEPCIÓN</th><th>STOCK</th><th>MÍNIMO</th><th>VENCIMIENTO</th><th>COSTO UNITARIO</th><th>PRECIO VENTA</th>{isAdmin && <th>ACCIONES</th>}</tr>
              </thead>
              <tbody>
                {filteredProducts.map((product) => (
                  <tr
                    key={product.id}
                    className={`${product.isExpired ? "row-expired" : product.isExpiringSoon ? "row-expiring" : ""}`}
                    data-testid={`row-product-${product.id}`}
                  >
                    <td data-label="Código"><span className="username-cell product-code">{product.id}</span></td>
                    <td data-label="Producto"><div className="inventory-product"><strong>{product.name}</strong><small>{product.description || "Sin descripción"}</small></div></td>
                    <td data-label="Tipo">{product.categoryName || "Sin tipo"}</td>
                    <td data-label="Proveedor">{product.supplier || "—"}</td>
                    <td data-label="Recepción">{product.receivedDate ? formattedDate(product.receivedDate) : "—"}</td>
                    <td data-label="Stock"><span className={`stock-value ${product.isLowStock ? "low" : ""}`}>{product.currentStock} {product.unit} {product.isLowStock && <AlertTriangle size={13} aria-label="Existencia crítica" />}</span></td>
                    <td data-label="Mínimo">{product.minStock} {product.unit}</td>
                    <td data-label="Vencimiento"><ExpiryStatus product={product} /></td>
                    <td data-label="Costo unitario">{product.costPrice == null ? "—" : new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 2 }).format(product.costPrice)}</td>
                    <td data-label="Precio venta">{product.price == null ? "—" : new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 2 }).format(product.price)}</td>
                    {isAdmin && (
                      <td data-label="Acciones">
                        <div className="row-actions">
                          <button className="table-action" onClick={() => openEdit(product)} title="Actualizar producto" aria-label={`Actualizar ${product.name}`} data-testid={`button-edit-product-${product.id}`}><Edit3 size={16} /></button>
                          <button className="table-action delete-action" onClick={() => removeProduct(product)} disabled={deleteProduct.isPending} title="Eliminar producto" aria-label={`Eliminar ${product.name}`} data-testid={`button-delete-product-${product.id}`}><Trash2 size={16} /></button>
                        </div>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {modalOpen && (
        <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) closeModal(); }}>
          <section className="user-modal" role="dialog" aria-modal="true" aria-labelledby="product-modal-title">
            <header className="modal-heading">
              <div>
                <div className="modal-kicker">{editingProduct ? "ACTUALIZAR INVENTARIO" : "ALTA DE INVENTARIO"}</div>
                <h2 id="product-modal-title">{editingProduct ? "Actualizar producto" : "Nuevo producto"}</h2>
                <p>{editingProduct ? `Editando ${editingProduct.id}` : "Completa los datos para incorporarlo a la lista."}</p>
              </div>
              <button className="icon-button modal-close" onClick={closeModal} disabled={busy} aria-label="Cerrar"><X size={19} /></button>
            </header>
            <form onSubmit={submit} noValidate>
              <div className="modal-body">
                <div className="form-field">
                  <label htmlFor="product-name">Nombre <span>*</span></label>
                  <input id="product-name" {...form.register("name")} aria-invalid={!!form.formState.errors.name} />
                  {form.formState.errors.name && <small className="field-error">{form.formState.errors.name.message}</small>}
                </div>
                <div className="form-field">
                  <label htmlFor="product-description">Descripción</label>
                  <textarea id="product-description" {...form.register("description")} />
                </div>
                <div className="inventory-form-grid">
                  <div className="form-field">
                    <label htmlFor="product-category">Tipo de producto <span>*</span></label>
                    <select id="product-category" {...form.register("categoryId")} aria-invalid={!!form.formState.errors.categoryId}>
                      <option value="">Selecciona un tipo</option>
                      {categories.map((category) => <option key={category.id} value={category.id}>{category.name}</option>)}
                    </select>
                    {form.formState.errors.categoryId && <small className="field-error">{form.formState.errors.categoryId.message}</small>}
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-unit">Unidad <span>*</span></label>
                    <input id="product-unit" {...form.register("unit")} placeholder="unidad, kg…" aria-invalid={!!form.formState.errors.unit} />
                    {form.formState.errors.unit && <small className="field-error">{form.formState.errors.unit.message}</small>}
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-current-stock">{editingProduct ? "Stock actual" : "Existencias iniciales"} <span>*</span></label>
                    <input id="product-current-stock" type="number" min="0" step="any" {...form.register("currentStock", { valueAsNumber: true })} aria-invalid={!!form.formState.errors.currentStock} />
                    {form.formState.errors.currentStock && <small className="field-error">{form.formState.errors.currentStock.message}</small>}
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-min-stock">Stock mínimo <span>*</span></label>
                    <input id="product-min-stock" type="number" min="0" step="any" {...form.register("minStock", { valueAsNumber: true })} aria-invalid={!!form.formState.errors.minStock} />
                    {form.formState.errors.minStock && <small className="field-error">{form.formState.errors.minStock.message}</small>}
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-cost-price">Costo unitario (COP) <span>*</span></label>
                    <input id="product-cost-price" type="number" min="0" step="0.01" {...form.register("costPrice", { setValueAs: (value: string) => value === "" ? undefined : Number(value) })} aria-invalid={!!form.formState.errors.costPrice} />
                    {form.formState.errors.costPrice && <small className="field-error">{form.formState.errors.costPrice.message}</small>}
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-price">Precio de venta (COP)</label>
                    <input id="product-price" type="number" min="0" step="0.01" {...form.register("price", { setValueAs: (value: string) => value === "" ? undefined : Number(value) })} aria-invalid={!!form.formState.errors.price} />
                    {form.formState.errors.price && <small className="field-error">{form.formState.errors.price.message}</small>}
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-expiry">Fecha de vencimiento</label>
                    <input id="product-expiry" type="date" {...form.register("expiryDate")} />
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-supplier">Proveedor</label>
                    <input id="product-supplier" maxLength={255} {...form.register("supplier")} placeholder="Nombre del proveedor" />
                    {form.formState.errors.supplier && <small className="field-error">{form.formState.errors.supplier.message}</small>}
                  </div>
                  <div className="form-field">
                    <label htmlFor="product-received-date">Fecha de recepción</label>
                    <input id="product-received-date" type="date" {...form.register("receivedDate")} />
                  </div>
                </div>
                {(createProduct.isError || updateProduct.isError) && (
                  <div className="form-api-error" role="alert"><AlertCircle size={16} />{apiMessage(createProduct.error || updateProduct.error)}</div>
                )}
              </div>
              <footer className="modal-footer">
                <button type="button" className="secondary-button" onClick={closeModal} disabled={busy}>Cancelar</button>
                <button className="primary-button" type="submit" disabled={busy}>
                  {busy ? <><span className="button-spinner" /> Guardando</> : <><PackagePlus size={16} /> {editingProduct ? "Guardar cambios" : "Crear producto"}</>}
                </button>
              </footer>
            </form>
          </section>
        </div>
      )}

      {deleteTarget && <ConfirmDialog
        title="Enviar producto a la papelera"
        description={<><strong>{deleteTarget.name}</strong> dejará de aparecer en el inventario. Podrás restaurarlo desde la papelera.</>}
        confirmLabel="Mover a papelera"
        pendingLabel="Moviendo…"
        isPending={deleteProduct.isPending}
        onConfirm={confirmRemoveProduct}
        onCancel={() => setDeleteTarget(null)}
      />}
    </div>
  );
}
