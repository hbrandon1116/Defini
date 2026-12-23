import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Check, Clock3, X } from "lucide-react";
import { apiUrl, fetchWithCsrf, getGetDashboardStatsQueryKey, getListMovementsQueryKey, getListProductsQueryKey, getListSalesQueryKey } from "@/api-client";
import { useAuth } from "@/hooks/use-auth";

type CancellationNotice = {
  id: string;
  saleId: string;
  saleTotal: number;
  saleStatus: string;
  customerInfo: string | null;
  requestedBy: string;
  requestedAt: string | null;
  reason: string | null;
  status: "pendiente" | "aprobada" | "rechazada";
  reviewedBy: string | null;
  reviewedAt: string | null;
  reviewNote: string | null;
};

const money = (value: number) => new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 2 }).format(value);

export default function NotificationCenter() {
  const { user } = useAuth();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [workingId, setWorkingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const isAdmin = user?.role === "admin";
  const requestsQuery = useQuery<CancellationNotice[]>({
    queryKey: ["sale-cancellation-requests"],
    queryFn: async ({ signal }) => {
      const response = await fetch(apiUrl("sale-cancellation-requests/"), { credentials: "include", signal });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error || "No se pudieron cargar las notificaciones.");
      return data as CancellationNotice[];
    },
    enabled: Boolean(user),
    refetchInterval: 15000,
  });
  const requests = requestsQuery.data ?? [];
  const pendingCount = requests.filter((request) => request.status === "pendiente").length;
  const previousStatuses = useRef(new Map<string, CancellationNotice["status"]>());

  useEffect(() => {
    if (!requestsQuery.data) return;
    const previous = previousStatuses.current;
    const wasReviewed = requestsQuery.data.some((request) => previous.get(request.id) === "pendiente" && request.status !== "pendiente");
    previousStatuses.current = new Map(requestsQuery.data.map((request) => [request.id, request.status]));
    if (wasReviewed) {
      void client.invalidateQueries({ queryKey: getListProductsQueryKey() });
      void client.invalidateQueries({ queryKey: getListMovementsQueryKey() });
      void client.invalidateQueries({ queryKey: getListSalesQueryKey() });
      void client.invalidateQueries({ queryKey: getGetDashboardStatsQueryKey() });
    }
  }, [requestsQuery.data, client]);

  const reviewRequest = async (id: string, decision: "aprobada" | "rechazada") => {
    setWorkingId(id);
    setError("");
    try {
      const response = await fetchWithCsrf(apiUrl(`sale-cancellation-requests/${encodeURIComponent(id)}/review/`), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error || "No se pudo revisar la solicitud.");
      await Promise.all([
        client.invalidateQueries({ queryKey: ["sale-cancellation-requests"] }),
        client.invalidateQueries({ queryKey: getListProductsQueryKey() }),
        client.invalidateQueries({ queryKey: getListMovementsQueryKey() }),
        client.invalidateQueries({ queryKey: getListSalesQueryKey() }),
        client.invalidateQueries({ queryKey: getGetDashboardStatsQueryKey() }),
      ]);
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "No se pudo revisar la solicitud.");
    } finally {
      setWorkingId(null);
    }
  };

  if (!user) return null;

  return <div className="notification-center">
    {open && <section className="notification-panel" aria-label="Notificaciones" role="dialog" aria-modal="false">
      <header className="notification-panel-heading"><div><span className="notification-kicker">ACTIVIDAD DEL EQUIPO</span><h2>Notificaciones</h2></div><button className="icon-button" onClick={() => setOpen(false)} aria-label="Cerrar notificaciones"><X size={18} /></button></header>
      {isAdmin && <div className="notification-admin-note"><Clock3 size={15} /> Las anulaciones de empleados requieren tu revisión.</div>}
      {error && <div className="notification-error" role="alert">{error}</div>}
      {requestsQuery.isLoading ? <div className="notification-empty">Cargando notificaciones…</div> : requestsQuery.isError ? <div className="notification-empty">No se pudieron cargar. <button className="text-link" onClick={() => requestsQuery.refetch()}>Reintentar</button></div> : requests.length === 0 ? <div className="notification-empty"><Bell size={21} /><strong>Todo al día</strong><span>Las solicitudes y novedades aparecerán aquí.</span></div> : <div className="notification-list">
        {requests.map((request) => <article className={`notification-item ${request.status}`} key={request.id}>
          <div className="notification-item-top"><span className={`notification-status ${request.status}`}>{request.status}</span><time>{request.requestedAt ? new Date(request.requestedAt).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" }) : ""}</time></div>
          <strong className="notification-title">Solicitud para anular venta {request.saleId}</strong>
          <span className="notification-detail">{isAdmin ? `Solicita ${request.requestedBy}` : `Tu solicitud${request.reviewedBy ? ` · revisada por ${request.reviewedBy}` : ""}`}{request.customerInfo ? ` · ${request.customerInfo}` : ""}</span>
          <span className="notification-amount">{money(request.saleTotal)}</span>
          {request.reason && <p className="notification-reason">Motivo: {request.reason}</p>}
          {request.status !== "pendiente" && request.reviewedBy && <small className="notification-review-note">{request.status === "aprobada" ? "Aprobada" : "Rechazada"} por {request.reviewedBy}{request.reviewNote ? ` · ${request.reviewNote}` : ""}</small>}
          {isAdmin && request.status === "pendiente" && <div className="notification-actions"><button className="notification-reject" disabled={workingId === request.id} onClick={() => reviewRequest(request.id, "rechazada")}>Rechazar</button><button className="notification-approve" disabled={workingId === request.id} onClick={() => reviewRequest(request.id, "aprobada")}>{workingId === request.id ? "Guardando…" : <><Check size={14} /> Aprobar y devolver stock</>}</button></div>}
        </article>)}
      </div>}
      <footer className="notification-panel-footer"><span>Actualización automática cada 15 segundos</span><button className="text-link" onClick={() => requestsQuery.refetch()}>Actualizar</button></footer>
    </section>}
    <button className={`notification-fab ${open ? "active" : ""}`} aria-label={open ? "Cerrar notificaciones" : "Abrir notificaciones"} aria-expanded={open} onClick={() => setOpen(!open)}>
      <Bell size={20} />{pendingCount > 0 && <span className="notification-badge">{pendingCount > 99 ? "99+" : pendingCount}</span>}
    </button>
  </div>;
}
