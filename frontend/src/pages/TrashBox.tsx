import { useEffect, useState } from "react";
import { useQueryClient, useMutation } from "@tanstack/react-query";
import { AlertCircle, Check, RotateCcw, Search, Calendar, Filter, X, Trash2, Trash } from "lucide-react";
import { ConfirmDialog, PageHeader, LoadingRows } from "@/components/app-shell";
import { apiUrl, fetchWithCsrf } from "@/api-client";

function apiMessage(error: unknown) {
  const issue = error as { message?: string; response?: { data?: { error?: string; detail?: string } } };
  return issue?.response?.data?.error || issue?.response?.data?.detail || issue?.message || "No se pudo completar la solicitud. Intenta de nuevo.";
}

export default function TrashBox() {
  const client = useQueryClient();
  const [search, setSearch] = useState("");
  const [type, setType] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  // Estado para el modal de confirmación de eliminación permanente
  const [deleteConfirm, setDeleteConfirm] = useState<{ id: string; type: string; description: string } | null>(null);

  const fetchTrash = async () => {
    const params = new URLSearchParams();
    if (search) params.append("search", search);
    if (type) params.append("type", type);
    if (startDate) params.append("start_date", startDate);
    if (endDate) params.append("end_date", endDate);

    const res = await fetch(`${apiUrl("trashbox/")}?${params.toString()}`, {
      headers: { "Content-Type": "application/json" },
    });
    if (!res.ok) throw new Error("Error al cargar la papelera");
    return res.json();
  };

  const [trashItems, setTrashItems] = useState<any[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  const loadTrash = async () => {
    setIsLoading(true);
    try {
      const data = await fetchTrash();
      setTrashItems(data);
    } catch (e) {
      setFeedback({ type: "error", text: "Error al cargar los datos." });
    } finally {
      setIsLoading(false);
    }
  };

  const restoreMutation = useMutation({
    mutationFn: async ({ type: objType, id }: { type: string; id: string }) => {
      const res = await fetchWithCsrf(apiUrl(`trashbox/restore/${objType}/${encodeURIComponent(id)}/`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      });
      if (!res.ok) throw new Error("No se pudo restaurar el objeto");
      return res.json();
    },
    onSuccess: () => {
      loadTrash();
      setFeedback({ type: "success", text: "Objeto restaurado con éxito." });
    },
    onError: (error) => setFeedback({ type: "error", text: apiMessage(error) }),
  });

  const destroyMutation = useMutation({
    mutationFn: async ({ type: objType, id }: { type: string; id: string }) => {
      const res = await fetchWithCsrf(apiUrl(`trashbox/destroy/${objType}/${encodeURIComponent(id)}/`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.error || "No se pudo eliminar el objeto");
      }
      return res.json();
    },
    onSuccess: () => {
      loadTrash();
      setDeleteConfirm(null);
      setFeedback({ type: "success", text: "Objeto eliminado permanentemente." });
    },
    onError: (error) => {
      setDeleteConfirm(null);
      setFeedback({ type: "error", text: apiMessage(error) });
    },
  });

  useEffect(() => {
    void loadTrash();
  }, []);

  return (
    <div className="trash-page">
      <PageHeader
        eyebrow="CONTROL DE SISTEMA"
        title="Papelera Global"
        subtitle="Historial de eliminaciones y recuperación de datos."
      />

      {feedback && (
        <div className={`notice-banner ${feedback.type}`}>
          <span className="notice-icon">{feedback.type === "success" ? <Check size={17} /> : <AlertCircle size={17} />}</span>
          <span>{feedback.text}</span>
          <button onClick={() => setFeedback(null)}><X size={16} /></button>
        </div>
      )}

      <section className="filter-panel trash-filters">
        <div className="form-field">
          <label>Búsqueda</label>
          <div style={{ position: 'relative' }}>
            <Search size={16} style={{ position: 'absolute', left: '8px', top: '8px', opacity: 0.5 }} />
            <input
              style={{ paddingLeft: '32px' }}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Nombre, ID..."
            />
          </div>
        </div>
        <div className="form-field">
          <label>Tipo de Objeto</label>
          <select value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">Todos</option>
            <option value="USR">Usuarios</option>
            <option value="CAT">Categorías</option>
            <option value="PRO">Productos</option>
          </select>
        </div>
        <div className="form-field">
          <label>Desde</label>
          <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
        </div>
        <div className="form-field">
          <label>Hasta</label>
          <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
        </div>
        <div className="trash-filter-action">
          <button className="primary-button" onClick={loadTrash} disabled={isLoading}>
            {isLoading ? "Cargando..." : "Filtrar"}
          </button>
        </div>
      </section>

      <section className="users-card">
        <div className="list-heading">
          <div>
            <h2>Registros Eliminados</h2>
            <p>Cualquier objeto restaurador volverá a estar activo en su respectiva sección.</p>
          </div>
        </div>

        {isLoading ? <LoadingRows count={5} /> : trashItems.length === 0 ? (
          <div className="state-panel empty-state">
            <div className="state-icon"><Trash2 size={22} /></div>
            <h3>Papelera vacía</h3>
            <p>No hay registros eliminados que coincidan con los filtros.</p>
          </div>
        ) : (
          <div className="user-table-wrap">
            <table className="user-table">
              <thead>
                <tr>
                  <th>TIPO</th>
                  <th>DESCRIPCIÓN</th>
                  <th>ELIMINADO POR</th>
                  <th>FECHA</th>
                  <th className="actions-head">ACCIÓN</th>
                </tr>
              </thead>
              <tbody>
                {trashItems.map((item) => (
                  <tr key={item.id}>
                    <td data-label="Tipo"><span className="role-chip">{item.action.split('_')[0].toUpperCase()}</span></td>
                    <td data-label="Descripción">
                      <div><strong>{item.description}</strong></div>
                      <small style={{ opacity: 0.6 }}>ID: {item.objectId || 'N/A'}</small>
                    </td>
                    <td data-label="Eliminado por">
                      <div>{item.user}</div>
                      <small style={{ opacity: 0.6 }}>{item.role}</small>
                    </td>
                    <td data-label="Fecha">{new Date(item.createdAt).toLocaleString()}</td>
                    <td data-label="Acción"><div className="trash-row-actions">
                      <button
                        className="table-action"
                        onClick={() => {
                          const type = item.action.includes("user") ? "USR" : item.action.includes("category") ? "CAT" : "PRO";
                          if (item.objectId) {
                            restoreMutation.mutate({ id: item.objectId, type: type });
                          } else {
                            setFeedback({ type: "error", text: "No se puede restaurar: ID no encontrado." });
                          }
                        }}
                        title="Restaurar registro"
                        disabled={restoreMutation.isPending}
                      >
                        <RotateCcw size={16} />
                      </button>
                      <button
                        className="table-action delete-action"
                        onClick={() => {
                          const type = item.action.includes("user") ? "USR" : item.action.includes("category") ? "CAT" : "PRO";
                          if (item.objectId) {
                            setDeleteConfirm({ id: item.objectId, type: type, description: item.description });
                          } else {
                            setFeedback({ type: "error", text: "No se puede eliminar: ID no encontrado." });
                          }
                        }}
                        title="Eliminar permanentemente"
                      >
                        <Trash size={16} />
                      </button>
                    </div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {deleteConfirm && <ConfirmDialog
        title="Eliminar permanentemente"
        description={<>Se eliminará definitivamente <strong>{deleteConfirm.description}</strong>. Esta acción no se puede deshacer.</>}
        confirmLabel="Eliminar definitivamente"
        pendingLabel="Eliminando…"
        isPending={destroyMutation.isPending}
        onConfirm={() => destroyMutation.mutate({ id: deleteConfirm.id, type: deleteConfirm.type })}
        onCancel={() => setDeleteConfirm(null)}
      />}
    </div>
  );
}
