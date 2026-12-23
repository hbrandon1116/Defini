# Defini — Miniproyecto de inventario, Sprint 5

Este paquete conserva la versión corregida del Sprint 2 y agrega las funciones de inventario del Sprint 3. Incluye frontend, backend Django y la base de datos SQLite recibida.

## Funciones incluidas

- Usuarios, roles, validación de acceso y cédula en el formulario de creación.
- Administración de tipos de producto.
- Consulta, creación, actualización y eliminación recuperable de productos.
- Registro de entradas y salidas con actualización inmediata del stock.
- Rechazo de salidas cuando no hay existencias suficientes.
- Alertas de stock crítico y de productos vencidos o próximos a vencer.
- Historial filtrable de movimientos.
- Registro de ventas con validación de existencias, descuento automático y factura imprimible.
- Resumen de ventas, productos con stock crítico, valor del inventario y exportación de reportes CSV.
- Proveedor y fecha de recepción en los productos; los productos nuevos reciben por defecto la fecha local del día.
- Costo unitario separado del precio de venta; el valor del inventario se calcula con el costo.
- Anulación de ventas con devolución de existencias. El historial impide eliminar permanentemente productos vinculados.
- Cada entrada puede conservar su proveedor y fecha de recepción en el movimiento; los datos más recientes también actualizan la ficha del producto.
- Los empleados pueden registrar entradas y salidas con motivo. Los ajustes de stock y la administración del catálogo siguen bajo control administrativo.
- Las ventas de productos vencidos o sin precio válido se rechazan desde el servidor, y cada empleado consulta únicamente sus ventas.
- Exportación de inventario, ventas y movimientos generada en el servidor, sin el límite de 500 registros.
- La API protege las acciones con sesión vigente, permisos por rol y token CSRF.

Las eliminaciones de productos van a la papelera; la eliminación permanente se confirma desde esa sección.

## Estructura del ZIP descargable

```text
frontend/   Interfaz React, TypeScript y Vite
backend/    API Django, reglas de negocio y archivos de configuración
backend/data/inventario.sqlite3   Base SQLite con los datos del archivo recibido
```

El paquete descargable no incluye entornos virtuales, dependencias instaladas, contraseñas en texto plano ni scripts `.bat` o `.ps1`.

## Requisitos

- Python 3.11 o posterior.
- Node.js 20.19 o posterior y npm.

## Ejecución local

Instala las dependencias del backend una vez:

```bash
cd backend
pip install -r requirements.txt
```

En una terminal, inicia la API:

```bash
cd backend
python run.py
```

En otra terminal, inicia el frontend:

```bash
cd frontend
npm install
npm run dev
```

Abre `http://localhost:5173`. El frontend se conecta a la API local en `http://localhost:8080/api/`.

## Uso en una red local

El frontend escucha en todas las interfaces de red. Para abrirlo desde otro dispositivo de la misma red, usa la IP local del computador que lo ejecuta y permite el puerto del frontend en el firewall de la red privada. No configures reenvío de puertos del router ni lo expongas a Internet.

## Datos y credenciales

La base SQLite conserva los registros del archivo recibido, incluidos los usuarios y datos de prueba. No contiene contraseñas legibles; inicia sesión con las credenciales que ya usa el equipo. La clave de sesión se genera localmente al primer inicio y se guarda en `backend/data/.session_secret`.
