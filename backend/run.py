#!/usr/bin/env python3
import json
import os
import secrets
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(
    os.environ.get("INVENTARIO_DATA_DIR", BACKEND_DIR / "data")
).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "inventario.settings")
os.environ.setdefault("INVENTARIO_DATA_DIR", str(DATA_DIR))
sys.path.insert(0, str(BACKEND_DIR))

if not os.environ.get("SESSION_SECRET"):
    session_secret_file = DATA_DIR / ".session_secret"
    if session_secret_file.exists():
        os.environ["SESSION_SECRET"] = session_secret_file.read_text(encoding="utf-8").strip()
    else:
        generated_secret = secrets.token_urlsafe(48)
        try:
            descriptor = os.open(
                session_secret_file,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as secret_file:
                secret_file.write(generated_secret)
            os.environ["SESSION_SECRET"] = generated_secret
        except FileExistsError:
            os.environ["SESSION_SECRET"] = session_secret_file.read_text(
                encoding="utf-8"
            ).strip()

import bcrypt
import django

django.setup()

from django.core.management import call_command, execute_from_command_line
from django.db import connection

call_command("migrate", interactive=False, verbosity=1)

# El ID de cada tabla es un código legible, no un autoincremental:
#   users          -> cédula de la persona (ej. V-12345678)
#   categories     -> CAT-001
#   products       -> PRO-0001
#   movements      -> MOV-000001
#   sales          -> VEN-000001
#   sale_items     -> DET-000001
#   audit_logs     -> AUD-000001
schema_statements = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id VARCHAR(20) PRIMARY KEY,
        username VARCHAR(255) NOT NULL UNIQUE,
        name VARCHAR(255) NOT NULL,
        password_hash TEXT NOT NULL,
        role VARCHAR(50) NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS categories (
        id VARCHAR(20) PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        description TEXT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS products (
        id VARCHAR(20) PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        description TEXT NULL,
        category_id VARCHAR(20) NULL REFERENCES categories(id)
            ON DELETE SET NULL ON UPDATE CASCADE,
        unit VARCHAR(50) NOT NULL,
        current_stock DECIMAL(12, 4) NOT NULL DEFAULT 0,
        min_stock DECIMAL(12, 4) NOT NULL DEFAULT 0,
        price DECIMAL(12, 2) NULL,
        unit_cost DECIMAL(12, 2) NULL,
        expiry_date DATE NULL,
        supplier VARCHAR(255) NULL,
        received_date DATE NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS movements (
        id VARCHAR(20) PRIMARY KEY,
        product_id VARCHAR(20) NOT NULL REFERENCES products(id)
            ON DELETE CASCADE ON UPDATE CASCADE,
        type VARCHAR(50) NOT NULL,
        quantity DECIMAL(12, 4) NOT NULL,
        previous_stock DECIMAL(12, 4) NOT NULL,
        new_stock DECIMAL(12, 4) NOT NULL,
        notes TEXT NULL,
        supplier VARCHAR(255) NULL,
        received_date DATE NULL,
        created_by VARCHAR(20) NULL REFERENCES users(id)
            ON DELETE SET NULL ON UPDATE CASCADE,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sales (
        id VARCHAR(20) PRIMARY KEY,
        total DECIMAL(14, 2) NOT NULL,
        notes TEXT NULL,
        customer_info TEXT NULL,
        customer_document VARCHAR(30) NULL,
        invoice_number VARCHAR(20) NULL,
        status VARCHAR(50) NOT NULL DEFAULT 'activa',
        created_by VARCHAR(20) NULL REFERENCES users(id)
            ON DELETE SET NULL ON UPDATE CASCADE,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sale_items (
        id VARCHAR(20) PRIMARY KEY,
        sale_id VARCHAR(20) NOT NULL REFERENCES sales(id)
            ON DELETE CASCADE ON UPDATE CASCADE,
        product_id VARCHAR(20) NOT NULL REFERENCES products(id)
            ON DELETE CASCADE ON UPDATE CASCADE,
        quantity DECIMAL(12, 4) NOT NULL,
        unit_price DECIMAL(12, 2) NOT NULL,
        subtotal DECIMAL(14, 2) NOT NULL,
        tax_rate DECIMAL(5, 2) NOT NULL DEFAULT 0,
        tax_amount DECIMAL(14, 2) NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sale_cancellation_requests (
        id VARCHAR(50) PRIMARY KEY,
        sale_id VARCHAR(20) NOT NULL REFERENCES sales(id)
            ON DELETE CASCADE ON UPDATE CASCADE,
        requested_by VARCHAR(20) NULL REFERENCES users(id)
            ON DELETE SET NULL ON UPDATE CASCADE,
        reviewed_by VARCHAR(20) NULL REFERENCES users(id)
            ON DELETE SET NULL ON UPDATE CASCADE,
        status VARCHAR(20) NOT NULL DEFAULT 'pendiente',
        reason TEXT NULL,
        review_note TEXT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        reviewed_at DATETIME NULL
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_sale_cancel_pending
    ON sale_cancellation_requests (sale_id) WHERE status = 'pendiente'
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_logs (
        id VARCHAR(20) PRIMARY KEY,
        user_id VARCHAR(20) NOT NULL,
        username VARCHAR(255) NOT NULL,
        user_role VARCHAR(50) NOT NULL,
        action VARCHAR(100) NOT NULL,
        description TEXT NOT NULL,
        session_key VARCHAR(40) NOT NULL DEFAULT '',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
]


def _map_legacy_id(value, prefix, width):
    """Convierte un id numérico viejo (1, 2...) en un código legible."""
    if value is None:
        return None
    text = str(value)
    if text.isdigit():
        return f"{prefix}-{int(text):0{width}d}"
    return text


def _table_exists(cursor, table):
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", [table]
    )
    return cursor.fetchone() is not None


def _rows(cursor, table):
    if not _table_exists(cursor, table):
        return []
    cursor.execute(f"SELECT * FROM {table}")
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def migrate_legacy_ids():
    """Pasa una base vieja de ids numéricos a ids con significado lógico.

    Solo actúa una vez: si users.id ya es texto, no hace nada.
    Antes de tocar nada guarda una copia de seguridad del archivo SQLite.
    """
    db_path = Path(connection.settings_dict["NAME"])

    with connection.cursor() as cursor:
        if not _table_exists(cursor, "users"):
            return
        cursor.execute("PRAGMA table_info(users)")
        id_type = ""
        for column in cursor.fetchall():
            if column[1] == "id":
                id_type = (column[2] or "").upper()
                break

    if "INT" not in id_type:
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = db_path.with_name(f"{db_path.name}.bak-{stamp}")
    connection.close()
    shutil.copy2(db_path, backup_path)
    print(f"Copia de seguridad de la base creada en {backup_path.name}")

    raw = sqlite3.connect(str(db_path))
    raw.row_factory = sqlite3.Row
    raw.isolation_level = None
    cursor = raw.cursor()
    cursor.execute("PRAGMA foreign_keys = OFF")
    cursor.execute("BEGIN")
    try:
        users = _rows(cursor, "users")
        categories = _rows(cursor, "categories")
        products = _rows(cursor, "products")
        movements = _rows(cursor, "movements")
        sales = _rows(cursor, "sales")
        sale_items = _rows(cursor, "sale_items")
        audit_logs = _rows(cursor, "audit_logs")

        user_map = {row["id"]: _map_legacy_id(row["id"], "V", 8) for row in users}
        category_map = {
            row["id"]: _map_legacy_id(row["id"], "CAT", 3) for row in categories
        }
        product_map = {
            row["id"]: _map_legacy_id(row["id"], "PRO", 4) for row in products
        }
        movement_map = {
            row["id"]: _map_legacy_id(row["id"], "MOV", 6) for row in movements
        }
        sale_map = {row["id"]: _map_legacy_id(row["id"], "VEN", 6) for row in sales}
        sale_item_map = {
            row["id"]: _map_legacy_id(row["id"], "DET", 6) for row in sale_items
        }
        audit_map = {
            row["id"]: _map_legacy_id(row["id"], "AUD", 6) for row in audit_logs
        }

        for table in (
            "audit_logs",
            "sale_items",
            "movements",
            "sales",
            "products",
            "categories",
            "users",
        ):
            cursor.execute(f"DROP TABLE IF EXISTS {table}")

        for statement in schema_statements:
            cursor.execute(statement)

        for row in users:
            cursor.execute(
                """
                INSERT INTO users
                    (id, username, name, password_hash, role, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    user_map[row["id"]],
                    row["username"],
                    row["name"],
                    row["password_hash"],
                    row["role"],
                    row["is_active"],
                    row["created_at"],
                ],
            )

        for row in categories:
            cursor.execute(
                """
                INSERT INTO categories (id, name, description, created_at)
                VALUES (?, ?, ?, ?)
                """,
                [
                    category_map[row["id"]],
                    row["name"],
                    row["description"],
                    row["created_at"],
                ],
            )

        for row in products:
            cursor.execute(
                """
                INSERT INTO products
                    (id, name, description, category_id, unit, current_stock,
                     min_stock, price, expiry_date, created_at, unit_cost,
                     supplier, received_date)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    product_map[row["id"]],
                    row["name"],
                    row["description"],
                    category_map.get(row["category_id"]),
                    row["unit"],
                    row["current_stock"],
                    row["min_stock"],
                    row["price"],
                    row["expiry_date"],
                    row["created_at"],
                    row.get("unit_cost") if row.get("unit_cost") is not None else row["price"],
                    row.get("supplier"),
                    row.get("received_date"),
                ],
            )

        for row in movements:
            cursor.execute(
                """
                INSERT INTO movements
                    (id, product_id, type, quantity, previous_stock, new_stock,
                     notes, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    movement_map[row["id"]],
                    product_map.get(row["product_id"]),
                    row["type"],
                    row["quantity"],
                    row["previous_stock"],
                    row["new_stock"],
                    row["notes"],
                    user_map.get(row["created_by"]),
                    row["created_at"],
                ],
            )

        for row in sales:
            cursor.execute(
                """
                INSERT INTO sales
                    (id, total, notes, customer_info, status, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    sale_map[row["id"]],
                    row["total"],
                    row["notes"],
                    row["customer_info"],
                    row["status"],
                    user_map.get(row["created_by"]),
                    row["created_at"],
                ],
            )

        for row in sale_items:
            cursor.execute(
                """
                INSERT INTO sale_items
                    (id, sale_id, product_id, quantity, unit_price, subtotal)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    sale_item_map[row["id"]],
                    sale_map.get(row["sale_id"]),
                    product_map.get(row["product_id"]),
                    row["quantity"],
                    row["unit_price"],
                    row["subtotal"],
                ],
            )

        for row in audit_logs:
            cursor.execute(
                """
                INSERT INTO audit_logs
                    (id, user_id, username, user_role, action, description,
                     session_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    audit_map[row["id"]],
                    user_map.get(row["user_id"], str(row["user_id"])),
                    row["username"],
                    row["user_role"],
                    row["action"],
                    row["description"],
                    row["session_key"],
                    row["created_at"],
                ],
            )

        cursor.execute("COMMIT")
    except Exception:
        cursor.execute("ROLLBACK")
        raise
    finally:
        raw.close()

    print(
        "Ids migrados a formato legible: "
        f"{len(users)} usuarios, {len(categories)} tipos, {len(products)} productos."
    )


migrate_legacy_ids()

with connection.cursor() as cursor:
    cursor.execute("PRAGMA table_info(products)")
    existing_product_columns = {column[1] for column in cursor.fetchall()}
    cursor.execute("PRAGMA table_info(movements)")
    existing_movement_columns = {column[1] for column in cursor.fetchall()}
    cursor.execute("PRAGMA table_info(sales)")
    existing_sale_columns = {column[1] for column in cursor.fetchall()}
    cursor.execute("PRAGMA table_info(sale_items)")
    existing_sale_item_columns = {column[1] for column in cursor.fetchall()}
    required_product_columns = {"supplier", "received_date", "unit_cost"}
    missing_product_columns = required_product_columns - existing_product_columns
    missing_movement_columns = {"supplier", "received_date"} - existing_movement_columns
    missing_sale_columns = {"customer_document", "invoice_number"} - existing_sale_columns
    missing_sale_item_columns = {"tax_rate", "tax_amount"} - existing_sale_item_columns
    needs_schema_backup = any((missing_product_columns, missing_movement_columns, missing_sale_columns, missing_sale_item_columns))
    has_existing_schema = any((existing_product_columns, existing_movement_columns, existing_sale_columns, existing_sale_item_columns))
    if needs_schema_backup and has_existing_schema:
        database_path = Path(connection.settings_dict["NAME"])
        backup_path = database_path.with_name(
            f"{database_path.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        )
        backup_connection = sqlite3.connect(str(backup_path))
        try:
            connection.connection.backup(backup_connection)
        finally:
            backup_connection.close()
        print(f"Copia de seguridad de la base creada en {backup_path.name}")
    for statement in schema_statements:
        cursor.execute(statement)

    # Additive migration for Sprint 4/5: keep existing inventory records and
    # add nullable receiving metadata to databases created by Sprint 3.
    cursor.execute("PRAGMA table_info(products)")
    product_columns = {column[1] for column in cursor.fetchall()}
    cursor.execute("PRAGMA table_info(movements)")
    movement_columns = {column[1] for column in cursor.fetchall()}
    if "supplier" not in product_columns:
        cursor.execute("ALTER TABLE products ADD COLUMN supplier VARCHAR(255) NULL")
    if "received_date" not in product_columns:
        cursor.execute("ALTER TABLE products ADD COLUMN received_date DATE NULL")
    if "unit_cost" not in product_columns:
        cursor.execute("ALTER TABLE products ADD COLUMN unit_cost DECIMAL(12, 2) NULL")
        # Existing records use their former price as an initial cost estimate.
        cursor.execute("UPDATE products SET unit_cost = price WHERE unit_cost IS NULL AND price IS NOT NULL")
    if "supplier" not in movement_columns:
        cursor.execute("ALTER TABLE movements ADD COLUMN supplier VARCHAR(255) NULL")
    if "received_date" not in movement_columns:
        cursor.execute("ALTER TABLE movements ADD COLUMN received_date DATE NULL")

    cursor.execute("PRAGMA table_info(sales)")
    sale_columns = {column[1] for column in cursor.fetchall()}
    if "customer_document" not in sale_columns:
        cursor.execute("ALTER TABLE sales ADD COLUMN customer_document VARCHAR(30) NULL")
    if "invoice_number" not in sale_columns:
        cursor.execute("ALTER TABLE sales ADD COLUMN invoice_number VARCHAR(20) NULL")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sales_invoice_number ON sales(invoice_number) WHERE invoice_number IS NOT NULL")

    cursor.execute("PRAGMA table_info(sale_items)")
    sale_item_columns = {column[1] for column in cursor.fetchall()}
    if "tax_rate" not in sale_item_columns:
        cursor.execute("ALTER TABLE sale_items ADD COLUMN tax_rate DECIMAL(5, 2) NOT NULL DEFAULT 0")
        cursor.execute("UPDATE sale_items SET tax_rate = 19.00")
    if "tax_amount" not in sale_item_columns:
        cursor.execute("ALTER TABLE sale_items ADD COLUMN tax_amount DECIMAL(14, 2) NOT NULL DEFAULT 0")
        cursor.execute("UPDATE sale_items SET tax_amount = ROUND(subtotal * 19.00 / 119.00, 2)")

    cursor.execute("CREATE TABLE IF NOT EXISTS invoice_sequences (id INTEGER PRIMARY KEY CHECK (id = 1), last_value INTEGER NOT NULL DEFAULT 0)")
    cursor.execute("INSERT OR IGNORE INTO invoice_sequences (id, last_value) VALUES (1, 0)")
    cursor.execute("SELECT COUNT(*) FROM sales WHERE invoice_number IS NULL")
    unnumbered_sales = cursor.fetchone()[0]
    if unnumbered_sales:
        cursor.execute("SELECT last_value FROM invoice_sequences WHERE id = 1")
        next_number = cursor.fetchone()[0]
        cursor.execute("SELECT id FROM sales WHERE invoice_number IS NULL ORDER BY created_at, id")
        for (sale_id,) in cursor.fetchall():
            next_number += 1
            cursor.execute("UPDATE sales SET invoice_number = ? WHERE id = ?", (f"DEF-{next_number:06d}", sale_id))
        cursor.execute("UPDATE invoice_sequences SET last_value = ? WHERE id = 1", (next_number,))

from api.models import User


def load_seed_snapshot() -> None:
    seed_file = BACKEND_DIR / "seed_data.json"
    if not seed_file.is_file():
        return

    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM users")
        if cursor.fetchone()[0] > 0:
            return

    snapshot = json.loads(seed_file.read_text(encoding="utf-8"))
    from django.db import transaction

    with transaction.atomic():
        with connection.cursor() as cursor:
            for user in snapshot.get("users", []):
                cursor.execute(
                    """
                    INSERT INTO users
                        (id, username, name, password_hash, role, is_active, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        user["id"],
                        user["username"],
                        user["name"],
                        user["password_hash"],
                        user["role"],
                        user["is_active"],
                        user["created_at"],
                    ],
                )
            for category in snapshot.get("categories", []):
                cursor.execute(
                    """
                    INSERT INTO categories (id, name, description, created_at)
                    VALUES (%s, %s, %s, %s)
                    """,
                    [
                        category["id"],
                        category["name"],
                        category["description"],
                        category["created_at"],
                    ],
                )
            for product in snapshot.get("products", []):
                cursor.execute(
                    """
                    INSERT INTO products
                        (id, name, description, category_id, unit, current_stock,
                         min_stock, price, unit_cost, created_at, expiry_date)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        product["id"],
                        product["name"],
                        product["description"],
                        product["category_id"],
                        product["unit"],
                        product["current_stock"],
                        product["min_stock"],
                        product["price"],
                        product.get("unit_cost", product.get("price")),
                        product["created_at"],
                        product["expiry_date"],
                    ],
                )
    print(
        "Datos de prueba importados: "
        f"{len(snapshot.get('users', []))} usuarios, "
        f"{len(snapshot.get('categories', []))} tipos y "
        f"{len(snapshot.get('products', []))} productos."
    )


load_seed_snapshot()

if not User.objects.filter(username="admin").exists():
    initial_password = secrets.token_urlsafe(12)
    User.objects.create(
        id="V-00000000",
        username="admin",
        name="Administrador",
        password_hash=bcrypt.hashpw(
            initial_password.encode("utf-8"),
            bcrypt.gensalt(),
        ).decode("utf-8"),
        role="admin",
        is_active=True,
    )
    print("\nCuenta inicial creada")
    print("Usuario: admin")
    print(f"Contraseña temporal: {initial_password}")
    print("Guárdala: solo se muestra en este primer inicio.\n")

if os.environ.get("INVENTARIO_INIT_ONLY") == "1":
    print("Base de datos inicializada.")
    raise SystemExit(0)

port = os.environ.get("PORT", "8080")
print(f"API disponible en http://127.0.0.1:{port}/api/")
print("En desarrollo, ejecuta el frontend Vite en el puerto 5173.")
print("Para acceso por LAN, abre el frontend en la IP de este computador.")
print("No configures reenvío de puertos del router ni expongas el sistema a Internet.")
execute_from_command_line(
    ["manage.py", "runserver", f"0.0.0.0:{port}", "--noreload"]
)
