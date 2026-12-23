import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "inventario.settings")
django.setup()

from api.models import AuditLog, User, Category, Product, Sale

def update_logs():
    print("Actualizando registros de la papelera...")
    # Corregido: el filtro de Django es description__startswith, no description__startswith como variable
    logs = AuditLog.objects.filter(action__icontains="delete").exclude(description__startswith="delete:")
    
    count = 0
    for log in logs:
        desc = log.description
        try:
            obj_id = None
            if "categoría" in desc.lower():
                name = desc.split("'")[1] if "'" in desc else ""
                if name:
                    obj = Category.objects.filter(name=name).first()
                    if obj: obj_id = obj.id
            elif "producto" in desc.lower():
                name = desc.split("'")[1] if "'" in desc else ""
                if name:
                    obj = Product.objects.filter(name=name).first()
                    if obj: obj_id = obj.id
            elif "usuario" in desc.lower():
                username = desc.split("'")[1] if "'" in desc else ""
                if username:
                    obj = User.objects.filter(username=username).first()
                    if obj: obj_id = obj.id
            
            if obj_id:
                log.description = f"delete:{obj_id}|{desc}"
                log.save()
                count += 1
        except Exception as e:
            print(f"Error actualizando log {log.id}: {e}")

    print(f"Se actualizaron {count} registros exitosamente.")

if __name__ == "__main__":
    update_logs()
