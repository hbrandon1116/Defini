import json
import re
import csv
import io
import logging
import bcrypt
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import ensure_csrf_cookie, get_token
from django.views.decorators.http import require_http_methods
from django.db import IntegrityError, transaction, connection
from django.utils import timezone

from .models import User, Category, Product, Movement, Sale, SaleItem, SaleCancellationRequest, AuditLog

logger = logging.getLogger(__name__)


def _f(v):
    if v is None:
        return None
    return float(v)


def _body(request):
    try:
        return json.loads(request.body) if request.body else {}
    except Exception:
        return {}


CEDULA_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{4,19}$")


def _normalize_cedula(value):
    return re.sub(r"\s+", "", str(value or "")).upper()


def _valid_cedula(value):
    return bool(CEDULA_RE.fullmatch(value))


def _generate_significant_id(model, prefix, seed=None, context=None):
    """
    Genera un ID con significado, numérico/alfanumérico, evitando colisiones.
    """
    from datetime import datetime

    # 1. Definir el núcleo del ID basado en el tipo de modelo
    if prefix == "USR":
        # Basado en los últimos 4 dígitos de la cédula y el día del año
        seed_val = str(seed)[-4:] if seed else "0000"
        context_val = datetime.now().strftime("%j") # Día del año (001-366)
    elif prefix == "CAT":
        # Basado en año y mes
        seed_val = datetime.now().strftime("%y%m")
        context_val = "00"
    elif prefix == "PRO":
        # Basado en la categoría y un código breve
        seed_val = str(seed)[:4] if seed else "0000"
        context_val = datetime.now().strftime("%m%d")
    elif prefix == "VEN":
        # Basado en fecha y hora compacta
        seed_val = datetime.now().strftime("%y%m%d")
        context_val = datetime.now().strftime("%H%M")
    else:
        # Genérico para MOV, DET, AUD
        seed_val = datetime.now().strftime("%y%m%d")
        context_val = "00"

    base_id = f"{prefix}-{seed_val}-{context_val}"

    # 2. Resolución de colisiones mediante persistencia
    counter = 1
    final_id = base_id
    while model.objects.filter(pk=final_id).exists():
        final_id = f"{base_id}-{counter:02d}"
        counter += 1

    return final_id

def _next_code(model, prefix, width):
    # Se mantiene por compatibilidad temporal, pero se recomienda usar _generate_significant_id
    return _generate_significant_id(model, prefix)


def _next_invoice_number():
    with connection.cursor() as cursor:
        cursor.execute("UPDATE invoice_sequences SET last_value = last_value + 1 WHERE id = 1")
        if cursor.rowcount == 0:
            cursor.execute("INSERT INTO invoice_sequences (id, last_value) VALUES (1, 1)")
            value = 1
        else:
            cursor.execute("SELECT last_value FROM invoice_sequences WHERE id = 1")
            value = cursor.fetchone()[0]
    return f"DEF-{value:06d}"


def _user_dict(session):
    return {
        "id": session.get("user_id"),
        "username": session.get("user_username"),
        "name": session.get("user_name"),
        "role": session.get("user_role"),
    }


def auth_required(f):
    @wraps(f)
    def wrapper(request, *args, **kwargs):
        user_id = request.session.get("user_id")
        if not user_id:
            return JsonResponse({"error": "No autenticado"}, status=401)
        try:
            user = User.objects.get(pk=user_id, is_active=True, is_deleted=False)
        except User.DoesNotExist:
            request.session.flush()
            return JsonResponse({"error": "La cuenta ya no está activa"}, status=401)
        request.session["user_username"] = user.username
        request.session["user_name"] = user.name
        request.session["user_role"] = user.role
        request.inventory_user = user
        return f(request, *args, **kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(request, *args, **kwargs):
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        return f(request, *args, **kwargs)
    return auth_required(wrapper)


def log_action(request, action, description, object_id=None):
    user_id = request.session.get("user_id")
    if not user_id:
        return
    session_key = request.session.session_key or ""

    # Para la papelera, si es una eliminación, guardamos el ID en el formato esperado: delete:ID|Descripción
    final_description = description
    if "delete" in action and object_id:
        final_description = f"delete:{object_id}|{description}"

    try:
        AuditLog(
            id=_next_code(AuditLog, "AUD", 6),
            user_id=user_id,
            username=request.session.get("user_username", ""),
            user_role=request.session.get("user_role", ""),
            action=action,
            description=final_description,
            session_key=session_key,
        ).save()
    except Exception:
        logger.exception("No se pudo guardar la auditoría %s", action)

@admin_required
def restore_any(request, object_type, pk):
    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    if request.session.get("user_role") != "admin":
        return JsonResponse({"error": "Acceso denegado"}, status=403)

    models_map = {
        "USR": User,
        "CAT": Category,
        "PRO": Product,
        "VEN": Sale,
    }

    model = models_map.get(object_type.upper())
    if not model:
        return JsonResponse({"error": "Tipo de objeto no válido"}, status=400)

    try:
        obj = model.objects.get(pk=pk)
        obj.is_deleted = False
        obj.save()
        log_action(request, "restore", f"Restauró {object_type} con ID {pk}")
        return JsonResponse({"message": f"{object_type} restaurado con éxito"})
    except model.DoesNotExist:
        return JsonResponse({"error": "Objeto no encontrado"}, status=404)
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)

@admin_required
def destroy_any(request, object_type, pk):
    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    if request.session.get("user_role") != "admin":
        return JsonResponse({"error": "Acceso denegado"}, status=403)

    models_map = {
        "USR": User,
        "CAT": Category,
        "PRO": Product,
        "VEN": Sale,
    }

    model = models_map.get(object_type.upper())
    if not model:
        return JsonResponse({"error": "Tipo de objeto no válido"}, status=400)

    try:
        obj = model.objects.get(pk=pk)
        if object_type.upper() == "PRO" and (
            Movement.objects.filter(product_id=pk).exists()
            or SaleItem.objects.filter(product_id=pk).exists()
        ):
            return JsonResponse(
                {"error": "No se puede eliminar permanentemente un producto con movimientos o ventas asociados. Déjalo en la papelera para conservar su historial."},
                status=409,
            )
        obj.delete()
        log_action(request, "permanent_delete", f"Eliminó permanentemente {object_type} con ID {pk}")
        return JsonResponse({"message": f"{object_type} eliminado definitivamente"})
    except model.DoesNotExist:
        # Si el objeto ya no existe físicamente, eliminamos el log para limpiar la papelera
        AuditLog.objects.filter(description__icontains=f"delete:{pk}|").delete()
        return JsonResponse({"message": f"El registro ya no existía y ha sido limpiado de la papelera"})
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)

@admin_required
def trash_box(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)

    # Filtros de búsqueda y fecha
    search = request.GET.get("search", "").strip()
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")
    object_type = request.GET.get("type") # 'USR', 'CAT', 'PRO'

    # Buscamos en el AuditLog las acciones de 'delete'
    # El formato de descripción en log_action es: "Marcó como eliminado la categoría 'Nombre'"
    logs = AuditLog.objects.filter(action__icontains="delete").exclude(action="permanent_delete").order_by("-created_at")

    if search:
        logs = logs.filter(description__icontains=search)
    action_by_type = {"USR": "delete_user", "CAT": "delete_category", "PRO": "delete_product"}
    if object_type:
        expected_action = action_by_type.get(object_type.upper())
        if not expected_action:
            return JsonResponse({"error": "Tipo de objeto no válido"}, status=400)
        logs = logs.filter(action=expected_action)
    if start_date:
        logs = logs.filter(created_at__date__gte=start_date)
    if end_date:
        logs = logs.filter(created_at__date__lte=end_date)

    data = []
    for log in logs:
        # Intentamos extraer el ID del objeto desde la descripción o el contexto
        # Para que sea recuperable, necesitamos que la descripción guarde el ID
        # Modificaremos log_action para que guarde el ID en la descripción: "delete:ID|Descripción"
        parts = log.description.split('|')
        object_id = parts[0].replace("delete:", "") if len(parts) > 1 else None
        desc = parts[1] if len(parts) > 1 else log.description

        data.append({
            "id": log.id,
            "objectId": object_id,
            "action": log.action,
            "description": desc,
            "user": log.username,
            "role": log.user_role,
            "createdAt": log.created_at.isoformat(),
        })

    return JsonResponse(data, safe=False)


def fmt_product(p, category_name=None):
    from datetime import date, timedelta
    current_stock = _f(p.current_stock)
    min_stock = _f(p.min_stock)
    today = date.today()
    expiry = p.expiry_date if p.expiry_date else None
    is_expired = expiry is not None and expiry < today
    is_expiring_soon = expiry is not None and not is_expired and expiry <= today + timedelta(days=7)
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "categoryId": p.category_id,
        "categoryName": category_name if category_name is not None else None,
        "unit": p.unit,
        "currentStock": current_stock,
        "minStock": min_stock,
        "price": _f(p.price),
        "costPrice": _f(p.unit_cost),
        "supplier": p.supplier,
        "receivedDate": p.received_date.isoformat() if p.received_date else None,
        "isLowStock": current_stock <= min_stock,
        "expiryDate": expiry.isoformat() if expiry else None,
        "isExpired": is_expired,
        "isExpiringSoon": is_expiring_soon,
        "createdAt": p.created_at.isoformat() if p.created_at else None,
    }


def auth_login(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    body = _body(request)
    username = body.get("username", "")
    password = body.get("password", "")
    if not username or not password:
        return JsonResponse({"error": "Usuario y contraseña requeridos"}, status=400)
    try:
        user = User.objects.get(username=username, is_active=True, is_deleted=False)
    except User.DoesNotExist:
        return JsonResponse({"error": "Credenciales inválidas"}, status=401)
    try:
        valid = bcrypt.checkpw(password.encode("utf-8"), user.password_hash.encode("utf-8"))
    except Exception:
        valid = False
    if not valid:
        return JsonResponse({"error": "Credenciales inválidas"}, status=401)
    request.session.cycle_key()
    request.session["user_id"] = user.id
    request.session["user_username"] = user.username
    request.session["user_name"] = user.name
    request.session["user_role"] = user.role
    request.session.save()
    try:
        AuditLog(
            id=_next_code(AuditLog, "AUD", 6),
            user_id=user.id,
            username=user.username,
            user_role=user.role,
            action="login",
            description=f"{user.name} inició sesión",
            session_key=request.session.session_key or "",
        ).save()
    except Exception:
        logger.exception("No se pudo guardar el evento de inicio de sesión")
    return JsonResponse({"id": user.id, "username": user.username, "name": user.name, "role": user.role})


@ensure_csrf_cookie
def auth_csrf(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    return JsonResponse({"csrfToken": get_token(request)})


def auth_logout(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    log_action(request, "logout", f"{request.session.get('user_name', '')} cerró sesión")
    request.session.flush()
    return JsonResponse({"message": "Sesión cerrada"})


@auth_required
def auth_me(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    return JsonResponse(_user_dict(request.session))


@auth_required
def categories(request):
    if request.method == "GET":
        # Filtro para manejar la papelera
        show_deleted = request.GET.get("deleted") == "true"
        if show_deleted:
            cats = Category.objects.filter(is_deleted=True).order_by("name")
        else:
            cats = Category.objects.filter(is_deleted=False).order_by("name")

        data = [
            {
                "id": c.id,
                "name": c.name,
                "description": c.description,
                "productCount": Product.objects.filter(category_id=c.id, is_deleted=False).count(),
                "createdAt": c.created_at.isoformat() if c.created_at else None,
                "isDeleted": c.is_deleted
            }
            for c in cats
        ]
        return JsonResponse(data, safe=False)
    if request.method == "POST":
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        body = _body(request)
        name = body.get("name", "").strip()
        if not name:
            return JsonResponse({"error": "El nombre es requerido"}, status=400)
        cat = Category(
            id=_next_code(Category, "CAT", 3),
            name=name,
            description=body.get("description"),
        )
        cat.save()
        log_action(request, "create_category", f"Creó categoría '{cat.name}'")
        return JsonResponse(
            {
                "id": cat.id,
                "name": cat.name,
                "description": cat.description,
                "productCount": 0,
                "createdAt": cat.created_at.isoformat() if cat.created_at else None,
            },
            status=201,
        )
    return JsonResponse({"error": "Método no permitido"}, status=405)


@auth_required
def category_restore(request, pk):
    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    if request.session.get("user_role") != "admin":
        return JsonResponse({"error": "Acceso denegado"}, status=403)

    try:
        cat = Category.objects.get(pk=pk)
        cat.is_deleted = False
        cat.save()
        log_action(request, "restore_category", f"Restauró categoría '{cat.name}'")
        return JsonResponse({"message": "Categoría restaurada con éxito"})
    except Category.DoesNotExist:
        return JsonResponse({"error": "Categoría no encontrada"}, status=404)


@auth_required
def category_detail(request, pk):
    try:
        cat = Category.objects.get(pk=pk)
    except Category.DoesNotExist:
        return JsonResponse({"error": "Categoría no encontrada"}, status=404)
    if request.method in ("PUT", "PATCH"):
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        body = _body(request)
        old_name = cat.name
        cat.name = body.get("name", cat.name)
        cat.description = body.get("description", cat.description)
        cat.save()
        log_action(request, "edit_category", f"Editó categoría '{old_name}'")
        return JsonResponse(
            {
                "id": cat.id,
                "name": cat.name,
                "description": cat.description,
                "productCount": Product.objects.filter(category_id=cat.id).count(),
                "createdAt": cat.created_at.isoformat() if cat.created_at else None,
            }
        )
    if request.method == "DELETE":
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)

        # Verificar si hay productos asociados
        if Product.objects.filter(category_id=cat.id, is_deleted=False).exists():
            return JsonResponse(
                {"error": "No se puede eliminar una categoría que contiene productos activos. Mueva los productos a otra categoría primero."},
                status=400
            )

        try:
            log_action(request, "delete_category", f"Marcó como eliminada la categoría '{cat.name}'", object_id=cat.id)
            cat.is_deleted = True
            cat.save()
            return JsonResponse({"message": "Categoría eliminada (lógica)"})
        except Exception as e:
            return JsonResponse({"error": f"Error al eliminar la categoría: {str(e)}"}, status=500)
    return JsonResponse({"error": "Método no permitido"}, status=405)


@auth_required
def products(request):
    if request.method == "GET":
        qs = Product.objects.filter(is_deleted=False).select_related("category").order_by("name")
        search = request.GET.get("search", "")
        category_id = request.GET.get("categoryId", "")
        low_stock = request.GET.get("lowStock", "")
        if search:
            qs = qs.filter(name__icontains=search)
        if category_id:
            qs = qs.filter(category_id=category_id)
        expiring = request.GET.get("expiring", "")
        result = [fmt_product(p, p.category.name if p.category else None) for p in qs]
        if low_stock == "true":
            result = [p for p in result if p["isLowStock"]]
        if expiring == "true":
            result = [p for p in result if p["isExpired"] or p["isExpiringSoon"]]
        return JsonResponse(result, safe=False)
    if request.method == "POST":
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        body = _body(request)
        name = body.get("name", "").strip()
        unit = body.get("unit", "").strip()
        if not name or not unit:
            return JsonResponse({"error": "Nombre y unidad son requeridos"}, status=400)
        try:
            current_stock = Decimal(str(body.get("currentStock", 0)))
            min_stock = Decimal(str(body.get("minStock", 0)))
            price = Decimal(str(body["price"])) if body.get("price") is not None else None
            cost_price = Decimal(str(body["costPrice"])) if body.get("costPrice") is not None else price
        except (InvalidOperation, TypeError, ValueError):
            return JsonResponse({"error": "Stock o precio no válido"}, status=400)
        if (
            not current_stock.is_finite()
            or not min_stock.is_finite()
            or current_stock < 0
            or min_stock < 0
            or (price is not None and (not price.is_finite() or price < 0))
            or (cost_price is not None and (not cost_price.is_finite() or cost_price < 0))
        ):
            return JsonResponse({"error": "Stock y precio deben ser valores no negativos"}, status=400)
        cat_id = body.get("categoryId")
        if cat_id and not Category.objects.filter(pk=cat_id, is_deleted=False).exists():
            return JsonResponse({"error": "El tipo de producto seleccionado no existe"}, status=400)
        from datetime import date as date_type
        expiry_raw = body.get("expiryDate")
        expiry = None
        if expiry_raw:
            try:
                expiry = date_type.fromisoformat(expiry_raw)
            except (TypeError, ValueError):
                return JsonResponse({"error": "La fecha de vencimiento no es válida"}, status=400)
        supplier = str(body.get("supplier") or "").strip() or None
        if supplier and len(supplier) > 255:
            return JsonResponse({"error": "El proveedor no puede superar 255 caracteres"}, status=400)
        received_raw = body.get("receivedDate")
        try:
            received_date = date_type.fromisoformat(received_raw) if received_raw else date_type.today()
        except (TypeError, ValueError):
            return JsonResponse({"error": "La fecha de recepción no es válida"}, status=400)
        p = Product(
            id=_next_code(Product, "PRO", 4),
            name=name,
            description=body.get("description"),
            unit=unit,
            current_stock=current_stock,
            min_stock=min_stock,
            price=price,
            unit_cost=cost_price,
            expiry_date=expiry,
            supplier=supplier,
            received_date=received_date,
        )
        if cat_id is not None:
            p.category_id = str(cat_id)
        p.save()
        category_name = None
        if p.category_id:
            try:
                category_name = Category.objects.get(pk=p.category_id).name
            except Category.DoesNotExist:
                pass
        log_action(request, "create_product", f"Creó producto '{p.name}'")
        return JsonResponse(fmt_product(p, category_name), status=201)
    return JsonResponse({"error": "Método no permitido"}, status=405)


@auth_required
def product_detail(request, pk):
    try:
        p = Product.objects.filter(is_deleted=False).select_related("category").get(pk=pk)
    except Product.DoesNotExist:
        return JsonResponse({"error": "Producto no encontrado"}, status=404)
    if request.method == "GET":
        return JsonResponse(fmt_product(p, p.category.name if p.category else None))
    if request.method in ("PUT", "PATCH"):
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        body = _body(request)
        old_name = p.name
        name = str(body.get("name", p.name)).strip()
        unit = str(body.get("unit", p.unit)).strip()
        if not name or not unit:
            return JsonResponse({"error": "Nombre y unidad son requeridos"}, status=400)
        p.name = name
        p.description = body.get("description", p.description)
        p.unit = unit
        try:
            if "currentStock" in body:
                p.current_stock = Decimal(str(body["currentStock"]))
            if "minStock" in body:
                p.min_stock = Decimal(str(body["minStock"]))
            if "price" in body:
                p.price = Decimal(str(body["price"])) if body["price"] is not None else None
            if "costPrice" in body:
                p.unit_cost = Decimal(str(body["costPrice"])) if body["costPrice"] is not None else None
        except (InvalidOperation, TypeError, ValueError):
            return JsonResponse({"error": "Stock o precio no válido"}, status=400)
        if (
            not p.current_stock.is_finite()
            or not p.min_stock.is_finite()
            or p.current_stock < 0
            or p.min_stock < 0
            or (p.price is not None and (not p.price.is_finite() or p.price < 0))
            or (p.unit_cost is not None and (not p.unit_cost.is_finite() or p.unit_cost < 0))
        ):
            return JsonResponse({"error": "Stock y precio deben ser valores no negativos"}, status=400)
        if "expiryDate" in body:
            from datetime import date as date_type
            expiry_raw = body["expiryDate"]
            if expiry_raw:
                try:
                    p.expiry_date = date_type.fromisoformat(expiry_raw)
                except (TypeError, ValueError):
                    return JsonResponse({"error": "La fecha de vencimiento no es válida"}, status=400)
            else:
                p.expiry_date = None
        if "supplier" in body:
            supplier = str(body.get("supplier") or "").strip() or None
            if supplier and len(supplier) > 255:
                return JsonResponse({"error": "El proveedor no puede superar 255 caracteres"}, status=400)
            p.supplier = supplier
        if "receivedDate" in body:
            from datetime import date as date_type
            received_raw = body["receivedDate"]
            if received_raw:
                try:
                    p.received_date = date_type.fromisoformat(received_raw)
                except (TypeError, ValueError):
                    return JsonResponse({"error": "La fecha de recepción no es válida"}, status=400)
            else:
                p.received_date = None
        cat_id = body.get("categoryId", "UNCHANGED")
        if cat_id != "UNCHANGED":
            if cat_id and not Category.objects.filter(pk=cat_id, is_deleted=False).exists():
                return JsonResponse({"error": "El tipo de producto seleccionado no existe"}, status=400)
            p.category_id = str(cat_id) if cat_id else None
        p.save()
        category_name = None
        if p.category_id:
            try:
                category_name = Category.objects.get(pk=p.category_id).name
            except Category.DoesNotExist:
                pass
        log_action(request, "edit_product", f"Editó producto '{old_name}'")
        return JsonResponse(fmt_product(p, category_name))
    if request.method == "DELETE":
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        log_action(request, "delete_product", f"Eliminó producto '{p.name}'", object_id=p.id)
        p.is_deleted = True
        p.save(update_fields=["is_deleted"])
        return JsonResponse({"message": "Producto enviado a la papelera"})
    return JsonResponse({"error": "Método no permitido"}, status=405)


@auth_required
def movements(request):
    if request.method == "GET":
        try:
            limit = int(request.GET.get("limit", 200))
            offset = max(0, min(int(request.GET.get("offset", 0)), 1000000))
        except (TypeError, ValueError):
            limit = 200
            offset = 0
        limit = max(1, min(limit, 500))
        qs = Movement.objects.select_related("product", "created_by").order_by("-created_at")
        product_id = request.GET.get("productId", "")
        type_filter = request.GET.get("type", "")
        date_from = request.GET.get("dateFrom", "")
        date_to = request.GET.get("dateTo", "")
        if product_id:
            qs = qs.filter(product_id=product_id)
        if type_filter:
            if type_filter not in ("entrada", "salida", "ajuste"):
                return JsonResponse({"error": "Tipo de movimiento inválido"}, status=400)
            qs = qs.filter(type=type_filter)
        try:
            if date_from:
                from datetime import date as date_type
                qs = qs.filter(created_at__date__gte=date_type.fromisoformat(date_from))
            if date_to:
                from datetime import date as date_type
                qs = qs.filter(created_at__date__lte=date_type.fromisoformat(date_to))
        except (TypeError, ValueError):
            return JsonResponse({"error": "El rango de fechas no es válido"}, status=400)
        qs = qs[offset:offset + limit]
        result = [
            {
                "id": m.id,
                "productId": m.product_id,
                "productName": m.product.name if m.product else "Producto eliminado",
                "type": m.type,
                "quantity": _f(m.quantity),
                "previousStock": _f(m.previous_stock),
                "newStock": _f(m.new_stock),
                "notes": m.notes,
                "supplier": m.supplier,
                "receivedDate": m.received_date.isoformat() if m.received_date else None,
                "createdBy": m.created_by.name if m.created_by else None,
                "createdAt": m.created_at.isoformat() if m.created_at else None,
            }
            for m in qs
        ]
        return JsonResponse(result, safe=False)
    if request.method == "POST":
        role = request.session.get("user_role")
        if role not in ("admin", "empleado"):
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        body = _body(request)
        product_id = body.get("productId")
        mov_type = body.get("type")
        quantity = body.get("quantity")
        notes = body.get("notes")
        supplier = str(body.get("supplier") or "").strip() or None
        received_raw = body.get("receivedDate")
        received_date = None
        if supplier and len(supplier) > 255:
            return JsonResponse({"error": "El proveedor no puede superar 255 caracteres"}, status=400)
        if received_raw:
            try:
                received_date = date.fromisoformat(received_raw)
            except (TypeError, ValueError):
                return JsonResponse({"error": "La fecha de recepción no es válida"}, status=400)
        user_id = request.session.get("user_id")
        if not product_id or not mov_type or quantity is None:
            return JsonResponse({"error": "Datos incompletos"}, status=400)
        try:
            qty = Decimal(str(quantity))
        except (InvalidOperation, TypeError, ValueError):
            return JsonResponse({"error": "La cantidad no es válida"}, status=400)
        if not qty.is_finite():
            return JsonResponse({"error": "La cantidad no es válida"}, status=400)
        if mov_type not in ("entrada", "salida", "ajuste"):
            return JsonResponse({"error": "Tipo de movimiento inválido"}, status=400)
        if role == "empleado" and mov_type == "ajuste":
            return JsonResponse({"error": "Solo un administrador puede ajustar el stock"}, status=403)
        if role == "empleado" and not str(notes or "").strip():
            return JsonResponse({"error": "El motivo es obligatorio para registrar movimientos"}, status=400)
        if mov_type == "ajuste":
            if qty < 0:
                return JsonResponse({"error": "El stock ajustado no puede ser negativo"}, status=400)
        elif qty <= 0:
            return JsonResponse({"error": "La cantidad debe ser mayor que cero"}, status=400)
        if qty > Decimal("99999999.9999") or qty.as_tuple().exponent < -4:
            return JsonResponse({"error": "Usa una cantidad de máximo 4 decimales"}, status=400)

        try:
            with transaction.atomic():
                product = Product.objects.select_for_update().filter(is_deleted=False).get(pk=product_id)
                previous_stock = Decimal(str(product.current_stock))
                if mov_type == "entrada":
                    new_stock = previous_stock + qty
                elif mov_type == "salida":
                    new_stock = previous_stock - qty
                    if new_stock < 0:
                        return JsonResponse({"error": "Stock insuficiente para la salida"}, status=400)
                else:
                    new_stock = qty
                if new_stock > Decimal("99999999.9999"):
                    return JsonResponse({"error": "El stock resultante supera el máximo permitido"}, status=400)

                product.current_stock = new_stock
                update_fields = ["current_stock"]
                if mov_type == "entrada":
                    if supplier:
                        product.supplier = supplier
                        update_fields.append("supplier")
                    if received_date:
                        product.received_date = received_date
                        update_fields.append("received_date")
                product.save(update_fields=update_fields)
                m = Movement(
                    id=_next_code(Movement, "MOV", 6),
                    product_id=product_id,
                    type=mov_type,
                    quantity=qty,
                    previous_stock=previous_stock,
                    new_stock=new_stock,
                    notes=notes,
                    supplier=supplier if mov_type == "entrada" else None,
                    received_date=received_date if mov_type == "entrada" else None,
                    created_by_id=user_id,
                )
                m.save()
        except Product.DoesNotExist:
            return JsonResponse({"error": "Producto no encontrado"}, status=404)

        tipo_label = {"entrada": "Entrada", "salida": "Salida", "ajuste": "Ajuste"}.get(mov_type, mov_type)
        log_action(
            request,
            "create_movement",
            f"Registró {tipo_label} de {qty} {product.unit} en '{product.name}' (Stock: {previous_stock} → {new_stock})",
        )
        user_name = request.session.get("user_name")
        return JsonResponse(
            {
                "id": m.id,
                "productId": m.product_id,
                "productName": product.name,
                "type": m.type,
                "quantity": _f(m.quantity),
                "previousStock": _f(m.previous_stock),
                "newStock": _f(m.new_stock),
                "notes": m.notes,
                "supplier": m.supplier,
                "receivedDate": m.received_date.isoformat() if m.received_date else None,
                "createdBy": user_name,
                "createdAt": m.created_at.isoformat() if m.created_at else None,
            },
            status=201,
        )
    return JsonResponse({"error": "Método no permitido"}, status=405)


@admin_required
def users(request):
    if request.method == "GET":
        us = User.objects.filter(is_deleted=False).order_by("name")
        data = [
            {
                "id": u.id,
                "cedula": u.cedula,
                "username": u.username,
                "name": u.name,
                "role": u.role,
                "isActive": u.is_active,
            }
            for u in us
        ]
        return JsonResponse(data, safe=False)
    if request.method == "POST":
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        body = _body(request)
        cedula = _normalize_cedula(body.get("id") or body.get("cedula"))
        username = body.get("username", "").strip()
        name = body.get("name", "").strip()
        password = body.get("password", "")
        role = body.get("role", "").strip()
        if not cedula or not username or not name or not password or not role:
            return JsonResponse(
                {"error": "Cédula, usuario, nombre, contraseña y rol son requeridos"},
                status=400,
            )
        if len(password) < 8:
            return JsonResponse({"error": "La contraseña debe tener al menos 8 caracteres"}, status=400)
        if not _valid_cedula(cedula):
            return JsonResponse(
                {
                    "error": (
                        "La cédula no es válida. Usa entre 5 y 20 letras, "
                        "números o guiones (ej. V-12345678)."
                    )
                },
                status=400,
            )
        if role not in ("admin", "empleado"):
            return JsonResponse({"error": "Rol inválido"}, status=400)
        if User.objects.filter(cedula=cedula).exists():
            return JsonResponse(
                {"error": "Ya existe un usuario con esa cédula"}, status=400
            )
        if User.objects.filter(username=username).exists():
            return JsonResponse({"error": "El usuario ya existe"}, status=400)
        password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        u = User(
            id=_generate_significant_id(User, "USR", seed=cedula),
            cedula=cedula,
            username=username,
            name=name,
            password_hash=password_hash,
            role=role,
            is_active=True,
        )
        u.save()
        log_action(request, "create_user", f"Creó usuario '{username}' ({role})")
        return JsonResponse(
            {"id": u.id, "cedula": u.cedula, "username": u.username, "name": u.name, "role": u.role, "isActive": u.is_active},
            status=201,
        )
    return JsonResponse({"error": "Método no permitido"}, status=405)


@admin_required
def user_detail(request, pk):
    try:
        u = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return JsonResponse({"error": "Usuario no encontrado"}, status=404)
    if request.method in ("PUT", "PATCH"):
        was_last_active_admin = (
            u.role == "admin"
            and u.is_active
            and not u.is_deleted
            and User.objects.filter(role="admin", is_active=True, is_deleted=False).count() <= 1
        )
        body = _body(request)
        # El ID es inmutable, ignoramos cualquier intento de cambiarlo

        if "cedula" in body or "id" in body:
            new_cedula = _normalize_cedula(body.get("cedula") or body.get("id"))
            if new_cedula:
                if not _valid_cedula(new_cedula):
                    return JsonResponse(
                        {"error": "La cédula no es válida."},
                        status=400,
                    )
                # Verificar que la nueva cédula no sea usada por otro usuario
                if User.objects.filter(cedula=new_cedula).exclude(pk=u.pk).exists():
                    return JsonResponse(
                        {"error": "Ya existe otro usuario con esa cédula"}, status=400
                    )
                u.cedula = new_cedula

        if "name" in body:
            u.name = body["name"]
        if "role" in body:
            if body["role"] not in ("admin", "empleado"):
                return JsonResponse({"error": "Rol inválido"}, status=400)
            u.role = body["role"]
        if "isActive" in body:
            if not isinstance(body["isActive"], bool):
                return JsonResponse({"error": "El estado de la cuenta no es válido"}, status=400)
            u.is_active = body["isActive"]
        if body.get("password"):
            if len(body["password"]) < 8:
                return JsonResponse({"error": "La contraseña debe tener al menos 8 caracteres"}, status=400)
            u.password_hash = bcrypt.hashpw(
                body["password"].encode("utf-8"), bcrypt.gensalt()
            ).decode("utf-8")
        if was_last_active_admin and (u.role != "admin" or not u.is_active):
            return JsonResponse({"error": "Debe quedar al menos un administrador activo"}, status=409)
        u.save()
        log_action(request, "edit_user", f"Editó usuario '{u.username}'")
        return JsonResponse(
            {"id": u.id, "cedula": u.cedula, "username": u.username, "name": u.name, "role": u.role, "isActive": u.is_active}
        )
    if request.method == "DELETE":
        if request.session.get("user_role") != "admin":
            return JsonResponse({"error": "Acceso denegado"}, status=403)
        if u.id == request.session.get("user_id"):
            return JsonResponse({"error": "No puedes eliminar la cuenta con la que tienes la sesión abierta"}, status=400)
        if u.role == "admin" and u.is_active and User.objects.filter(role="admin", is_active=True, is_deleted=False).count() <= 1:
            return JsonResponse({"error": "Debe quedar al menos un administrador activo"}, status=409)
        log_action(request, "delete_user", f"Marcó como eliminado al usuario '{u.username}'", object_id=u.id)
        u.is_deleted = True
        u.is_active = False
        u.save()
        return JsonResponse({"message": "Usuario eliminado (lógica)"})
    return JsonResponse({"error": "Método no permitido"}, status=405)


@auth_required
def sales(request):
    if request.method == "GET":
        qs = Sale.objects.select_related("created_by").order_by("-created_at")
        if request.session.get("user_role") != "admin":
            qs = qs.filter(created_by_id=request.session.get("user_id"))
        date_from = request.GET.get("dateFrom", "")
        date_to = request.GET.get("dateTo", "")
        status = request.GET.get("status", "")
        try:
            from datetime import date as date_type
            if date_from:
                qs = qs.filter(created_at__date__gte=date_type.fromisoformat(date_from))
            if date_to:
                qs = qs.filter(created_at__date__lte=date_type.fromisoformat(date_to))
        except (TypeError, ValueError):
            return JsonResponse({"error": "El rango de fechas no es válido"}, status=400)
        if status in ("activa", "cancelada"):
            qs = qs.filter(status=status)
        try:
            limit = max(1, min(int(request.GET.get("limit", 200)), 500))
            offset = max(0, min(int(request.GET.get("offset", 0)), 1000000))
        except (TypeError, ValueError):
            limit = 200
            offset = 0
        qs = qs[offset:offset + limit]
        data = []
        for s in qs:
            ci = s.customer_info
            if s.customer_info:
                try:
                    decoded = json.loads(s.customer_info)
                    if isinstance(decoded, str):
                        ci = decoded
                except Exception:
                    pass
            data.append({
                "id": s.id,
                "invoiceNumber": s.invoice_number or s.id,
                "total": _f(s.total),
                "notes": s.notes,
                "customerInfo": ci,
                "customerDocument": s.customer_document,
                "status": s.status,
                "createdBy": s.created_by.name if s.created_by else None,
                "createdAt": s.created_at.isoformat() if s.created_at else None,
            })
        return JsonResponse(data, safe=False)
    if request.method == "POST":
        body = _body(request)
        items = body.get("items", [])
        notes = body.get("notes")
        customer_info = body.get("customerInfo")
        customer_document = str(body.get("customerDocument") or "").strip()
        user_id = request.session.get("user_id")
        if not isinstance(customer_info, str) or not customer_info.strip():
            return JsonResponse({"error": "El nombre del cliente es obligatorio"}, status=400)
        customer_info = customer_info.strip()
        if not customer_document:
            return JsonResponse({"error": "El documento o NIT del cliente es obligatorio"}, status=400)
        if len(customer_document) > 30:
            return JsonResponse({"error": "El documento del cliente no puede superar 30 caracteres"}, status=400)
        if not items:
            return JsonResponse({"error": "La venta debe tener al menos un producto"}, status=400)
        with transaction.atomic():
            total = Decimal("0")
            sale_items_data = []
            quantities = {}
            for item in items:
                pid = item.get("productId")
                try:
                    qty = Decimal(str(item.get("quantity", 0)))
                except (InvalidOperation, TypeError, ValueError):
                    return JsonResponse({"error": "La cantidad de cada producto no es válida"}, status=400)
                if not qty.is_finite() or qty <= 0 or qty.as_tuple().exponent < -4:
                    return JsonResponse({"error": "Cada cantidad debe ser positiva y tener máximo 4 decimales"}, status=400)
                quantities[pid] = quantities.get(pid, Decimal("0")) + qty
            for pid, qty in quantities.items():
                try:
                    product = Product.objects.select_for_update().get(pk=pid, is_deleted=False)
                except Product.DoesNotExist:
                    return JsonResponse({"error": f"Producto {pid} no encontrado"}, status=404)
                if product.expiry_date is not None and product.expiry_date < date.today():
                    return JsonResponse({"error": f"No se puede vender {product.name}: el producto está vencido"}, status=400)
                if product.current_stock < qty:
                    return JsonResponse(
                        {"error": f"Stock insuficiente para {product.name}"}, status=400
                    )
                if product.price is None or product.price <= 0:
                    return JsonResponse({"error": f"Configura un precio de venta mayor que cero para {product.name}"}, status=400)
                unit_price = product.price
                subtotal = (unit_price * qty).quantize(Decimal("0.01"))
                tax_rate = Decimal("19.00")
                base_amount = (subtotal / (Decimal("1") + tax_rate / Decimal("100"))).quantize(Decimal("0.01"))
                tax_amount = subtotal - base_amount
                total += subtotal
                sale_items_data.append((product, qty, unit_price, subtotal, tax_rate, tax_amount))
            total = total.quantize(Decimal("0.01"))
            invoice_number = _next_invoice_number()
            sale = Sale(
                id=_next_code(Sale, "VEN", 6),
                invoice_number=invoice_number,
                total=total,
                notes=notes,
                customer_info=customer_info,
                customer_document=customer_document,
                status="activa",
                created_by_id=user_id,
            )
            sale.save()
            product_names = []
            for product, qty, unit_price, subtotal, tax_rate, tax_amount in sale_items_data:
                previous_stock = product.current_stock
                new_stock = previous_stock - qty
                product.current_stock = new_stock
                product.save()
                SaleItem(
                    id=_next_code(SaleItem, "DET", 6),
                    sale_id=sale.id,
                    product_id=product.id,
                    quantity=qty,
                    unit_price=unit_price,
                    subtotal=subtotal,
                    tax_rate=tax_rate,
                    tax_amount=tax_amount,
                ).save()
                Movement(
                    id=_next_code(Movement, "MOV", 6),
                    product_id=product.id,
                    type="salida",
                    quantity=qty,
                    previous_stock=previous_stock,
                    new_stock=new_stock,
                    notes=f"Venta #{sale.id}",
                    created_by_id=user_id,
                ).save()
                product_names.append(f"{product.name} x{float(qty)}")
        log_action(
            request,
            "create_sale",
            f"Registró venta #{sale.id} por ${float(total):.2f} ({', '.join(product_names)})",
        )
        return JsonResponse(
            {
                "id": sale.id,
                "invoiceNumber": sale.invoice_number,
                "total": _f(sale.total),
                "notes": sale.notes,
                "customerInfo": customer_info,
                "customerDocument": customer_document,
                "status": sale.status,
                "createdBy": request.session.get("user_name"),
                "createdAt": sale.created_at.isoformat() if sale.created_at else None,
            },
            status=201,
        )
    return JsonResponse({"error": "Método no permitido"}, status=405)


@auth_required
def sale_detail(request, pk):
    try:
        sale = Sale.objects.select_related("created_by").get(pk=pk)
    except Sale.DoesNotExist:
        return JsonResponse({"error": "Venta no encontrada"}, status=404)
    if request.method == "GET":
        if request.session.get("user_role") != "admin" and sale.created_by_id != request.session.get("user_id"):
            return JsonResponse({"error": "Venta no encontrada"}, status=404)
        items = SaleItem.objects.select_related("product").filter(sale_id=pk)
        items_data = [
            {
                "id": si.id,
                "productId": si.product_id,
                "productName": si.product.name if si.product else "Producto eliminado",
                "quantity": _f(si.quantity),
                "unitPrice": _f(si.unit_price),
                "subtotal": _f(si.subtotal),
                "taxRate": _f(si.tax_rate),
                "taxAmount": _f(si.tax_amount),
                "unit": si.product.unit if si.product else "unidad",
            }
            for si in items
        ]
        ci = sale.customer_info
        if ci:
            try:
                decoded = json.loads(ci)
                if isinstance(decoded, str):
                    ci = decoded
            except Exception:
                pass
        return JsonResponse(
            {
                "id": sale.id,
                "invoiceNumber": sale.invoice_number or sale.id,
                "total": _f(sale.total),
                "notes": sale.notes,
                "customerInfo": ci,
                "customerDocument": sale.customer_document,
                "status": sale.status,
                "createdBy": sale.created_by.name if sale.created_by else None,
                "createdAt": sale.created_at.isoformat() if sale.created_at else None,
                "items": items_data,
            }
        )
    return JsonResponse({"error": "Método no permitido"}, status=405)


@auth_required
def sale_cancel(request, pk):
    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    if request.session.get("user_role") != "admin":
        return JsonResponse({"error": "Los empleados deben solicitar la anulación a un administrador"}, status=403)
    try:
        with transaction.atomic():
            sale = Sale.objects.select_for_update().get(pk=pk)
            _cancel_sale_and_restore_stock(sale, request.session.get("user_id"), "Anulación administrativa")
    except Sale.DoesNotExist:
        return JsonResponse({"error": "Venta no encontrada"}, status=404)
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)
    log_action(request, "cancel_sale", f"Canceló venta #{sale.id} (${float(sale.total):.2f})")
    return JsonResponse(
        {
            "id": sale.id,
            "total": _f(sale.total),
            "notes": sale.notes,
            "status": sale.status,
            "createdAt": sale.created_at.isoformat() if sale.created_at else None,
        }
    )


def _cancel_sale_and_restore_stock(sale, actor_id, movement_note):
    if sale.status == "cancelada":
        raise ValueError("La venta ya está cancelada")
    items = SaleItem.objects.select_related("product").filter(sale_id=sale.id)
    for item in items:
        product = Product.objects.select_for_update().get(pk=item.product_id)
        previous_stock = product.current_stock
        new_stock = previous_stock + item.quantity
        product.current_stock = new_stock
        product.save()
        Movement(
            id=_next_code(Movement, "MOV", 6),
            product_id=product.id,
            type="entrada",
            quantity=item.quantity,
            previous_stock=previous_stock,
            new_stock=new_stock,
            notes=f"{movement_note}: venta #{sale.id}",
            created_by_id=actor_id,
        ).save()
    sale.status = "cancelada"
    sale.save()


def _cancellation_request_dict(cancellation):
    sale = cancellation.sale
    customer = None
    if sale.customer_info:
        try:
            customer = json.loads(sale.customer_info)
        except Exception:
            customer = sale.customer_info
    return {
        "id": cancellation.id,
        "saleId": sale.id,
        "saleTotal": _f(sale.total),
        "saleStatus": sale.status,
        "customerInfo": customer,
        "requestedBy": cancellation.requested_by.name if cancellation.requested_by else "Usuario eliminado",
        "requestedAt": cancellation.created_at.isoformat() if cancellation.created_at else None,
        "reason": cancellation.reason,
        "status": cancellation.status,
        "reviewedBy": cancellation.reviewed_by.name if cancellation.reviewed_by else None,
        "reviewedAt": cancellation.reviewed_at.isoformat() if cancellation.reviewed_at else None,
        "reviewNote": cancellation.review_note,
    }


@auth_required
def sale_cancellation_requests(request):
    if request.method == "GET":
        query = SaleCancellationRequest.objects.select_related("sale", "requested_by", "reviewed_by")
        if request.session.get("user_role") == "admin":
            pending = list(query.filter(status="pendiente").order_by("-created_at")[:100])
            reviewed = list(query.exclude(status="pendiente").order_by("-created_at")[:20])
            items = pending + reviewed
        else:
            items = list(query.filter(requested_by_id=request.session.get("user_id")).order_by("-created_at")[:50])
        return JsonResponse([_cancellation_request_dict(item) for item in items], safe=False)

    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    if request.session.get("user_role") != "empleado":
        return JsonResponse({"error": "Solo los empleados deben enviar solicitudes de anulación"}, status=403)
    body = _body(request)
    sale_id = str(body.get("saleId") or "").strip()
    reason = str(body.get("reason") or "").strip()
    if not sale_id:
        return JsonResponse({"error": "La venta es obligatoria"}, status=400)
    try:
        with transaction.atomic():
            sale = Sale.objects.select_for_update().get(pk=sale_id)
            if sale.created_by_id != request.session.get("user_id"):
                return JsonResponse({"error": "Solo puedes solicitar la anulación de tus propias ventas"}, status=403)
            if sale.status != "activa":
                return JsonResponse({"error": "Solo se pueden solicitar anulaciones de ventas activas"}, status=400)
            if SaleCancellationRequest.objects.filter(sale_id=sale_id, status="pendiente").exists():
                return JsonResponse({"error": "Ya hay una solicitud pendiente para esta venta"}, status=409)
            cancellation = SaleCancellationRequest.objects.create(
                id=_next_code(SaleCancellationRequest, "SOL", 6),
                sale_id=sale_id,
                requested_by_id=request.session.get("user_id"),
                status="pendiente",
                reason=reason or None,
            )
    except Sale.DoesNotExist:
        return JsonResponse({"error": "Venta no encontrada"}, status=404)
    except IntegrityError:
        return JsonResponse({"error": "Ya hay una solicitud pendiente para esta venta"}, status=409)
    log_action(request, "request_sale_cancellation", f"Solicitó anular venta #{sale.id} ({cancellation.id})")
    cancellation = SaleCancellationRequest.objects.select_related("sale", "requested_by", "reviewed_by").get(pk=cancellation.id)
    return JsonResponse(_cancellation_request_dict(cancellation), status=201)


@admin_required
def sale_cancellation_request_review(request, pk):
    if request.method != "POST":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    body = _body(request)
    decision = body.get("decision")
    review_note = str(body.get("reviewNote") or "").strip()
    if decision not in ("aprobada", "rechazada"):
        return JsonResponse({"error": "La decisión debe ser aprobada o rechazada"}, status=400)

    try:
        with transaction.atomic():
            cancellation = SaleCancellationRequest.objects.select_for_update().select_related("sale").get(pk=pk)
            if cancellation.status != "pendiente":
                return JsonResponse({"error": "Esta solicitud ya fue revisada"}, status=409)
            if decision == "aprobada":
                sale = Sale.objects.select_for_update().get(pk=cancellation.sale_id)
                if sale.status != "activa":
                    return JsonResponse({"error": "La venta ya no está activa"}, status=409)
                _cancel_sale_and_restore_stock(
                    sale,
                    request.session.get("user_id"),
                    f"Anulación aprobada (solicitud {cancellation.id})",
                )
            cancellation.status = decision
            cancellation.reviewed_by_id = request.session.get("user_id")
            cancellation.review_note = review_note or None
            cancellation.reviewed_at = timezone.now()
            cancellation.save()
    except SaleCancellationRequest.DoesNotExist:
        return JsonResponse({"error": "Solicitud no encontrada"}, status=404)
    except Sale.DoesNotExist:
        return JsonResponse({"error": "La venta asociada ya no existe"}, status=404)
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=409)

    action = "approve_sale_cancellation" if decision == "aprobada" else "reject_sale_cancellation"
    log_action(request, action, f"{decision.capitalize()} solicitud {cancellation.id} para anular venta #{cancellation.sale_id}")
    cancellation = SaleCancellationRequest.objects.select_related("sale", "requested_by", "reviewed_by").get(pk=pk)
    return JsonResponse(_cancellation_request_dict(cancellation))


@admin_required
def dashboard_stats(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    from django.db.models import Count, Sum
    from datetime import date

    total_products = Product.objects.filter(is_deleted=False).count()
    total_categories = Category.objects.filter(is_deleted=False).count()
    total_movements = Movement.objects.count()

    from datetime import timedelta
    all_products = Product.objects.filter(is_deleted=False).values("current_stock", "min_stock", "unit_cost", "expiry_date")
    low_stock = 0
    total_value = 0.0
    expiring_count = 0
    today = date.today()
    threshold = today + timedelta(days=7)
    for p in all_products:
        cs = float(p["current_stock"] or 0)
        ms = float(p["min_stock"] or 0)
        pr = float(p["unit_cost"] or 0)
        if cs <= ms:
            low_stock += 1
        total_value += cs * pr
        exp = p["expiry_date"]
        if exp is not None and today <= exp <= threshold:
            expiring_count += 1

    sales_today = Sale.objects.filter(created_at__date=today, status="activa")
    total_sales_today = sum(float(s.total) for s in sales_today)
    total_sales_count = Sale.objects.filter(status="activa").count()

    return JsonResponse(
        {
            "totalProducts": total_products,
            "lowStockProducts": low_stock,
            "expiringProducts": expiring_count,
            "totalCategories": total_categories,
            "recentMovements": total_movements,
            "totalValue": total_value,
            "totalSalesToday": total_sales_today,
            "totalSalesCount": total_sales_count,
        }
    )


def _report_dates(request):
    from datetime import date as date_type
    date_from = request.GET.get("dateFrom", "")
    date_to = request.GET.get("dateTo", "")
    try:
        start = date_type.fromisoformat(date_from) if date_from else None
        end = date_type.fromisoformat(date_to) if date_to else None
    except (TypeError, ValueError):
        return None, None, JsonResponse({"error": "El rango de fechas no es válido"}, status=400)
    if start and end and start > end:
        return None, None, JsonResponse({"error": "La fecha inicial debe ser anterior o igual a la fecha final"}, status=400)
    return start, end, None


@admin_required
def reports_summary(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    from django.db.models import Count, Sum
    start, end, error = _report_dates(request)
    if error:
        return error
    sales_qs = Sale.objects.filter(status="activa")
    movements_qs = Movement.objects.all()
    if start:
        sales_qs = sales_qs.filter(created_at__date__gte=start)
        movements_qs = movements_qs.filter(created_at__date__gte=start)
    if end:
        sales_qs = sales_qs.filter(created_at__date__lte=end)
        movements_qs = movements_qs.filter(created_at__date__lte=end)
    sales_totals = sales_qs.aggregate(total=Sum("total"), count=Count("id"))
    return JsonResponse({
        "salesTotal": _f(sales_totals["total"]) or 0,
        "salesCount": sales_totals["count"] or 0,
        "movementCount": movements_qs.count(),
    })


def _csv_cell(value):
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@admin_required
def reports_export(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    kind = request.GET.get("kind", "")
    if kind not in ("inventory", "sales", "movements"):
        return JsonResponse({"error": "Tipo de reporte inválido"}, status=400)
    start, end, error = _report_dates(request)
    if error:
        return error

    if kind == "inventory":
        headers = ["Código", "Producto", "Tipo", "Proveedor", "Fecha de recepción", "Stock", "Stock mínimo", "Costo unitario", "Precio de venta", "Valor en inventario"]
        queryset = Product.objects.filter(is_deleted=False).select_related("category").order_by("name")
        def rows():
            for product in queryset.iterator(chunk_size=500):
                stock = product.current_stock or Decimal("0")
                unit_cost = product.unit_cost or Decimal("0")
                yield [product.id, product.name, product.category.name if product.category else "", product.supplier or "", product.received_date or "", stock, product.min_stock, unit_cost, product.price if product.price is not None else "", stock * unit_cost]
    elif kind == "sales":
        headers = ["Factura", "Fecha", "Cliente", "Estado", "Total", "Vendedor"]
        queryset = Sale.objects.select_related("created_by").order_by("-created_at")
        if start:
            queryset = queryset.filter(created_at__date__gte=start)
        if end:
            queryset = queryset.filter(created_at__date__lte=end)
        def rows():
            for sale in queryset.iterator(chunk_size=500):
                yield [sale.id, sale.created_at or "", sale.customer_info or "", sale.status, sale.total, sale.created_by.name if sale.created_by else ""]
    else:
        headers = ["Código", "Fecha", "Producto", "Tipo", "Cantidad", "Stock anterior", "Stock nuevo", "Proveedor", "Fecha de recepción", "Usuario", "Nota"]
        queryset = Movement.objects.select_related("product", "created_by").order_by("-created_at")
        if start:
            queryset = queryset.filter(created_at__date__gte=start)
        if end:
            queryset = queryset.filter(created_at__date__lte=end)
        def rows():
            for movement in queryset.iterator(chunk_size=500):
                yield [movement.id, movement.created_at or "", movement.product.name if movement.product else "", movement.type, movement.quantity, movement.previous_stock, movement.new_stock, movement.supplier or "", movement.received_date or "", movement.created_by.name if movement.created_by else "", movement.notes or ""]

    def stream_csv():
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        yield "\ufeff"
        writer.writerow(headers)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
        for row in rows():
            writer.writerow([_csv_cell(value) for value in row])
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)

    response = StreamingHttpResponse(stream_csv(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="defini-{kind}.csv"'
    response["Cache-Control"] = "no-store"
    return response


# ─── AUDIT ENDPOINTS ───────────────────────────────────────────────────────────

@admin_required
def audit_sessions(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT
                session_key,
                user_id,
                username,
                user_role,
                MIN(created_at) AS started_at,
                MAX(created_at) AS last_action_at,
                COUNT(*) AS total_events,
                SUM(CASE WHEN action = 'logout' THEN 1 ELSE 0 END) AS logged_out
            FROM audit_logs
            WHERE session_key != ''
            GROUP BY session_key, user_id, username, user_role
            ORDER BY MIN(created_at) DESC
            LIMIT 300
        """)
        cols = [c[0] for c in cursor.description]
        rows = cursor.fetchall()
    sessions = []
    for row in rows:
        r = dict(zip(cols, row))
        sessions.append({
            "sessionKey": r["session_key"],
            "userId": r["user_id"],
            "username": r["username"],
            "userRole": r["user_role"],
            "startedAt": r["started_at"].isoformat() if r["started_at"] else None,
            "lastActionAt": r["last_action_at"].isoformat() if r["last_action_at"] else None,
            "totalEvents": r["total_events"],
            "loggedOut": int(r["logged_out"] or 0) > 0,
        })
    return JsonResponse(sessions, safe=False)


@admin_required
def audit_session_detail(request, session_key):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    logs = AuditLog.objects.filter(session_key=session_key).order_by("created_at")
    data = [
        {
            "id": l.id,
            "action": l.action,
            "description": l.description,
            "createdAt": l.created_at.isoformat() if l.created_at else None,
        }
        for l in logs
    ]
    return JsonResponse(data, safe=False)


@admin_required
def audit_monthly_summary(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    from datetime import date
    year = int(request.GET.get("year", date.today().year))
    month = int(request.GET.get("month", date.today().month))
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT
                u.id AS user_id,
                u.name AS user_name,
                u.role AS user_role,
                DATE(m.created_at) AS activity_date,
                COUNT(*) AS movement_count
            FROM movements m
            JOIN users u ON u.id = m.created_by
            WHERE EXTRACT(YEAR FROM m.created_at) = %s
              AND EXTRACT(MONTH FROM m.created_at) = %s
            GROUP BY u.id, u.name, u.role, DATE(m.created_at)
            ORDER BY u.name, DATE(m.created_at)
        """, [year, month])
        cols = [c[0] for c in cursor.description]
        rows = cursor.fetchall()
    users_map = {}
    for row in rows:
        r = dict(zip(cols, row))
        uid = r["user_id"]
        if uid not in users_map:
            users_map[uid] = {
                "userId": uid,
                "userName": r["user_name"],
                "userRole": r["user_role"],
                "days": [],
            }
        users_map[uid]["days"].append({
            "date": r["activity_date"].isoformat() if r["activity_date"] else None,
            "movementCount": r["movement_count"],
        })
    return JsonResponse(list(users_map.values()), safe=False)


@admin_required
def audit_day_movements(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método no permitido"}, status=405)
    date_str = request.GET.get("date")
    user_id = request.GET.get("userId")
    if not date_str or not user_id:
        return JsonResponse({"error": "Parámetros requeridos: date, userId"}, status=400)
    qs = (
        Movement.objects.select_related("product", "created_by")
        .filter(created_by_id=user_id, created_at__date=date_str)
        .order_by("created_at")
    )
    data = [
        {
            "id": m.id,
            "productName": m.product.name if m.product else "Producto eliminado",
            "type": m.type,
            "quantity": _f(m.quantity),
            "previousStock": _f(m.previous_stock),
            "newStock": _f(m.new_stock),
            "notes": m.notes,
            "createdAt": m.created_at.isoformat() if m.created_at else None,
        }
        for m in qs
    ]
    return JsonResponse(data, safe=False)
